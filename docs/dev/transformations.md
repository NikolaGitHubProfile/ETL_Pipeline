# Referenca transformacijskih funkcija

Kompletna referenca svih transform funkcija dostupnih u ETL pipeline-u.

Svaka funkcija slijedi potpis: `func_name(value: Any, **kwargs) -> Any`
Funkcije **nikad ne raisu** na lošem inputu — logiraju warning i vraćaju original.

Za YAML konfiguraciju, transformacije se navode **inline** unutar `field_mapping` sekcije:
```yaml
field_mapping:
  naziv_polja:
    source: "xml_tag"
    transforms:
      - type: ime_funkcije
        parametar1: vrijednost
# Polja bez transformacija ostaju kao jednostavan string:
# naziv_polja: "xml_tag"
```

> **Napomena o backward compatibility:** Top-level `transforms:` sekcija (kao zasebni blok pored `field_mapping`) je još uvijek podržana, ali se smatra legacy sintaksom. Nova konfiguracija treba koristiti inline format.

---

## String funkcije

### `strip`

Uklanja whitespace s početka i kraja stringa.

**Parametri:** nema

**Python potpis:** `strip(value: Any) -> Any`

**Primjer:**
```yaml
field_mapping:
  naziv:
    source: "naziv_iz_feeda"
    transforms:
      - type: strip
```

| Input | Output |
|---|---|
| `"  LEGO Kocke  "` | `"LEGO Kocke"` |
| `"\n Naziv\t"` | `"Naziv"` |
| `""` | `""` |
| `None` | `None` (nije string, vraća se original) |

---

### `capitalize`

Prvo slovo veliko, ostalo malo.

**Parametri:** nema

**Python potpis:** `capitalize(value: Any) -> Any`

**Napomena:** Koristi Python `str.capitalize()` (ne Polars native) — obrađuje redak po redak.

**Primjer:**
```yaml
field_mapping:
  naziv:
    source: "naziv_iz_feeda"
    transforms:
      - type: capitalize
```

| Input | Output |
|---|---|
| `"LEGO KOCKE"` | `"Lego kocke"` |
| `"autosjedalice do 13 kg"` | `"Autosjedalice do 13 kg"` |

---

### `lowercase`

Pretvara cijeli string u mala slova.

**Parametri:** nema

**Python potpis:** `lowercase(value: Any) -> Any`

**Primjer:**
```yaml
field_mapping:
  kategorija1:
    source: "kategorija_iz_feeda"
    transforms:
      - type: lowercase
```

| Input | Output |
|---|---|
| `"IGRAČKE"` | `"igračke"` |

---

### `uppercase`

Pretvara cijeli string u velika slova.

**Parametri:** nema

**Python potpis:** `uppercase(value: Any) -> Any`

---

### `replace`

Zamjenjuje sve pojavnosti substringa.

**Parametri:**
- `find` (string) — substring koji tražimo
- `replace` (string) — zamjena

**Python potpis:** `replace(value: Any, find: str, replace: str) -> Any`

**Primjer — uklanjanje trademark simbola:**
```yaml
field_mapping:
  naziv:
    source: "naziv_iz_feeda"
    transforms:
      - type: replace
        find: "™"
        replace: ""
      - type: replace
        find: "®"
        replace: ""
```

| Input | Output |
|---|---|
| `"LEGO™ Kocke"` | `"LEGO Kocke"` |
| `"Brand® Naziv"` | `"Brand Naziv"` |

---

### `truncate`

Odrezuje string na maksimalnu duljinu.

**Parametri:**
- `max_len` (int, default: 255) — maksimalan broj znakova

**Python potpis:** `truncate(value: Any, max_len: int = 255) -> Any`

**Primjer:**
```yaml
field_mapping:
  opis:
    source: "opis_iz_feeda"
    transforms:
      - type: truncate
        max_len: 2000
```

