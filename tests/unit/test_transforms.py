"""Unit tests for transforms/functions.py.

Covers every function with:
- Normal input (happy path)
- Edge cases (boundaries, zero, empty string, numeric strings)
- Null / non-string input (functions must not raise; return value unchanged)
"""

import math
import pytest
from transforms.functions import (
    add_vat,
    apply_discount,
    capitalize,
    cdata_strip,
    clamp,
    convert_currency,
    decimal_cleanup,
    default_if_null,
    fixed_adjustment,
    lowercase,
    map_availability,
    map_value,
    pdvdown,
    prefix,
    price_margin,
    regex_extract,
    replace,
    round_price,
    specs_formatter,
    strip,
    suffix,
    truncate,
    uppercase,
)
from transforms.runner import TransformRunner


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def approx(a, b, rel_tol=1e-9):
    """Floating-point proximity check."""
    return math.isclose(a, b, rel_tol=rel_tol)


# ===========================================================================
# String functions
# ===========================================================================

class TestStrip:
    def test_leading_trailing_spaces(self):
        assert strip("  hello  ") == "hello"

    def test_internal_spaces_preserved(self):
        assert strip("  hello world  ") == "hello world"

    def test_empty_string(self):
        assert strip("") == ""

    def test_only_whitespace(self):
        assert strip("   ") == ""

    def test_tabs_and_newlines(self):
        assert strip("\t\nhello\n\t") == "hello"

    def test_already_clean(self):
        assert strip("hello") == "hello"

    # Non-string passthrough
    def test_none_passthrough(self):
        assert strip(None) is None

    def test_int_passthrough(self):
        assert strip(42) == 42

    def test_list_passthrough(self):
        v = [1, 2]
        assert strip(v) is v


class TestCapitalize:
    def test_normal(self):
        assert capitalize("hello world") == "Hello world"

    def test_already_capitalized(self):
        assert capitalize("Hello") == "Hello"

    def test_all_caps_lowercased(self):
        assert capitalize("HELLO") == "Hello"

    def test_empty_string(self):
        assert capitalize("") == ""

    def test_single_char(self):
        assert capitalize("a") == "A"

    def test_leading_number(self):
        # digits are unchanged; rest lowercased
        assert capitalize("1abc") == "1abc"

    def test_none_passthrough(self):
        assert capitalize(None) is None

    def test_int_passthrough(self):
        assert capitalize(7) == 7


class TestLowercase:
    def test_normal(self):
        assert lowercase("HELLO WORLD") == "hello world"

    def test_mixed_case(self):
        assert lowercase("HeLLo") == "hello"

    def test_already_lower(self):
        assert lowercase("hello") == "hello"

    def test_empty(self):
        assert lowercase("") == ""

    def test_none_passthrough(self):
        assert lowercase(None) is None


class TestUppercase:
    def test_normal(self):
        assert uppercase("hello") == "HELLO"

    def test_already_upper(self):
        assert uppercase("HELLO") == "HELLO"

    def test_empty(self):
        assert uppercase("") == ""

    def test_none_passthrough(self):
        assert uppercase(None) is None


class TestReplace:
    def test_normal(self):
        assert replace("hello world", find="world", replace="there") == "hello there"

    def test_multiple_occurrences(self):
        assert replace("aaa", find="a", replace="b") == "bbb"

    def test_remove_symbol(self):
        assert replace("AMD™ Ryzen", find="™", replace="") == "AMD Ryzen"

    def test_find_not_present(self):
        assert replace("hello", find="xyz", replace="abc") == "hello"

    def test_empty_string(self):
        assert replace("", find="a", replace="b") == ""

    def test_none_passthrough(self):
        assert replace(None, find="a", replace="b") is None

    def test_int_passthrough(self):
        assert replace(42, find="4", replace="5") == 42


class TestTruncate:
    def test_normal_within_limit(self):
        assert truncate("hello", max_len=10) == "hello"

    def test_exact_limit(self):
        assert truncate("hello", max_len=5) == "hello"

    def test_exceeds_limit(self):
        assert truncate("hello world", max_len=5) == "hello"

    def test_zero_limit(self):
        assert truncate("hello", max_len=0) == ""

    def test_empty_string(self):
        assert truncate("", max_len=10) == ""

    def test_default_limit(self):
        long = "x" * 300
        assert len(truncate(long)) == 255

    def test_none_passthrough(self):
        assert truncate(None, max_len=10) is None

    def test_int_passthrough(self):
        assert truncate(12345, max_len=3) == 12345


# ===========================================================================
# Price functions
# ===========================================================================

