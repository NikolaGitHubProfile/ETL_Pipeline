# Arhitektura ETL pipeline-a

Ovaj dokument opisuje podatkovni tok, granice modula i API između komponenti.

---

## Podatkovni tok — end-to-end

```
python main.py --supplier supplier_name
        │
        ▼
┌─────────────────────────────────────────────────────┐
│  main.py — CLI entry point                          │
│  build_parser() → args                              │
│  discover_suppliers() → [(country, supplier, path)] │
│  run_supplier() ─────────────────────────────────── │
└───────────────────┬─────────────────────────────────┘
                    │
        ┌───────────▼────────────┐
        │  [1] LOAD SETTINGS     │
        │  SettingsTableLoader   │◄── FTP / local XLSX
        │  ParamsLoader          │◄── Params sheet
        └───────────┬────────────┘
                    │ settings_rows: list[dict]
                    │ params_rows: list[dict]
        ┌───────────▼────────────┐
        │  [2] FETCH             │
        │  get_adapter(supplier) │
        │  adapter.fetch()       │◄── HTTP / FTP / SFTP / local
        │  → raw_rows: list[dict]│    (dobavljačeva polja)
        └───────────┬────────────┘
                    │ raw_rows: list[dict]
        ┌───────────▼────────────┐
        │  [3] TRANSFORM         │
        │  TransformRunner.run() │
        │  3a. _map_fields()     │  YAML field_mapping → interna polja
        │  3b. _add_param_cols() │  Params sheet lookup → __param_* kolone
        │  3c. _apply_transforms │  Polars vektorizirane operacije
        │  3d. _apply_filters()  │  izbaci redove koji ne prolaze
        └───────────┬────────────┘
                    │ transformed: list[dict] (interna polja)
        ┌───────────▼────────────┐
        │  [4] VALIDATE          │
        │  RowValidator.validate()│
        │  → valid_rows          │──► logs/<country>/<supplier>/errors_*.csv
        │  abort if > 10% invalid│    (PipelineAborted exception)
        └───────────┬────────────┘
                    │ valid_rows: list[dict]
        ┌───────────▼────────────┐
        │  [5] MERGE             │
        │  SettingsTableMerger   │
        │  .merge(settings_rows, │
        │         valid_rows)    │
        │  Polars LEFT JOIN on   │
        │  ŠifraOriginal         │
        └───────────┬────────────┘
                    │ merged_rows: list[dict]
        ┌───────────▼────────────┐
        │  [6] WRITEBACK         │  [preskočeno s --dry-run]
        │  SettingsTableWriter   │──► FTP: <supplier>_postavke.xlsx
        │  FinalXlsxWriter       │──► FTP: <supplier>.xlsx
        └───────────┬────────────┘
                    │
        ┌───────────▼────────────┐
        │  [7] STATE + ALERTI    │
        │  pipeline/state.py     │──► data/pipeline_state.json
        │  notifications/email   │──► SMTP (developer alerti)
        │  notifications/comm.   │──► SMTP (komercijalist obavijesti)
        │  logs/metrics/         │──► timing_YYYY-MM.csv
        └────────────────────────┘
```

---

## Moduli i granice odgovornosti

### `main.py` — CLI shell

- CLI parsing (`argparse`) — delegira svu logiku na `pipeline/`
- `discover_suppliers()` — rglob po `configs/suppliers/**/*.yaml`
- Sortiranje po `pipeline.priority`, filtriranje po `pipeline.schedule`
- Paralelno pokretanje (`ThreadPoolExecutor`) za `--all`, `--country`, `--countries`
- `--two-phase`: fetch sve paralelno → transform sve (bolji throughput)
- `--ignore-schedule`: preskoči provjeru rasporeda
- Batch summary email na kraju `--all` runa

**Nema business logike** — samo poziva komponente iz `pipeline/`.

### `pipeline/runner.py` — Orchestrator

- `run_supplier()` — kompletna ETL logika za jednog dobavljača (koraci 1–7)
- `run_fetch_only()` — samo fetch faza (za `--fetch-only` i `--two-phase`)
- FTP semaphore: `threading.Semaphore(max_ftp_connections)` za ograničenje writeback veza
- Logiranje timing metrika u `logs/metrics/timing_YYYY-MM.csv`
- Ažurira state file i šalje alertove (korak 7)

### `pipeline/state.py` — State persistence

- `get_supplier_state(supplier)` → dict s `last_run`, `last_success`, `status`, itd.
- `update_supplier_state(supplier, **kwargs)` → thread-safe write na `data/pipeline_state.json`
- Čita `last_alert` za anti-spam logiku u `notifications/email.py`

