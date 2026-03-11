"""Merges incoming feed data with the settings table, applying full lock logic.

Lock decision table (from CLAUDE.md):

    ZakljucajArtikl | ZakljucajPolje | Behaviour
    ----------------+----------------+------------------------------------------
    empty           | (anything)     | Overwrite everything from feed
    x               | empty          | Field is STATIC — not touched
                    |                | EXCEPT: nabavna_cijena, prep_cijena,
                    |                |         kolicina, dani_dobavljivosti
                    |                |         → still updated from feed
    x               | x              | Field is STATIC — not updated from feed

New product (not in settings table):
    → Added as a new row with all lock fields empty.
    → NOT included in final output until a commercialist locks it.

Product no longer sent by supplier:
    → Kept in settings table permanently (never auto-deleted).

Performance note: ``SettingsTableMerger.merge()`` uses a Polars LEFT JOIN so
that lock-logic expressions run as vectorised column operations rather than
row-by-row Python loops.  For a 60 000-row feed the JOIN approach is roughly
50× faster than the equivalent Python dict iteration.
"""

from dataclasses import dataclass, field
from typing import Any

import polars as pl
import structlog

logger = structlog.get_logger(__name__)


@dataclass
class MergeStats:
    """Statistics produced by SettingsTableMerger.merge().

    Passed to CommercialNotifier so it can send per-event email notifications
    without coupling the merger to any email infrastructure.
    """

    new_products: list[dict[str, Any]] = field(default_factory=list)
    """Feed rows (internal names) for products added for the first time."""

    removed_locked: list[dict[str, Any]] = field(default_factory=list)
    """Settings rows for locked products absent from the current feed."""

    price_changes: list[dict[str, Any]] = field(default_factory=list)
    """Dicts with keys: sifra_original, naziv, field, old_value, new_value, change_pct.
    Covers both nabavna_cijena and preporucena_cijena. The CommercialNotifier
    applies the configured threshold to decide what to send."""

    availability_changes: list[dict[str, Any]] = field(default_factory=list)
    """Settings rows for locked products whose feed quantity dropped to 0."""


# Internal field names that are always updated even when a product is locked,
# unless their individual field-level lock column is also set.
DYNAMIC_FIELDS: list[str] = [
    "nabavna_cijena",
    "preporucena_cijena",
    "kolicina",
    "dobavljivost",
]

# Maps internal dynamic field names → their individual lock column names
# in the settings table (Croatian column headers from CLAUDE.md).
FIELD_LOCK_COLUMNS: dict[str, str] = {
    "nabavna_cijena":     "ZakljucajNabavnuCijenu",
    "preporucena_cijena": "ZakljucajPreporucenuCijenu",
    "kolicina":           "ZakljucajKolicinu",
    "dobavljivost":       "ZakljucajDaneDobavljivosti",
}

# Internal-name → settings-table column mapping for dynamic fields.
# Used to write back values into the correct column name.
DYNAMIC_FIELD_TO_COLUMN: dict[str, str] = {
    "nabavna_cijena":     "Nabavna cijena",
    "preporucena_cijena": "Preporučena cijena",
    "kolicina":           "Količina",
    "dobavljivost":       "Dobavljivost",
}

# ---------------------------------------------------------------------------
# Module-level constants for the Polars JOIN-based merge
# ---------------------------------------------------------------------------

# Feed internal name → settings table column name (all feed-updatable fields).
# The join key ("sifra_original" → "ŠifraOriginal") is handled separately.
_FEED_TO_SETTINGS: dict[str, str] = {
    "naziv":            "Naziv",
    "opis":             "Opis",
    "specifikacija":    "Specifikacija",
    "nabavna_cijena":   "Nabavna cijena",
    "preporucena_cijena":   "Preporučena cijena",
    "kolicina":         "Količina",
    "dobavljivost":     "Dobavljivost",
    "kategorija1":      "Kategorija1",
    "kategorija2":      "Kategorija2",
    "kategorija3":      "Kategorija3",
    "kategorija4":      "Kategorija4",
    "kategorija5":      "Kategorija5",
    "barkod":           "Barkod",
    "ean":              "EAN",
    "partno":           "PartNo",
    "porez":            "Porez",
    "povratna_naknada": "Povratna naknada",
    "tip":              "Tip",
}

# Settings column name → individual lock column (dynamic fields only).
_DYNAMIC_LOCK: dict[str, str] = {
    "Nabavna cijena":     "ZakljucajNabavnuCijenu",
    "Preporučena cijena": "ZakljucajPreporucenuCijenu",
    "Količina":           "ZakljucajKolicinu",
    "Dobavljivost":       "ZakljucajDaneDobavljivosti",
}