class TestPriceMargin:
    def test_15_percent(self):
        assert approx(price_margin(100, margin_pct=15), 115.0)

    def test_zero_margin(self):
        assert approx(price_margin(100, margin_pct=0), 100.0)

    def test_100_percent(self):
        assert approx(price_margin(50, margin_pct=100), 100.0)

    def test_string_value(self):
        assert approx(price_margin("200", margin_pct=10), 220.0)

    def test_zero_price(self):
        assert approx(price_margin(0, margin_pct=15), 0.0)

    def test_none_passthrough(self):
        assert price_margin(None, margin_pct=15) is None

    def test_non_numeric_string_passthrough(self):
        assert price_margin("abc", margin_pct=15) == "abc"


class TestAddVat:
    def test_25_percent(self):
        assert approx(add_vat(100, vat_pct=25), 125.0)

    def test_zero_vat(self):
        assert approx(add_vat(100, vat_pct=0), 100.0)

    def test_string_value(self):
        assert approx(add_vat("80", vat_pct=25), 100.0)

    def test_default_vat(self):
        # default is 25%
        assert approx(add_vat(100), 125.0)

    def test_none_passthrough(self):
        assert add_vat(None) is None

    def test_non_numeric_string_passthrough(self):
        assert add_vat("n/a", vat_pct=25) == "n/a"


class TestApplyDiscount:
    def test_10_percent(self):
        assert approx(apply_discount(100, discount_pct=10), 90.0)

    def test_zero_discount(self):
        assert approx(apply_discount(100, discount_pct=0), 100.0)

    def test_100_percent(self):
        assert approx(apply_discount(100, discount_pct=100), 0.0)

    def test_string_value(self):
        assert approx(apply_discount("200", discount_pct=50), 100.0)

    def test_none_passthrough(self):
        assert apply_discount(None, discount_pct=10) is None

    def test_non_numeric_passthrough(self):
        assert apply_discount("bad", discount_pct=10) == "bad"


class TestFixedAdjustment:
    def test_add_positive(self):
        assert approx(fixed_adjustment(100, amount=5), 105.0)

    def test_subtract_negative(self):
        assert approx(fixed_adjustment(100, amount=-5), 95.0)

    def test_zero_amount(self):
        assert approx(fixed_adjustment(100, amount=0), 100.0)

    def test_string_value(self):
        assert approx(fixed_adjustment("50", amount=10), 60.0)

    def test_none_passthrough(self):
        assert fixed_adjustment(None, amount=5) is None

    def test_non_numeric_passthrough(self):
        assert fixed_adjustment("bad", amount=5) == "bad"


class TestConvertCurrency:
    def test_usd_to_eur(self):
        assert approx(convert_currency(100, from_currency="USD", to_currency="EUR"), 92.0)

    def test_eur_to_usd(self):
        assert approx(convert_currency(100, from_currency="EUR", to_currency="USD"), 108.7)

    def test_usd_to_hrk(self):
        assert approx(convert_currency(100, from_currency="USD", to_currency="HRK"), 693.0)

    def test_eur_to_hrk(self):
        assert approx(convert_currency(100, from_currency="EUR", to_currency="HRK"), 753.0)

    def test_same_currency_returns_float(self):
        assert convert_currency(100, from_currency="EUR", to_currency="EUR") == 100.0

    def test_same_currency_case_insensitive(self):
        assert convert_currency(100, from_currency="eur", to_currency="EUR") == 100.0

    def test_unsupported_pair_passthrough(self):
        # GBP not in the rate table
        assert convert_currency(100, from_currency="GBP", to_currency="EUR") == 100

    def test_string_value(self):
        assert approx(convert_currency("100", from_currency="USD", to_currency="EUR"), 92.0)

    def test_none_passthrough(self):
        result = convert_currency(None, from_currency="USD", to_currency="EUR")
        assert result is None

    def test_non_numeric_passthrough(self):
        result = convert_currency("abc", from_currency="USD", to_currency="EUR")
        assert result == "abc"


class TestRoundPrice:
    def test_two_decimals(self):
        assert round_price(1.2345, decimals=2) == 1.23

    def test_zero_decimals(self):
        assert round_price(1.6, decimals=0) == 2.0

    def test_already_exact(self):
        assert round_price(1.50, decimals=2) == 1.50

    def test_string_value(self):
        assert round_price("3.14159", decimals=3) == 3.142

    def test_default_decimals(self):
        assert round_price(1.999) == 2.0

    def test_none_passthrough(self):
        assert round_price(None) is None

    def test_non_numeric_passthrough(self):
        assert round_price("bad") == "bad"


# ===========================================================================
# Quantity / availability functions
# ===========================================================================