### `pipeline/registry.py` — Config i adapter discovery

- `discover_suppliers()` — otkriva YAML configove, sortira po `pipeline.priority` DESC
- `get_adapter(config)` — dynamic import adaptera po konvenciji (`adapters/<name>.py`)
- `load_config(path)` — čita i validira YAML config

---

### `adapters/` — Thin wrapperi

```
adapters/
├── base.py       # BaseAdapter ABC
├── supplier_name.py     # supplier_nameAdapter
├── supplier_name.py       # supplier_nameAdapter
├── supplier_name.py     # supplier_nameAdapter
├── supplier_name.py   # supplier_nameAdapter
├── supplier_name.py # supplier_nameAdapter
├── supplier_name.py      # supplier_nameAdapter
└── supplier_name.py      # supplier_nameAdapter
```

Svaki adapter nasljeđuje `BaseAdapter` i implementira jednu metodu:

```python
class BaseAdapter(ABC):
    def __init__(self, config: dict[str, Any]) -> None: ...
    def fetch(self, skip_fetch: bool = False) -> list[dict[str, Any]]: ...
```

**Adapter ne smije** transformirati podatke. Vraća raw dict s dobavljačevim imenima polja.

U 90% slučajeva adapter je 5 linija:
```python
class supplier_nameAdapter(BaseAdapter):
    def fetch(self, skip_fetch: bool = False) -> list[dict[str, Any]]:
        from fetchers import get_fetcher
        return get_fetcher(self.config).fetch(skip_fetch=skip_fetch)
```

---

### `fetchers/` — Transport + format parseri

Odgovoran za:
- Preuzimanje podataka od dobavljača (HTTP, FTP, SFTP, lokalni fajl)
- Parsiranje formata (XML, JSON, CSV, XLSX)
- Caching u `data/raw/<country>/<supplier>/<supplier>_latest.<ext>`

```
fetchers/
├── __init__.py    # get_fetcher(config) → FtpFetcher | RestApiFetcher | ...
├── ftp_fetcher.py
├── sftp_fetcher.py
├── rest_api_fetcher.py
└── local_file_fetcher.py
```

`get_fetcher(config)` bira konkretan fetcher na osnovu `source.type` u YAML-u.

---

### `transforms/` — Field mapping + transformacije

```
transforms/
├── runner.py      # TransformRunner — orkestrira mapping i transformacije
└── functions.py   # Sve čiste transform funkcije
```

**`TransformRunner.run(raw_rows)`** prolazi kroz 4 koraka:

1. **`_map_fields()`** — Python loop, čita `field_mapping` iz YAML-a, podržava:
   - Direktan string (key lookup)
   - Dot-notation (`"Price.Net"`)
   - Array wildcard (`"Images[*].URL"`)
   - `type: static`, `split`, `spec_builder`, `template`, `split_list`, `multi_source_list`

2. **`_add_param_columns()`** — Polars operacija, dodaje `__param_*` kolone iz Params sheeta (prioritet: brand+kategorija > brand > kategorija > default)

3. **`_apply_transforms()`** — Polars vektorizirane operacije, svaka transform funkcija prima `pl.Expr` i vraća `pl.Expr`

4. **`_apply_filters()`** — Polars boolean masking, izbacuje redove koji ne prolaze filter

**`functions.py`** — čiste Python funkcije, svaka prima `(value: Any, **kwargs) -> Any`. Nikad ne raisu — logiraju warning i vraćaju original.

---

### `settings_table/` — Upravljanje tablicom postavki

```
settings_table/
├── loader.py       # SettingsTableLoader — čita postavke.xlsx (FTP ili lokalno)
├── params_loader.py # ParamsLoader — čita Params sheet
├── merger.py       # SettingsTableMerger — lock logika, Polars LEFT JOIN
└── writer.py       # SettingsTableWriter — atomarni writeback
```

#### Lock logika (merger.py)

```
Polars LEFT JOIN: settings_rows LEFT JOIN valid_rows ON ŠifraOriginal
```

Za svaki stupac u merged tablici:

```
if ZakljucajArtikl == "" (prazan):
    → prepiši SVE iz feeda

elif ZakljucajArtikl == "x" AND ZakljucajPolje == "" (prazan):
    if stupac je dinamičan (nabavna_cijena, preporucena_cijena, kolicina, dobavljivost):
        → prepiši iz feeda
    else:
        → zadrži vrijednost iz postavke.xlsx

elif ZakljucajArtikl == "x" AND ZakljucajPolje == "x":
    → zadrži vrijednost iz postavke.xlsx (čak ni dinamičan stupac)
```

