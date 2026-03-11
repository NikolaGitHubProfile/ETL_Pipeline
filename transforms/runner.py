"""Transform runner: reads YAML config and applies transform functions to each field.

Responsibilities:
1. Resolve dot-notation and array-notation field paths from raw supplier dicts.
2. Apply the ordered list of transform functions using Polars vectorised operations.
3. Apply row-level filters using Polars boolean expressions.

Field mapping (step 1) runs in Python because it must traverse arbitrary nested dict
structures (dot-notation, array wildcards) that do not map cleanly to a DataFrame
schema.  Once fields are flat and renamed, the data is handed to Polars for steps 2
and 3, which gives a large performance improvement at typical feed sizes (60 000+ rows).

The runner does NOT know about lock logic or FTP — it operates purely on in-memory
data and returns a new list of transformed dicts using internal field names.
"""

from __future__ import annotations

from typing import Any

import polars as pl
import structlog

from transforms import functions as fn_module
from transforms.functions import _CURRENCY_RATES

logger = structlog.get_logger(__name__)

# Registry of Python transform functions — used as fallback for map_elements calls
_FUNCTIONS: dict[str, Any] = {
    name: getattr(fn_module, name)
    for name in dir(fn_module)
    if callable(getattr(fn_module, name)) and not name.startswith("_")
}

# Polars filter operators
_POLARS_OPS: dict[str, Any] = {
    "gte": lambda e, t: e >= t,
    "gt":  lambda e, t: e > t,
    "lte": lambda e, t: e <= t,
    "lt":  lambda e, t: e < t,
    "eq":  lambda e, t: e == t,
    "ne":  lambda e, t: e != t,
}


def _aggregate_values(
    value: Any,
    operation: str = "sum",
    default: Any = 0,
    separator: str = ", ",
) -> Any:
    """Aggregate a list of values from a repeated XML tag into a single scalar.

    Normalises *value* to a list first, so scalar inputs are handled gracefully
    (e.g. when only one child element exists and the parser didn't wrap it).

    Supported operations:
        ``sum``   — sum all numeric values (default). Returns *default* if no
                    numeric values are found.
        ``max``   — maximum numeric value.
        ``min``   — minimum numeric value.
        ``count`` — count of non-empty items in the list.
        ``first`` — first non-empty item (raw, not cast to float).
        ``join``  — join all non-empty string representations with *separator*.

    Args:
        value:     Resolved field value — may be a list, a scalar, or ``""``.
        operation: Aggregation function name (see above).
        default:   Returned when the list is empty, all values are non-numeric,
                   or the source path doesn't exist.
        separator: Delimiter used by the ``join`` operation.

    Returns:
        Aggregated scalar result.
    """
    # Normalise to flat list; discard empty/None items
    if value is None or value == "":
        return default
    items: list = value if isinstance(value, list) else [value]
    items = [v for v in items if v is not None and v != ""]

    if not items:
        return default

    if operation == "join":
        return separator.join(str(v) for v in items)

    if operation == "count":
        return len(items)

    if operation == "first":
        return items[0]

    # Numeric operations: cast each item to float, skip non-numeric
    numeric: list[float] = []
    for v in items:
        try:
            numeric.append(float(str(v).replace(",", ".")))
        except (TypeError, ValueError):
            pass

    if not numeric:
        return default

    if operation == "sum":
        return sum(numeric)
    if operation == "max":
        return max(numeric)
    if operation == "min":
        return min(numeric)

    logger.warning("aggregate_unknown_operation", operation=operation)
    return default