class TestClamp:
    def test_within_range(self):
        assert clamp(50, min=0, max=100) == 50.0

    def test_at_min_boundary(self):
        assert clamp(0, min=0, max=100) == 0.0

    def test_at_max_boundary(self):
        assert clamp(100, min=0, max=100) == 100.0

    def test_below_min(self):
        assert clamp(-10, min=0, max=100) == 0.0

    def test_above_max(self):
        assert clamp(200, min=0, max=100) == 100.0

    def test_string_value(self):
        assert clamp("50", min=0, max=100) == 50.0

    def test_float_value(self):
        assert clamp(15.7, min=0, max=99999) == 15.7

    def test_none_passthrough(self):
        assert clamp(None, min=0, max=100) is None

    def test_non_numeric_passthrough(self):
        assert clamp("bad", min=0, max=100) == "bad"

    def test_negative_range(self):
        assert clamp(-5, min=-10, max=-1) == -5.0

    def test_large_max(self):
        assert clamp(99999, min=0, max=99999) == 99999.0


class TestDefaultIfNull:
    def test_none_returns_default(self):
        assert default_if_null(None, default="N/A") == "N/A"

    def test_empty_string_returns_default(self):
        assert default_if_null("", default="N/A") == "N/A"

    def test_non_empty_string_unchanged(self):
        assert default_if_null("hello", default="N/A") == "hello"

    def test_zero_is_not_null(self):
        assert default_if_null(0, default=99) == 0

    def test_false_is_not_null(self):
        assert default_if_null(False, default=True) is False

    def test_default_is_empty_string_by_default(self):
        assert default_if_null(None) == ""

    def test_numeric_default(self):
        assert default_if_null(None, default=0) == 0


class TestMapAvailability:
    MAPPING = {"Y": "in_stock", "N": "out_of_stock", "B": "backorder"}

    def test_known_code(self):
        assert map_availability("Y", mapping_dict=self.MAPPING) == "in_stock"

    def test_another_known_code(self):
        assert map_availability("N", mapping_dict=self.MAPPING) == "out_of_stock"

    def test_unknown_code_passthrough(self):
        assert map_availability("Z", mapping_dict=self.MAPPING) == "Z"

    def test_numeric_code_as_string(self):
        mapping = {"1": "in_stock", "0": "out_of_stock"}
        assert map_availability(1, mapping_dict=mapping) == "in_stock"

    def test_none_mapping_passthrough(self):
        assert map_availability("Y", mapping_dict=None) == "Y"

    def test_none_value_with_mapping(self):
        # None stringified → "None", not in mapping → passthrough
        assert map_availability(None, mapping_dict=self.MAPPING) is None


# ===========================================================================
# Composite functions
# ===========================================================================

class TestSpecsFormatter:
    def test_list_joined_with_default_separator(self):
        assert specs_formatter(["Wi-Fi 6", "Dual-band", "4K"]) == "Wi-Fi 6 | Dual-band | 4K"

    def test_list_with_custom_separator(self):
        assert specs_formatter(["A", "B"], separator="; ") == "A; B"

    def test_list_items_stripped(self):
        assert specs_formatter(["  A  ", " B "]) == "A | B"

    def test_empty_list(self):
        assert specs_formatter([]) == ""

    def test_list_with_empty_items_skipped(self):
        assert specs_formatter(["A", "", "B"]) == "A | B"

    def test_single_item_list(self):
        assert specs_formatter(["only"]) == "only"

    def test_string_returned_stripped(self):
        assert specs_formatter("  already a string  ") == "already a string"

    def test_empty_string(self):
        assert specs_formatter("") == ""

    def test_non_string_non_list_passthrough(self):
        assert specs_formatter(None) is None

    def test_int_passthrough(self):
        assert specs_formatter(42) == 42

    def test_list_of_mixed_types(self):
        # Non-string items are cast via str()
        assert specs_formatter([1, 2, 3], separator="-") == "1-2-3"


# ===========================================================================
# Value mapping and string decoration
# ===========================================================================

class TestMapValue:
    MAPPING = {"Da": 100, "Ne": 0}

    def test_value_in_mapping(self):
        assert map_value("Da", mapping=self.MAPPING) == 100

    def test_another_value_in_mapping(self):
        assert map_value("Ne", mapping=self.MAPPING) == 0

    def test_value_not_in_mapping_with_on_missing(self):
        assert map_value("Maybe", mapping=self.MAPPING, on_missing=0) == 0

    def test_value_not_in_mapping_without_on_missing_passthrough(self):
        assert map_value("Maybe", mapping=self.MAPPING) == "Maybe"

    def test_none_value_not_in_mapping_passthrough(self):
        assert map_value(None, mapping=self.MAPPING) is None

    def test_none_value_with_on_missing(self):
        assert map_value(None, mapping=self.MAPPING, on_missing=-1) == -1

    def test_no_mapping_passthrough(self):
        assert map_value("Da", mapping=None) == "Da"

    def test_on_missing_none_vs_not_provided(self):
        # on_missing=None is explicitly set → return None, not pass-through
        assert map_value("X", mapping=self.MAPPING, on_missing=None) is None

    def test_numeric_key_compared_as_string(self):
        mapping = {"1": "one", "2": "two"}
        assert map_value(1, mapping=mapping) == "one"