Dinamički stupci (uvijek se ažuriraju osim ako nije ZakljucajPolje=x):
`nabavna_cijena`, `preporucena_cijena`, `kolicina`, `dobavljivost`

#### Novi artikl (nije u postavkama)

→ Dodan kao novi red, svi lock stupci prazni.
→ Ne pojavljuje se u finalnom outputu dok komercijalist ne zaključa.
→ `auto_lock_new_products: true` u YAML-u → automatski dobiva `ZakljucajArtikl = x`.

#### Artikl koji dobavljač više ne šalje

→ Ostaje u tablici zauvijek (nikad se ne briše automatski).

---

### `validators/rules.py` — Validacija

```python
class RowValidator:
    ABORT_THRESHOLD = 0.10  # 10% invalid → PipelineAborted

    def validate(rows) -> tuple[valid_rows, error_log_path | None]
```

Koristi Polars boolean masku za identifikaciju nevaljanih redova u jednom prolazu.
Python per-field validatori se pokreću samo za nevaljani podskup.

**Validirana polja:**

| Polje | Pravilo |
|---|---|
| `sifra_original` | Non-null, non-empty string |
| `naziv` | String duljine 2–500 |
| `nabavna_cijena` | Float > 0 (prihvaća "17,84" i "17.84") |
| `preporucena_cijena` | Float ≥ 0 |
| `kolicina` | Integer ≥ 0 (bez decimala) |
| `ean` | Null ILI string duljine 8–14 |

**Error log:** `logs/<country>/<supplier>/<supplier>_errors_YYYYMMDD_HHMMSS.csv`
**Log rotacija:** max 20 fajlova, stariji od 14 dana se brišu.

---

### `outputs/xlsx_writer.py` — Finalni output

**`FinalXlsxWriter.write_local(merged_rows, path)`**

Filtrira samo zaključane artikle (`ZakljucajArtikl == "x"`), izbacuje interne stupce
(lock stupci, `__param_*`), i piše XLSX koji ide na ekupi.hr platformu.

Output stupci počinju od `"Šifra"` i dalje (bez lock stupaca).

---

### `notifications/` — Email obavijesti

```
notifications/
├── email.py      # AlertEmailer — SMTP dev alerti, anti-spam via pipeline_state.json
└── commercial.py # CommercialNotifier — poslovni emailovi komercijalisti
```

**`AlertEmailer`** (`notifications/email.py`):
- Šalje SMTP alertove developeru na greške (FetchTimeout, PipelineAborted, drastičan pad broja redova)
- Anti-spam: isti tip greške se ne šalje češće od `suppress_repeat_hours` (default: 6 h)
- Koristi `pipeline_state.json` za praćenje `last_alert` po tipu greške
- Konfigurira se u `configs/settings.yaml` pod `alerts:` sekcijom

**`CommercialNotifier`** (`notifications/commercial.py`):
- Čita `MergeStats` iz mergera i šalje email komercijalisti za poslovne događaje:
  - Novi artikli (new_products)
  - Nestali zaključani artikli (removed_locked)
  - Promjene cijena iznad praga (price_changes)
  - Nestanak zalihe zaključanih artikala (availability_changes)
- Konfigurira se u YAML-u dobavljača pod `notifications:` sekcijom

#### MergeStats dataclass

```python
@dataclass
class MergeStats:
    new_products: list[dict]         # Novi artikli dodani u ovom runu
    removed_locked: list[dict]       # Zaključani artikli kojih nema u feedu
    price_changes: list[dict]        # {sifra, naziv, field, old, new, change_pct}
    availability_changes: list[dict] # Zaključani artikli čija količina pala na 0
```

`merger.merge()` vraća `(list[dict], MergeStats)` — uvijek raspakiraj kao tuple:
```python
merged_rows, merge_stats = merger.merge(settings_rows, valid_rows)
```

---

### `ftp/client.py` — FTP operacije

```python
class FTPClient:
    def download(remote_path, local_path) -> None
    def upload_atomic(local_path, remote_path) -> None  # upload .tmp → rename
    def ensure_dir(remote_path) -> None
```

Sve FTP operacije koriste context manager: `with FTPClient(host, user, pass_, port) as ftp`.
Atomarni upload: piše na `.tmp` putanju, zatim `RNFR/RNTO` rename — sprječava korumpirani fajl.

---

## Konfiguracija: `configs/suppliers/<country>/<supplier>.yaml`

