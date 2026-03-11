"""Standard transform functions used by the transform runner.

Every function follows the signature: func_name(value: Any, **kwargs) -> Any
The runner calls them in order as defined in the YAML transforms list per field.

Functions never raise on bad input — they log a warning and return the original
value so a single bad cell does not abort the whole feed.
"""

from __future__ import annotations

import builtins as _builtins
from typing import Any

import structlog

logger = structlog.get_logger(__name__)

# ---------------------------------------------------------------------------
# Shared constants
# ---------------------------------------------------------------------------

_CURRENCY_RATES: dict[tuple[str, str], float] = {
    ("USD", "EUR"): 0.92,
    ("EUR", "USD"): 1.087,
    ("USD", "HRK"): 6.93,
    ("HRK", "USD"): 0.144,
    ("EUR", "HRK"): 7.53,
    ("HRK", "EUR"): 0.133,
}


# ---------------------------------------------------------------------------
# String functions
# ---------------------------------------------------------------------------


def strip(value: Any, **kwargs: Any) -> Any:
    """Remove leading/trailing whitespace from a string value."""
    if not isinstance(value, str):
        return value
    return value.strip()


def capitalize(value: Any, **kwargs: Any) -> Any:
    """Uppercase the first character, lowercase the rest."""
    if not isinstance(value, str):
        return value
    return value.capitalize()


def lowercase(value: Any, **kwargs: Any) -> Any:
    """Convert string to all lowercase."""
    if not isinstance(value, str):
        return value
    return value.lower()


def uppercase(value: Any, **kwargs: Any) -> Any:
    """Convert string to all uppercase."""
    if not isinstance(value, str):
        return value
    return value.upper()


def replace(value: Any, find: str = "", replace: str = "", **kwargs: Any) -> Any:
    """Substitute all occurrences of *find* with *replace* in a string.

    Args:
        value: Input string.
        find: Substring to search for.
        replace: Replacement string.
    """
    if not isinstance(value, str):
        return value
    return value.replace(find, replace)


def truncate(value: Any, max_len: int = 255, **kwargs: Any) -> Any:
    """Cut the string to at most *max_len* characters.

    Args:
        value: Input string.
        max_len: Maximum allowed length (default 255).
    """
    if not isinstance(value, str):
        return value
    return value[:max_len]


# ---------------------------------------------------------------------------
# Price functions
# ---------------------------------------------------------------------------


def price_margin(value: Any, margin_pct: float = 0.0, **kwargs: Any) -> Any:
    """Multiply value by (1 + margin_pct / 100).

    Args:
        value: Numeric price.
        margin_pct: Margin percentage to add (e.g. 15 for +15%).
    """
    try:
        return float(value) * (1 + float(margin_pct) / 100)
    except (TypeError, ValueError):
        logger.warning("price_margin_invalid_value", value=value)
        return value


def add_vat(value: Any, vat_pct: float = 25.0, **kwargs: Any) -> Any:
    """Add VAT to a net price: value * (1 + vat_pct / 100).

    Args:
        value: Net price.
        vat_pct: VAT percentage (e.g. 25 for Croatian standard rate).
    """
    try:
        return float(value) * (1 + float(vat_pct) / 100)
    except (TypeError, ValueError):
        logger.warning("add_vat_invalid_value", value=value)
        return value


def apply_discount(value: Any, discount_pct: float = 0.0, **kwargs: Any) -> Any:
    """Apply a percentage discount: value * (1 - discount_pct / 100).

    Args:
        value: Original price.
        discount_pct: Discount percentage (e.g. 10 for -10%).
    """
    try:
        return float(value) * (1 - float(discount_pct) / 100)
    except (TypeError, ValueError):
        logger.warning("apply_discount_invalid_value", value=value)
        return value


def fixed_adjustment(value: Any, amount: float = 0.0, **kwargs: Any) -> Any:
    """Add (or subtract when negative) a fixed amount to the price.

    Args:
        value: Original price.
        amount: Amount to add; negative to subtract.
    """
    try:
        return float(value) + float(amount)
    except (TypeError, ValueError):
        logger.warning("fixed_adjustment_invalid_value", value=value)
        return value