class TestPrefix:
    def test_normal_string(self):
        assert prefix("SKU123", pfx="SKU-") == "SKU-SKU123"

    def test_empty_prefix(self):
        assert prefix("ABC", pfx="") == "ABC"

    def test_none_input_returns_prefix_only(self):
        assert prefix(None, pfx="SKU-") == "SKU-"

    def test_numeric_value_cast_to_string(self):
        assert prefix(42, pfx="ID-") == "ID-42"

    def test_empty_string_value(self):
        assert prefix("", pfx="PRE-") == "PRE-"


class TestSuffix:
    def test_normal_string(self):
        assert suffix("SKU123", sfx="-HR") == "SKU123-HR"

    def test_empty_suffix(self):
        assert suffix("ABC", sfx="") == "ABC"

    def test_none_input_returns_suffix_only(self):
        assert suffix(None, sfx="-HR") == "-HR"

    def test_numeric_value_cast_to_string(self):
        assert suffix(42, sfx="-END") == "42-END"

    def test_empty_string_value(self):
        assert suffix("", sfx="-SFX") == "-SFX"


# ===========================================================================
# Runner field-mapping types (spec_builder, split, static)
# ===========================================================================

def _make_runner(field_mapping: dict) -> TransformRunner:
    """Return a minimal TransformRunner with the given field_mapping."""
    return TransformRunner({"supplier": "test", "field_mapping": field_mapping})


class TestSpecBuilder:
    RAW = {"brand": "Samsung", "vrsta_uredaja": "Mobitel", "empty_field": ""}

    MAPPING = {
        "specifikacija": {
            "type": "spec_builder",
            "delimiter": "§",
            "items": [
                {"label": "Brand", "source": "brand"},
                {"label": "Tip proizvoda", "source": "vrsta_uredaja"},
            ],
        }
    }

    def test_normal_input(self):
        runner = _make_runner(self.MAPPING)
        result = runner._map_fields(self.RAW)
        assert result["specifikacija"] == "Brand:Samsung§Tip proizvoda:Mobitel"

    def test_one_item_null_skipped(self):
        mapping = {
            "specifikacija": {
                "type": "spec_builder",
                "delimiter": "§",
                "items": [
                    {"label": "Brand", "source": "brand"},
                    {"label": "Missing", "source": "nonexistent"},
                ],
            }
        }
        runner = _make_runner(mapping)
        result = runner._map_fields(self.RAW)
        assert result["specifikacija"] == "Brand:Samsung"

    def test_one_item_empty_string_skipped(self):
        mapping = {
            "specifikacija": {
                "type": "spec_builder",
                "delimiter": "§",
                "items": [
                    {"label": "Brand", "source": "brand"},
                    {"label": "Empty", "source": "empty_field"},
                ],
            }
        }
        runner = _make_runner(mapping)
        result = runner._map_fields(self.RAW)
        assert result["specifikacija"] == "Brand:Samsung"

    def test_empty_delimiter(self):
        mapping = {
            "specifikacija": {
                "type": "spec_builder",
                "delimiter": "",
                "items": [
                    {"label": "A", "source": "brand"},
                    {"label": "B", "source": "vrsta_uredaja"},
                ],
            }
        }
        runner = _make_runner(mapping)
        result = runner._map_fields(self.RAW)
        assert result["specifikacija"] == "A:SamsungB:Mobitel"


class TestSplit:
    RAW = {"categories": "Electronics > Mobile > Smartphones"}

    def _mapping(self, index: int) -> dict:
        return {
            "kategorija": {
                "type": "split",
                "source": "categories",
                "delimiter": " > ",
                "index": index,
            }
        }

    def test_index_0(self):
        runner = _make_runner(self._mapping(0))
        assert runner._map_fields(self.RAW)["kategorija"] == "Electronics"

    def test_index_1(self):
        runner = _make_runner(self._mapping(1))
        assert runner._map_fields(self.RAW)["kategorija"] == "Mobile"

    def test_index_2(self):
        runner = _make_runner(self._mapping(2))
        assert runner._map_fields(self.RAW)["kategorija"] == "Smartphones"

    def test_index_out_of_range_returns_empty(self):
        runner = _make_runner(self._mapping(5))
        assert runner._map_fields(self.RAW)["kategorija"] == ""

    def test_missing_source_returns_empty(self):
        mapping = {
            "kategorija": {
                "type": "split",
                "source": "nonexistent",
                "delimiter": " > ",
                "index": 0,
            }
        }
        runner = _make_runner(mapping)
        assert runner._map_fields({})["kategorija"] == ""


