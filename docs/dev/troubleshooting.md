# Rješavanje čestih problema

Svi poznati problemi prikupljeni na jednom mjestu.

Za svaki problem: simptom → uzrok → što napraviti.

---

## Sadržaj

1. [Cijene su 0 ili null](#1-cijene-su-0-ili-null)
2. [Decimale su s točkom umjesto zarezom](#2-decimale-su-s-točkom-umjesto-zarezom)
3. [Zaliha je string umjesto broja](#3-zaliha-je-string-umjesto-broja)
4. [Slike su prazne](#4-slike-su-prazne)
5. [Specifikacija nema sve segmente](#5-specifikacija-nema-sve-segmente)
6. [Duplikati u tablici postavki](#6-duplikati-u-tablici-postavki)
7. [dynamic_param uvijek koristi YAML default](#7-dynamic_param-uvijek-koristi-yaml-default)
8. [Pipeline se prekida s PipelineAborted](#8-pipeline-se-prekida-s-pipelineaborted)
9. [Opis je prazan ili kratak](#9-opis-je-prazan-ili-kratak)
10. [Kategorija je prazna](#10-kategorija-je-prazna)
11. [EAN polje neispravan format](#11-ean-polje-neispravan-format)
12. [Adapter ne može se pronaći](#12-adapter-ne-može-se-pronaći)
13. [FTP greška](#13-ftp-greška)
14. [Env varijabla nije postavljena](#14-env-varijabla-nije-postavljena)
15. [Oznaka polja se prepisuje iz feeda](#15-oznaka-polja-se-prepisuje-iz-feeda)
16. [TypeError pri raspakiravanju merge rezultata](#16-typeerror-pri-raspakiravanju-merge-rezultata)
17. [Email alerti ne stižu](#17-email-alerti-ne-stižu)
18. [--two-phase ili --fetch-only ne radi](#18---two-phase-ili---fetch-only-ne-radi)

---

## 1. Cijene su 0 ili null

**Simptom:** U outputu `Nabavna cijena` je `0` ili prazno.

### Uzrok A: Decimalni separator je zarez u feedu

Feed šalje `"17,84"` (europski format) ali Polars ne može castati string s
zarezom u `Float64` → null → filter `nabavna_cijena gt 0` izbacuje red.

**Dijagnoza:** Pogledaj raw XML: `<VPC>17,84</VPC>` (ima zarez).

**Rješenje:** Dodaj `decimal_cleanup` ISPRED numeričkih transformacija:
```yaml
transforms:
  nabavna_cijena:
    - type: decimal_cleanup      # "17,84" → "17.84"
    - type: price_margin
      margin_pct: 10
    - type: localize_decimal
      decimals: 2
```

### Uzrok B: Pogrešan path u field_mapping

Feed ima `<Price><Net>17.84</Net></Price>` ali config kaže `nabavna_cijena: "Price"`.

**Rješenje:** Korigiraj na dot-notation:
```yaml
field_mapping:
  nabavna_cijena: "Price.Net"
```

### Uzrok C: Filter izbacuje sve redove

Filtar `nabavna_cijena op: gt value: 0` radi ispravno — ali cijene su null zbog
uzroka A ili B, pa filtar izbacuje sve.

**Dijagnoza:** Pokreni s `--dry-run`, pogledaj log:
```
rows_after_filter=0  # problem je u filtru ili cijenama
```

Provjeri i `logs/<country>/<supplier>/` CSV za detalje koji field puca.

---

## 2. Decimale su s točkom umjesto zarezom

**Simptom:** U outputu piše `"17.84"` umjesto `"17,84"`.

**Uzrok:** Nedostaje `localize_decimal` na kraju transform chain-a.

**Rješenje:** `localize_decimal` mora biti **posljednji** korak za svako cjenovno polje:
```yaml
transforms:
  nabavna_cijena:
    - type: price_margin
      margin_pct: 10
    - type: localize_decimal    # ← ovo nedostaje
      decimals: 2
```

**Provjera:** U outputu XLSX, sve cijene moraju biti format `"17,84"`, nikad `17.84`.

---

## 3. Zaliha je string umjesto broja

**Simptom:** Stupac `Količina` sadrži `"True"`, `"False"`, `"DA"`, `"NE"` ili `100.0`.

### Uzrok A: `map_value` nije konfiguriran

**Rješenje:**
```yaml
transforms:
  kolicina:
    - type: map_value
      mapping:
        "DA": 100
        "NE": 0
      on_missing: 0
```

### Uzrok B: Pogrešni ključevi u mapping-u

Feed šalje `"True"` (s velikim T) ali mapping ima `"true"` (malo t).
`map_value` uspoređuje ključeve kao stringove — case-sensitive!

**Rješenje:**
```yaml
mapping:
  "True": 100
  "False": 0
  "true": 100    # dodaj i lowercase varijantu
  "false": 0
  "1": 100
  "0": 0
```

### Uzrok C: Vrijednost je `100.0` umjesto `100`

Polars casta integer u Float64 pri JOIN-u. Validator zahtijeva integer ≥ 0.

**Rješenje:** Dodaj `clamp` ili `round_price` s `decimals: 0` pa `localize_decimal`
s `decimals: 0`:
```yaml
transforms:
  kolicina:
    - type: map_value
      mapping: {"DA": 100, "NE": 0}
      on_missing: 0
    - type: clamp
      min: 0
      max: 99999
```

---

## 4. Slike su prazne

**Simptom:** `Slika1`..`Slika10` su prazni u outputu.

### Uzrok A: Pogrešan path za slike

XML: `<Imgs><img>url</img></Imgs>` ali config kaže `"Imgs.URL"` (pogrešan tag).

**Rješenje:** Provjeri točan nested path:
```yaml
field_mapping:
  slike:
    type: split_list
    source: "Imgs.img"    # parent.child sintaksa
```

Za example_supplier-stil atributa: `<Image URL="..."/>`:
```yaml
field_mapping:
  slike: "Images[*].URL"    # array wildcard za atribute
```

### Uzrok B: Feed šalje jednu sliku kao string

`split_list` normalizira string u jednočlanu listu — ali samo ako polje postoji.
Provjeri što parser vraća za `Imgs.img` tag kad ima jednu sliku vs. više.

### Uzrok C: CDATA wrapper na URL-ovima

example_supplier šalje URL-ove s malformiranim CDATA wrapperom:
`"![CDATA[https://example.com/img.jpg]]"`

**Rješenje:**
```yaml
transforms:
  slike:
    - type: cdata_strip
```

### Uzrok D: Lista slika u drugom tagu

Neki dobavljači imaju i `<Slike>url1;;;url2</Slike>` kao alternativu nested tagovima.

**Rješenje:**
```yaml
field_mapping:
  slike:
    type: split_list
    source: "Slike"
    delimiter: ";;;"
```

---

## 5. Specifikacija nema sve segmente

**Simptom:** Specifikacija ima samo `"Brand:LEGO"` ali nedostaju Težina i ostalo.

### Uzrok A: Tag je prazan u feedu

`<teza_neto></teza_neto>` → spec_builder preskače prazne — ovo je **ispravno ponašanje**.

**Provjeri:** Je li tag zaista prazan za te artikle u feedu?

### Uzrok B: Pogrešan naziv taga u `items.source`

Config: `source: "weight"` ali XML tag je `<teza_neto>`.

**Rješenje:** Korigiraj naziv:
```yaml
items:
  - label: "Neto težina"
    source: "teza_neto"    # točan naziv XML taga
```

### Uzrok C: Decimalna točka u spec stringu (nije bug)

`<teza_neto>3,20</teza_neto>` ostaje kao `"3,20"` u specifikaciji — ovo je ispravno.
Europski format u specifikaciji je ok; `decimal_cleanup` ne treba.

---

## 6. Duplikati u tablici postavki

**Simptom:** Nakon svakog runa se dodaju novi redovi za iste artikle.

**Uzrok:** `ŠifraOriginal` se čita iz Excela kao float (`969837.0`) ali feed daje
string (`"969837"`) → JOIN ne pronalazi match → svaki run dodaje novi red.

**Napomena:** Merger automatski normalizira (uklanja `.0`), ali problem može ostati
ako Excel formatira stupac kao Number s decimalama.

**Dijagnoza:** Otvori `postavke.xlsx`, pogledaj `ŠifraOriginal` stupac — piše li
`969837` ili `969837.0` ili `969837,0`?

**Rješenje:**
1. Otvori `postavke.xlsx`
2. Označi stupac `ŠifraOriginal`
3. Formatiraj kao "Text" (ne Number)
4. Izbrisi duplicirane redove
5. Spremi i re-uploadaj na FTP

---

## 7. dynamic_param uvijek koristi YAML default

**Simptom:** Params sheet postoji ali pipeline uvijek koristi `default` vrijednost
iz YAML-a.

### Uzrok A: Pogrešno ime sheeta

Sheet mora se zvati **točno** `Params` (s velikim P).

**Provjeri:** Otvori `postavke.xlsx` → tab na dnu sheet-a mora pisati `Params`.

### Uzrok B: Pogrešna zaglavlja stupaca

Moraju biti točno (case-sensitive):
```
| Parametar | Kategorija | Brand | Vrijednost |
```

### Uzrok C: `params_lookup` nije u YAML-u

Bez `params_lookup` sekcije, pipeline ne zna odakle izvući brand/kategoriju:
```yaml
params_lookup:
  kategorija_field: kategorija1    # obavezno
  brand_extract:
    field: specifikacija
    label: "Brand"
    delimiter: "§"
```

### Uzrok D: Case-sensitive kategorija matching

Kategorija u Params sheetu je `"Igračke"` ali u feedu dolazi `"igračke"`.
Matching je case-sensitive!

**Rješenje:** Provjeri točan naziv kategorije u feedu i korigiraj u Params sheetu.

---

## 8. Pipeline se prekida s PipelineAborted

**Simptom:**
```
PipelineAborted: [example_supplier] Validation aborted: 350/3000 rows invalid (11.7% > 10% threshold)
Details: logs/hr/example_supplier/example_supplier_errors_20240315_142305.csv
```

**Korak 1:** Otvori CSV log:
```
logs/<country>/<supplier>/<supplier>_errors_<timestamp>.csv
```

**Korak 2:** Pronađi koji `field` i `rule` se ponavljaju:

| field | rule | Uzrok |
|---|---|---|
| `sifra_original` | `not_null_or_empty` | Feed ima redove bez šifre |
| `nabavna_cijena` | `number_gt_0` | Cijene su null (decimal_cleanup problem) |
| `naziv` | `length_2_500` | Nazivi su prekratki ili predugi |
| `kolicina` | `integer_gte_0` | Kolicina nije cijeli broj |
| `ean` | `null_or_length_8_14` | EAN ima pogrešan broj znakova |

**Korak 3:** Ispravi field_mapping ili transform, ili dodaj filtar koji izbacuje
problematične redove PRIJE validacije:
```yaml
filters:
  - field: sifra_original
    op: ne
    value: ""
  - field: nabavna_cijena
    op: gt
    value: 0
```

**Napomena:** Ako feed legitimno mijenja strukturu (novi tag, premješteno polje),
potrebno je ažurirati YAML config.

---

## 9. Opis je prazan ili kratak

**Simptom:** Stupac `Opis` je prazan ili sadrži samo prvih 50-100 znakova.

### Uzrok A: Pogrešan tag

Feed ima `<kratki_opis>` i `<dugacki_opis>`, a config mapira krivi:
```yaml
field_mapping:
  opis: "Dolgi_opis"    # provjeri točan naziv taga u feedu
```

### Uzrok B: HTML entiteti

Opis sadrži `&amp;`, `&lt;`, `&gt;` — ovo je normalno ponašanje XML parsera.
Odluči hoćeš li ih ostaviti (ekupi.hr platforma ih prikazuje ispravno) ili stripati:
```yaml
transforms:
  opis:
    - type: replace
      find: "&amp;"
      replace: "&"
    - type: replace
      find: "&lt;"
      replace: "<"
```

### Uzrok C: CDATA tag s HTML-om

XML: `<Dolgi_opis><![CDATA[<p>Udobna auto sjedalica...</p>]]></Dolgi_opis>`
lxml čita CDATA sadržaj ispravno — HTML tagovi ostaju u stringu.

---

## 10. Kategorija je prazna

**Simptom:** `Kategorija1` je prazna u outputu.

### Uzrok A: Pogrešan tag

**Rješenje:** Provjeri u feedu koji tag sadrži kategoriju:
```yaml
field_mapping:
  kategorija1: "tipArtiklaNaziv"    # točan naziv taga
```

### Uzrok B: Kategorija je u hijerarhijskom stringu

Feed: `<category>Igračke\Lego\Kocke</category>`

**Rješenje:** Koristi `split` mapping:
```yaml
field_mapping:
  kategorija1:
    type: split
    source: "category"
    delimiter: "\\"    # backslash mora biti escaped u YAML-u
    index: 0
```

### Uzrok C: Kategorija u CSV-formatu unutar JSON-a

example_supplier šalje `"categories": "5,Igračke,3,Lego,1,Kocke"` — potrebna je custom logika.

---

## 11. EAN polje neispravan format

**Simptom:** Validator odbacuje redove s greškom `ean: null_or_length_8_14`.

**Uzrok A:** EAN je integer u feedu — Excel/Python ga pretvori u `float` pa dobijemo
`"3830075041267.0"` (15 znakova) umjesto `"3830075041267"` (13 znakova).

**Rješenje:** Korigiraj u transform:
```yaml
transforms:
  ean:
    - type: replace
      find: ".0"
      replace: ""
```

Ili provjeri da field_mapping čita EAN kao string, ne integer.

**Uzrok B:** EAN je kraći od 8 ili duži od 14 znakova — problem u feedu.

---

## 12. Adapter ne može se pronaći

**Simptom:**
```
ImportError: No module named 'adapters.novodobavljac'
AttributeError: module 'adapters.novodobavljac' has no attribute 'NovodobavljacAdapter'
```

**Uzrok A:** Fajl `adapters/novodobavljac.py` ne postoji.

**Uzrok B:** Klasa u fajlu ima pogrešno ime.

**Konvencija:** `adapters/<supplier>.py` mora sadržavati klasu `<Supplier>Adapter`:
- `example_supplier.py` → `example_supplierAdapter`
- `example_supplier.py` → `example_supplierAdapter` (sve-caps za kratice)
- `example_supplier.py` → `example_supplierAdapter`

---

## 13. FTP greška

**Simptom:**
```
ftplib.error_perm: 550 No such file or directory
ftplib.error_temp: 421 Too many connections
ConnectionRefusedError: [Errno 111] Connection refused
```

**FTP 550 — putanja ne postoji:**
Pipeline će automatski kreirati direktorij na prvom runu (`ftp.ensure_dir()`).
Ako greška perzistira, provjeri `ftp_paths` u YAML-u:
```yaml
ftp_paths:
  postavke: "/example_supplier/example_supplier_postavke.xlsx"    # mora biti apsolutna putanja
  output:   "/example_supplier/example_supplier.xlsx"
```

**FTP 421 — previše konekcija:**
Smanjiti `--all` paralelizam ili provjeri FTP server konfiguraciju.

**Connection refused:**
Provjeri FTP credentials u `.env`:
```bash
INTERNAL_FTP_HOST=192.168.x.x
INTERNAL_FTP_USER=etl_user
INTERNAL_FTP_PASS=lozinka
```

---

## 14. Env varijabla nije postavljena

**Simptom:**
```
Error: required environment variable 'example_supplier_FTP_HOST' is not set.
```

**Rješenje:**
1. Provjeri da `.env` fajl postoji u project root-u
2. Provjeri da varijabla postoji u `.env`
3. Provjeri da koristiš ispravno ime (`example_supplier_FTP_HOST`, ne `FTP_example_supplier_HOST`)

Naziv env varijabli je definiran u YAML-u dobavljača:
```yaml
source:
  host_env: example_supplier_FTP_HOST    # ovaj naziv mora biti u .env
  user_env: example_supplier_FTP_USER
  pass_env: example_supplier_FTP_PASS
```

---

## 15. Oznaka polja se prepisuje iz feeda

**Simptom:** Komercijalistove napomene u `Oznaka1`/`Oznaka2`/`Oznaka3` se gube
ili prepisuju pri svakom runu.

**Uzrok:** example_supplier YAML mapira `oznaka1` i `oznaka3` iz feeda. Ovo je intentional
za example_supplier — mapira `tipArtiklaNaziv` i `tipGrupeNaziv` kao oznake.

**Važno razlikovanje:**
- Merger **nikad** ne dira Oznaka stupce za **postojeće** artikle (zaštita komercijalistovih bilješki)
- Kada se kreira **novi** artikl, Oznaka polja se pišu iz feeda ako su mapirana u YAML-u

Ako ne želiš da se Oznaka polja pišu čak ni pri kreiranju novog artikla,
ukloni ih iz `field_mapping` sekcije YAML-a.

---

## 16. TypeError pri raspakiravanju merge rezultata

**Simptom:**
```
ValueError: too many values to unpack (expected 1)
TypeError: cannot unpack non-sequence list
```

**Uzrok:** `SettingsTableMerger.merge()` vraća `(list[dict], MergeStats)` tuple.
Kod koji očekuje samo `list[dict]` puca.

**Rješenje:**
```python
# KRIVO:
merged_rows = merger.merge(settings_rows, valid_rows)

# ISPRAVNO:
merged_rows, merge_stats = merger.merge(settings_rows, valid_rows)
```

Ovo se može dogoditi u custom skriptama koje direktno pozivaju merger.
`pipeline/runner.py` već koristi ispravni obrazac.

---

## 17. Email alerti ne stižu

**Simptom:** Greška se dogodi ali developer ne dobije email, ili komercijalist ne
dobiva obavijesti o novim artiklima.

### Provjera za developer alertove

1. **`alerts.enabled: false` u `configs/settings.yaml`** — postavi na `true`

2. **SMTP env varijable nisu postavljene** — provjeri `.env`:
   ```
   SMTP_HOST=smtp.example.com
   SMTP_USER=pipeline@example.com
   SMTP_PASS=lozinka
   ```

3. **Anti-spam suppression** — isti tip alertova ne šalje se češće od `suppress_repeat_hours` (default: 6 h).
   Provjeri `data/pipeline_state.json` → `last_alert` za tog dobavljača.
   Privremeno resetiraj: otvori JSON fajl i izbrisi `last_alert` sekciju za tog dobavljača.

4. **`developer_emails: []`** — lista mora imati barem jednu email adresu:
   ```yaml
   alerts:
     developer_emails:
       - developer@example.com
   ```

### Provjera za korisnički email (CommercialNotifier)

1. **`notifications:` sekcija nedostaje u YAML-u dobavljača** — dodaj:
   ```yaml
   notifications:
     recipients:
       - komercijalista@example.com
     events:
       new_products: true
   ```

2. **Nema događaja za prijaviti** — email se šalje samo kad postoji nešto u MergeStats.
   Ako nije bilo novih artikala, promjena cijena itd., email se ne šalje.

---

## 18. `--two-phase` ili `--fetch-only` ne radi

**Simptom:** Flag se ignorira ili se dogodi greška pri korištenju.

**`--fetch-only`** — samo preuzme feed, spremi u `data/raw/`, ništa dalje:
```bash
python main.py --supplier example_supplier --fetch-only
```
Output je u `data/raw/hr/example_supplier/example_supplier_latest.xml` (ili json).
Za inspect preuzetog feedu, ovo je najbrži način.

**`--two-phase`** — koristi se zajedno s `--all` ili `--country`:
```bash
python main.py --all --two-phase
python main.py --country hr --two-phase
```
Ne kombinirati s `--supplier` (nema smisla za jednog dobavljača).

**`--skip-fetch`** — preskače fetch, koristi postojeći `_latest` file:
```bash
# Preuzmi jednom:
python main.py --supplier example_supplier --fetch-only
# Iteriraj bez re-fetchinga:
python main.py --supplier example_supplier --dry-run --skip-fetch
```
Greška `FileNotFoundError` znači da `_latest` file ne postoji — pokreni fetch jednom.

---

## Opće dijagnostičke naredbe

```bash
# Dry-run — nema FTP writeback-a, rezultat u data/raw/
python main.py --supplier example_supplier --dry-run

# Skip fetch — radi s prethodno preuzetim feedom (brže iteriranje)
python main.py --supplier example_supplier --dry-run --skip-fetch

# Samo preuzmi feed (za inspekciju raw podataka)
python main.py --supplier example_supplier --fetch-only

# Provjeri log za greške
cat logs/hr/example_supplier/example_supplier_errors_*.csv

# Provjeri state file
python -m json.tool data/pipeline_state.json

# Provjeri output
ls data/raw/hr/example_supplier/
# example_supplier_dry_run.xlsx   ← mergeana tablica za inspekciju
# example_supplier_latest.xml     ← raw feed za inspekciju

# Provjeri timing metrike
cat logs/metrics/timing-$(date +%Y-%m).csv

# Pokreni testove
python -m pytest tests/unit/ -v
python -m pytest tests/unit/test_transforms.py -v -k "test_decimal"
```