def convert_currency(
    value: Any,
    from_currency: str = "EUR",
    to_currency: str = "EUR",
    **kwargs: Any,
) -> Any:
    """Convert a price between currencies using a static rate table.

    Supported pairs: USD→EUR, USD→HRK, EUR→HRK, and their inverses.
    For unsupported pairs the value is returned unchanged with a warning.

    Args:
        value: Numeric price in *from_currency*.
        from_currency: Source currency code (e.g. "USD").
        to_currency: Target currency code (e.g. "EUR").
    """
    if from_currency == to_currency:
        try:
            return float(value)
        except (TypeError, ValueError):
            return value

    rate = _CURRENCY_RATES.get((from_currency.upper(), to_currency.upper()))
    if rate is None:
        logger.warning(
            "convert_currency_unsupported_pair",
            from_currency=from_currency,
            to_currency=to_currency,
        )
        return value

    try:
        return float(value) * rate
    except (TypeError, ValueError):
        logger.warning("convert_currency_invalid_value", value=value)
        return value


def round_price(value: Any, decimals: int = 2, **kwargs: Any) -> Any:
    """Round a price to the given number of decimal places.

    Args:
        value: Numeric price.
        decimals: Decimal places (default 2).
    """
    try:
        return round(float(value), int(decimals))
    except (TypeError, ValueError):
        logger.warning("round_price_invalid_value", value=value)
        return value


def divide_by(value: Any, divisor: float = 1.0, **kwargs: Any) -> Any:
    """Divide value by a fixed divisor.

    Args:
        value: Numeric price.
        divisor: Number to divide by (e.g. 0.7 to reverse a 30% discount).
    """
    try:
        d = float(divisor)
        if d == 0:
            logger.warning("divide_by_zero_divisor", value=value)
            return value
        return float(value) / d
    except (TypeError, ValueError):
        logger.warning("divide_by_invalid_value", value=value)
        return value


def round_to_99(value: Any, **kwargs: Any) -> Any:
    """Round up to next integer then subtract 0.01, producing .99 prices.

    Formula: math.ceil(value) - 0.01
    Example: 17.14 → 18 - 0.01 = 17.99; 12.00 → 12 - 0.01 = 11.99

    Args:
        value: Numeric price (float or string with dot decimal).
    """
    import math
    try:
        return math.ceil(float(value)) - 0.01
    except (TypeError, ValueError):
        logger.warning("round_to_99_invalid_value", value=value)
        return value


def divide_by_discount(value: Any, discount_pct: float = 0.0, **kwargs: Any) -> Any:
    """Divide by (1 - discount_pct/100) — inverse of apply_discount.

    Equivalent to reversing a percentage discount applied as a divisor.
    E.g. discount_pct=30 → value / 0.70 (Pulse Serbia 'marža Srbija').

    Args:
        value: Numeric price.
        discount_pct: Percentage (e.g. 30 for 30%), used as 1 - pct/100 divisor.
    """
    try:
        divisor = 1 - float(discount_pct) / 100
        if divisor == 0:
            logger.warning("divide_by_discount_zero_divisor", value=value)
            return value
        return float(value) / divisor
    except (TypeError, ValueError):
        logger.warning("divide_by_discount_invalid_value", value=value)
        return value


def round_to_multiple(
    value: Any,
    multiple: float = 100,
    direction: str = "up",
    adjust: float = 0,
    **kwargs: Any,
) -> Any:
    """Round value to the nearest multiple of *multiple*, then apply *adjust*.

    Args:
        value: Numeric price.
        multiple: Round to this multiple (e.g. 100 for hundreds, 10 for tens, 1 for units).
        direction: 'up' (ceil), 'down' (floor), or 'nearest' (standard round).
        adjust: Static amount added after rounding (e.g. -1, -10, -0.01).
    """
    import math
    try:
        v, m = float(value), float(multiple)
        if direction == "up":
            rounded = math.ceil(v / m) * m
        elif direction == "down":
            rounded = math.floor(v / m) * m
        else:
            rounded = round(v / m) * m
        return rounded + float(adjust)
    except (TypeError, ValueError):
        logger.warning("round_to_multiple_invalid_value", value=value)
        return value


