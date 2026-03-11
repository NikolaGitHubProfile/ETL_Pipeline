# Referenca konfiguracije — ETL Pipeline

Kompletna referenca svih konfigurabilnih polja po fajlu.

---

## Globalni config — `configs/settings.yaml`

```yaml
pipeline:
  max_parallel_suppliers: 3     # Max istovremenih dobavljača u transform fazi
                                # (ThreadPoolExecutor max_workers za --all)
                                # Zadano: 3

  max_fetch_parallel: 10        # Max istovremenih fetch operacija u --two-phase modu
                                # Zadano: 10

  max_ftp_connections: 2        # Max istovremenih FTP writeback veza (semaphore)
                                # Zadano: 2

logging:
  level: INFO                   # DEBUG | INFO | WARNING | ERROR
  format: json                  # json | text
  file: logs/pipeline.log       # Putanja do log fajla
  backup_count: 30              # Max broj rotiranih log fajlova

validation:
  max_invalid_pct: 10           # Postotak nevaljanih redova koji prekida pipeline
                                # Zadano: 10 (%)

alerts:
  enabled: false                # Uključi/isključi SMTP alertove developeru
  smtp_host_env: SMTP_HOST      # Env varijabla s SMTP hostname-om
  smtp_port: 587                # SMTP port (587 = STARTTLS, 465 = SSL)
  smtp_user_env: SMTP_USER      # Env varijabla s SMTP usernameom
  smtp_pass_env: SMTP_PASS      # Env varijabla s SMTP lozinkom
  from_addr: pipeline@example.com  # From adresa emailova
  developer_emails: []             # Lista email adresa za dev alertove
  suppress_repeat_hours: 6      # Anti-spam: isti tip alertova ne šalji češće od X sati
```

---

## Config po dobavljaču — `configs/suppliers/<country>/<supplier>.yaml`

### Obavezna polja

```yaml
supplier: supplier_name        # Interni identifikator — malo slovo, bez razmaka, bez dijakritika
                        # Mora biti identičan klasi adaptera i env varijablama
country: hr             # Dvoslovna šifra zemlje: hr | rs | ...
display_name: "supplier_name d.o.o."   # Puno ime za logove i emailove (slobodan format)
```

### Pipeline postavke

```yaml
pipeline:
  priority: 50          # Redoslijed pokretanja pri --all (viši = ranije)
                        # Zadano: 50 ako nije navedeno
                        # Preporučen raspon: 1–100

  schedule: always      # Rasporedni interval:
                        #   always     — pokreni svaki put (bez ograničenja)
                        #   every_1h   — jedanput na sat
                        #   every_2h   — svaka 2 sata
                        #   every_4h   — svaka 4 sata
                        #   every_6h   — svakih 6 sati  ← preporučeno za većinu
                        #   every_8h   — svakih 8 sati
                        #   every_12h  — dva puta dnevno
                        #   every_24h  — jedanput dnevno
                        #   daily      — jedanput dnevno (sinonim za every_24h)
                        #   weekly     — jedanput tjedno
                        # --ignore-schedule zanemari ovu postavku
```

### Ponašanje novih artikala

```yaml
auto_lock_new_products: false   # false (default): novi artikli čekaju odobrenje komercijaliste
                                # true: novi artikli automatski dobivaju ZakljucajArtikl = x
                                #       i odmah se pojavljuju u finalnom outputu
```

### Email obavijesti za komercijaliste

```yaml
notifications:
  recipients:
    - komercijalista@example.com   # Lista email adresa primatelja

  events:
    new_products: true          # Šalji email kad se pojave novi artikli
    removed_products: true      # Šalji email kad zaključani artikl nestane iz feeda
    price_change_pct: 5.0       # Šalji email kad cijena promijeni za >= X%
                                # 0 = ne šalji price change alertove
    availability_change: false  # Šalji email kad zaključani artikl ostane bez zalihe
    low_stock_threshold: 0      # Šalji email kad količina padne ispod X
                                # 0 = disabled
    digest: none                # Grupiranje emailova:
                                #   none    — šalji odmah (po događaju)
                                #   daily   — jedanput dnevno zbirni email
                                #   weekly  — jedanput tjedno zbirni email
                                #   monthly — jedanput mjesečno
```