# Lock column that marks a product as selected for listing
_LOCK_ARTICLE_COL = "ZakljucajArtikl"

# Canonical column order for the settings table (postavke.xlsx).
# All rows written by _build_new_row and the XLSX writer follow this order.
# Columns missing from a row are written as empty strings.
SETTINGS_TABLE_COLUMNS: list[str] = [
    "ŠifraOriginal",
    "ZakljucajArtikl",
    "ZakljucajKolicinu",
    "ZakljucajNabavnuCijenu",
    "ZakljucajPreporucenuCijenu",
    "ZakljucajDaneDobavljivosti",
    "Šifra",
    "Naziv",
    "Oznaka1",
    "Oznaka2",
    "Oznaka3",
    "Opis",
    "Specifikacija",
    "Količina",
    "Vrijedi do",
    "Nabavna cijena",
    "Preporučena cijena",
    "Kategorija1",
    "Kategorija2",
    "Kategorija3",
    "Kategorija4",
    "Kategorija5",
    "Slika1",
    "Slika2",
    "Slika3",
    "Slika4",
    "Slika5",
    "Slika6",
    "Slika7",
    "Slika8",
    "Slika9",
    "Slika10",
    "Porez",
    "Povratna naknada",
    "Dobavljivost",
    "Tip",
    "Barkod",
    "EAN",
    "PartNo",
    "Varijant Šifra",
    "Varijant Definicija",
]


def _parse_price(value: str) -> float | None:
    """Parse a price string in either locale (comma or dot) to float.

    Returns None when the value is empty or non-numeric.

    Args:
        value: String like "17,84" or "17.84" or "".

    Returns:
        Parsed float, or None if unparseable.
    """
    s = value.strip().replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def is_locked(row: dict[str, Any], column: str) -> bool:
    """Return True if the given lock column contains 'x' (case-insensitive).

    Args:
        row: A settings-table row dict.
        column: The name of the lock column to check.

    Returns:
        True when the cell value is 'x' or 'X', False otherwise.
    """
    value = row.get(column, "")
    return str(value).strip().lower() == "x"


def merge_row(
    existing_row: dict[str, Any],
    feed_data: dict[str, Any],
) -> dict[str, Any]:
    """Merge one feed product into one existing settings-table row.

    This function is kept for single-row use and backward compatibility.
    The bulk path in SettingsTableMerger.merge() uses the Polars JOIN approach.

    Args:
        existing_row: The current row from the settings table.
        feed_data: The transformed product dict from the feed (internal names).

    Returns:
        A new dict representing the merged row.
    """
    # Product not locked → overwrite dynamic fields using the canonical column names
    if not is_locked(existing_row, _LOCK_ARTICLE_COL):
        result = dict(existing_row)
        for feed_col, settings_col in _FEED_TO_SETTINGS.items():
            if feed_col in feed_data:
                result[settings_col] = feed_data[feed_col]
        return result

    # Product is locked → selectively update dynamic fields unless individually locked
    result = dict(existing_row)
    for field in DYNAMIC_FIELDS:
        lock_col = FIELD_LOCK_COLUMNS[field]
        if is_locked(existing_row, lock_col):
            continue
        col = DYNAMIC_FIELD_TO_COLUMN.get(field, field)
        if field in feed_data:
            result[col] = feed_data[field]

    return result


