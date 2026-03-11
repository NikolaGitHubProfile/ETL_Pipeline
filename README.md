# ekupi.hr ETL Pipeline

Python ETL pipeline koji preuzima XML/JSON feedove od dobavljača, transformira podatke,
i generira XLSX fajlove za upload na ekupi.hr platformu.

Namijenjen je internim korisnicima (komercijalistima i developerima) koji upravljaju
katalogom artikala od više dobavljača — bez ručnog kopiranja podataka iz dobavljačevih
cjenika u internu tablicu.

---

## Preduvjeti i instalacija

**Preduvjeti:** Python 3.11+, pip

```bash
# 1. Aktiviraj virtualni environment
cd ekupi_python
python -m venv venv
venv\Scripts\activate      # Windows
# source venv/bin/activate  # Linux/macOS

# 2. Instaliraj dependencies
pip install -r requirements.txt

# 3. Postavi env varijable (kopiraj .env.example u .env i popuni)
cp .env.example .env
# uredi .env s ispravnim credentials
```

Minimalni `.env` za interni FTP:
```
INTERNAL_FTP_HOST=192.168.1.10
INTERNAL_FTP_USER=etl_user
INTERNAL_FTP_PASS=tajnalozinka
```

Za email alertove (opcionalno):
```
SMTP_HOST=smtp.example.com
SMTP_USER=pipeline@ekupi.hr
SMTP_PASS=lozinka
```

---

## Brzo pokretanje

```bash
# Jedan dobavljač
python main.py --supplier supplier

# Dry-run (bez FTP writeback-a — za testiranje)
python main.py --supplier supplier --dry-run

# Skip fetch (koristi prethodno preuzeti feed — bez veze prema dobavljaču)
python main.py --supplier supplier --dry-run --skip-fetch

# Samo fetch faza (preuzmi feed, ne transformiraj)
python main.py --supplier supplier --fetch-only

# Svi dobavljači jedne zemlje
python main.py --country hr
python main.py --country rs

# Više zemalja
python main.py --countries hr rs

# Svi dobavljači paralelno
python main.py --all

# Dvije faze: fetch sve paralelno → transform sve (bolji throughput)
python main.py --all --two-phase

# Preskoči provjeru rasporeda (pokrni neovisno o pipeline.schedule u YAML-u)
python main.py --all --ignore-schedule
```

**Dry-run** mode: pipeline preuzima i transformira podatke, merge-a s lokalnom kopijom
`data/<country>/<supplier>_postavke.xlsx` (ako postoji), i sprema rezultat u
`data/raw/<country>/<supplier>/<supplier>_dry_run.xlsx`. Ništa se ne šalje na FTP.

---

## Struktura projekta