| Input (max_len=10) | Output |
|---|---|
| `"Kratki"` | `"Kratki"` |
| `"Jako dugačak naziv artikla"` | `"Jako dugač"` |

---

### `prefix`

Dodaje fiksni string ispred vrijednosti.

**Parametri:**
- `value` (string) — string koji se dodaje ispred

**Python potpis:** `prefix(value: Any, pfx: str) -> str`

**Primjer:**
```yaml
field_mapping:
  partno:
    source: "partno_iz_feeda"
    transforms:
      - type: prefix
        value: "HR-"
```

| Input | Output |
|---|---|
| `"41267"` | `"HR-41267"` |
| `None` | `"HR-"` |

---

### `suffix`

Dodaje fiksni string iza vrijednosti.

**Parametri:**
- `value` (string) — string koji se dodaje iza

**Python potpis:** `suffix(value: Any, sfx: str) -> str`

**Primjer:**
```yaml
field_mapping:
  partno:
    source: "partno_iz_feeda"
    transforms:
      - type: suffix
        value: "-RS"
```

| Input | Output |
|---|---|
| `"41267"` | `"41267-RS"` |
| `None` | `"-RS"` |

---

### `cdata_strip`

Uklanja malformirani CDATA wrapper (`![CDATA[...]]`) iz stringa.

**Parametri:** nema

**Python potpis:** `cdata_strip(value: Any) -> Any`

**Napomena:** Standardni CDATA (`<![CDATA[...]]>`) lxml parsira automatski.
Ova funkcija je za nestandarni format koji example_supplier koristi u URL-ovima slika gdje
lxml vrati tekst s wraperom kao plain string.

**Primjer:**
```yaml
field_mapping:
  slike:
    source: "slike_iz_feeda"
    transforms:
      - type: cdata_strip
```

| Input | Output |
|---|---|
| `"![CDATA[https://example.com/img.jpg]]"` | `"https://example.com/img.jpg"` |
| `"https://example.com/img.jpg"` | `"https://example.com/img.jpg"` |

---

## Cjenovne funkcije

### `price_margin`

Dodaje maržu: `value × (1 + margin_pct / 100)`

**Parametri:**
- `margin_pct` (float, default: 0.0) — postotak marže (npr. 15 za +15%)

**Python potpis:** `price_margin(value: Any, margin_pct: float = 0.0) -> Any`

**Primjer:**
```yaml
field_mapping:
  preporucena_cijena:
    source: "cijena_iz_feeda"
    transforms:
      - type: price_margin
        margin_pct: 15
```

| Input | margin_pct | Output |
|---|---|---|
| `17.84` | `15` | `20.516` |
| `100.00` | `10` | `110.00` |

---

### `add_vat`

Dodaje PDV: `value × (1 + vat_pct / 100)`

**Parametri:**
- `vat_pct` (float, default: 25.0) — PDV postotak (hrvatska standardna stopa = 25%)

**Python potpis:** `add_vat(value: Any, vat_pct: float = 25.0) -> Any`

**Napomena:** Uvijek se primjenjuje na kraju lanca transformacija za preporučenu cijenu.

**Primjer:**
```yaml
field_mapping:
  preporucena_cijena:
    source: "cijena_iz_feeda"
    transforms:
      - type: price_margin
        margin_pct: 10
      - type: add_vat
        vat_pct: 25
      - type: localize_decimal
        decimals: 2
```

| Input | vat_pct | Output |
|---|---|---|
| `19.624` | `25` | `24.53` |
| `100.00` | `20` | `120.00` |

---

### `apply_discount`

Primjenjuje popust: `value × (1 - discount_pct / 100)`

**Parametri:**
- `discount_pct` (float, default: 0.0) — postotak popusta (npr. 10 za -10%)

**Python potpis:** `apply_discount(value: Any, discount_pct: float = 0.0) -> Any`

**Primjer:**
```yaml
field_mapping:
  nabavna_cijena:
    source: "cijena_iz_feeda"
    transforms:
      - type: apply_discount
        discount_pct: 5
```