### Izvor podataka

```yaml
source:
  type: rest_api        # Tip izvora: rest_api | ftp | sftp | local_file

  # ── Za rest_api (HTTP) ────────────────────────────────────────────────────
  url: "https://api.example.com/products"
  format: xml           # Format podataka: xml | json | csv | xlsx
  product_tag: "item"   # XML: tag koji označava jedan artikl (ne root tag!)
                        # JSON: nije potrebno (vidi json_root_key)
  json_root_key: "data" # JSON: ključ koji sadrži listu artikala
                        # Npr. {"data": [...]} → json_root_key: "data"
                        # Ako je root lista → izostaviti

  # ── Autentifikacija za REST API ───────────────────────────────────────────
  auth:
    type: query_params          # Vrsta auth: query_params | jwt_body | jwt | api_key | basic | bearer | none

    # query_params: dodaje parametre u URL querystring
    params_env:
      api_key: supplier_name_API_KEY   # env var name: URL param name

    # api_key: šalje u HTTP headeru
    header_name: "X-API-Key"    # naziv headera
    key_env: supplier_name_API_KEY       # env var s API ključem

    # jwt_body: šalje POST na login URL, dobiva JWT token
    login_url: "https://api.example.com/auth/token"
    username_env: SUPPLIER_USER
    password_env: SUPPLIER_PASS
    token_field: "access_token" # JSON ključ u response tijelu koji sadrži token

    # basic: HTTP Basic Auth
    username_env: SUPPLIER_USER
    password_env: SUPPLIER_PASS

  # ── Paginacija (za rest_api s paginiranim endpointima) ────────────────────
  pagination:
    type: page            # Tip paginacije: page | offset | cursor | none
    page_param: "page"    # Ime URL parametra za broj stranice
    size_param: "pageSize" # Ime URL parametra za veličinu stranice
    size: 100             # Broj artikala po stranici

  # ── Za FTP izvor ──────────────────────────────────────────────────────────
  # type: ftp
  host_env: SUPPLIER_FTP_HOST       # env var za FTP host dobavljača
  user_env: SUPPLIER_FTP_USER
  pass_env: SUPPLIER_FTP_PASS
  port: 21
  path: "/feeds/supplier_feed.xml"  # Putanja na FTP-u dobavljača
  format: xml

  # ── Za SFTP izvor ─────────────────────────────────────────────────────────
  # type: sftp
  # (iste opcije kao ftp, ali port default je 22)

  # ── Za lokalni fajl (testiranje) ──────────────────────────────────────────
  # type: local_file
  # path: "tests/fixtures/supplier_name_feed.xml"
  # format: xml
```

### Interni FTP

```yaml
ftp:
  host_env: INTERNAL_FTP_HOST   # UVIJEK env varijabla — nikad direktno u YAML!
  user_env: INTERNAL_FTP_USER
  pass_env: INTERNAL_FTP_PASS
  port: 21                      # FTP port (default: 21)

ftp_paths:
  postavke: "/supplier_name/supplier_name_postavke.xlsx"  # Putanja do tablice postavki na FTP-u
  output:   "/supplier_name/supplier_name.xlsx"           # Putanja za finalni output XLSX
```

### Sortiranje

```yaml
sort:
  - by: locked            # locked: zaključani artikli (ZakljucajArtikl = x) idu prvi
  - by: insertion_order   # insertion_order: redoslijed prvog pojavljivanja u feedu
  # - by: naziv           # naziv: abecedno po nazivu (po potrebi)
```

Sortiranja se primjenjuju u navedenom redoslijedu (prvi kriterij je dominantan).

### Field mapping