```
ekupi_python/
├── main.py                          # CLI entry point (argparse)
│
├── pipeline/
│   ├── runner.py                    # run_supplier() — orchestrator za cijeli ETL flow
│   ├── registry.py                  # discover_suppliers(), get_adapter(), load_config()
│   └── state.py                     # Thread-safe state → data/pipeline_state.json
│
├── adapters/
│   ├── base.py                      # BaseAdapter ABC
│   ├── supplier1.py                    # Supplier1Adapter (HR, XML/HTTP)
│   ├── supplier2.py                    # Supplier2Adapter (RS, XML/HTTP)
│   ├── supplier3.py                  # Supplier3dapter (RS, JSON/HTTP, JWT)
│   ├── supplier4.py                # Supplier4Adapter (RS, XML/FTP)
│   ├── supplier5.py                      # Supplier5Adapter (HR, XML/FTP)
│   ├── supplier6.py                     # Supplier6Adapter (RS, JSON/HTTP, paginacija)
│   └── supplier7.py                     # Supplier7Adapter (RS, XML/HTTP)
│
├── transforms/
│   ├── runner.py                    # TransformRunner — field mapping + Polars transforms
│   └── functions.py                 # Sve čiste transform funkcije
│
├── settings_table/
│   ├── loader.py                    # SettingsTableLoader — čita postavke.xlsx (Sheet 1)
│   ├── params_loader.py             # ParamsLoader — čita Params sheet
│   ├── merger.py                    # SettingsTableMerger — lock logika, LEFT JOIN
│   └── writer.py                    # SettingsTableWriter — load-modify-save, atomirani FTP
│
├── outputs/
│   └── xlsx_writer.py               # FinalXlsxWriter — output (samo zaključani artikli)
│
├── ftp/
│   └── client.py                    # FTPClient — download, upload_atomic, rename
│
├── validators/
│   └── rules.py                     # RowValidator — validacija, CSV error log, abort >10%
│
├── notifications/
│   ├── email.py                     # AlertEmailer — SMTP dev alerti, anti-spam
│   └── commercial.py                # CommercialNotifier — email komercijalisti
│
├── configs/
│   ├── settings.yaml                # Globalni config (logging, pipeline, alerts)
│   └── suppliers/
│       ├── hr/supplierHr.yaml
│       └── rs/supplierRs.yaml
│
├── tests/
│   ├── unit/                        # pytest testovi (bez mreže, bez FTP)
│   └── fixtures/                    # Mali testni feedovi (~10-20 artikala)
│
├── data/
│   ├── raw/                         # Privremeni fajlovi (.gitignore)
│   └── pipeline_state.json          # Auto-generiran; status po dobavljaču
│
├── logs/
│   ├── <supplier>/                  # supplier_errors_YYYYMMDD.csv
│   └── metrics/                     # timing_YYYY-MM.csv
│
├── docs/                            # Dokumentacija
├── .env                             # Credentials (ne commitati!)
├── .env.example                     # Template za .env
└── requirements.txt
```

---

## Pregled dobavljača

| Dobavljač | Zemlja | Format | Auth | Posebnosti |
|---|---|---|---|---|
| supplierHr1 | HR | XML/HTTP | Bez auth | Boolean zaliha DA/NE, dynamic_param, spec_builder |
| supplierHr2 | HR | XML/FTP | FTP credentials | Array wildcard `Images[*].URL`, dot-notation |
| supplierRs1 | RS | XML/HTTP | query_params | CDATA strip, multi_source_list slike |
| supplierRs2 | RS | JSON/HTTP | jwt_body | 5-razinre kategorije, `divide_by` za PDV |
| supplierRs3 | RS | XML/FTP | FTP credentials | `regex_extract` dimenzije guma, `pdvdown` |
| supplierRs4 | RS | JSON/HTTP | api_key header | Paginacija (100/str), `round_to_multiple` |
| supplierRs5 | RS | XML/HTTP | Bez auth | Azure Blob, `map_value` True/False, 30% discount |

Configs su u `configs/suppliers/<country>/<supplier>.yaml`.

---

## Kako pipeline funkcionira

Za svakog dobavljača pipeline izvršava 7 koraka:

**1. Učitaj postavke** — učitaj `postavke.xlsx` s FTP-a (ili lokalno u dry-run modu).
Isti fajl sadrži opcijski "Params" sheet s dinamičkim parametrima
(rabat, marža, prag količine) koje komercijalist može mijenjati bez pristupa kodu.

**2. Preuzmi feed** — adapter povuče raw podatke od dobavljača (XML, JSON, REST API).
Sprema kopiju u `data/raw/` za sljedeće `--skip-fetch` pokretanje.

**3. Transformiraj** — `TransformRunner` mapira dobavljačeva polja na interna polja
i primjenjuje YAML-om konfigurirane transformacije (cijene, string, mapiranja).

**4. Validiraj** — `RowValidator` odbaci redove s nevažećim podacima. Ako je > 10%
redova nevažeće, pipeline se prekida da ne korumpira tablicu postavki.