| Input | discount_pct | Output |
|---|---|---|
| `17.84` | `5` | `16.948` |
| `100.00` | `30` | `70.00` |

---

### `fixed_adjustment`

Dodaje fiksni iznos: `value + amount` (negativan za oduzimanje)

**Parametri:**
- `amount` (float, default: 0.0) — iznos za dodati/oduzeti

**Python potpis:** `fixed_adjustment(value: Any, amount: float = 0.0) -> Any`

**Primjer:**
```yaml
field_mapping:
  nabavna_cijena:
    source: "cijena_iz_feeda"
    transforms:
      - type: fixed_adjustment
        amount: -2.00    # oduzmi 2 EUR od cijene
```

| Input | amount | Output |
|---|---|---|
| `17.84` | `-2.00` | `15.84` |
| `17.84` | `5.00` | `22.84` |

---

### `convert_currency`

Preračunava cijenu između valuta koristeći statičke tečajeve.

**Parametri:**
- `from_currency` (string, default: "EUR") — izvorna valuta
- `to_currency` (string, default: "EUR") — ciljna valuta

**Python potpis:** `convert_currency(value: Any, from_currency: str, to_currency: str) -> Any`

**Podržani parovi i statički tečajevi:**

| Par | Tečaj |
|---|---|
| USD → EUR | 0.92 |
| EUR → USD | 1.087 |
| USD → HRK | 6.93 |
| HRK → USD | 0.144 |
| EUR → HRK | 7.53 |
| HRK → EUR | 0.133 |

Za nepoznat par: warning + original vrijednost.

**Napomena:** Tečajevi su statični u kodu (`transforms/functions.py`). Za live tečajeve
potrebna je izmjena `convert_currency` funkcije.

**Primjer:**
```yaml
field_mapping:
  nabavna_cijena:
    source: "cijena_iz_feeda"
    transforms:
      - type: convert_currency
        from_currency: "USD"
        to_currency: "EUR"
      - type: price_margin
        margin_pct: 12
      - type: localize_decimal
        decimals: 2
```

| Input (USD) | Output (EUR) |
|---|---|
| `100.00` | `92.00` |

---

### `round_price`

Zaokružuje na N decimala.

**Parametri:**
- `decimals` (int, default: 2) — broj decimalnih mjesta

**Python potpis:** `round_price(value: Any, decimals: int = 2) -> Any`

**Primjer:**
```yaml
field_mapping:
  nabavna_cijena:
    source: "cijena_iz_feeda"
    transforms:
      - type: round_price
        decimals: 2
```

| Input | decimals | Output |
|---|---|---|
| `17.846` | `2` | `17.85` |
| `17.844` | `2` | `17.84` |
| `17.00` | `0` | `17` |

---

### `divide_by`

Dijeli s fiksnim brojem: `value / divisor`

**Parametri:**
- `divisor` (float, default: 1.0) — djelitelj

**Python potpis:** `divide_by(value: Any, divisor: float = 1.0) -> Any`

**Rubni slučaj:** `divisor = 0` → warning, vraća original.

**Primjer — example_supplier (skidanje PDV-a iz bruto cijene):**
```yaml
field_mapping:
  nabavna_cijena:
    source: "cijena_iz_feeda"
    transforms:
      - type: divide_by
        divisor: 1.20    # bruto / 1.20 = neto (PDV 20%)
```

---

### `divide_by_discount`

Dijeli s `(1 - discount_pct/100)` — inverz od `apply_discount`.

**Parametri:**
- `discount_pct` (float, default: 0.0) — postotak (npr. 30 za dijeljenje s 0.70)

**Python potpis:** `divide_by_discount(value: Any, discount_pct: float = 0.0) -> Any`

**Rubni slučaj:** Ako je `1 - discount_pct/100 = 0` → warning, vraća original.