```yaml
field_mapping:
  # Interna polja:  naziv u tablici postavki (engleski, snake_case)
  # Vrijednosti:    izvor u feedu

  # ── Direktan tag ───────────────────────────────────────────────────────────
  sifra_original: "sifra"           # <sifra>969837</sifra>
  naziv:          "ProductName"     # <ProductName>LEGO Kocke</ProductName>
  ean:            "EAN"

  # ── Dot-notation (ugniježđen objekt) ──────────────────────────────────────
  nabavna_cijena: "Price.Net"       # {"Price": {"Net": 17.84}}

  # ── Array wildcard (lista elemenata) ──────────────────────────────────────
  slike: "Images[*].URL"            # [{"URL": "..."}, {"URL": "..."}]

  # ── source + transforms (inline) — s transformacijama ────────────────────
  naziv:
    source: "ProductName"     # ime taga/ključa u feedu
    transforms:               # transformacije se primjenjuju redom
      - type: strip
      - type: capitalize

  nabavna_cijena:
    source: "Price.Net"       # dot-notation radi i ovdje
    transforms:
      - type: decimal_cleanup
      - type: apply_discount
        discount_pct: 10
      - type: localize_decimal
        decimals: 2

  # Polja bez transformacija ostaju kao jednostavan string — to je ekvivalentno
  # source: "TAG" bez transforms: bloka.
  # Vidi sekciju "Transforms (inline sintaksa)" za sve dostupne funkcije.

  # ── type: static (fiksna vrijednost) ──────────────────────────────────────
  porez:
    type: static
    value: 25                       # Uvijek 25% PDV

  dobavljivost:
    type: static
    value: 1

  tip:
    type: static
    value: "A"

  # ── type: split (razdvoji string po delimiteru) ────────────────────────────
  kategorija1:
    type: split
    source: "category_path"         # "Igračke > Lego > Kocke"
    delimiter: " > "
    index: 0                        # 0 = prva razina: "Igračke"

  kategorija2:
    type: split
    source: "category_path"
    delimiter: " > "
    index: 1                        # 1 = druga razina: "Lego"

  # ── type: spec_builder (specifikacija iz više polja) ──────────────────────
  specifikacija:
    type: spec_builder
    delimiter: "§"                  # Separator između segmenata (obavezan)
    items:
      - label: "Brand"
        source: "brand"             # XML tag
      - label: "Neto težina"
        source: "teza_neto"
        transforms:                 # Opcionalna per-item transformacija
          - type: suffix
            value: " kg"
      - label: "Boja"
        source: "color"
        # Prazne vrijednosti se automatski preskaču

  # ── type: template (spoji polja u string) ─────────────────────────────────
  oznaka2:
    type: template
    template: "Dob: {dobOd}-{dobDo} mj"
    required_sources: ["dobOd", "dobDo"]  # Ako je jedno prazno → cijeli template = ""

  # ── type: split_list (normalizira string ili listu u listu URL-ova) ────────
  slike:
    type: split_list
    source: "Imgs.img"              # Nested tag <Imgs><img>url</img></Imgs>
    # delimiter: ";;;"             # Za string format "url1;;;url2;;;url3"

  # ── type: multi_source_list (spaja više tagova u jednu listu) ─────────────
  slike:
    type: multi_source_list
    sources:
      - "slikaVelika"
      - "dodatnaSlikaVelika"
      - "thumbnail"

  # ── slika1..slika10 (fiksni tagovi, direktno mapiranje) ───────────────────
  # Alternativa za dobavljače koji imaju zasebne tagove po sloту:
  # <Slika1>url1</Slika1> <Slika2>url2</Slika2>
  # Merger automatski prepoznaje slika1..slika10 i upisuje ih u Slika1..Slika10.
  # Ne treba koristiti slike: — slika1/slika2 i slike su međusobno isključivi.
  slika1: "Slika1"
  slika2: "Slika2"
```

### Params lookup

```yaml
params_lookup:
  # Definira kako TransformRunner pronalazi kategoriju i brand za Params sheet matching

  kategorija_field: kategorija1     # Koje interno polje sadrži kategoriju artikla
                                    # (mora biti prethodno mapirano u field_mapping)

  # Opcija A: brand iz spec stringa ("Brand:LEGO§...")
  brand_extract:
    field: specifikacija            # Interno polje koje sadrži spec string
    label: "Brand"                  # Label u spec stringu
    delimiter: "§"                  # Separator segmenata

  # Opcija B: brand direktno kao interno polje
  brand_field: brand                # Interna kolona s brand vrijednošću
```

### Transforms (inline sintaksa)

Transformacije se navode **inline** unutar odgovarajućeg polja u `field_mapping` sekciji —
zajedno s `source:` ključem koji govori odakle se čita vrijednost iz feeda.