class TransformRunner:
    """Apply field mapping, transforms, and filters defined in a supplier YAML config.

    Field mapping runs in Python to handle arbitrary nested paths and array wildcards.
    Transforms and filters run as vectorised Polars operations — at 60 000 rows the
    difference vs. a Python loop is roughly 50–100×.

    Usage::

        runner = TransformRunner(config)
        transformed_rows = runner.run(raw_rows)
    """

    def __init__(self, config: dict[str, Any], params_rows: list[dict[str, Any]] | None = None) -> None:
        """Initialise with a parsed supplier YAML config dict.

        Args:
            config: Full parsed YAML config for one supplier.
            params_rows: Optional rows from the 'Params' sheet in postavke.xlsx.
                Each row has keys Parametar, Kategorija, Brand, Vrijednost.
                When provided, dynamic_param transform steps will resolve
                per-row values from this table instead of using the YAML default.
        """
        self.config = config
        self.supplier = config.get("supplier", "unknown")

        # Normalise field_mapping: extract inline transforms into self.transforms.
        # Three supported forms in the YAML:
        #   1. Simple string:  "field: source_path"  — unchanged
        #   2. Expanded direct: "field: {source: path, transforms: [...]}"
        #      → field_mapping stores only the path string; transforms extracted.
        #   3. Complex type WITH inline transforms:
        #      "field: {type: split, ..., transforms: [...]}"
        #      → field_mapping stores the dict minus "transforms"; transforms extracted.
        raw_mapping: dict[str, Any] = config.get("field_mapping", {})
        self.field_mapping: dict[str, Any] = {}
        inline_transforms: dict[str, list[dict[str, Any]]] = {}

        for field, value in raw_mapping.items():
            if isinstance(value, dict) and "source" in value and "type" not in value:
                # Expanded direct form: {source: "path", transforms: [...]}
                self.field_mapping[field] = value["source"]
                if "transforms" in value:
                    inline_transforms[field] = value["transforms"]
            elif isinstance(value, dict) and "type" in value and "transforms" in value:
                # Complex type (static/split/spec_builder/...) WITH inline transforms
                inline_transforms[field] = value["transforms"]
                self.field_mapping[field] = {k: v for k, v in value.items() if k != "transforms"}
            else:
                # Simple string OR complex type without transforms — pass through unchanged
                self.field_mapping[field] = value

        # Inline transforms override top-level; top-level kept for backward compatibility
        top_level: dict[str, list[dict[str, Any]]] = config.get("transforms", {})
        self.transforms: dict[str, list[dict[str, Any]]] = {**top_level, **inline_transforms}

        self.filters: list[dict[str, Any]] = config.get("filters", [])
        self.params_rows: list[dict[str, Any]] = params_rows or []
        self.logger = structlog.get_logger(__name__).bind(supplier=self.supplier)
        self._template_skip_counts: dict[str, int] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(self, raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Map fields, apply transforms, then filter rows.

        Field mapping runs row-by-row in Python to resolve nested paths.
        Transforms and filters use Polars vectorised operations.

        Args:
            raw_rows: List of dicts from the adapter, using supplier field names.

        Returns:
            List of dicts using internal field names, with transforms applied and
            filter-failing rows excluded.
        """
        # Step 1: field mapping — Python (nested path resolution)
        self._template_skip_counts = {}
        mapped = [self._map_fields(row) for row in raw_rows]
        for field, count in self._template_skip_counts.items():
            self.logger.warning(
                "template_required_sources_skipped",
                field=field,
                skipped_rows=count,
                total_rows=len(raw_rows),
            )
        if not mapped:
            return []

        # Step 2: convert to Polars DataFrame
        df = pl.DataFrame(mapped)

        # Force identifier columns to String so Polars cannot infer them as Int64
        # and silently drop leading zeros (e.g. EAN "0012345678905" → 12345678905).
        _ID_COLUMNS = {"sifra_original", "ean", "barkod", "partno"}
        id_cast = [pl.col(c).cast(pl.String) for c in _ID_COLUMNS if c in df.columns]
        if id_cast:
            df = df.with_columns(id_cast)

        # Step 2.5: resolve per-row dynamic param values into __param_* columns
        param_names = self._collect_dynamic_param_names()
        if param_names:
            df = self._add_param_columns(df, param_names)

        # Step 3: transforms — build one chained expression per configured field
        current_cols = list(df.columns)
        exprs = [
            self._build_transform_expr(field, steps, current_cols).alias(field)
            for field, steps in self.transforms.items()
            if field in df.columns
        ]
        if exprs:
            df = df.with_columns(exprs)

        # Drop helper __param_* columns — they must not appear in the output
        drop = [c for c in df.columns if c.startswith("__param_")]
        if drop:
            df = df.drop(drop)

        # Step 4: row-level filters — Polars boolean expressions
        for f in self.filters:
            df = self._apply_filter(df, f)

        self.logger.info(
            "transform_runner_complete",
            rows_in=len(raw_rows),
            rows_after_filter=len(df),
            rows_dropped=len(raw_rows) - len(df),
        )

        # Step 5: convert back to list[dict] — interface unchanged for downstream
        return df.to_dicts()

    # ------------------------------------------------------------------
    # Private: field mapping (Python — handles nested paths and [*] wildcards)
    # ------------------------------------------------------------------

    def _map_fields(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Resolve supplier field paths to internal field names.

        Supports:
        - Simple key:      ``"ProductID"``
        - Dot-notation:    ``"Price.Net"``       → ``raw["Price"]["Net"]``
        - Array wildcard:  ``"Images[*].URL"``   → list of URL strings
        - Dict mapping:    ``{type: static, ...}`` / ``{type: split, ...}`` /
                           ``{type: spec_builder, ...}``

        Unmapped fields from the raw dict are silently discarded.

        Args:
            raw: One product dict with supplier field names.

        Returns:
            Dict with internal field names and resolved values.
        """
        result: dict[str, Any] = {}
        for internal_name, supplier_path in self.field_mapping.items():
            if isinstance(supplier_path, dict):
                result[internal_name] = self._resolve_complex_mapping(raw, supplier_path, internal_name)
            else:
                result[internal_name] = self._resolve_path(raw, supplier_path)
        return result

    def _resolve_complex_mapping(self, raw: dict[str, Any], mapping_def: dict[str, Any], field_name: str = "") -> Any:
        """Handle dict-type field_mapping entries (``static``, ``split``, ``spec_builder``).

        Args:
            raw: One raw product dict from the supplier adapter.
            mapping_def: The dict value from field_mapping, must have a ``type`` key.

        Returns:
            Resolved value according to the mapping type, or ``""`` for unknown types.
        """
        mapping_type = mapping_def.get("type")

        if mapping_type == "static":
            return mapping_def.get("value")

        if mapping_type == "split":
            source = str(mapping_def.get("source", ""))
            delimiter = str(mapping_def.get("delimiter", " > "))
            index = int(mapping_def.get("index", 0))
            raw_value = self._resolve_path(raw, source)
            if not isinstance(raw_value, str) or not raw_value:
                return ""
            parts = raw_value.split(delimiter)
            if index < 0 or index >= len(parts):
                return ""
            return parts[index]

        if mapping_type == "spec_builder":
            delimiter = str(mapping_def.get("delimiter", "§"))
            items = mapping_def.get("items") or []
            parts: list[str] = []
            for item in items:
                label = str(item.get("label", ""))
                source = str(item.get("source", ""))
                val = self._resolve_path(raw, source)
                # Optional singular inline transform (type: ...) applied before spec string.
                if "transform" in item:
                    t = item["transform"]
                    fn = _FUNCTIONS.get(t.get("type", ""))
                    if fn:
                        fn_kwargs = {k: v for k, v in t.items() if k != "type"}
                        val = fn(val, **fn_kwargs)
                    else:
                        self.logger.warning("spec_builder_unknown_transform", function=t.get("type"))
                if val is None or val == "":
                    continue
                # Optional per-item transforms list applied before the value enters the spec string.
                for step in (item.get("transforms") or []):
                    fn_name = step.get("type", "")
                    kwargs = {k: v for k, v in step.items() if k != "type"}
                    fn = _FUNCTIONS.get(fn_name)
                    if fn:
                        val = fn(val, **kwargs)
                    else:
                        self.logger.warning("spec_builder_unknown_transform", function=fn_name)
                if val is None or val == "":
                    continue
                parts.append(f"{label}:{val}")
            return delimiter.join(parts)

        if mapping_type == "template":
            import re
            template = str(mapping_def.get("template", ""))
            required = mapping_def.get("required_sources") or []
            keys = re.findall(r"\{(\w+)\}", template)
            resolved = {k: self._resolve_path(raw, k) for k in keys}
            if any(not resolved.get(r) for r in required):
                if field_name:
                    self._template_skip_counts[field_name] = (
                        self._template_skip_counts.get(field_name, 0) + 1
                    )
                return ""
            try:
                return template.format(**resolved)
            except KeyError:
                return ""

        if mapping_type == "split_list":
            source = str(mapping_def.get("source", ""))
            delimiter = mapping_def.get("delimiter")
            prepend = str(mapping_def.get("prepend", ""))
            val = self._resolve_path(raw, source)
            if val is None or val == "":
                return []
            if isinstance(val, list):
                result: list = val
            elif isinstance(val, str):
                if delimiter:
                    result = [v for v in val.split(str(delimiter)) if v]
                else:
                    result = [val]
            else:
                return []
            if prepend:
                return [str(prepend) + str(v) for v in result]
            return result

        if mapping_type == "multi_source_list":
            import re
            sources = mapping_def.get("sources", [])
            do_cdata = bool(mapping_def.get("cdata_strip", False))
            result: list[str] = []
            for source in sources:
                val = self._resolve_path(raw, source)
                if not val or val == "":
                    continue
                if isinstance(val, str):
                    if do_cdata:
                        val = re.sub(r"^!\s*\[CDATA\[", "", val.strip())
                        val = re.sub(r"\]\]\s*$", "", val).strip()
                    else:
                        val = val.strip()
                if val:
                    result.append(str(val))
            return result

        if mapping_type == "aggregate":
            source = str(mapping_def.get("source", ""))
            operation = str(mapping_def.get("operation", "sum"))
            default = mapping_def.get("default", 0)
            separator = str(mapping_def.get("separator", ", "))
            val = self._resolve_path(raw, source)
            return _aggregate_values(val, operation=operation, default=default, separator=separator)

        self.logger.warning("unknown_field_mapping_type", mapping_type=mapping_type)
        return ""

    def _resolve_path(self, data: dict[str, Any], path: str) -> Any:
        """Resolve a field path (possibly nested or array-wildcard) from a dict.

        Args:
            data: The source dict (may be nested).
            path: A dot-notation path, optionally with ``[*]`` for list expansion.

        Returns:
            The resolved value, a list of values for ``[*]`` paths, or ``""``
            if the path does not exist.
        """
        if "[*]" in path:
            return self._resolve_array_path(data, path)

        parts = path.split(".")
        current: Any = data
        for part in parts:
            if not isinstance(current, dict):
                return ""
            current = current.get(part, "")
        return current

    def _resolve_array_path(self, data: dict[str, Any], path: str) -> list[Any]:
        """Resolve an array-wildcard path like ``"Images[*].URL"``.

        Splits on ``[*]`` to get the list key and the sub-path within each item,
        then collects one value from every element in the list.

        Args:
            data: The source dict.
            path: Path containing ``[*]``, e.g. ``"Images[*].URL"``.

        Returns:
            List of values extracted from each list element.
        """
        before, _, after = path.partition("[*]")
        list_value: Any = self._resolve_path(data, before) if before else data
        if not isinstance(list_value, list):
            list_value = [list_value] if list_value != "" else []

        sub_path = after.lstrip(".")
        results: list[Any] = []
        for item in list_value:
            if sub_path:
                results.append(self._resolve_path(item if isinstance(item, dict) else {}, sub_path))
            else:
                results.append(item)
        return results

    # ------------------------------------------------------------------
    # Private: Polars transforms
    # ------------------------------------------------------------------

    def _build_transform_expr(
        self, field: str, steps: list[dict[str, Any]], df_columns: list[str] | None = None
    ) -> pl.Expr:
        """Chain all transform steps for one field into a single Polars expression.

        Args:
            field: Internal field name (column name in the DataFrame).
            steps: Ordered list of transform step dicts from the YAML config.
            df_columns: Current DataFrame column list — required so that
                dynamic_param steps can detect whether __param_* helper
                columns are present.

        Returns:
            A Polars expression that applies all steps in order.
        """
        expr = pl.col(field)
        cols = df_columns or []
        for step in steps:
            fn_name = step.get("type", "")
            kwargs = {k: v for k, v in step.items() if k != "type"}
            expr = self._step_to_expr(expr, fn_name, kwargs, cols)
        return expr

    def _step_to_expr(
        self, expr: pl.Expr, fn_name: str, kwargs: dict[str, Any], df_columns: list[str] | None = None
    ) -> pl.Expr:
        """Map one YAML transform step to a Polars expression.

        Numeric and most string operations are fully vectorised.
        ``capitalize`` and ``specs_formatter`` use ``map_elements`` because
        Polars has no exact equivalent — they still benefit from Polars'
        thread-level parallelism.

        Args:
            expr: Accumulated Polars expression from previous steps.
            fn_name: Transform function name from the YAML ``type`` key.
            kwargs: Remaining YAML keys (parameters) for the step.

        Returns:
            Updated Polars expression with this step applied.
        """
        # ── String ──────────────────────────────────────────────────────
        if fn_name == "strip":
            return expr.cast(pl.String).str.strip_chars()

        if fn_name == "lowercase":
            return expr.cast(pl.String).str.to_lowercase()

        if fn_name == "uppercase":
            return expr.cast(pl.String).str.to_uppercase()

        if fn_name == "capitalize":
            # Polars str.to_titlecase() capitalises every word.
            # Python str.capitalize() uppercases only the first character and
            # lowercases the rest — semantically different, so use map_elements.
            return expr.cast(pl.String).map_elements(
                lambda v: v.capitalize() if v else v,
                return_dtype=pl.String,
            )

        if fn_name == "replace":
            find = str(kwargs.get("find", ""))
            repl = str(kwargs.get("replace", ""))
            return expr.cast(pl.String).str.replace_all(find, repl, literal=True)

        if fn_name == "truncate":
            max_len = int(kwargs.get("max_len", 255))
            return expr.cast(pl.String).str.slice(0, max_len)

        # ── Price / numeric ──────────────────────────────────────────────
        # strict=False: values that cannot be cast (e.g. empty string, "N/A")
        # become null instead of raising an error.

        if fn_name == "price_margin":
            pct = float(kwargs.get("margin_pct", 0))
            return expr.cast(pl.Float64, strict=False) * (1 + pct / 100)

        if fn_name == "add_vat":
            pct = float(kwargs.get("vat_pct", 25))
            return expr.cast(pl.Float64, strict=False) * (1 + pct / 100)
        
        if fn_name in ("remove_vat", "pdvdown"):
            if fn_name == "pdvdown":
                self.logger.warning("pdvdown_deprecated", use_instead="remove_vat")
            pct = float(kwargs.get("vat_pct", 25))
            divisor = 1 + pct / 100
            if divisor == 0:
                self.logger.warning("remove_vat_zero_divisor")
                return expr
            return expr.cast(pl.Float64, strict=False) / divisor

        if fn_name == "apply_discount":
            pct = float(kwargs.get("discount_pct", 0))
            return expr.cast(pl.Float64, strict=False) * (1 - pct / 100)

        if fn_name == "fixed_adjustment":
            amount = float(kwargs.get("amount", 0))
            return expr.cast(pl.Float64, strict=False) + amount

        if fn_name == "round_price":
            decimals = int(kwargs.get("decimals", 2))
            return expr.cast(pl.Float64, strict=False).round(decimals)

        if fn_name == "divide_by":
            divisor = float(kwargs.get("divisor", 1.0))
            if divisor == 0:
                self.logger.warning("divide_by_zero_divisor")
                return expr
            return expr.cast(pl.Float64, strict=False) / divisor

        if fn_name == "divide_by_discount":
            pct = float(kwargs.get("discount_pct", 0))
            divisor = 1 - pct / 100
            if divisor == 0:
                self.logger.warning("divide_by_discount_zero_divisor")
                return expr
            return expr.cast(pl.Float64, strict=False) / divisor

        if fn_name == "round_to_99":
            return expr.cast(pl.Float64, strict=False).ceil() - 0.01

        if fn_name == "round_to_multiple":
            multiple = float(kwargs.get("multiple", 100))
            direction = str(kwargs.get("direction", "up"))
            adjust = float(kwargs.get("adjust", 0))
            base = expr.cast(pl.Float64, strict=False)
            if direction == "up":
                rounded = (base / multiple).ceil() * multiple
            elif direction == "down":
                rounded = (base / multiple).floor() * multiple
            else:
                rounded = (base / multiple).round(0) * multiple
            return rounded + adjust

        if fn_name == "clamp":
            lo = float(kwargs.get("min", 0))
            hi = float(kwargs.get("max", 99999))
            return expr.cast(pl.Float64, strict=False).clip(lo, hi)

        if fn_name == "convert_currency":
            from_curr = str(kwargs.get("from_currency", "EUR")).upper()
            to_curr = str(kwargs.get("to_currency", "EUR")).upper()
            if from_curr == to_curr:
                return expr.cast(pl.Float64, strict=False)
            rate = _CURRENCY_RATES.get((from_curr, to_curr))
            if rate is None:
                self.logger.warning(
                    "convert_currency_unsupported_pair",
                    from_currency=from_curr,
                    to_currency=to_curr,
                )
                return expr
            return expr.cast(pl.Float64, strict=False) * rate

        # ── Mixed / complex ──────────────────────────────────────────────

        if fn_name == "default_if_null":
            default = str(kwargs.get("default", ""))
            filled = expr.cast(pl.String).fill_null(default)
            return pl.when(filled == "").then(pl.lit(default)).otherwise(filled)

        if fn_name == "map_availability":
            mapping: dict = kwargs.get("mapping_dict") or {}
            if not mapping:
                return expr
            return expr.cast(pl.String).replace({str(k): str(v) for k, v in mapping.items()})

        if fn_name == "specs_formatter":
            sep = str(kwargs.get("separator", " | "))
            py_fn = _FUNCTIONS["specs_formatter"]
            return expr.map_elements(
                lambda v: py_fn(v, separator=sep),
                return_dtype=pl.String,
            )

        if fn_name == "map_value":
            mapping: dict = kwargs.get("mapping") or {}
            has_on_missing = "on_missing" in kwargs
            on_missing_val = kwargs.get("on_missing")
            py_fn = _FUNCTIONS["map_value"]
            # Infer return dtype from the mapping values (and on_missing if present).
            # Mapping DA→100/NE→0 must produce Int64, not String.
            all_vals = list(mapping.values()) + ([on_missing_val] if has_on_missing else [])
            if all_vals and all(isinstance(v, int) and not isinstance(v, bool) for v in all_vals):
                ret_dtype: pl.PolarsDataType = pl.Int64
            elif all_vals and all(isinstance(v, float) for v in all_vals):
                ret_dtype = pl.Float64
            else:
                ret_dtype = pl.String
            if has_on_missing:
                return expr.map_elements(
                    lambda v, m=mapping, om=on_missing_val: py_fn(v, mapping=m, on_missing=om),
                    return_dtype=ret_dtype,
                )
            return expr.map_elements(
                lambda v, m=mapping: py_fn(v, mapping=m),
                return_dtype=ret_dtype,
            )

        if fn_name == "prefix":
            pfx = str(kwargs.get("value", ""))
            return pl.lit(pfx).cast(pl.String) + expr.cast(pl.String)

        if fn_name == "suffix":
            sfx = str(kwargs.get("value", ""))
            return expr.cast(pl.String) + pl.lit(sfx).cast(pl.String)

        if fn_name == "cdata_strip":
            return (
                expr.cast(pl.String)
                .str.replace(r"^!\s*\[CDATA\[", "", literal=False)
                .str.replace(r"\]\]\s*$", "", literal=False)
                .str.strip_chars()
            )

        if fn_name == "decimal_cleanup":
            return expr.cast(pl.String).str.replace_all(",", ".", literal=True)

        if fn_name == "localize_decimal":
            decimals = int(kwargs.get("decimals", 2))
            if decimals == 0:
                # Cast to Int64 first so Polars produces "35299", not "35299.0"
                return (
                    expr.cast(pl.Float64, strict=False)
                    .round(0)
                    .cast(pl.Int64, strict=False)
                    .cast(pl.String)
                )
            return (
                expr.cast(pl.Float64, strict=False)
                .round(decimals)
                .cast(pl.String)
                .str.replace(".", ",", literal=True)
            )

        # ── Quantity threshold (static variant) ─────────────────────────
        if fn_name == "quantity_threshold":
            thr = float(kwargs.get("threshold", 0))
            qty = expr.cast(pl.Float64, strict=False)
            if thr == 0:
                return qty
            return pl.when(qty <= thr).then(pl.lit(0.0)).otherwise(qty)

        if fn_name == "regex_extract":
            pat = str(kwargs.get("pattern", ""))
            grp = int(kwargs.get("group", 1))
            fallback = str(kwargs.get("match_not_found", ""))
            return (
                expr.cast(pl.String)
                    .str.extract(pat, group_index=grp)
                    .fill_null(fallback)
            )

        # ── Dynamic param (value resolved per-row from Params sheet) ────
        if fn_name == "dynamic_param":
            param_name = str(kwargs.get("param", ""))
            transform_name = str(kwargs.get("transform", ""))
            default_val = float(kwargs.get("default", 0))
            col_name = f"__param_{param_name}"
            known = df_columns or []

            # Use per-row param column if present; fall back to YAML default
            param_val: pl.Expr = (
                pl.col(col_name).fill_null(pl.lit(default_val))
                if col_name in known
                else pl.lit(default_val)
            )

            if transform_name == "apply_discount":
                return expr.cast(pl.Float64, strict=False) * (1 - param_val / 100)
            if transform_name == "price_margin":
                return expr.cast(pl.Float64, strict=False) * (1 + param_val / 100)
            if transform_name == "add_vat":
                return expr.cast(pl.Float64, strict=False) * (1 + param_val / 100)
            if transform_name == "divide_by_discount":
                return expr.cast(pl.Float64, strict=False) / (1 - param_val / 100)
            if transform_name in ("remove_vat", "pdvdown"):
                if transform_name == "pdvdown":
                    self.logger.warning("pdvdown_deprecated", use_instead="remove_vat")
                divisor_expr = 1 + param_val / 100
                return expr.cast(pl.Float64, strict=False) / divisor_expr
            if transform_name == "quantity_threshold":
                qty = expr.cast(pl.Float64, strict=False)
                return pl.when((param_val > 0) & (qty <= param_val)).then(pl.lit(0.0)).otherwise(qty)

            # Unknown nested transform — fall back to static call with YAML default
            fallback_key = str(kwargs.get("param_key", "value"))
            return self._step_to_expr(expr, transform_name, {fallback_key: default_val}, known)

        self.logger.warning("unknown_transform_function", function=fn_name)
        return expr

    # ------------------------------------------------------------------
    # Private: dynamic params (Params sheet lookup)
    # ------------------------------------------------------------------

    def _collect_dynamic_param_names(self) -> list[str]:
        """Collect distinct param names used in any dynamic_param transform step.

        Scans all transform lists for steps of type 'dynamic_param' and returns
        the unique param names found — these are the rows in the Params sheet.

        Returns:
            Ordered list of unique param name strings (insertion order).
        """
        names: list[str] = []
        for steps in self.transforms.values():
            for step in steps:
                if step.get("type") == "dynamic_param":
                    name = step.get("param", "")
                    if name and name not in names:
                        names.append(name)
        return names

    def _add_param_columns(self, df: pl.DataFrame, param_names: list[str]) -> pl.DataFrame:
        """Add one __param_<name> Float64 column per dynamic param to the DataFrame.

        Each column holds the resolved parameter value for that row, based on the
        four-level priority: brand+kategorija > brand > kategorija > supplier default.
        Rows where no match is found get null (the transform step fills null with the
        YAML default at expression-evaluation time).

        The brand value can be sourced from:
        - A direct field (params_lookup.brand_field) if mapped in field_mapping.
        - A spec string (params_lookup.brand_extract) parsed as "Label:Value§..." format.
        If neither is configured, brand matching is skipped.

        Args:
            df: DataFrame after field mapping (contains internal field names).
            param_names: List of param names to resolve (from _collect_dynamic_param_names).

        Returns:
            DataFrame with additional __param_* Float64 columns appended.
        """
        lookup_cfg: dict[str, Any] = self.config.get("params_lookup", {})
        kat_field = str(lookup_cfg.get("kategorija_field", "kategorija1"))
        has_kat = kat_field in df.columns

        # Brand source configuration
        brand_direct_field = str(lookup_cfg.get("brand_field", ""))
        brand_extract_cfg: dict[str, Any] = lookup_cfg.get("brand_extract", {}) or {}
        spec_field = str(brand_extract_cfg.get("field", ""))
        label_prefix = str(brand_extract_cfg.get("label", "Brand")) + ":"
        spec_delim = str(brand_extract_cfg.get("delimiter", "§"))

        has_brand_direct = bool(brand_direct_field) and brand_direct_field in df.columns
        has_brand_extract = bool(brand_extract_cfg) and bool(spec_field) and spec_field in df.columns

        for param_name in param_names:
            col_name = f"__param_{param_name}"
            param_rows = [
                r for r in self.params_rows if str(r.get("Parametar", "")) == param_name
            ]

            # Build four-level lookup structure
            exact_lookup: dict[tuple[str, str], float] = {}  # (brand, kat) -> val
            brand_lookup: dict[str, float] = {}
            kat_lookup: dict[str, float] = {}
            supplier_default: float | None = None

            for r in param_rows:
                kat = str(r.get("Kategorija") or "").strip().lower()
                brand = str(r.get("Brand") or "").strip().lower()
                try:
                    val = float(r.get("Vrijednost", 0))
                except (TypeError, ValueError):
                    continue
                if brand and kat:
                    exact_lookup[(brand, kat)] = val
                elif brand:
                    brand_lookup[brand] = val
                elif kat:
                    kat_lookup[kat] = val
                else:
                    supplier_default = val

            # No Params data for this param → constant null column (YAML default used later)
            if not param_rows:
                df = df.with_columns(pl.lit(None).cast(pl.Float64).alias(col_name))
                continue

            # Determine which field(s) to pass into map_elements via pl.struct
            brand_source_field: str | None = None
            if has_brand_direct:
                brand_source_field = brand_direct_field
            elif has_brand_extract:
                brand_source_field = spec_field

            struct_fields = [f for f in [brand_source_field, kat_field if has_kat else None] if f]

            if not struct_fields:
                # No brand or category context available — use supplier default as constant
                df = df.with_columns(
                    pl.lit(supplier_default).cast(pl.Float64).alias(col_name)
                )
                continue

            # Capture all lookup tables and config in default args to avoid closure issues
            _el = exact_lookup
            _bl = brand_lookup
            _kl = kat_lookup
            _d = supplier_default
            _has_bd = has_brand_direct
            _has_be = has_brand_extract
            _bdf = brand_direct_field
            _sf = spec_field
            _lp = label_prefix
            _sd = spec_delim
            _kf = kat_field
            _has_kat = has_kat

            def _resolve(
                row: dict[str, Any],
                el: dict = _el, bl: dict = _bl, kl: dict = _kl, d: float | None = _d,
                has_bd: bool = _has_bd, has_be: bool = _has_be,
                bdf: str = _bdf, sf: str = _sf, lp: str = _lp, sd: str = _sd,
                kf: str = _kf, has_kat: bool = _has_kat,
            ) -> float | None:
                # Extract brand value and normalise to lowercase for case-insensitive lookup
                if has_bd:
                    b = str(row.get(bdf) or "").strip().lower()
                elif has_be:
                    spec = str(row.get(sf) or "")
                    b = ""
                    for part in spec.split(sd):
                        if part.startswith(lp):
                            b = part[len(lp):].strip().lower()
                            break
                else:
                    b = ""

                k = str(row.get(kf) or "").strip().lower() if has_kat else ""

                if (b, k) in el:
                    return el[(b, k)]
                if b in bl:
                    return bl[b]
                if k in kl:
                    return kl[k]
                return d

            df = df.with_columns(
                pl.struct(struct_fields)
                  .map_elements(_resolve, return_dtype=pl.Float64)
                  .alias(col_name)
            )

        return df

    # ------------------------------------------------------------------
    # Private: Polars filters
    # ------------------------------------------------------------------

    def _apply_filter(self, df: pl.DataFrame, f: dict[str, Any]) -> pl.DataFrame:
        """Apply one row-level filter to the DataFrame.

        Numeric filters (value is a number or numeric string): the field is cast
        to Float64 so that localize_decimal output ("12,49") and raw numbers both
        work.  Non-numeric values become null and fail the filter.

        String filters (value cannot be parsed as float, e.g. ``""``): the field
        is cast to String and compared directly — useful for ``ne: ""`` to drop
        rows where a field is empty.

        Args:
            df: Current DataFrame.
            f: Filter dict with keys ``field``, ``op``, and ``value``.

        Returns:
            DataFrame with non-passing rows removed.
        """
        field = f["field"]
        op_name = f["op"]
        raw_value = f["value"]

        if field not in df.columns:
            self.logger.warning("filter_field_missing", field=field)
            return df

        op_fn = _POLARS_OPS.get(op_name)
        if op_fn is None:
            self.logger.warning("unknown_filter_op", op=op_name, field=field)
            return df

        # Determine whether this is a numeric or string filter.
        try:
            threshold: float = float(str(raw_value).replace(",", "."))
            is_string_filter = False
        except (ValueError, TypeError):
            is_string_filter = True

        if is_string_filter:
            # String comparison: cast field to String and compare directly.
            str_col = pl.col(field).cast(pl.String, strict=False).fill_null("")
            return df.filter(op_fn(str_col, str(raw_value)).fill_null(False))

        # Normalise comma decimal separator before casting so that fields
        # processed by localize_decimal ("12,49") still pass numeric filters.
        numeric_col = (
            pl.col(field)
            .cast(pl.String, strict=False)
            .str.replace(",", ".", literal=True)
            .cast(pl.Float64, strict=False)
        )
        return df.filter(op_fn(numeric_col, threshold).fill_null(False))