**Primjer — example_supplier (reverse discount):**
```yaml
field_mapping:
  preporucena_cijena:
    source: "cijena_iz_feeda"
    transforms:
      - type: divide_by_discount
        discount_pct: 30    # value / 0.70
```

| Input | discount_pct | Output |
|---|---|---|
| `70.00` | `30` | `100.00` |

---

### `round_to_99`

Zaokružuje gore na cijeli broj pa oduzima 0.01.

**Parametri:** nema

**Python potpis:** `round_to_99(value: Any) -> Any`

**Formula:** `math.ceil(value) - 0.01`

**Primjer:**
```yaml
field_mapping:
  preporucena_cijena:
    source: "cijena_iz_feeda"
    transforms:
      - type: round_to_99
```

| Input | Output |
|---|---|
| `17.14` | `17.99` |
| `17.00` | `16.99` |
| `17.99` | `17.99` |
| `18.00` | `17.99` |

---

### `round_to_multiple`

Zaokružuje na višekratnik broja, opcijski s korekcijom.

**Parametri:**
- `multiple` (float, default: 100) — višekratnik (npr. 100 za stotice, 10 za desetice)
- `direction` (string, default: "up") — `"up"` (gore), `"down"` (dolje), `"nearest"` (najbliži)
- `adjust` (float, default: 0) — fiksni iznos koji se dodaje nakon zaokruživanja

**Python potpis:** `round_to_multiple(value, multiple, direction, adjust) -> Any`

**Primjer — example_supplier (cijena na stoticu minus 1):**
```yaml
field_mapping:
  preporucena_cijena:
    source: "cijena_iz_feeda"
    transforms:
      - type: round_to_multiple
        multiple: 100
        direction: up
        adjust: -1     # 35299 → 35300 - 1 = 35299
```

| Input | multiple | direction | adjust | Output |
|---|---|---|---|---|
| `35250` | `100` | `up` | `-1` | `35299` |
| `35001` | `100` | `up` | `-1` | `35099` |
| `35000` | `100` | `down` | `0` | `35000` |

---

### `remove_vat`

Skida PDV iz bruto cijene: `value / (1 + vat_pct / 100)`

**Parametri:**
- `vat_pct` (float, default: 20.0) — postotak PDV-a koji se skida

**Python potpis:** `remove_vat(value: Any, vat_pct: float = 20.0) -> Any`

**Napomena:** Srbija koristi 20% PDV. Ova funkcija je inverz od `add_vat`.
Staro ime `pdvdown` ostaje kao **deprecated alias** — radi ali ispisuje warning u logu.
Koristiti `remove_vat` u svim novim i migriranim YAML fajlovima.

**Primjer — example_supplier (srbijanske cijene s PDV-om):**
```yaml
field_mapping:
  nabavna_cijena:
    source: "cijena_iz_feeda"
    transforms:
      - type: remove_vat
        vat_pct: 20    # 120.00 / 1.20 = 100.00
```

| Input (bruto) | vat_pct | Output (neto) |
|---|---|---|
| `120.00` | `20` | `100.00` |
| `125.00` | `25` | `100.00` |

---

## Količina / dostupnost

### `clamp`

Ograničuje numeričku vrijednost na raspon `[min, max]`.

**Parametri:**
- `min` (float, default: 0)
- `max` (float, default: 99999)

**Python potpis:** `clamp(value: Any, min: float = 0, max: float = 99999) -> Any`

**Primjer:**
```yaml
field_mapping:
  kolicina:
    source: "kolicina_iz_feeda"
    transforms:
      - type: clamp
        min: 0
        max: 9999
```

| Input | min | max | Output |
|---|---|---|---|
| `150` | `0` | `99999` | `150` |
| `-5` | `0` | `99999` | `0` |
| `200000` | `0` | `99999` | `99999` |

---

### `default_if_null`

Vraća default vrijednost kada je input `None` ili prazan string.

**Parametri:**
- `default` (any, default: "") — fallback vrijednost

**Python potpis:** `default_if_null(value: Any, default: Any = "") -> Any`