#### Tri oblika zapisa u field_mapping

**1. Jednostavan string — bez transformacija**

Koristi se kad vrijednost iz feeda ne treba nikakvu obradu:

```yaml
field_mapping:
  sifra_original: "id"          # izravno mapiranje, bez transformacije
  ean:            "EAN"
  kategorija1:    "category"
```

**2. Inline s transformacijama — `source` + `transforms`**

Koristi se kad polje treba jednu ili više transformacija:

```yaml
field_mapping:
  naziv:
    source: "name"              # ← ime taga/ključa u feedu
    transforms:                 # ← lista koraka, primjenjuju se redom
      - type: strip             # 1. ukloni whitespace
      - type: capitalize        # 2. prvo slovo veliko
```

Svaki korak u `transforms` listi prima rezultat prethodnog koraka.
Transformacije se uvijek primjenjuju **redom odozgo prema dolje**.

**3. Kompleksni tip — `type:` direktno u field_mapping**

Koristi se za `static`, `split`, `spec_builder`, `template`, `split_list`:

```yaml
field_mapping:
  porez:
    type: static
    value: 25                   # ← ne čita iz feeda; uvijek 25
  kategorija1:
    type: split
    source: "category_path"     # "Igračke > Lego" → "Igračke"
    delimiter: " > "
    index: 0
```

#### Primjer kompletnog field_mapping s više oblika

```yaml
field_mapping:
  # Oblik 1 — jednostavan string (bez transforms)
  sifra_original: "id"
  ean:            "barcode"
  kategorija1:    "primary_category.name"   # dot-notation, bez transforms

  # Oblik 2 — inline transforms
  naziv:
    source: "name"
    transforms:
      - type: strip

  nabavna_cijena:
    source: "price"
    transforms:
      - type: decimal_cleanup         # "17,84" → "17.84" (ako feed šalje zarez)
      - type: apply_discount
        discount_pct: 10              # fiksni rabat od 10%
      - type: localize_decimal        # UVIJEK posljednji za cijene
        decimals: 2

  preporucena_cijena:
    source: "price"
    transforms:
      - type: decimal_cleanup
      - type: dynamic_param           # rabat iz Params sheeta
        param: rabat
        transform: apply_discount
        param_key: discount_pct
        default: 20
      - type: price_margin
        margin_pct: 15
      - type: add_vat
        vat_pct: 25
      - type: localize_decimal
        decimals: 2

  kolicina:
    source: "stock"
    transforms:
      - type: clamp
        min: 0
        max: 99999

  # Oblik 3 — kompleksni tipovi
  porez:
    type: static
    value: 25

  dobavljivost:
    type: static
    value: 4

  specifikacija:
    type: spec_builder
    delimiter: "§"
    items:
      - label: "Brand"
        source: "brand"
      - label: "Dimenzije"
        source: "dimensions"
        transforms:               # per-item transforms su podržane u spec_builder
          - type: suffix
            value: " cm"

  slike:
    type: split_list
    source: "image"
```

#### Napomena o redoslijedu za cjenovne transformacije

Za svako polje s cijenom, preporučeni redoslijed je:
1. `decimal_cleanup` — ako feed šalje europski zarez (`"17,84"`)
2. Cjenovne operacije — `apply_discount`, `price_margin`, `add_vat`, `divide_by`...
3. `localize_decimal` — **uvijek zadnji**, vraća europski string (`"17,84"`)

> **Backward compatibility:** Top-level `transforms:` sekcija (zasebni blok pored `field_mapping`) je još uvijek podržana, ali je legacy sintaksa. Novi kod treba koristiti inline format.

### Filteri

```yaml
filters:
  # Numerički filter — value je broj; polje se castira u Float64
  - field: nabavna_cijena           # Interno ime polja (nakon transformacija)
    op: gt                          # Operator: gt | gte | lt | lte | eq | ne
    value: 0                        # Vrijednost za usporedbu

  - field: kolicina
    op: gte
    value: 0

  # String filter — value je string (ne može se parsirati kao broj)
  # Polje se castira u String i uspoređuje direktno.
  # Tipična upotreba: izbaci artikle bez šifre (feed šalje prazne redove)
  - field: sifra_original
    op: ne
    value: ""
```