class TestStatic:
    def test_always_returns_config_value(self):
        mapping = {"dobavljivost": {"type": "static", "value": 1}}
        runner = _make_runner(mapping)
        assert runner._map_fields({})["dobavljivost"] == 1
        assert runner._map_fields({"dobavljivost": "ignored"})["dobavljivost"] == 1

    def test_static_string_value(self):
        mapping = {"tip": {"type": "static", "value": "fizicki"}}
        runner = _make_runner(mapping)
        assert runner._map_fields({})["tip"] == "fizicki"

    def test_static_none_value(self):
        mapping = {"porez": {"type": "static", "value": None}}
        runner = _make_runner(mapping)
        assert runner._map_fields({})["porez"] is None


# ===========================================================================
# decimal_cleanup
# ===========================================================================

class TestDecimalCleanup:
    def test_comma_replaced_with_dot(self):
        assert decimal_cleanup("25,00") == "25.00"

    def test_multiple_commas(self):
        assert decimal_cleanup("1.234,56") == "1.234.56"

    def test_already_dot_format(self):
        assert decimal_cleanup("17.84") == "17.84"

    def test_no_decimal_separator(self):
        assert decimal_cleanup("100") == "100"

    def test_empty_string(self):
        assert decimal_cleanup("") == ""

    def test_none_passthrough(self):
        assert decimal_cleanup(None) is None

    def test_int_passthrough(self):
        assert decimal_cleanup(42) == 42

    def test_float_passthrough(self):
        assert decimal_cleanup(3.14) == 3.14


# ===========================================================================
# Runner field-mapping types: template and split_list
# ===========================================================================

class TestTemplate:
    RAW = {"dobOd": "0", "dobDo": "36"}

    MAPPING = {
        "oznaka2": {
            "type": "template",
            "template": "Dob: {dobOd}-{dobDo} mj",
            "required_sources": ["dobOd", "dobDo"],
        }
    }

    def test_normal_input(self):
        runner = _make_runner(self.MAPPING)
        assert runner._map_fields(self.RAW)["oznaka2"] == "Dob: 0-36 mj"

    def test_missing_required_source_returns_empty(self):
        runner = _make_runner(self.MAPPING)
        assert runner._map_fields({"dobOd": "0"})["oznaka2"] == ""

    def test_all_required_missing_returns_empty(self):
        runner = _make_runner(self.MAPPING)
        assert runner._map_fields({})["oznaka2"] == ""

    def test_empty_required_source_returns_empty(self):
        runner = _make_runner(self.MAPPING)
        assert runner._map_fields({"dobOd": "", "dobDo": ""})["oznaka2"] == ""

    def test_no_required_sources_always_renders(self):
        mapping = {
            "label": {
                "type": "template",
                "template": "Naziv: {naziv}",
                "required_sources": [],
            }
        }
        runner = _make_runner(mapping)
        assert runner._map_fields({"naziv": "Test"})["label"] == "Naziv: Test"


class TestSplitList:
    def test_list_input_returned_as_is(self):
        mapping = {"slike": {"type": "split_list", "source": "Imgs.img"}}
        runner = _make_runner(mapping)
        raw = {"Imgs": {"img": ["https://a.jpg", "https://b.jpg"]}}
        assert runner._map_fields(raw)["slike"] == ["https://a.jpg", "https://b.jpg"]

    def test_single_string_wrapped_in_list(self):
        mapping = {"slike": {"type": "split_list", "source": "Imgs.img"}}
        runner = _make_runner(mapping)
        raw = {"Imgs": {"img": "https://only.jpg"}}
        assert runner._map_fields(raw)["slike"] == ["https://only.jpg"]

    def test_semicolon_delimited_string(self):
        mapping = {
            "slike": {
                "type": "split_list",
                "source": "Slike",
                "delimiter": ";;;",
            }
        }
        runner = _make_runner(mapping)
        raw = {"Slike": "https://a.jpg;;;https://b.jpg;;;https://c.jpg"}
        assert runner._map_fields(raw)["slike"] == [
            "https://a.jpg", "https://b.jpg", "https://c.jpg"
        ]

    def test_null_source_returns_empty_list(self):
        mapping = {"slike": {"type": "split_list", "source": "Imgs.img"}}
        runner = _make_runner(mapping)
        assert runner._map_fields({})["slike"] == []

    def test_empty_string_source_returns_empty_list(self):
        mapping = {"slike": {"type": "split_list", "source": "Imgs.img"}}
        runner = _make_runner(mapping)
        raw = {"Imgs": {"img": ""}}
        assert runner._map_fields(raw)["slike"] == []


# ===========================================================================
# cdata_strip (function)
# ===========================================================================