**Primjer:**
```yaml
field_mapping:
  dobavljivost:
    source: "dobavljivost_iz_feeda"
    transforms:
      - type: default_if_null
        default: 14    # ako tag postoji ali je prazan → 14 dana
```

| Input | default | Output |
|---|---|---|
| `None` | `14` | `14` |
| `""` | `14` | `14` |
| `"7"` | `14` | `"7"` |
| `0` | `14` | `0` (0 nije null) |

---

### `quantity_threshold`

Postavlja količinu na 0 ako je ona manja ili jednaka pragu.

**Parametri:**
- `threshold` (float, default: 0) — prag; 0 = disabled (funkcija ne radi ništa)

**Python potpis:** `quantity_threshold(value: Any, threshold: float = 0) -> Any`

**Primjer:**
```yaml
field_mapping:
  kolicina:
    source: "kolicina_iz_feeda"
    transforms:
      - type: quantity_threshold
        threshold: 3    # qty ≤ 3 → prikaži kao 0
```

| Input | threshold | Output |
|---|---|---|
| `5` | `3` | `5` |
| `3` | `3` | `0` |
| `1` | `3` | `0` |
| `0` | `3` | `0` |
| `5` | `0` | `5` (disabled) |

---

### `map_availability`

Mapira dobavljačev kod dostupnosti na interne oznake.

**Parametri:**
- `mapping_dict` (dict) — rječnik kodova dostupnosti

**Python potpis:** `map_availability(value: Any, mapping_dict: dict) -> Any`

**Primjer:**
```yaml
field_mapping:
  dobavljivost:
    source: "dostupnost_iz_feeda"
    transforms:
      - type: map_availability
        mapping_dict:
          "Y": "in_stock"
          "N": "out_of_stock"
          "P": "pre_order"
```

---

## Mapiranje vrijednosti

### `map_value`

Mapira vrijednost kroz lookup rječnik.

**Parametri:**
- `mapping` (dict) — rječnik ulaz→izlaz; ključevi se uspoređuju kao stringovi
- `on_missing` (any, opcionalno) — što vratiti ako ključ nije u rječniku; ako nije navedeno, vraća original

**Python potpis:** `map_value(value: Any, mapping: dict, on_missing: Any = sentinel) -> Any`

**Primjer — example_supplier (boolean zaliha):**
```yaml
field_mapping:
  kolicina:
    source: "zaliha_iz_feeda"
    transforms:
      - type: map_value
        mapping:
          "DA": 100
          "NE": 0
        on_missing: 0    # nepoznati kodovi → 0
```

**Primjer — example_supplier (Python boolean):**
```yaml
field_mapping:
  kolicina:
    source: "zaliha_iz_feeda"
    transforms:
      - type: map_value
        mapping:
          "True": 100
          "False": 0
        on_missing: 0
```

| Input | Mapping | on_missing | Output |
|---|---|---|---|
| `"DA"` | `{"DA": 100, "NE": 0}` | `0` | `100` |
| `"NE"` | `{"DA": 100, "NE": 0}` | `0` | `0` |
| `"NEPOZNATO"` | `{"DA": 100, "NE": 0}` | `0` | `0` |
| `"NEPOZNATO"` | `{"DA": 100, "NE": 0}` | (nije dato) | `"NEPOZNATO"` |

---

## Formatiranje i čišćenje

### `decimal_cleanup`

Zamjenjuje decimalni zarez s točkom: `"17,84"` → `"17.84"`

**Parametri:** nema

**Python potpis:** `decimal_cleanup(value: Any) -> Any`

**Napomena:** Koristiti PRIJE numeričkih transformacija kada feed šalje europski decimalni
format. **Ne koristiti** za specifikaciju — tamo zarez ostaje.

**Primjer:**
```yaml
field_mapping:
  nabavna_cijena:
    source: "cijena_iz_feeda"
    transforms:
      - type: decimal_cleanup    # "17,84" → "17.84"
      - type: price_margin
        margin_pct: 10
      - type: localize_decimal
        decimals: 2
```