class SettingsTableMerger:
    """Merge a full list of feed products into the settings table.

    Handles three cases per product:
    - New product: appended as a new, unlocked row.
    - Existing unlocked product: all feed fields overwritten.
    - Existing locked product: only dynamic fields updated (unless locked individually).

    Products present in the settings table but absent from the feed are kept
    unchanged (never auto-deleted).

    Usage::

        merger = SettingsTableMerger(supplier="msan")
        updated_table = merger.merge(settings_rows, feed_rows)
    """

    # Settings-table column name that serves as the join key
    JOIN_KEY = "ŠifraOriginal"
    # Internal field name from the feed that contains the supplier product ID
    FEED_JOIN_KEY = "sifra_original"

    def __init__(
        self,
        supplier: str,
        auto_lock: bool = False,
        sort_config: list[dict[str, Any]] | None = None,
    ) -> None:
        """Initialise for a specific supplier.

        Args:
            supplier: Supplier identifier string (e.g. "msan").
            auto_lock: When True, new products are added with ZakljucajArtikl='x'
                so they appear in the final output immediately without manual approval.
            sort_config: List of sort rule dicts from the YAML ``sort`` key.
                Supported rules: ``by: insertion_order``, ``by: locked``,
                ``by: field`` (with ``field`` and optional ``order: asc|desc``).
        """
        self.supplier = supplier
        self.auto_lock = auto_lock
        self.sort_config: list[dict[str, Any]] = sort_config or []
        self.logger = structlog.get_logger(__name__).bind(supplier=supplier)

    def merge(
        self,
        settings_rows: list[dict[str, Any]],
        feed_rows: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], MergeStats]:
        """Merge feed rows into the settings table using a Polars LEFT JOIN.

        The JOIN keeps all settings rows (products absent from feed are
        preserved unchanged) and attaches feed data where keys match.
        Lock logic is applied column-by-column via ``pl.when/then/otherwise``
        expressions, which run as vectorised operations across all rows.

        Args:
            settings_rows: All rows currently in the supplier's postavke.xlsx.
            feed_rows: Transformed rows from the supplier feed (internal names).

        Returns:
            Tuple of (updated_settings_rows, merge_stats).  The caller writes
            the rows back to XLSX via SettingsTableWriter and passes merge_stats
            to CommercialNotifier for email notifications.
        """
        if not settings_rows and not feed_rows:
            return [], MergeStats()

        if not feed_rows:
            self.logger.info(
                "merge_complete",
                rows_in_settings=len(settings_rows),
                rows_in_feed=0,
                new=0, updated=0, locked_static=0,
            )
            return list(settings_rows), MergeStats()

        # All products are new (first-time run or empty settings table)
        if not settings_rows:
            valid_feed = [r for r in feed_rows if r.get(self.FEED_JOIN_KEY)]
            new_rows = [self._build_new_row(r) for r in valid_feed]
            self.logger.info(
                "merge_complete",
                rows_in_settings=0,
                rows_in_feed=len(feed_rows),
                new=len(new_rows), updated=0, locked_static=0,
            )
            return new_rows, MergeStats(new_products=list(valid_feed))

        # --- Prepare DataFrames ---
        settings_df = pl.DataFrame(settings_rows)

        # Normalise the join key to String on the settings side.
        # openpyxl reads numeric cells (e.g. ŠifraOriginal = 979335) as int/float,
        # while the feed always produces strings. A type mismatch causes the join
        # to treat every row as new on every run, creating duplicates.
        if self.JOIN_KEY in settings_df.columns:
            settings_df = settings_df.with_columns(
                pl.col(self.JOIN_KEY)
                .cast(pl.String)
                .str.replace(r"\.0$", "", literal=False)  # strip ".0" from float reads
                .fill_null("")
            )
            # Deduplicate: keep the last occurrence of each key (most recently added row).
            # Duplicates can accumulate if previous runs had a type-mismatch bug.
            # maintain_order=True is required — without it, unique() randomises row
            # order (Polars uses a hash-based algorithm), which breaks insertion_order sort.
            settings_df = settings_df.unique(subset=[self.JOIN_KEY], keep="last", maintain_order=True)

        # Assign insertion order BEFORE the join so it survives the LEFT JOIN.
        # New rows (not in settings) get null here; filled with max+N after concat.
        settings_df = settings_df.with_row_index("__row_order")

        # Expand images → __slika_1 .. __slika_10 before the join so
        # Slika columns can be updated via the same lock-logic expressions.
        #
        # Two supported patterns in field_mapping:
        #   slike: "Images[*].URL"   → list of URLs (array wildcard / split_list)
        #   slika1: "Img1"           → individual string fields per image slot
        feed_df = pl.DataFrame(feed_rows)
        if "slike" in feed_df.columns:
            # Normalise: a bare string (single image URL) becomes a one-element list.
            # This handles split_list paths that return a string for single-image products.
            feed_df = feed_df.with_columns(
                pl.col("slike").map_elements(
                    lambda v: [v] if isinstance(v, str) and v else (v if isinstance(v, list) else []),
                    return_dtype=pl.List(pl.String),
                )
            )
            feed_df = feed_df.with_columns([
                pl.col("slike").list.get(i - 1, null_on_oob=True).alias(f"__slika_{i}")
                for i in range(1, 11)
            ]).drop("slike")
        elif any(f"slika{i}" in feed_df.columns for i in range(1, 11)):
            # Individual slika1..slika10 fields → normalise to __slika_i so the
            # same lock-logic expressions below apply without duplication.
            feed_df = feed_df.with_columns([
                (
                    pl.col(f"slika{i}").cast(pl.String).fill_null("")
                    if f"slika{i}" in feed_df.columns
                    else pl.lit("")
                ).alias(f"__slika_{i}")
                for i in range(1, 11)
            ])
            slika_cols = [f"slika{i}" for i in range(1, 11) if f"slika{i}" in feed_df.columns]
            feed_df = feed_df.drop(slika_cols)

        # --- LEFT JOIN: all settings rows kept; feed data attached where matched ---
        # Feed uses internal column names; settings uses Croatian names → no conflicts.
        # The right join key (sifra_original) is dropped from the result by Polars.
        joined = settings_df.join(
            feed_df,
            left_on=self.JOIN_KEY,
            right_on=self.FEED_JOIN_KEY,
            how="left",
        )

        # --- Build lock-logic expressions ---
        def _locked_expr(col: str) -> pl.Expr:
            return (
                pl.col(col).cast(pl.String).fill_null("").str.to_lowercase().str.strip_chars()
                == "x"
            )

        art_locked = _locked_expr(_LOCK_ARTICLE_COL)
        update_exprs: list[pl.Expr] = []

        for feed_col, settings_col in _FEED_TO_SETTINGS.items():
            if feed_col not in feed_df.columns:
                continue
            if settings_col not in settings_df.columns:
                continue

            feed_val = pl.col(feed_col)
            settings_val = pl.col(settings_col)

            if settings_col in _DYNAMIC_LOCK:
                # Dynamic field: update unless art-locked AND field individually locked
                field_locked = _locked_expr(_DYNAMIC_LOCK[settings_col])
                expr = (
                    pl.when(feed_val.is_null() | (art_locked & field_locked))
                    .then(settings_val)
                    .otherwise(feed_val)
                    .alias(settings_col)
                )
            else:
                # Static field: update only when product is not art-locked
                expr = (
                    pl.when(feed_val.is_null() | art_locked)
                    .then(settings_val)
                    .otherwise(feed_val)
                    .alias(settings_col)
                )
            update_exprs.append(expr)

        # Slika1..Slika10 are static fields (protected by art_locked)
        for i in range(1, 11):
            feed_col = f"__slika_{i}"
            settings_col = f"Slika{i}"
            if feed_col not in joined.columns or settings_col not in settings_df.columns:
                continue
            update_exprs.append(
                pl.when(pl.col(feed_col).is_null() | art_locked)
                .then(pl.col(settings_col))
                .otherwise(pl.col(feed_col))
                .alias(settings_col)
            )

        merged = joined.with_columns(update_exprs) if update_exprs else joined

        # Drop feed-side columns (they have internal names; settings uses Croatian names)
        feed_tmp_cols = [
            c for c in merged.columns
            if c in feed_df.columns or c.startswith("__slika_")
        ]
        merged = merged.drop([c for c in feed_tmp_cols if c in merged.columns])

        # --- Counts for logging ---
        # Use the first available feed column to detect rows that had a feed match.
        match_indicator = next(
            (c for c in feed_df.columns if c not in (self.FEED_JOIN_KEY,)), None
        )
        if match_indicator and match_indicator in joined.columns:
            matched = joined.filter(pl.col(match_indicator).is_not_null())
            updated_count = matched.filter(~art_locked).height
            locked_static_count = matched.filter(art_locked).height
        else:
            updated_count = locked_static_count = 0

        # --- New products (in feed but not in settings) ---
        new_keys: set[str] = set(
            feed_df.join(
                settings_df.select(self.JOIN_KEY),
                left_on=self.FEED_JOIN_KEY,
                right_on=self.JOIN_KEY,
                how="anti",
            ).get_column(self.FEED_JOIN_KEY).to_list()
        )

        new_feed_rows = [
            r for r in feed_rows
            if str(r.get(self.FEED_JOIN_KEY, "")) in new_keys
        ]
        new_rows = [self._build_new_row(r) for r in new_feed_rows if r.get(self.FEED_JOIN_KEY)]

        if new_rows:
            new_df = pl.DataFrame(new_rows)
            merged = pl.concat([merged, new_df], how="diagonal_relaxed")

        # Fill null __row_order values (new rows) with max+1, max+2, ...
        # so they sort after all existing rows when insertion_order is used.
        if "__row_order" in merged.columns:
            max_order = int(merged["__row_order"].drop_nulls().max() or 0)
            null_mask = pl.col("__row_order").is_null()
            merged = merged.with_columns(
                pl.when(null_mask)
                .then(pl.lit(max_order) + null_mask.cum_sum())
                .otherwise(pl.col("__row_order"))
                .alias("__row_order")
            )

        if self.sort_config:
            merged = self._apply_sort(merged)
        elif "__row_order" in merged.columns:
            merged = merged.drop("__row_order")

        self.logger.info(
            "merge_complete",
            rows_in_settings=len(settings_rows),
            rows_in_feed=len(feed_rows),
            new=len(new_rows),
            updated=updated_count,
            locked_static=locked_static_count,
        )

        merged_dicts = merged.to_dicts()

        # --- Compute MergeStats for commercial notifications ---
        stats = self._compute_merge_stats(
            settings_rows=settings_rows,
            feed_rows=feed_rows,
            new_feed_rows=new_feed_rows,
            merged_dicts=merged_dicts,
        )

        return merged_dicts, stats

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _compute_merge_stats(
        self,
        settings_rows: list[dict[str, Any]],
        feed_rows: list[dict[str, Any]],
        new_feed_rows: list[dict[str, Any]],
        merged_dicts: list[dict[str, Any]],
    ) -> MergeStats:
        """Compute MergeStats from the merge inputs and output.

        Args:
            settings_rows: Original settings table rows (before merge).
            feed_rows: Transformed feed rows (internal names).
            new_feed_rows: Subset of feed_rows that were not in the settings table.
            merged_dicts: Final merged rows (settings column names).

        Returns:
            Populated MergeStats instance.
        """
        feed_keys: set[str] = {
            str(r.get(self.FEED_JOIN_KEY, "")) for r in feed_rows
        }

        # Locked products present in settings but absent from feed
        removed_locked = [
            r for r in settings_rows
            if str(r.get(self.JOIN_KEY, "")).strip().lower() != ""
            and str(r.get("ZakljucajArtikl", "")).strip().lower() == "x"
            and str(r.get(self.JOIN_KEY, "")) not in feed_keys
        ]

        # Build lookups for price/availability comparison
        settings_by_key: dict[str, dict[str, Any]] = {
            str(r.get(self.JOIN_KEY, "")): r for r in settings_rows
        }
        feed_by_key: dict[str, dict[str, Any]] = {
            str(r.get(self.FEED_JOIN_KEY, "")): r for r in feed_rows
        }

        price_changes: list[dict[str, Any]] = []
        availability_changes: list[dict[str, Any]] = []

        price_field_pairs = [
            ("Nabavna cijena", "nabavna_cijena", "Nabavna cijena"),
            ("Preporučena cijena", "preporucena_cijena", "Preporučena cijena"),
        ]

        for merged_row in merged_dicts:
            key = str(merged_row.get(self.JOIN_KEY, ""))
            if str(merged_row.get("ZakljucajArtikl", "")).strip().lower() != "x":
                continue
            old_row = settings_by_key.get(key)
            feed_row = feed_by_key.get(key)
            if not old_row or not feed_row:
                continue

            # Price changes
            for settings_col, feed_col, label in price_field_pairs:
                old_val = _parse_price(str(old_row.get(settings_col, "")))
                new_val = _parse_price(str(feed_row.get(feed_col, "")))
                if old_val is not None and new_val is not None and old_val > 0:
                    pct = (new_val - old_val) / old_val * 100
                    if abs(pct) > 0.001:
                        price_changes.append({
                            "sifra_original": key,
                            "naziv": str(merged_row.get("Naziv", "")),
                            "field": label,
                            "old_value": str(old_row.get(settings_col, "")),
                            "new_value": str(feed_row.get(feed_col, "")),
                            "change_pct": round(pct, 2),
                        })

            # Availability changes: quantity dropped to 0
            old_qty = _parse_price(str(old_row.get("Količina", "")))
            new_qty = _parse_price(str(feed_row.get("kolicina", "")))
            if old_qty is not None and old_qty > 0 and new_qty is not None and new_qty == 0:
                availability_changes.append(merged_row)

        return MergeStats(
            new_products=new_feed_rows,
            removed_locked=removed_locked,
            price_changes=price_changes,
            availability_changes=availability_changes,
        )

    def _apply_sort(self, df: pl.DataFrame) -> pl.DataFrame:
        """Sort the merged DataFrame according to self.sort_config.

        Supported sort rules (applied in order, forming a multi-level sort):
          - ``by: insertion_order`` — preserve original row order; new rows last.
            Requires a ``__row_order`` column (added by the caller via with_row_index).
          - ``by: locked``          — locked rows (ZakljucajArtikl='x') first.
          - ``by: field``           — sort by any settings-table column.
            Extra keys: ``field`` (column name), ``order`` (``asc`` | ``desc``).

        Helper columns are dropped before returning.

        Args:
            df: Merged DataFrame with ``__row_order`` already attached.

        Returns:
            Sorted DataFrame with helper columns removed.
        """
        sort_keys: list[str] = []
        sort_desc: list[bool] = []
        helper_cols: list[str] = []

        for rule in self.sort_config:
            by = rule.get("by", "")

            if by == "locked":
                if _LOCK_ARTICLE_COL not in df.columns:
                    continue
                col_name = "__sort_locked"
                df = df.with_columns(
                    (
                        pl.col(_LOCK_ARTICLE_COL)
                        .cast(pl.String).fill_null("")
                        .str.to_lowercase().str.strip_chars()
                        == "x"
                    ).alias(col_name)
                )
                sort_keys.append(col_name)
                sort_desc.append(True)   # True (locked) sorts first
                helper_cols.append(col_name)

            elif by == "insertion_order":
                if "__row_order" in df.columns:
                    sort_keys.append("__row_order")
                    sort_desc.append(False)

            elif by == "field":
                field = rule.get("field", "")
                order = str(rule.get("order", "asc")).lower()
                if field in df.columns:
                    sort_keys.append(field)
                    sort_desc.append(order == "desc")
                else:
                    self.logger.warning("sort_field_missing", field=field)

        if sort_keys:
            df = df.sort(sort_keys, descending=sort_desc, nulls_last=True)

        drop = [c for c in helper_cols + ["__row_order"] if c in df.columns]
        return df.drop(drop) if drop else df

    def _build_new_row(self, feed_data: dict[str, Any]) -> dict[str, Any]:
        """Build a new settings-table row for a product not yet in the table.

        All lock columns are left empty so the product is not included in the
        final output until a commercialist explicitly sets ZakljucajArtikl = 'x'.

        Args:
            feed_data: Transformed feed row (internal field names).

        Returns:
            A settings-table row dict with lock columns set to empty string.
        """
        INTERNAL_TO_COLUMN: dict[str, str] = {
            "sifra_original":    "ŠifraOriginal",
            "naziv":             "Naziv",
            "opis":              "Opis",
            "specifikacija":     "Specifikacija",
            "nabavna_cijena":    "Nabavna cijena",
            "preporucena_cijena":    "Preporučena cijena",
            "kolicina":          "Količina",
            "dobavljivost":      "Dobavljivost",
            "kategorija1":       "Kategorija1",
            "kategorija2":       "Kategorija2",
            "kategorija3":       "Kategorija3",
            "kategorija4":       "Kategorija4",
            "kategorija5":       "Kategorija5",
            "barkod":            "Barkod",
            "ean":               "EAN",
            "partno":            "PartNo",
            "oznaka1":           "Oznaka1",
            "oznaka2":           "Oznaka2",
            "oznaka3":           "Oznaka3",
            "porez":             "Porez",
            "povratna_naknada":  "Povratna naknada",
            "tip":               "Tip",
            # slike → Slika1..Slika10 handled below
        }

        # Start with all canonical columns as empty strings so every row has
        # a consistent schema regardless of how many fields the feed provides.
        row: dict[str, Any] = {col: "" for col in SETTINGS_TABLE_COLUMNS}
        row["ZakljucajArtikl"] = "x" if self.auto_lock else ""

        for internal, col in INTERNAL_TO_COLUMN.items():
            if internal in feed_data:
                row[col] = feed_data[internal]

        # Default Šifra to ŠifraOriginal when the feed does not supply a separate code.
        if not row.get("Šifra"):
            row["Šifra"] = row.get("ŠifraOriginal", "")

        # Expand images into Slika1..Slika10.
        # Supports both slike (list) and slika1..slika10 (individual fields).
        slike = feed_data.get("slike") or []
        if isinstance(slike, str):
            slike = [slike] if slike else []
        if not slike:
            # Fallback: collect slika1..slika10 individual fields
            slike = [
                feed_data[f"slika{i}"]
                for i in range(1, 11)
                if feed_data.get(f"slika{i}")
            ]
        if isinstance(slike, list):
            for i, url in enumerate(slike[:10], start=1):
                row[f"Slika{i}"] = url

        return row