Svaki dobavljač ima jedan YAML fajl koji definira sve:
- `source` — odakle dolaze podaci i format
- `ftp` + `ftp_paths` — lokacija na internom FTP-u
- `field_mapping` — mapiranje dobavljačevih polja na interna
- `params_lookup` — kako izvući kategoriju i brand za Params matching
- `transforms` — Polars transformacije po polju
- `filters` — uvjeti za odbacivanje redova

**Nije moguće** konfigurirati business logiku koja ne postoji u kodu — YAML je deklarativan.

---

## Dry-run mode

```
--dry-run flag:
  - Koristi lokalnu kopiju postavke.xlsx iz data/<country>/<supplier>_postavke.xlsx
    (ako ne postoji → startamo s praznom tablicom)
  - NIšta se ne šalje na FTP
  - Output: data/raw/<country>/<supplier>/<supplier>_dry_run.xlsx
```

---

## Paralelno pokretanje

### Standardni mod (`--all`, `--country`, `--countries`)

Svaki dobavljač se pokreće paralelno s kompletnim ETL flowom (fetch + transform + write):

```python
with ThreadPoolExecutor(max_workers=max_parallel_suppliers) as pool:
    futures = {pool.submit(run_supplier, ...): (country, supplier)}
```

Konfigurabilan: `configs/settings.yaml` → `pipeline.max_parallel_suppliers` (default: 3)

### Two-phase mod (`--two-phase`)

Razdvaja I/O-bound fetch od CPU-bound transform:

```
Faza 1 (fetch sve paralelno):
  ThreadPoolExecutor(max_workers=max_fetch_parallel) → run_fetch_only() za svaki
  Sprema raw podatke u data/raw/<country>/<supplier>/<supplier>_latest.<ext>

Faza 2 (transform + write paralelno):
  ThreadPoolExecutor(max_workers=max_parallel_suppliers) → run_supplier(skip_fetch=True)
```

Konfigurabilan: `pipeline.max_fetch_parallel` (default: 10), `pipeline.max_parallel_suppliers` (default: 3)

### FTP semaphore

Writeback operacije (upload na FTP) su ograničene semaphorom:
- `pipeline.max_ftp_connections` (default: 2) — max istovremenih FTP veza
- Svaki thread čeka na semaphore prije FTP uploada

Pipeline je I/O-bound (HTTP/FTP čekanje dominira), pa je ThreadPoolExecutor prikladan.
Svaki dobavljač piše u vlastite fajlove — nema shared state između threadova osim semaphora.

### Prioritet i raspored

Dobavljači se sortiraju po `pipeline.priority` DESC (viši = ranije) prije pokretanja.
`pipeline.schedule` definira koliko često se dobavljač pokreće (npr. `every_6h`, `daily`).
`--ignore-schedule` preskoči provjeru rasporeda i pokreni sve odmah.

---

## Stupci tablice postavki

```
Zaključaj stupci (ETL čita, komercijalist piše):
  ŠifraOriginal, ZakljucajArtikl, ZakljucajKolicinu,
  ZakljucajNabavnuCijenu, ZakljucajPreporucenuCijenu, ZakljucajDaneDobavljivosti

Interna šifra:
  Šifra  ← auto-puni se iz ŠifraOriginal ako nije posebno mapirana

Napomene komercijalista (ETL NIKAD ne ažurira postojeće):
  Oznaka1, Oznaka2, Oznaka3

Polja koja ETL ažurira (osim kad su zaključana):
  Naziv, Opis, Specifikacija, Količina, Vrijedi do
  Nabavna cijena, Preporučena cijena
  Kategorija1..5, Slika1..10
  Porez, Povratna naknada, Dobavljivost, Tip, Barkod, EAN, PartNo

Uvijek prazno (rezervirano):
  Varijant Šifra, Varijant Definicija
```

---

## Enviroment varijable

Sve credentials su isključivo kroz env varijable (`.env` fajl za lokalni razvoj).

| Varijabla | Opis |
|---|---|
| `INTERNAL_FTP_HOST` | Interni FTP server (gdje su postavke.xlsx i output) |
| `INTERNAL_FTP_USER` | Interni FTP korisnik |
| `INTERNAL_FTP_PASS` | Interni FTP lozinka |
| `<SUPPLIER>_FTP_HOST` | Dobavljačev FTP (ako source type = ftp) |
| `<SUPPLIER>_API_USER` | API username (za REST API dobavljače) |
| `<SUPPLIER>_API_PASS` | API lozinka / token |

Nikad ne commitati `.env` niti direktno unositi credentials u YAML konfiguracije.