| Input | Output |
|---|---|
| `"17,84"` | `"17.84"` |
| `"17.84"` | `"17.84"` |
| `17.84` (float) | `17.84` (nije string, vraća original) |

---

### `localize_decimal`

Pretvara broj u string s europskim decimalnim zarezom.

**Parametri:**
- `decimals` (int, default: 2) — broj decimalnih mjesta

**Python potpis:** `localize_decimal(value: Any, decimals: int = 2) -> str`

**Napomena:** Koristiti na **kraju** transform chain-a za svako polje s cijenom.
Ovo je obavezan posljednji korak za `nabavna_cijena` i `preporucena_cijena`.

**Primjer:**
```yaml
field_mapping:
  nabavna_cijena:
    source: "cijena_iz_feeda"
    transforms:
      - type: price_margin
        margin_pct: 15
      - type: localize_decimal    # uvijek posljednji
        decimals: 2
```

| Input | decimals | Output |
|---|---|---|
| `17.84` | `2` | `"17,84"` |
| `17.8` | `2` | `"17,80"` |
| `17.0` | `0` | `"17"` |
| `"17.84"` | `2` | `"17,84"` |
| `"17,84"` | `2` | `"17,84"` (već comma-format, vraća as-is) |

---

### `specs_formatter`

Spaja listu specifikacijskih stringova u jedan string.

**Parametri:**
- `separator` (string, default: " | ") — razdjelnik između elemenata

**Python potpis:** `specs_formatter(value: Any, separator: str = " | ") -> Any`

**Primjer:**
```yaml
field_mapping:
  specifikacija:
    source: "spec_iz_feeda"
    transforms:
      - type: specs_formatter
        separator: "§"
```

| Input | separator | Output |
|---|---|---|
| `["Brand:LEGO", "Težina:3,20"]` | `"§"` | `"Brand:LEGO§Težina:3,20"` |
| `"Brand:LEGO"` | `"§"` | `"Brand:LEGO"` (string, vraća as-is) |

---

### `regex_extract`

Izvlači capture grupu iz stringa pomoću regularnog izraza.

**Parametri:**
- `pattern` (string) — regex pattern s capture grupom
- `group` (int, default: 1) — broj capture grupe (0 = cijeli match)
- `match_not_found` (any, default: "") — vraća se ako nema matcha

**Python potpis:** `regex_extract(value: Any, pattern: str, group: int = 1, match_not_found: Any = "") -> Any`

**Primjer — example_supplier (dimenzije guma iz naziva):**
```yaml
field_mapping:
  oznaka1:
    source: "naziv_iz_feeda"
    transforms:
      - type: regex_extract
        pattern: "^(\\d{3}/\\d{2}R\\d{2})"    # "215/50R17 94V" → "215/50R17"
        group: 1
        match_not_found: ""
```

| Input | Pattern | Output |
|---|---|---|
| `"215/50R17 94V BRAND"` | `"^(\\d{3}/\\d{2}R\\d{2})"` | `"215/50R17"` |
| `"Zimska guma"` | `"^(\\d{3}/\\d{2}R\\d{2})"` | `""` |

---

## Dinamički parametri

### `dynamic_param`

Čita parametar iz Params sheeta u `postavke.xlsx` i primjenjuje drugu transform funkciju.

**Parametri:**
- `param` (string) — naziv retka u Params sheetu (stupac `Parametar`)
- `transform` (string) — ime transform funkcije koja se primjenjuje s tim parametrom
- `param_key` (string) — ime kwarg-a koji ta funkcija prima (npr. `discount_pct`)
- `default` (any) — fallback vrijednost ako Params sheet ne postoji ili nema retka

**Python potpis:** Implementirano u `TransformRunner._step_to_expr()`, nije direktna Python funkcija.

**Params sheet format** (drugi sheet u `postavke.xlsx`):