Filteri se primjenjuju **nakon** transformacija i **prije** validatora.
Redovi koji ne zadovoljavaju filter se odbacuju (ne logiraju se kao greška).

Tip vrijednosti se automatski detektira: ako `value` nije broj, filter radi kao
string usporedba (`eq`/`ne` s praznim stringom su najčešći slučajevi).

---

## State file — `data/pipeline_state.json`

Auto-generiran, ne uređivati ručno.

```json
{
  "supplier_name": {
    "last_run": "2026-03-07T08:00:00",       // ISO datetime zadnjeg pokretanja
    "last_success": "2026-03-07T08:00:00",   // ISO datetime zadnjeg uspješnog runa
    "status": "success",                      // success | error | aborted
    "last_row_count": 2269,                  // Broj redova u zadnjem uspješnom runu
    "last_alert": {                           // Anti-spam: zadnji send po tipu alertova
      "FetchTimeout": "2026-03-06T02:00:00",
      "PipelineAborted": "2026-03-05T14:30:00"
    }
  }
}
```

---

## Env varijable

Sve credentials moraju biti u `.env` fajlu (nikad direktno u YAML ili Python kodu).

```bash
# Interni FTP (obavezan za sve dobavljače)
INTERNAL_FTP_HOST=192.168.x.x
INTERNAL_FTP_USER=etl_user
INTERNAL_FTP_PASS=tajnalozinka

# Email alertovi (opcionalno — samo ako je alerts.enabled: true)
SMTP_HOST=smtp.example.com
SMTP_USER=pipeline@example.com
SMTP_PASS=tajnalozinka

# Po dobavljaču — samo oni koji imaju FTP ili API auth
supplier_name_API_KEY=your_api_key_here

supplier_name_USER=your_username
supplier_name_PASS=tajnalozinka

supplier_name_FTP_HOST=ftp.supplier-b.example
supplier_name_FTP_USER=your_ftp_user
supplier_name_FTP_PASS=tajnalozinka

supplier_name_API_KEY=your_api_key_here

# (supplier_name i Würth nemaju auth — nema env varijabli)
```

**Napomene:**
- `.env` fajl nikad ne commitati u git (u `.gitignore`)
- `.env.example` je template koji se commitira (bez stvarnih vrijednosti)
- U produkciji: koristiti server env varijable ili secrets manager

---

## Kompletni primjer YAML-a po dobavljaču

### supplier_name (XML/HTTP, dynamic_param, spec_builder)

```yaml
supplier: supplier_name
display_name: "supplier_name d.o.o."
country: hr
auto_lock_new_products: false

pipeline:
  priority: 80
  schedule: every_6h

notifications:
  recipients:
    - komercijalista@example.com
  events:
    new_products: true
    removed_products: true
    price_change_pct: 5.0
    availability_change: true
    low_stock_threshold: 0
    digest: none

source:
  type: rest_api
  url: "http://b2b.supplier-a.hr/export/products.php"
  format: xml
  product_tag: "proizvod"

ftp:
  host_env: INTERNAL_FTP_HOST
  user_env: INTERNAL_FTP_USER
  pass_env: INTERNAL_FTP_PASS

ftp_paths:
  postavke: "/supplier_name/supplier_name_postavke.xlsx"
  output:   "/supplier_name/supplier_name.xlsx"

sort:
  - by: locked
  - by: insertion_order

field_mapping:
  sifra_original: "sifra"
  naziv:
    source: "naziv"
    transforms:
      - type: strip
  opis:           "Dolgi_opis"
  nabavna_cijena:
    source: "VPC"
    transforms:
      - type: dynamic_param
        param: rabat_nabavna
        transform: apply_discount
        param_key: discount_pct
        default: 0
      - type: localize_decimal
        decimals: 2
  preporucena_cijena:
    source: "VPC"
    transforms:
      - type: dynamic_param
        param: marza_preporucena
        transform: price_margin
        param_key: margin_pct
        default: 10
      - type: add_vat
        vat_pct: 25
      - type: localize_decimal
        decimals: 2
  ean:            "EAN"
  barkod:         "EAN"
  partno:         "proizodaceva_sifra"
  kolicina:
    source: "zaliha"
    transforms:
      - type: map_value
        mapping:
          "DA": 100
          "NE": 0
        on_missing: 0
      - type: dynamic_param
        param: kolicina_prag
        transform: quantity_threshold
        param_key: threshold
        default: 0
  kategorija1:    "tipArtiklaNaziv"
  kategorija2:    "tipGrupeNaziv"
  oznaka1:        "tipArtiklaNaziv"
  oznaka3:        "tipGrupeNaziv"
  porez:
    type: static
    value: 25
  oznaka2:
    type: template
    template: "Dob: {dobOd}-{dobDo} mj"
    required_sources: ["dobOd", "dobDo"]
  specifikacija:
    type: spec_builder
    delimiter: "§"
    items:
      - label: "Brand"
        source: "brand"
      - label: "Neto težina"
        source: "teza_neto"
      - label: "Bruto težina"
        source: "teza_bruto"
  slike:
    type: split_list
    source: "Imgs.img"
  dobavljivost:
    type: static
    value: 1
  tip:
    type: static
    value: "A"

params_lookup:
  kategorija_field: kategorija1
  brand_extract:
    field: specifikacija
    label: "Brand"
    delimiter: "§"

filters:
  - field: nabavna_cijena
    op: gt
    value: 0
```