class TestCdataStrip:
    def test_strips_cdata_wrapper(self):
        value = "![CDATA[ http://example.com/img.jpg ]]"
        assert cdata_strip(value) == "http://example.com/img.jpg"

    def test_strips_with_no_inner_spaces(self):
        value = "![CDATA[http://example.com/img.jpg]]"
        assert cdata_strip(value) == "http://example.com/img.jpg"

    def test_strips_with_extra_whitespace(self):
        value = "  ![CDATA[  http://example.com/img.jpg  ]]  "
        assert cdata_strip(value) == "http://example.com/img.jpg"

    def test_no_wrapper_returned_unchanged(self):
        value = "http://example.com/img.jpg"
        assert cdata_strip(value) == "http://example.com/img.jpg"

    def test_empty_string_returned_unchanged(self):
        assert cdata_strip("") == ""

    def test_none_passthrough(self):
        assert cdata_strip(None) is None

    def test_int_passthrough(self):
        assert cdata_strip(42) == 42

    def test_list_passthrough(self):
        v = ["http://example.com/img.jpg"]
        assert cdata_strip(v) is v

    def test_cdata_with_query_string(self):
        value = "![CDATA[ http://b2b.avtera.rs/src/articleimage.php?articleid=30&pos=1&ext=.jpg ]]"
        result = cdata_strip(value)
        assert result == "http://b2b.avtera.rs/src/articleimage.php?articleid=30&pos=1&ext=.jpg"


# ===========================================================================
# multi_source_list (runner field-mapping type)
# ===========================================================================

class TestMultiSourceList:
    def test_collects_values_from_multiple_sources(self):
        mapping = {
            "slike": {
                "type": "multi_source_list",
                "cdata_strip": False,
                "sources": ["slika1", "slika2", "slika3"],
            }
        }
        runner = _make_runner(mapping)
        raw = {"slika1": "http://a.jpg", "slika2": "http://b.jpg", "slika3": "http://c.jpg"}
        assert runner._map_fields(raw)["slike"] == [
            "http://a.jpg", "http://b.jpg", "http://c.jpg"
        ]

    def test_skips_empty_sources(self):
        mapping = {
            "slike": {
                "type": "multi_source_list",
                "cdata_strip": False,
                "sources": ["slika1", "slika2", "slika3"],
            }
        }
        runner = _make_runner(mapping)
        raw = {"slika1": "http://a.jpg", "slika2": "", "slika3": "http://c.jpg"}
        assert runner._map_fields(raw)["slike"] == ["http://a.jpg", "http://c.jpg"]

    def test_skips_missing_sources(self):
        mapping = {
            "slike": {
                "type": "multi_source_list",
                "cdata_strip": False,
                "sources": ["slika1", "slika2"],
            }
        }
        runner = _make_runner(mapping)
        raw = {"slika1": "http://a.jpg"}  # slika2 missing
        assert runner._map_fields(raw)["slike"] == ["http://a.jpg"]

    def test_cdata_strip_enabled(self):
        mapping = {
            "slike": {
                "type": "multi_source_list",
                "cdata_strip": True,
                "sources": ["slikaVelika", "dodatneSlike.dodatnaSlika1"],
            }
        }
        runner = _make_runner(mapping)
        raw = {
            "slikaVelika": "![CDATA[ http://a.jpg ]]",
            "dodatneSlike": {"dodatnaSlika1": "![CDATA[ http://b.jpg ]]"},
        }
        assert runner._map_fields(raw)["slike"] == ["http://a.jpg", "http://b.jpg"]

    def test_all_sources_missing_returns_empty_list(self):
        mapping = {
            "slike": {
                "type": "multi_source_list",
                "cdata_strip": False,
                "sources": ["slika1", "slika2"],
            }
        }
        runner = _make_runner(mapping)
        assert runner._map_fields({})["slike"] == []

    def test_dot_notation_source(self):
        mapping = {
            "slike": {
                "type": "multi_source_list",
                "cdata_strip": False,
                "sources": ["Images.main", "Images.extra"],
            }
        }
        runner = _make_runner(mapping)
        raw = {"Images": {"main": "http://main.jpg", "extra": "http://extra.jpg"}}
        assert runner._map_fields(raw)["slike"] == ["http://main.jpg", "http://extra.jpg"]


# ===========================================================================
# pdvdown
# ===========================================================================

