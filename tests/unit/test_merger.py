"""Unit tests for settings_table/merger.py — full lock-logic decision table.

Every combination from CLAUDE.md is covered:

    ZakljucajArtikl | ZakljucajPolje | Expected behaviour
    ----------------+----------------+----------------------------------------------
    empty           | (any)          | All feed fields overwrite existing row
    x               | empty          | Static fields kept; dynamic fields updated
    x               | x              | Both static AND that dynamic field are kept

Additional scenarios:
    - New product (not in settings table) → added as unlocked skeleton row
    - Product absent from feed → kept unchanged in settings table
    - Feed row missing join key → skipped with a warning
    - Case-insensitive lock detection ('X' same as 'x')
    - Multiple products processed in one merge call
"""

import pytest
from settings_table.merger import (
    DYNAMIC_FIELD_TO_COLUMN,
    DYNAMIC_FIELDS,
    FIELD_LOCK_COLUMNS,
    SettingsTableMerger,
    is_locked,
    merge_row,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_settings_row(
    sifra: str = "MSN001",
    locked_artiku: str = "",
    locked_kolicina: str = "",
    locked_nabavna: str = "",
    locked_prep: str = "",
    locked_dani: str = "",
    naziv: str = "Old Name",
    nabavna: float = 500.0,
    prep: float = 625.0,
    kolicina: int = 10,
    dobavljivost: int = 3,
    extra: dict | None = None,
) -> dict:
    """Build a realistic settings-table row with all lock columns."""
    row = {
        "ŠifraOriginal":             sifra,
        "ZakljucajArtikl":           locked_artiku,
        "ZakljucajKolicinu":         locked_kolicina,
        "ZakljucajNabavnuCijenu":    locked_nabavna,
        "ZakljucajPreporucenuCijenu": locked_prep,
        "ZakljucajDaneDobavljivosti": locked_dani,
        "Šifra":                     f"EK-{sifra}",
        "Naziv":                     naziv,
        "Nabavna cijena":            nabavna,
        "Preporučena cijena":        prep,
        "Količina":                  kolicina,
        "Dobavljivost":              dobavljivost,
        "Opis":                      "Some description",
    }
    if extra:
        row.update(extra)
    return row


def make_feed_row(
    sifra: str = "MSN001",
    naziv: str = "New Name",
    nabavna: float = 977.5,
    prep: float = 1312.5,
    kolicina: int = 20,
    dani: int = 2,
    extra: dict | None = None,
) -> dict:
    """Build a transformed feed row using internal field names."""
    row = {
        "sifra_original":  sifra,
        "naziv":           naziv,
        "nabavna_cijena":  nabavna,
        "preporucena_cijena":     prep,
        "kolicina":        kolicina,
        "dobavljivost": dani,
        "opis":            "New description",
    }
    if extra:
        row.update(extra)
    return row


MERGER = SettingsTableMerger("msan")


# ===========================================================================
# is_locked helper
# ===========================================================================

class TestIsLocked:
    def test_x_lowercase(self):
        assert is_locked({"col": "x"}, "col") is True

    def test_x_uppercase(self):
        assert is_locked({"col": "X"}, "col") is True

    def test_x_with_whitespace(self):
        assert is_locked({"col": "  x  "}, "col") is True

    def test_empty_string(self):
        assert is_locked({"col": ""}, "col") is False

    def test_missing_column(self):
        assert is_locked({}, "col") is False

    def test_other_value(self):
        assert is_locked({"col": "yes"}, "col") is False

    def test_none_value(self):
        assert is_locked({"col": None}, "col") is False


# ===========================================================================
# merge_row — low-level function
# ===========================================================================

class TestMergeRowUnlocked:
    """ZakljucajArtikl = empty → all feed fields overwrite."""

    def test_feed_fields_overwrite_existing(self):
        existing = make_settings_row(locked_artiku="", naziv="Old", nabavna=500)
        feed = make_feed_row(naziv="New", nabavna=977.5)
        result = merge_row(existing, feed)
        assert result["naziv"] == "New"
        assert result["nabavna_cijena"] == 977.5

    def test_existing_fields_not_in_feed_are_preserved(self):
        existing = make_settings_row(locked_artiku="", extra={"Šifra": "EK-X99"})
        feed = make_feed_row()
        result = merge_row(existing, feed)
        assert result["Šifra"] == "EK-X99"

    def test_lock_columns_unchanged(self):
        existing = make_settings_row(locked_artiku="")
        feed = make_feed_row()
        result = merge_row(existing, feed)
        assert result["ZakljucajArtikl"] == ""

    def test_new_fields_from_feed_added(self):
        existing = make_settings_row(locked_artiku="")
        feed = make_feed_row(extra={"kategorija1": "Networking"})
        result = merge_row(existing, feed)
        assert result["kategorija1"] == "Networking"

    def test_none_lock_value_treated_as_unlocked(self):
        existing = make_settings_row(locked_artiku="")
        existing["ZakljucajArtikl"] = None
        feed = make_feed_row(naziv="Updated")
        result = merge_row(existing, feed)
        assert result["naziv"] == "Updated"


class TestMergeRowLockedNoFieldLocks:
    """ZakljucajArtikl = x, all field locks empty → static attributes kept,
    dynamic fields (nabavna, prep, kolicina, dobavljivost) updated."""

    def setup_method(self):
        self.existing = make_settings_row(
            locked_artiku="x",
            naziv="Keep This Name",
            nabavna=500.0,
            prep=625.0,
            kolicina=10,
            dobavljivost=3,
        )
        self.feed = make_feed_row(
            naziv="Ignored Name",
            nabavna=977.5,
            prep=1312.5,
            kolicina=20,
            dani=2,
        )
        self.result = merge_row(self.existing, self.feed)

    def test_static_name_unchanged(self):
        assert self.result["Naziv"] == "Keep This Name"

    def test_static_opis_unchanged(self):
        assert self.result["Opis"] == "Some description"

    def test_dynamic_nabavna_updated(self):
        assert self.result["Nabavna cijena"] == 977.5

    def test_dynamic_prep_updated(self):
        assert self.result["Preporučena cijena"] == 1312.5

    def test_dynamic_kolicina_updated(self):
        assert self.result["Količina"] == 20

    def test_dynamic_dani_updated(self):
        assert self.result["Dobavljivost"] == 2

    def test_lock_column_untouched(self):
        assert self.result["ZakljucajArtikl"] == "x"

    def test_uppercase_x_treated_as_locked(self):
        existing = make_settings_row(locked_artiku="X", naziv="Keep", nabavna=500)
        feed = make_feed_row(naziv="Ignored", nabavna=999)
        result = merge_row(existing, feed)
        assert result["Naziv"] == "Keep"
        assert result["Nabavna cijena"] == 999


class TestMergeRowLockedWithFieldLocks:
    """ZakljucajArtikl = x + individual field lock = x → that dynamic field kept."""

    def test_locked_nabavna_not_updated(self):
        existing = make_settings_row(locked_artiku="x", locked_nabavna="x", nabavna=500)
        feed = make_feed_row(nabavna=999)
        result = merge_row(existing, feed)
        assert result["Nabavna cijena"] == 500

    def test_locked_prep_not_updated(self):
        existing = make_settings_row(locked_artiku="x", locked_prep="x", prep=625)
        feed = make_feed_row(prep=9999)
        result = merge_row(existing, feed)
        assert result["Preporučena cijena"] == 625

    def test_locked_kolicina_not_updated(self):
        existing = make_settings_row(locked_artiku="x", locked_kolicina="x", kolicina=7)
        feed = make_feed_row(kolicina=100)
        result = merge_row(existing, feed)
        assert result["Količina"] == 7

    def test_locked_dani_not_updated(self):
        existing = make_settings_row(locked_artiku="x", locked_dani="x", dobavljivost=3)
        feed = make_feed_row(dani=99)
        result = merge_row(existing, feed)
        assert result["Dobavljivost"] == 3

    def test_partial_field_lock_other_dynamic_still_updated(self):
        """Only nabavna is field-locked; kolicina should still be updated."""
        existing = make_settings_row(
            locked_artiku="x", locked_nabavna="x", nabavna=500, kolicina=7
        )
        feed = make_feed_row(nabavna=999, kolicina=50)
        result = merge_row(existing, feed)
        assert result["Nabavna cijena"] == 500   # locked → not updated
        assert result["Količina"] == 50           # not locked → updated

    def test_all_four_dynamic_fields_locked(self):
        existing = make_settings_row(
            locked_artiku="x",
            locked_nabavna="x", locked_prep="x",
            locked_kolicina="x", locked_dani="x",
            nabavna=500, prep=625, kolicina=7, dobavljivost=3,
        )
        feed = make_feed_row(nabavna=999, prep=1234, kolicina=50, dani=99)
        result = merge_row(existing, feed)
        assert result["Nabavna cijena"] == 500
        assert result["Preporučena cijena"] == 625
        assert result["Količina"] == 7
        assert result["Dobavljivost"] == 3

    def test_field_lock_without_artiku_lock_still_overwrites(self):
        """Field-level lock is irrelevant when ZakljucajArtikl is empty."""
        existing = make_settings_row(
            locked_artiku="", locked_nabavna="x", nabavna=500
        )
        feed = make_feed_row(nabavna=999)
        result = merge_row(existing, feed)
        # Product is unlocked → feed overwrites everything including nabavna
        assert result["nabavna_cijena"] == 999


# ===========================================================================
# SettingsTableMerger — high-level merge
# ===========================================================================

class TestMergerNewProduct:
    """Products not yet in the settings table are added as unlocked skeleton rows."""

    def test_new_product_added(self):
        result, _ = MERGER.merge([], [make_feed_row(sifra="NEW001")])
        assert len(result) == 1

    def test_new_product_has_empty_artiku_lock(self):
        result, _ = MERGER.merge([], [make_feed_row()])
        assert result[0]["ZakljucajArtikl"] == ""

    def test_new_product_has_all_lock_columns_empty(self):
        result, _ = MERGER.merge([], [make_feed_row()])
        row = result[0]
        assert row["ZakljucajKolicinu"] == ""
        assert row["ZakljucajNabavnuCijenu"] == ""
        assert row["ZakljucajPreporucenuCijenu"] == ""
        assert row["ZakljucajDaneDobavljivosti"] == ""

    def test_new_product_naziv_copied(self):
        result, _ = MERGER.merge([], [make_feed_row(naziv="Brand New Router")])
        assert result[0]["Naziv"] == "Brand New Router"

    def test_new_product_sifra_original_set(self):
        result, _ = MERGER.merge([], [make_feed_row(sifra="MSN999")])
        assert result[0]["ŠifraOriginal"] == "MSN999"

    def test_new_product_images_expanded(self):
        feed = make_feed_row(extra={"slike": ["https://img1.jpg", "https://img2.jpg"]})
        result, _ = MERGER.merge([], [feed])
        assert result[0]["Slika1"] == "https://img1.jpg"
        assert result[0]["Slika2"] == "https://img2.jpg"

    def test_new_product_images_capped_at_10(self):
        urls = [f"https://img{i}.jpg" for i in range(15)]
        feed = make_feed_row(extra={"slike": urls})
        result, _ = MERGER.merge([], [feed])
        assert result[0].get("Slika10") == urls[9]
        assert result[0].get("Slika11") is None

    def test_multiple_new_products(self):
        feed = [make_feed_row(sifra=f"ID{i}") for i in range(5)]
        result, _ = MERGER.merge([], feed)
        assert len(result) == 5

    def test_settings_rows_preserved_when_new_added(self):
        existing = [make_settings_row(sifra="OLD001")]
        feed = [make_feed_row(sifra="NEW001")]
        result, _ = MERGER.merge(existing, feed)
        assert len(result) == 2
        sifry = [r.get("ŠifraOriginal") for r in result]
        assert "OLD001" in sifry
        assert "NEW001" in sifry


class TestMergerUnlockedProduct:
    """Unlocked existing products get all fields overwritten from the feed."""

    def test_naziv_overwritten(self):
        settings = [make_settings_row(locked_artiku="", naziv="Old")]
        feed = [make_feed_row(naziv="New")]
        result, _ = MERGER.merge(settings, feed)
        assert result[0]["Naziv"] == "New"

    def test_nabavna_overwritten(self):
        settings = [make_settings_row(locked_artiku="", nabavna=500)]
        feed = [make_feed_row(nabavna=977.5)]
        result, _ = MERGER.merge(settings, feed)
        assert result[0]["Nabavna cijena"] == 977.5

    def test_row_count_unchanged(self):
        settings = [make_settings_row()]
        feed = [make_feed_row()]
        result, _ = MERGER.merge(settings, feed)
        assert len(result) == 1


class TestMergerLockedProduct:
    """Locked products: static fields kept, dynamic fields updated."""

    def test_naziv_kept(self):
        settings = [make_settings_row(locked_artiku="x", naziv="Keep")]
        feed = [make_feed_row(naziv="Ignored")]
        result, _ = MERGER.merge(settings, feed)
        assert result[0]["Naziv"] == "Keep"

    def test_nabavna_updated(self):
        settings = [make_settings_row(locked_artiku="x", nabavna=500)]
        feed = [make_feed_row(nabavna=977.5)]
        result, _ = MERGER.merge(settings, feed)
        assert result[0]["Nabavna cijena"] == 977.5

    def test_kolicina_updated(self):
        settings = [make_settings_row(locked_artiku="x", kolicina=5)]
        feed = [make_feed_row(kolicina=25)]
        result, _ = MERGER.merge(settings, feed)
        assert result[0]["Količina"] == 25

    def test_prep_updated(self):
        settings = [make_settings_row(locked_artiku="x", prep=625)]
        feed = [make_feed_row(prep=1312.5)]
        result, _ = MERGER.merge(settings, feed)
        assert result[0]["Preporučena cijena"] == 1312.5

    def test_dani_updated(self):
        settings = [make_settings_row(locked_artiku="x", dobavljivost=3)]
        feed = [make_feed_row(dani=10)]
        result, _ = MERGER.merge(settings, feed)
        assert result[0]["Dobavljivost"] == 10

    def test_field_lock_nabavna(self):
        settings = [make_settings_row(locked_artiku="x", locked_nabavna="x", nabavna=500)]
        feed = [make_feed_row(nabavna=999)]
        result, _ = MERGER.merge(settings, feed)
        assert result[0]["Nabavna cijena"] == 500

    def test_field_lock_kolicina(self):
        settings = [make_settings_row(locked_artiku="x", locked_kolicina="x", kolicina=7)]
        feed = [make_feed_row(kolicina=100)]
        result, _ = MERGER.merge(settings, feed)
        assert result[0]["Količina"] == 7

    def test_field_lock_prep(self):
        settings = [make_settings_row(locked_artiku="x", locked_prep="x", prep=625)]
        feed = [make_feed_row(prep=9999)]
        result, _ = MERGER.merge(settings, feed)
        assert result[0]["Preporučena cijena"] == 625

    def test_field_lock_dani(self):
        settings = [make_settings_row(locked_artiku="x", locked_dani="x", dobavljivost=3)]
        feed = [make_feed_row(dani=99)]
        result, _ = MERGER.merge(settings, feed)
        assert result[0]["Dobavljivost"] == 3

    def test_partial_lock_unlocked_dynamic_still_updated(self):
        settings = [make_settings_row(
            locked_artiku="x", locked_nabavna="x", nabavna=500, kolicina=7
        )]
        feed = [make_feed_row(nabavna=999, kolicina=50)]
        result, _ = MERGER.merge(settings, feed)
        assert result[0]["Nabavna cijena"] == 500   # locked
        assert result[0]["Količina"] == 50           # not locked


class TestMergerAbsentProduct:
    """Products in the settings table but absent from the feed are kept unchanged."""

    def test_absent_product_retained(self):
        settings = [make_settings_row(sifra="GONE")]
        result, _ = MERGER.merge(settings, [])   # empty feed
        assert len(result) == 1
        assert result[0]["ŠifraOriginal"] == "GONE"

    def test_absent_product_values_unchanged(self):
        settings = [make_settings_row(sifra="GONE", locked_artiku="x", nabavna=500)]
        result, _ = MERGER.merge(settings, [])
        assert result[0]["Nabavna cijena"] == 500

    def test_mix_of_present_and_absent(self):
        settings = [
            make_settings_row(sifra="A"),
            make_settings_row(sifra="B"),
        ]
        feed = [make_feed_row(sifra="A", naziv="Updated A")]
        result, _ = MERGER.merge(settings, feed)
        assert len(result) == 2
        by_sifra = {r["ŠifraOriginal"]: r for r in result}
        assert by_sifra["B"]["Naziv"] == "Old Name"  # unchanged


class TestMergerEdgeCases:
    def test_feed_row_missing_join_key_skipped(self):
        feed = [{"naziv": "No ID"}]   # no sifra_original
        result, _ = MERGER.merge([], feed)
        assert result == []

    def test_feed_row_empty_join_key_skipped(self):
        feed = [{"sifra_original": "", "naziv": "Empty ID"}]
        result, _ = MERGER.merge([], feed)
        assert result == []

    def test_empty_settings_and_empty_feed(self):
        rows, stats = MERGER.merge([], [])
        assert rows == []

    def test_case_insensitive_lock_x_uppercase(self):
        settings = [make_settings_row(locked_artiku="X", naziv="Keep")]
        feed = [make_feed_row(naziv="Ignored")]
        result, _ = MERGER.merge(settings, feed)
        assert result[0]["Naziv"] == "Keep"

    def test_case_insensitive_field_lock(self):
        settings = [make_settings_row(locked_artiku="x", locked_nabavna="X", nabavna=500)]
        feed = [make_feed_row(nabavna=999)]
        result, _ = MERGER.merge(settings, feed)
        assert result[0]["Nabavna cijena"] == 500

    def test_multiple_products_mixed_locks(self):
        """Three products: new, unlocked, locked — all processed in one call."""
        settings = [
            make_settings_row(sifra="A", locked_artiku="",  naziv="Old A", nabavna=100),
            make_settings_row(sifra="B", locked_artiku="x", naziv="Keep B", nabavna=200),
        ]
        feed = [
            make_feed_row(sifra="A", naziv="New A",  nabavna=150),
            make_feed_row(sifra="B", naziv="Ignored", nabavna=999),
            make_feed_row(sifra="C", naziv="Brand New C", nabavna=300),
        ]
        result, _ = MERGER.merge(settings, feed)
        by_sifra = {r.get("ŠifraOriginal") or r.get("sifra_original"): r for r in result}

        # A is unlocked → static fields overwritten under Croatian column names
        assert by_sifra["A"]["Naziv"] == "New A"
        assert by_sifra["A"]["Nabavna cijena"] == 150

        # B is locked → static kept, but this test only checks static
        assert by_sifra["B"]["Naziv"] == "Keep B"
        # B dynamic (nabavna) updated from feed
        assert by_sifra["B"]["Nabavna cijena"] == 999

        # C is new → added unlocked
        assert by_sifra["C"]["ZakljucajArtikl"] == ""
        assert by_sifra["C"]["Naziv"] == "Brand New C"

    def test_duplicate_sifra_in_feed_last_wins(self):
        """If the feed contains duplicate keys the last occurrence wins."""
        settings = [make_settings_row(sifra="DUP", locked_artiku="", nabavna=100)]
        feed = [
            make_feed_row(sifra="DUP", nabavna=200),
            make_feed_row(sifra="DUP", nabavna=300),
        ]
        result, _ = MERGER.merge(settings, feed)
        assert result[0]["Nabavna cijena"] == 300

    def test_feed_missing_dynamic_field_leaves_existing_intact(self):
        """If the feed row doesn't contain a dynamic field, existing value stays."""
        settings = [make_settings_row(locked_artiku="x", kolicina=7)]
        feed_row = {"sifra_original": "MSN001", "naziv": "Ignored"}  # no kolicina
        result, _ = MERGER.merge(settings, [feed_row])
        assert result[0]["Količina"] == 7


# ===========================================================================
# Constants sanity checks
# ===========================================================================

class TestModuleConstants:
    def test_all_dynamic_fields_have_lock_column(self):
        for field in DYNAMIC_FIELDS:
            assert field in FIELD_LOCK_COLUMNS, f"{field} missing from FIELD_LOCK_COLUMNS"

    def test_all_dynamic_fields_have_column_mapping(self):
        for field in DYNAMIC_FIELDS:
            assert field in DYNAMIC_FIELD_TO_COLUMN, f"{field} missing from DYNAMIC_FIELD_TO_COLUMN"