# ---------------------------------------------------------------------------
# Quantity / availability functions
# ---------------------------------------------------------------------------


def clamp(value: Any, min: float = 0, max: float = 99999, **kwargs: Any) -> Any:  # noqa: A002
    """Constrain a numeric value to the range [min, max].

    Args:
        value: Numeric input.
        min: Lower bound (inclusive).
        max: Upper bound (inclusive).
    """
    try:
        v = float(value)
        return _builtins.max(float(min), _builtins.min(v, float(max)))
    except (TypeError, ValueError):
        logger.warning("clamp_invalid_value", value=value)
        return value


def default_if_null(value: Any, default: Any = "", **kwargs: Any) -> Any:
    """Return *default* when *value* is None or an empty string.

    Args:
        value: Input value.
        default: Fallback value when input is null/empty.
    """
    if value is None or value == "":
        return default
    return value


def quantity_threshold(value: Any, threshold: float = 0, **kwargs: Any) -> Any:
    """Set quantity to 0 if it is at or below the threshold.

    Threshold 0 means disabled — value is returned unchanged.
    Values above the threshold are returned as-is.

    Args:
        value: Numeric quantity from the feed.
        threshold: Quantities <= this value map to 0. 0 = disabled.
    """
    if threshold == 0:
        return value
    try:
        v = float(value)
        return 0 if v <= threshold else v
    except (TypeError, ValueError):
        logger.warning("quantity_threshold_invalid_value", value=value)
        return value


def map_availability(value: Any, mapping_dict: dict[str, str] | None = None, **kwargs: Any) -> Any:
    """Map a supplier availability code to an internal label.

    Args:
        value: Supplier availability code (e.g. "Y", "N").
        mapping_dict: Dict of code→label (e.g. {"Y": "in_stock", "N": "out_of_stock"}).
    """
    if mapping_dict is None:
        return value
    return mapping_dict.get(str(value), value)


# ---------------------------------------------------------------------------
# Value mapping and string decoration
# ---------------------------------------------------------------------------

_SENTINEL = object()
"""Sentinel that distinguishes "on_missing not provided" from ``on_missing=None``."""


def map_value(
    value: Any,
    mapping: dict | None = None,
    on_missing: Any = _SENTINEL,
    **kwargs: Any,
) -> Any:
    """Map *value* through a lookup dict with an optional fallback.

    Args:
        value: Input value; compared as ``str(value)`` against mapping keys.
        mapping: Dict of {str(input): output} pairs.
        on_missing: Returned when the key is absent from *mapping*.
            If not provided, the original value is returned unchanged (pass-through).
    """
    if not mapping:
        return value
    key = str(value) if value is not None else "None"
    if key in mapping:
        return mapping[key]
    if on_missing is not _SENTINEL:
        return on_missing
    return value


def prefix(value: Any, pfx: str = "", **kwargs: Any) -> str:
    """Prepend *pfx* to *value*, converting it to a string first.

    Args:
        value: Input value. If None, only *pfx* is returned.
        pfx: String to prepend.
    """
    if value is None:
        return pfx
    return pfx + str(value)


def suffix(value: Any, sfx: str = "", **kwargs: Any) -> str:
    """Append *sfx* to *value*, converting it to a string first.

    Args:
        value: Input value. If None, only *sfx* is returned.
        sfx: String to append.
    """
    if value is None:
        return sfx
    return str(value) + sfx


# ---------------------------------------------------------------------------
# Formatting / cleanup functions
# ---------------------------------------------------------------------------


def decimal_cleanup(value: Any, **kwargs: Any) -> Any:
    """Replace comma decimal separator with dot and return a string.

    Handles European-format decimals like "25,00" → "25.00".
    Useful for display in specifikacija strings. For numeric operations
    use convert_currency or price_margin which cast to float first.

    Args:
        value: Input string with possible comma as decimal separator.
    """
    if not isinstance(value, str):
        return value
    return value.replace(",", ".")