class TestPdvdown:
    def test_happy_path_float(self):
        result = pdvdown(120.0, vat_pct=20)
        assert approx(result, 100.0)

    def test_float_string_input(self):
        result = pdvdown("120.00", vat_pct=20)
        assert approx(result, 100.0)

    def test_default_vat_pct_is_20(self):
        result = pdvdown(120.0)
        assert approx(result, 100.0)

    def test_different_vat_rate(self):
        # 125.0 / 1.25 = 100.0
        result = pdvdown(125.0, vat_pct=25)
        assert approx(result, 100.0)

    def test_non_numeric_passthrough(self):
        assert pdvdown("abc", vat_pct=20) == "abc"

    def test_none_passthrough(self):
        assert pdvdown(None, vat_pct=20) is None

    def test_zero_divisor_guard(self):
        # vat_pct=-100 → divisor=0; must return original value without raising
        result = pdvdown(120.0, vat_pct=-100)
        assert result == 120.0

    def test_zero_price_returns_zero(self):
        assert approx(pdvdown(0.0, vat_pct=20), 0.0)


# ===========================================================================
# regex_extract
# ===========================================================================

class TestRegexExtract:
    def test_match_group_1(self):
        assert regex_extract("215/50R17 Sava", pattern=r"^(\d+)/", group=1) == "215"

    def test_full_tyre_width(self):
        assert regex_extract("215/50R17 Sava 95V ESKIMO HP 2 zim DOT23", pattern=r"^(\d+)/", group=1) == "215"

    def test_profile(self):
        assert regex_extract("215/50R17 Sava", pattern=r"^\d+/(\d+)", group=1) == "50"

    def test_rim_diameter(self):
        assert regex_extract("215/50R17 Sava", pattern=r"^\d+/\d+R(\d+)", group=1) == "17"

    def test_full_dimension_group(self):
        assert regex_extract("215/50R17 Sava", pattern=r"^(\d+/\d+R\d+)", group=1) == "215/50R17"

    def test_no_match_returns_default_empty(self):
        assert regex_extract("abc", pattern=r"\d+/\d+R\d+") == ""

    def test_no_match_custom_match_not_found(self):
        assert regex_extract("abc", pattern=r"\d+", match_not_found="0") == "0"

    def test_case_insensitive_season(self):
        assert regex_extract("zim DOT23", pattern=r"\b(zim|let)\b", group=1) == "zim"

    def test_case_insensitive_uppercase_input(self):
        assert regex_extract("ZIM DOT23", pattern=r"\b(zim|let)\b", group=1) == "ZIM"

    def test_non_string_passthrough_none(self):
        assert regex_extract(None, pattern=r"\d+") is None

    def test_non_string_passthrough_int(self):
        assert regex_extract(42, pattern=r"\d+") == 42

    def test_invalid_regex_returns_match_not_found(self):
        # Invalid pattern should log a warning and return match_not_found
        result = regex_extract("hello", pattern=r"[invalid", match_not_found="fallback")
        assert result == "fallback"

    def test_group_0_full_match(self):
        assert regex_extract("215/50R17", pattern=r"\d+/\d+R\d+", group=0) == "215/50R17"


# ===========================================================================
# spec_builder with inline transform key
# ===========================================================================

class TestSpecBuilderInlineTransform:
    RAW = {"identifier": "215/50R17 Sava 95V ESKIMO HP 2 zim DOT23", "brand": "Sava"}

    MAPPING = {
        "specifikacija": {
            "type": "spec_builder",
            "delimiter": "§",
            "items": [
                {"label": "Brand", "source": "brand"},
                {
                    "label": "Sirina",
                    "source": "identifier",
                    "transform": {
                        "type": "regex_extract",
                        "pattern": r"^(\d+)/",
                        "group": 1,
                        "match_not_found": "",
                    },
                },
                {
                    "label": "Promjer",
                    "source": "identifier",
                    "transform": {
                        "type": "regex_extract",
                        "pattern": r"^\d+/\d+R(\d+)",
                        "group": 1,
                        "match_not_found": "",
                    },
                },
            ],
        }
    }

    def test_spec_builder_with_inline_transform(self):
        runner = _make_runner(self.MAPPING)
        result = runner._map_fields(self.RAW)
        assert result["specifikacija"] == "Brand:Sava§Sirina:215§Promjer:17"

    def test_inline_transform_no_match_skips_item(self):
        mapping = {
            "specifikacija": {
                "type": "spec_builder",
                "delimiter": "§",
                "items": [
                    {"label": "Brand", "source": "brand"},
                    {
                        "label": "Profil",
                        "source": "identifier",
                        "transform": {
                            "type": "regex_extract",
                            "pattern": r"NEMA_MATCH",
                            "group": 1,
                            "match_not_found": "",
                        },
                    },
                ],
            }
        }
        runner = _make_runner(mapping)
        result = runner._map_fields(self.RAW)
        # Profil has no match → empty → skipped
        assert result["specifikacija"] == "Brand:Sava"


# ===========================================================================
# aggregate mapping type
# ===========================================================================