**5. Merge** — `SettingsTableMerger` spaja feed s tablicom postavki koristeći
`ŠifraOriginal` kao JOIN ključ. Lock logika određuje koje vrijednosti se smiju prepisati.
Vraća `(list[dict], MergeStats)` tuple.

**6. Upiši nazad** — ažurirana tablica postavki se sprema atomarno na FTP.
Finalni XLSX (samo zaključani artikli) se uploadira kao npr. `supplier.xlsx`.

**7. State i alerti** — ažurira `data/pipeline_state.json`, šalje SMTP alertove
developeru (na greške) i komercijalisti (novi artikli, promjene cijena).

### Lock logika

Komercijalist kontrolira koji artikli idu u output i koje vrijednosti su zaštićene:

| `ZakljucajArtikl` | `ZakljucajPolje` | Što se dogodi |
|---|---|---|
| prazno | bilo što | Sva polja prepisana iz feeda |
| `x` | prazno | Statična polja zaštićena; nabavna cijena, količina, dobavljivost se ažuriraju |
| `x` | `x` | Čak ni dinamičko polje ne biva ažurirano |

Novi artikl → dodan s praznim lock stupcima, ne pojavljuje se u outputu dok
komercijalist ne postavi `ZakljucajArtikl = x`.

---

## Dostupne transformacije

| Funkcija | Što radi | Primjer parametara |
|---|---|---|
| `strip` | Ukloni whitespace s rubova | — |
| `capitalize` | Prvo slovo veliko, ostalo malo | — |
| `lowercase` / `uppercase` | Promijeni case | — |
| `replace` | Zamijeni substring | `find: "™", replace: ""` |
| `truncate` | Odreži na max_len znakova | `max_len: 500` |
| `prefix` / `suffix` | Dodaj string ispred/iza | `value: "supplier: "` |
| `cdata_strip` | Ukloni CDATA wrapper | — |
| `price_margin` | Dodaj maržu: `× (1 + pct/100)` | `margin_pct: 10` |
| `add_vat` | Dodaj PDV: `× (1 + pct/100)` | `vat_pct: 25` |
| `apply_discount` | Primjeni rabat: `× (1 - pct/100)` | `discount_pct: 5` |
| `fixed_adjustment` | Dodaj fiksni iznos | `amount: -2.00` |
| `convert_currency` | Preračun valute (statičke stope) | `from_currency: USD, to_currency: EUR` |
| `round_price` | Zaokruži na N decimala | `decimals: 2` |
| `divide_by` | Dijeli s fiksnim brojem | `divisor: 1.20` |
| `divide_by_discount` | Inverz rabata: `÷ (1 - pct/100)` | `discount_pct: 30` |
| `round_to_99` | `ceil(x) - 0.01` | — |
| `round_to_multiple` | Zaokruži na višekratnik | `multiple: 100, adjust: -1` |
| `pdvdown` | Skini PDV iz bruto: `÷ (1 + pct/100)` | `vat_pct: 20` |
| `clamp` | Ograniči na raspon | `min: 0, max: 99999` |
| `default_if_null` | Zamijeni null s defaultom | `default: 14` |
| `quantity_threshold` | Postavi na 0 ako qty ≤ prag | `threshold: 3` |
| `map_availability` | Mapiranje kodova dostupnosti | `mapping_dict: {Y: in_stock}` |
| `map_value` | Dict lookup | `mapping: {DA: 100, NE: 0}` |
| `decimal_cleanup` | Zamijeni `,` s `.` | — |
| `localize_decimal` | Float → europski string | `decimals: 2` |
| `specs_formatter` | Spoji listu u string | `separator: "§"` |
| `regex_extract` | Izvuče capture grupu regexa | `pattern: "(\\d+)", group: 1` |
| `dynamic_param` | Vrijednost iz Params sheeta | `param: rabat_nabavna` |

Detaljna dokumentacija: **`docs/transformations.md`**

---

## Params sheet — dinamički parametri

Komercijalist može mijenjati rabat, maržu i prag količine direktno u `postavke.xlsx`
(drugi sheet, naziv `"Params"`) — bez pristupa YAML konfiguraciji ili kodu.