```
| Parametar         | Kategorija | Brand | Vrijednost |
| rabat_nabavna     |            |       | 5          |  ← default za sve
| rabat_nabavna     | Igračke    |       | 8          |  ← override za kategoriju
| rabat_nabavna     |            | LEGO  | 10         |  ← override za brand
```

**Prioritet:** brand+kategorija > brand > kategorija > default

**Primjer:**
```yaml
params_lookup:
  kategorija_field: kategorija1
  brand_extract:
    field: specifikacija
    label: "Brand"
    delimiter: "§"

field_mapping:
  nabavna_cijena:
    source: "cijena_iz_feeda"
    transforms:
      - type: dynamic_param
        param: rabat_nabavna       # čita iz Params sheeta
        transform: apply_discount  # primjenjuje apply_discount
        param_key: discount_pct    # pod ovim kwarg-om
        default: 0                 # 0% ako Params sheet ne postoji
      - type: localize_decimal
        decimals: 2
```

**Napomena:** `params_lookup` sekcija mora biti definirana u YAML-u da bi
`dynamic_param` mogao pronaći brand/kategoriju za matching.

---

## Field mapping tipovi

Ovi tipovi se definiraju u `field_mapping` sekciji, ne u `transforms`.

### Direktan string

```yaml
field_mapping:
  naziv: "ProductName"
```

### Dot-notation (ugniježđeni objekt)

```yaml
field_mapping:
  nabavna_cijena: "Price.Net"    # {"Price": {"Net": 17.84}}
```

### Array wildcard

```yaml
field_mapping:
  slike: "Images[*].URL"    # [{"URL": "..."}, {"URL": "..."}]
```

### `type: static` (fiksna vrijednost)

```yaml
field_mapping:
  porez:
    type: static
    value: 25
```

### `type: split` (razdvoji string)

```yaml
field_mapping:
  kategorija1:
    type: split
    source: "category_path"    # "Igračke > Lego > Kocke"
    delimiter: " > "
    index: 0                   # → "Igračke"
```

### `type: spec_builder` (specifikacija iz više izvora)

```yaml
field_mapping:
  specifikacija:
    type: spec_builder
    delimiter: "§"
    items:
      - label: "Brand"
        source: "brand"
      - label: "Neto težina"
        source: "teza_neto"
        transforms:
          - type: suffix
            value: " kg"
```

Output: `"Brand:BUBABA BY FREEON§Neto težina:3,20 kg"`
Prazne vrijednosti se automatski preskaču.

### `type: template` (kombiniraj polja)

```yaml
field_mapping:
  oznaka2:
    type: template
    template: "Dob: {dobOd}-{dobDo} mj"
    required_sources: ["dobOd", "dobDo"]    # ako je jedno prazno → cijeli template = ""
```

### `type: split_list` (normalizira string/listu u listu)

```yaml
field_mapping:
  slike:
    type: split_list
    source: "Imgs.img"        # radi i za string i za listu
    # delimiter: ";;;"        # opcionalno za string-odvojeni format
```

### `type: multi_source_list` (spaja više polja u listu)

```yaml
field_mapping:
  slike:
    type: multi_source_list
    sources:
      - "slikaVelika"
      - "dodatnaSlikaVelika"
      - "thumbnail"
```

### `type: aggregate` (agregiraj ponovljene XML tagove)

Koristi se kada dobavljač raspoređuje iste podatke kroz više istoimenih tagova unutar
roditeljskog elementa (npr. zaliha po skladištima). Parser vraća listu vrijednosti;
`aggregate` ih svodi na skalars.

**Parametri:**
- `source` (string) — path do vrijednosti (dot-notation ili array wildcard)
- `operation` (string, default: `sum`) — operacija agregacije
- `default` (any, default: `0`) — vrijednost ako nema podataka
- `separator` (string, default: `", "`) — separator za `join` operaciju

**Podržane operacije:**