def localize_decimal(value: Any, decimals: int = 2, **kwargs: Any) -> str:
    """Convert a number to a string using comma as the decimal separator.

    Intended for fields that must appear in the final table with European
    formatting (e.g. "17,84" instead of "17.84").  Numeric values are
    rounded to *decimals* places before formatting.  Strings that already
    contain a dot are simply converted (dot → comma); strings with a comma
    are returned as-is.

    Args:
        value: Numeric value or string representation of a number.
        decimals: Decimal places to use when formatting a numeric value (default 2).
    """
    if isinstance(value, (int, float)):
        return f"{round(float(value), int(decimals)):.{int(decimals)}f}".replace(".", ",")
    if isinstance(value, str):
        if "," in value:
            return value  # already comma-formatted
        return value.replace(".", ",")
    return value


# ---------------------------------------------------------------------------
# CDATA / markup cleanup
# ---------------------------------------------------------------------------


def cdata_strip(value: Any, **kwargs: Any) -> Any:
    """Remove malformed CDATA wrapper (![CDATA[ ... ]]) from a string.

    Avtera BA wraps image URLs in non-standard CDATA syntax that lxml reads
    as plain text. Strips the '![CDATA[' prefix and ']]' suffix.
    Returns value unchanged if no wrapper is detected.

    Args:
        value: Input string, possibly wrapped in ``![CDATA[...]]``.
    """
    import re
    if not isinstance(value, str):
        return value
    cleaned = re.sub(r"^!\s*\[CDATA\[", "", value.strip())
    return re.sub(r"\]\]\s*$", "", cleaned).strip()


# ---------------------------------------------------------------------------
# VAT / tax functions
# ---------------------------------------------------------------------------


def remove_vat(value: Any, vat_pct: float = 20.0, **kwargs: Any) -> Any:
    """Remove VAT from a gross price: value / (1 + vat_pct / 100).

    Example: 120.00 / 1.20 = 100.00 (VAT 20%).

    Args:
        value: Gross price (VAT included).
        vat_pct: VAT percentage to remove (e.g. 20 for Serbian standard rate).
    """
    try:
        divisor = 1 + float(vat_pct) / 100
        return float(value) / divisor
    except (TypeError, ValueError, ZeroDivisionError):
        logger.warning("remove_vat_invalid_value", value=value)
        return value


# Deprecated alias — use remove_vat instead
pdvdown = remove_vat


# ---------------------------------------------------------------------------
# Regex functions
# ---------------------------------------------------------------------------


def regex_extract(
    value: Any,
    pattern: str = "",
    group: int = 1,
    match_not_found: Any = "",
    **kwargs: Any,
) -> Any:
    """Extract a capture group from a string using a regex pattern.

    Returns match_not_found if the pattern does not match.

    Args:
        value: Input string to search.
        pattern: Regular expression with at least one capture group.
        group: Capture group index (1-based; 0 = full match). Default 1.
        match_not_found: Value returned when there is no match. Default "".
    """
    import re
    if not isinstance(value, str):
        return value
    try:
        m = re.search(pattern, value, re.IGNORECASE)
        if not m:
            return match_not_found
        return m.group(int(group))
    except (re.error, IndexError) as exc:
        logger.warning("regex_extract_error", value=value, pattern=pattern, error=str(exc))
        return match_not_found


# ---------------------------------------------------------------------------
# Composite functions
# ---------------------------------------------------------------------------


def specs_formatter(value: Any, separator: str = " | ", **kwargs: Any) -> Any:
    """Join a list of specification strings into a single string.

    If *value* is already a string it is returned as-is (after stripping).
    Useful when the feed provides specifications as a list of items.

    Args:
        value: A list of strings or a single string.
        separator: Delimiter placed between list items (default " | ").
    """
    if isinstance(value, list):
        return separator.join(str(item).strip() for item in value if item)
    if isinstance(value, str):
        return value.strip()
    return value