### supplier_name (JSON/REST, api_key, paginacija, dynamic_param)

```yaml
supplier: supplier_name
display_name: "supplier_name Serbia"
country: rs
auto_lock_new_products: false

pipeline:
  priority: 60
  schedule: every_4h

source:
  type: rest_api
  url: "https://api.supplier-b.rs/items"
  format: json
  json_root_key: "data"          # lista artikala je pod ključem "data"
  auth:
    type: api_key
    header: "authId"             # API ključ ide u HTTP header "authId"
    key_env: supplier_name_API_KEY
  pagination:
    type: page
    page_param: page
    size_param: per_page
    size: 100                    # 100 artikala po stranici

ftp:
  host_env: INTERNAL_FTP_HOST
  user_env: INTERNAL_FTP_USER
  pass_env: INTERNAL_FTP_PASS
  port: 21

ftp_paths:
  postavke: "/supplier_name/supplier_name_postavke.xlsx"
  output:   "/supplier_name/supplier_name.xlsx"

sort:
  - by: locked
  - by: insertion_order

field_mapping:
  sifra_original: "id"

  naziv:
    source: "name"
    transforms:
      - type: strip

  kolicina:
    source: "curr_stock"
    transforms:
      - type: localize_decimal
        decimals: 0

  barkod:   "barcode"
  partno:   "code"

  nabavna_cijena:
    source: "price"
    transforms:
      - type: decimal_cleanup                # feed može slati "1234,56"
      - type: dynamic_param
        param: rabat                         # % rabata iz Params sheeta
        transform: apply_discount            # × (1 - rabat/100)
        param_key: discount_pct
        default: 20
      - type: localize_decimal
        decimals: 2

  preporucena_cijena:
    source: "price"
    transforms:
      - type: decimal_cleanup
      - type: dynamic_param
        param: rabat
        transform: apply_discount
        param_key: discount_pct
        default: 20
      - type: dynamic_param
        param: marza
        transform: add_vat                   # × (1 + marza/100)
        param_key: vat_pct
        default: 20
      - type: dynamic_param
        param: marza_srbija
        transform: divide_by_discount        # / (1 - marza_srbija/100)
        param_key: discount_pct
        default: 30
      - type: round_to_multiple
        multiple: 100
        direction: up
        adjust: -1                           # 35300 - 1 = 35299
      - type: localize_decimal
        decimals: 0

  kategorija1: "primary_category.name"      # dot-notation za nested JSON
  kategorija2: "secondary_category.name"

  slike:
    type: split_list
    source: "image"
    prepend: "https://cdn.supplier-b.rs"  # relativni URL → apsolutni

  porez:
    type: static
    value: 20                               # Srbija: 20% PDV

  povratna_naknada:
    type: static
    value: 0

  dobavljivost:
    type: static
    value: 4

filters:
  - field: nabavna_cijena
    op: gt
    value: 0
```