| Operacija | Opis | Tip rezultata |
|---|---|---|
| `sum` | Zbroj svih numeričkih vrijednosti | `float` |
| `max` | Maksimalna numerička vrijednost | `float` |
| `min` | Minimalna numerička vrijednost | `float` |
| `count` | Broj nepraznih elemenata | `int` |
| `first` | Prva neprazna vrijednost (string) | `str` |
| `join` | Spoji sve vrijednosti s `separator` | `str` |

**Napomena:** Radi i kada postoji samo jedan element u XML-u — parser tada vraća dict
umjesto liste; `aggregate` ga automatski omata u listu.

**Primjer XML struktura:**
```xml
<Magacini>
  <Magacin>
    <Naziv>Skladište 1</Naziv>
    <Kolicina>2</Kolicina>
  </Magacin>
  <Magacin>
    <Naziv>Skladište 2</Naziv>
    <Kolicina>5</Kolicina>
  </Magacin>
</Magacini>
```

**Primjeri YAML konfiguracije:**
```yaml
field_mapping:
  # Zbroji zalihe iz svih skladišta
  kolicina:
    type: aggregate
    source: "Magacini.Magacin[*].Kolicina"
    operation: sum
    default: 0

  # Uzmi prvu (ili jedinu) kategoriju
  kategorija1:
    type: aggregate
    source: "Kategorije.Kategorija[*].Naziv"
    operation: first
    default: ""

  # Spoji sve nazive skladišta (debugging)
  skladista:
    type: aggregate
    source: "Magacini.Magacin[*].Naziv"
    operation: join
    separator: " | "
    default: ""
```

| Input (lista) | operation | Output |
|---|---|---|
| `["2", "5"]` | `sum` | `7.0` |
| `["2", "5"]` | `max` | `5.0` |
| `["2", "5"]` | `min` | `2.0` |
| `["2", "5"]` | `count` | `2` |
| `["2", "5"]` | `first` | `"2"` |
| `["Skl. 1", "Skl. 2"]` | `join` (sep: ` \| `) | `"Skl. 1 \| Skl. 2"` |
| dict (jedan element) | `sum` | isti rezultat kao lista s jednim elementom |
| `None` / `""` | (bilo koja) | `default` |

---

## Redoslijed transformacija — preporučeni obrazac

Za svako polje s cijenom (nabavna, preporučena):

```
1. decimal_cleanup    (ako feed šalje europski format s zarezom)
2. cjenovne funkcije  (price_margin, add_vat, apply_discount, divide_by...)
3. localize_decimal   (uvijek posljednji — vraća europski string)
```

Za polja s količinom:
```
1. map_value          (ako je DA/NE ili True/False)
2. clamp              (ograniči raspon)
3. quantity_threshold (prag na 0)
4. dynamic_param      (ako je kolicina_prag u Params sheetu)
```

Za naziv i string polja:
```
1. strip
2. capitalize / replace / truncate (po potrebi)
3. prefix / suffix (po potrebi)
```

---

## Dodavanje nove transform funkcije

1. Dodaj funkciju u `transforms/functions.py`:
   ```python
   def moja_funkcija(value: Any, parametar: float = 0.0, **kwargs: Any) -> Any:
       """Opis što radi."""
       try:
           return float(value) * parametar
       except (TypeError, ValueError):
           logger.warning("moja_funkcija_invalid_value", value=value)
           return value
   ```

2. Registriraj u `transforms/runner.py` — dodaj ime funkcije u `_step_to_expr()` blok
   i `_apply_transform()` dispatcher, isti pattern kao ostale funkcije.

3. Dodaj test u `tests/unit/test_transforms.py`:
   ```python
   def test_moja_funkcija_basic():
       assert moja_funkcija(10.0, parametar=2.0) == 20.0

   def test_moja_funkcija_invalid():
       assert moja_funkcija("abc", parametar=2.0) == "abc"
   ```

4. Dodaj u ovu dokumentaciju s potpisom, formulom i primjerima.