class TestAggregate:
    """Tests for type: aggregate field mapping — sums/aggregates repeated XML tags."""

    # Simulates: <Magacini><Magacin><Kolicina>2</Kolicina></Magacin>
    #                              <Magacin><Kolicina>5</Kolicina></Magacin></Magacini>
    # after _parse_element:
    RAW_WAREHOUSES = {
        "product_id": "P001",
        "Magacini": {
            "Magacin": [
                {"Naziv": "Skladište 1", "Kolicina": "2"},
                {"Naziv": "Skladište 2", "Kolicina": "5"},
            ]
        },
    }

    def _mapping(self, operation="sum", default=0, **extra):
        base = {
            "kolicina": {
                "type": "aggregate",
                "source": "Magacini.Magacin[*].Kolicina",
                "operation": operation,
                "default": default,
            }
        }
        base["kolicina"].update(extra)
        return base

    # --- sum ---

    def test_sum_two_warehouses(self):
        runner = _make_runner(self._mapping("sum"))
        assert runner._map_fields(self.RAW_WAREHOUSES)["kolicina"] == 7.0

    def test_sum_single_warehouse_scalar(self):
        """When only one Magacin exists the parser returns a dict, not a list."""
        raw = {"Magacini": {"Magacin": {"Naziv": "Skladi", "Kolicina": "9"}}}
        runner = _make_runner(self._mapping("sum"))
        assert runner._map_fields(raw)["kolicina"] == 9.0

    def test_sum_comma_decimal(self):
        """European decimal format (comma) should be handled."""
        raw = {"Magacini": {"Magacin": [{"Kolicina": "1,5"}, {"Kolicina": "2,5"}]}}
        runner = _make_runner(self._mapping("sum"))
        assert runner._map_fields(raw)["kolicina"] == 4.0

    def test_sum_empty_path_returns_default(self):
        runner = _make_runner(self._mapping("sum", default=0))
        assert runner._map_fields({})["kolicina"] == 0

    def test_sum_non_numeric_values_returns_default(self):
        raw = {"Magacini": {"Magacin": [{"Kolicina": "N/A"}, {"Kolicina": ""}]}}
        runner = _make_runner(self._mapping("sum", default=-1))
        assert runner._map_fields(raw)["kolicina"] == -1

    # --- max / min ---

    def test_max_operation(self):
        runner = _make_runner(self._mapping("max"))
        assert runner._map_fields(self.RAW_WAREHOUSES)["kolicina"] == 5.0

    def test_min_operation(self):
        runner = _make_runner(self._mapping("min"))
        assert runner._map_fields(self.RAW_WAREHOUSES)["kolicina"] == 2.0

    # --- count ---

    def test_count_operation(self):
        runner = _make_runner(self._mapping("count"))
        assert runner._map_fields(self.RAW_WAREHOUSES)["kolicina"] == 2

    def test_count_empty_items_excluded(self):
        raw = {"Magacini": {"Magacin": [{"Kolicina": ""}, {"Kolicina": "3"}]}}
        # count skips empty after normalisation: only "3" survives
        runner = _make_runner(self._mapping("count"))
        assert runner._map_fields(raw)["kolicina"] == 1

    # --- first ---

    def test_first_operation(self):
        runner = _make_runner(self._mapping("first"))
        assert runner._map_fields(self.RAW_WAREHOUSES)["kolicina"] == "2"

    # --- join ---

    def test_join_operation(self):
        raw = {"Kategorije": {"Kat": ["Elektronika", "Mobiteli", "Pametni telefoni"]}}
        mapping = {
            "kategorija": {
                "type": "aggregate",
                "source": "Kategorije.Kat[*]",
                "operation": "join",
                "separator": " > ",
                "default": "",
            }
        }
        runner = _make_runner(mapping)
        assert runner._map_fields(raw)["kategorija"] == "Elektronika > Mobiteli > Pametni telefoni"

    def test_join_default_separator(self):
        raw = {"Tags": {"Tag": ["a", "b"]}}
        mapping = {
            "tagovi": {
                "type": "aggregate",
                "source": "Tags.Tag[*]",
                "operation": "join",
                "default": "",
            }
        }
        runner = _make_runner(mapping)
        assert runner._map_fields(raw)["tagovi"] == "a, b"

    # --- edge cases ---

    def test_none_value_returns_default(self):
        raw = {"Magacini": {"Magacin": None}}
        runner = _make_runner(self._mapping("sum", default=0))
        assert runner._map_fields(raw)["kolicina"] == 0

    def test_already_flat_list_of_strings(self):
        """Direct list of strings (no child dict) should also work."""
        raw = {"Kolicine": ["3", "4", "5"]}
        mapping = {
            "kolicina": {
                "type": "aggregate",
                "source": "Kolicine",
                "operation": "sum",
                "default": 0,
            }
        }
        runner = _make_runner(mapping)
        assert runner._map_fields(raw)["kolicina"] == 12.0