```
| Parametar         | Kategorija | Brand | Vrijednost |
|-------------------|------------|-------|------------|
| rabat_nabavna     |            |       | 5          |  ← 5% rabat za sve
| rabat_nabavna     | Igračke    |       | 8          |  ← 8% za kategoriju Igračke
| marza_preporucena |            |       | 12         |  ← 12% marža
| kolicina_prag     |            |       | 3          |  ← qty ≤ 3 → prikaži kao 0
```

Prioritet: **brand+kategorija > brand > kategorija > default za sve**.
Ako sheet ne postoji, koristi se `default` vrijednost iz YAML-a.

---

## Email obavijesti

Pipeline može slati dvije vrste emailova:

**Developer alerti** (`notifications/email.py`) — šalju se na grešku (FetchTimeout,
PipelineAborted, drastičan pad broja redova). Anti-spam: isti tip greške se ne šalje
češće od `suppress_repeat_hours` (zadano: 6 h). Konfigurira se u `configs/settings.yaml`.

**Korisnički alerti** (`notifications/commercial.py`) — šalju se komercijalisti
za poslovne događaje: novi artikli, nestali zaključani artikli, promjene cijena,
nestanak zalihe. Konfigurira se u YAML-u dobavljača (`notifications:` sekcija).

---

## Prioritet i raspored dobavljača

Svaki dobavljač može imati `pipeline:` sekciju u svom YAML-u:

```yaml
pipeline:
  priority: 80      # Viši broj = ranije u redu (zadano: 50)
  schedule: every_6h  # always | every_Nh | daily | weekly
```

`--ignore-schedule` zanemari raspored i pokreni sve odmah.

---

## Pokretanje testova

```bash
python -m pytest tests/unit/ -v

# Pojedinačni test moduli
python -m pytest tests/unit/test_transforms.py -v
python -m pytest tests/unit/test_merger.py -v

# Filter po imenu testa
python -m pytest tests/unit/ -v -k "test_price_margin"
```

Testovi ne koriste live FTP niti HTTP veze — rade s in-memory podacima i fixture fajlovima.

---

## Poznata ograničenja

- **Valute:** Stope konverzije su statične u kodu (`transforms/functions.py`).
- **Slike:** Maksimalno 10 slika po artiklu. Višak se odbacuje.
- **Params sheet brand matching:** Radi samo ako je brand mapiran direktno ili se može
  izvući iz specifikacija polja. Bez toga, kategorija i default rade normalno.
- **Pre-existing test failures:** 9 padova (vidi CLAUDE.md za detalje).

---

## Dokumentacija

| Fajl | Publika | Sadržaj |
|---|---|---|
| `README.md` | Developer | Ovaj fajl — pregled, instalacija, pokretanje |
| `docs/commercial_guide.md` | Komercijalisti | Korisnički vodič — kako koristiti tablice postavki |
| `docs/adding_a_supplier.md` | Developer | Developer vodič — kako integrirati novog dobavljača |
| `docs/architecture.md` | Developer | Data flow, module boundaries, dizajn odluke |
| `docs/transformations.md` | Developer | Kompletna referenca svih transform funkcija |
| `docs/configuration_reference.md` | Developer | Kompletna YAML referenca s primjerima |
| `docs/troubleshooting.md` | Svi | Rješavanje čestih problema |

---

## Dodavanje novog dobavljača

Vidi detaljan vodič: **`docs/adding_a_supplier.md`**

Kratki koraci:
1. Analiziraj feed (XML/JSON tagovi, format, decimale, auth)
2. Kreiraj `configs/suppliers/<country>/<naziv>.yaml`
3. Kreiraj `adapters/<naziv>.py`
4. Postavi env varijable u `.env`
5. Testiraj s `--dry-run`
6. Provjeri output u `data/raw/<country>/<naziv>/<naziv>_dry_run.xlsx`
