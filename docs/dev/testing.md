# Testing Guide — ekupi.hr ETL Pipeline

## Pokretanje testova

```bash
# Svi unit testovi
python -m pytest tests/unit/ -v

# Samo transformacije
python -m pytest tests/unit/test_transforms.py -v

# Samo merger logika
python -m pytest tests/unit/test_merger.py -v

# Samo REST autentifikacija
python -m pytest tests/unit/test_rest_auth.py -v

# Specifična test klasa / metoda
python -m pytest tests/unit/test_transforms.py::TestTemplate -v
```

## Pisanje novog testa

### Za transform funkciju

```python
# tests/unit/test_transforms.py
class TestMojaFunkcija:
    def test_basic(self):
        assert moja_funkcija(100, parametar=10) == expected_value

    def test_invalid_input(self):
        # Funkcija NIKAD ne raise — vraća original pri lošem inputu
        result = moja_funkcija("nije broj", parametar=10)
        assert result == "nije broj"

    def test_none_input(self):
        result = moja_funkcija(None, parametar=10)
        assert result is None
```

### Za merge logiku

```python
# tests/unit/test_merger.py
# Koristiti Croatian column nazive u testnim podacima
settings_row = {
    "ŠifraOriginal": "123",
    "ZakljucajArtikl": "x",
    "Naziv": "Test",
    ...
}
result_rows, stats = MERGER.merge([settings_row], feed_rows)
```

## Fixture fajlovi

Svi fixture fajlovi se nalaze u `tests/fixtures/`. Format: kratki feed (~10-20 artikala)
koji dovoljno pokriva edge-caseove za testiranje parsera.

```
tests/fixtures/
├── example_supplier_feed.xml
```

## Poznati padovi (9 ukupno pre refactora, 6 preostalih)

### Riješeni u refactoru (3)

| Test | Uzrok | Fix |
|---|---|---|
| `TestTemplate::test_skip_on_missing_required` | `_template_skip_counts` nije inicijaliziran u `__init__()` | Premješten u `__init__()` |
| `TestTemplate::test_skip_count_accumulated` | Isto | Isto |
| `TestTemplate::test_empty_required_source` | Isto | Isto |

### Preostali padovi (6)

| Test | Razlog | Status |
|---|---|---|
| `test_merger.py` — 5 testova | Test koristi interna (lowercase) imena stupaca umjesto Croatian naziva; `merge_row()` vraća Croatian column names | Treba popraviti testove — ne mijenjati production kod |
| `TestOffsetPagination` | `unexpected keyword argument 'client'` — test monkey-patchira `_fetch_page()` s `fake_fetch()` koja ne prihvaća novi `client` parametar | Treba ažurirati test: dodati `client=None` u potpis `fake_fetch()` |

### Uputa za popravak merger testova

Merger testovi padaju jer pristupaju rezultatu kao:
```python
row["naziv"]  # wrong — lowercase interni naziv
```

Treba pristupati kao:
```python
row["Naziv"]  # correct — Croatian column name koji merger vraća
```

## Lint

```bash
python -m flake8 pipeline/ adapters/ transforms/ fetchers/ --max-line-length=120
```
