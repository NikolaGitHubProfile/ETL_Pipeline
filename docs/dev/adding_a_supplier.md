# Vodič za dodavanje novog dobavljača

Ovaj vodič opisuje svaki korak integracije novog dobavljača u ETL pipeline.
Namijenjen je osobama koje nisu nužno programeri — ali je potrebno osnovno razumijevanje
YAML formata i XML/JSON strukture.

---

## Sadržaj

1. [Što znači "dodati dobavljača"](#1-što-znači-dodati-dobavljača)
2. [Što trebaš imati](#2-što-trebaš-imati)
3. [Korak 1 — Analiza feeda](#3-korak-1--analiza-feeda)
4. [Korak 2 — Kreiranje konfiguracijske datoteke](#4-korak-2--kreiranje-konfiguracijske-datoteke)
5. [Korak 3 — Mapiranje polja](#5-korak-3--mapiranje-polja)
6. [Korak 4 — Transformacije — detaljan vodič](#6-korak-4--transformacije--detaljan-vodič)
7. [Validacije — što se automatski provjerava](#7-validacije--što-se-automatski-provjerava)
8. [Filteri — izbacivanje nevažećih artikala](#8-filteri--izbacivanje-nevažećih-artikala)
9. [Params sheet — dinamički parametri](#9-params-sheet--dinamički-parametri)
10. [Korak 5 — Kreiranje adaptera](#10-korak-5--kreiranje-adaptera)
11. [Korak 6 — Testiranje](#11-korak-6--testiranje)
12. [Česti problemi](#12-česti-problemi)

---

## 1. Što znači "dodati dobavljača"

Dodati dobavljača znači:

1. Reći pipeline-u **odakle** preuzeti podatke (URL, FTP server, format fajla)
2. Reći pipeline-u **kako** mapirati polja iz dobavljačevog feedu na interna polja
3. Definirati **transformacije** koje se primjenjuju na određena polja (cijene, string, mapiranja)
4. Definirati **filtre** koji odbacuju nevažeće artikle (npr. cijena = 0)

Sve ovo se radi isključivo kroz dvije datoteke:
- `configs/suppliers/<naziv>.yaml` — konfiguracija
- `adapters/<naziv>.py` — adapter (u 90% slučajeva su to 3-4 linije koda)

Kad sve to postoji, pipeline se pokreće s:
```bash
python main.py --supplier <naziv> --dry-run
```

---

## 2. Što trebaš imati

Prije nego počneš, pripremi:

- **URL feedu ili XML/JSON fajl** od dobavljača (primjer: `http://b2b.supplier.example.hr/export/products.php`)
- **Credentials za FTP/API** (ako feed zahtijeva autentifikaciju)
- **Primjer feedu** — otvori URL u browseru ili skini XML fajl i pogledaj strukturu
- **Tablicu Excel polja** — što dobavljač šalje i što treba mapirati na ekupi.hr polja

Također trebaš pristup internom FTP serveru gdje se čuvaju `postavke.xlsx` fajlovi
i finalni output fajlovi.

---

## 3. Korak 1 — Analiza feeda

### Kako otvoriti i pregledati XML

1. Otvori URL feeda u browseru (Chrome/Firefox prikazuje formatirani XML)
2. Ili preuzmi fajl i otvori ga u Notepad++ ili VS Code
3. Potražni: koji je root tag? koji tag označava jedan artikl?

**Primjer XML-a:**
```xml
<?xml version="1.0" encoding="UTF-8"?>
<proizvodi>
  <proizvod>
    <sifra>EX-001</sifra>
    <EAN>1234567890123</EAN>
    <sifra_proizvodaca>PROD-001</sifra_proizvodaca>
    <naziv><![CDATA[ExampleBrand Naziv Artikla]]></naziv>
    <opis_dugi><![CDATA[<p>Opis artikla...</p>]]></opis_dugi>
    <brand><![CDATA[ExampleBrand]]></brand>
    <neto_cijena>17.84</neto_cijena>
    <porez>25,00</porez>
    <zaliha>DA</zaliha>
    <teza_neto>3,20</teza_neto>
    <teza_bruto>3,50</teza_bruto>
    <kategorija_naziv><![CDATA[Elektronika]]></kategorija_naziv>
    <grupa_naziv><![CDATA[Laptopi]]></grupa_naziv>
    <info_od>0</info_od>
    <info_do>12</info_do>
    <Slike>
      <img>https://cdn.example.com/img/EX-001_1.jpg</img>
      <img>https://cdn.example.com/img/EX-001_2.jpg</img>
    </Slike>
  </proizvod>
  <proizvod>
    ...
  </proizvod>
</proizvodi>
```

### Na što obratiti pažnju

**Root tag i tag artikla:**
- Root: `<proizvodi>` — ovo nije bitno za konfiguraciju
- Tag artikla: `<proizvod>` — ovo se stavlja u `product_tag: "proizvod"` u YAML-u

**CDATA sekcije** (`<![CDATA[...]]>`):
- Sadržaj između je obični tekst, XML parser ga čita automatski
- Može sadržavati HTML (`<p>`, `<br>`) — treba odlučiti hoćeš li stripati HTML ili ne

**Decimalni separator:**
- `<neto_cijena>17.84</neto_cijena>` → točka (standardna, Polars čita direktno)
- `<porez>25,00</porez>` → zarez (europski format, treba `decimal_cleanup`)
- `<teza_neto>3,20</teza_neto>` → zarez (ali u specifikaciji ostaje zarez!)
- cijene s točkom → direktno čitanje

**Boolean zaliha:**
- `<zaliha>DA</zaliha>` ili `<zaliha>NE</zaliha>` → treba `map_value`
- Neki dobavljači: `<stock>1</stock>` ili `<stock>0</stock>` → direktno ili `clamp`
- Neki dobavljači: `<inStock>true</inStock>` → treba `map_value: {"true": 100, "false": 0}`

**Lista slika:**
- više `<img>` tagova unutar `<Slike>` → path: `Slike.img` (split_list)
- `<Images><Image URL="..."/><Image URL="..."/></Images>` → path: `Images[*].URL`
- Neki: slike u jednom stringu odvojene `;;;` → `split_list` s delimiterom

**Ugniježđeni elementi:**
- `<Price><Net>17.84</Net></Price>` → dot-notation: `"Price.Net"`
- JSON: `{"pricing": {"partnerPrice": 100}}` → dot-notation: `"pricing.partnerPrice"`

**Nedostajuća polja:**
- Ako tag ne postoji u feedu → koristi `type: static` s fiksnom vrijednošću
- Primjer: ako dobavljač ne šalje `dobavljivost` → `type: static, value: 1`

---

## 4. Korak 2 — Kreiranje konfiguracijske datoteke

### Gdje se sprema

Lokacija: `configs/suppliers/<naziv_dobavljaca>.yaml`

Primjer: za novog dobavljača "supplier_name" → `configs/suppliers/supplier_name.yaml`

Naziv mora biti **malim slovima, bez razmaka**, identičan onome što ćeš koristiti u:
- `python main.py --supplier supplier_name`
- `SUPPLIER_NAME_FTP_HOST` (env varijabla)

### Kompletna struktura konfiguracijske datoteke

```yaml
# =============================================================================
# OBAVEZNA polja
# =============================================================================

supplier: dobavljac_a               # identifikator dobavljača (malo slovo, bez razmaka)
country: hr                         # dvoslovna šifra zemlje (hr | rs) — OBAVEZNO
display_name: "Dobavljac A d.o.o."  # naziv za logove (slobodan format)

# =============================================================================
# IZVOR PODATAKA
# =============================================================================

source:
  type: rest_api                    # ODABERI: ftp | sftp | rest_api | local_file
  url: "http://b2b.supplier-a.hr/export/products.php"
  format: xml                       # ODABERI: xml | json | csv | xlsx
  product_tag: "proizvod"           # XML: tag koji označava jedan artikl (ne root!)

  # Za FTP feed:
  # type: ftp
  # host_env: SUPPLIER_FTP_HOST     # uvijek env varijabla, nikad direktna vrijednost
  # user_env: SUPPLIER_FTP_USER
  # pass_env: SUPPLIER_FTP_PASS
  # port: 21
  # path: "/feeds/supplier_feed.xml"

  # Za REST API s autentifikacijom:
  # auth:
  #   type: jwt                     # basic | bearer | jwt | api_key
  #   login_url: "https://api.supplier.hr/auth"
  #   username_env: SUPPLIER_USER
  #   password_env: SUPPLIER_PASS
  #   token_field: "access_token"
  #
  # pagination:
  #   type: page                    # none | page | cursor
  #   page_param: "page"
  #   size_param: "pageSize"
  #   size: 100

# =============================================================================
# INTERNI FTP (gdje se čuvaju postavke.xlsx i finalni output)
# =============================================================================

ftp:
  host_env: INTERNAL_FTP_HOST       # env varijable za interni server
  user_env: INTERNAL_FTP_USER
  pass_env: INTERNAL_FTP_PASS
  port: 21

ftp_paths:
  postavke: "/dobavljac_a/dobavljac_a_postavke.xlsx"    # gdje se čuva tablica postavki
  output:   "/dobavljac_a/dobavljac_a.xlsx"             # gdje ide finalni output

# =============================================================================
# OPCIONALNO: ponašanje novih artikala i sortiranje
# =============================================================================

auto_lock_new_products: false       # true = novi artikli odmah idu u output
                                    # false = čekaju odobrenje komercijalista

sort:
  - by: locked                      # zaključani artikli prvi
  - by: insertion_order             # zatim redoslijed unosa (novi na dnu)

# =============================================================================
# MAPIRANJE POLJA
# =============================================================================

field_mapping:
  # internal_name: "XmlTag"         ili "ugniježdeni.tag" ili {type: ...}
  sifra_original: "sifra"
  naziv:
    source: "naziv"
    transforms:
      - type: strip
  opis:           "opis_dugi"
  nabavna_cijena:
    source: "neto_cijena"
    transforms:
      - type: dynamic_param
        param: rabat_nabavna
        transform: apply_discount
        param_key: discount_pct
        default: 0
      - type: localize_decimal
        decimals: 2
  preporucena_cijena:
    source: "neto_cijena"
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
  partno:         "sifra_proizvodaca"
  kolicina:
    source: "zaliha"
    transforms:
      - type: map_value
        mapping:
          "DA": 100
          "NE": 0
        on_missing: 0
  kategorija1:    "kategorija_naziv"
  kategorija2:    "grupa_naziv"
  oznaka1:        "kategorija_naziv"
  oznaka3:        "grupa_naziv"
  porez:
    type: static
    value: 25
  oznaka2:
    type: template
    template: "Info: {info_od}-{info_do}"
    required_sources: ["info_od", "info_do"]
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
    source: "Slike.img"
  dobavljivost:
    type: static
    value: 1
  tip:
    type: static
    value: "A"

# =============================================================================
# DINAMIČKI PARAMETRI (opcijsko — za rabat/marža/prag iz Params sheeta)
# =============================================================================

params_lookup:
  kategorija_field: kategorija1     # interna kolona za kategorizaciju
  brand_extract:
    field: specifikacija            # brand se izvlači iz "Brand:X§..." stringa
    label: "Brand"
    delimiter: "§"
  # Alternativa (brand kao zasebno polje): brand_field: brand

# =============================================================================
# FILTRIRANJE REDOVA
# =============================================================================

filters:
  - field: nabavna_cijena
    op: gt                          # gte | gt | lte | lt | eq | ne
    value: 0
```

### Primjer za jednostavnog dobavljača (direktno mapiranje, bez transformacija)

Dobavljač šalje JSON s numeričkim cijenama, ASCII nazivi, bez posebnih formata:

```yaml
supplier: jednostavni
display_name: "Jednostavni d.o.o."

source:
  type: rest_api
  url: "https://api.jednostavni.hr/products"
  format: json
  json_root_key: "items"

ftp:
  host_env: INTERNAL_FTP_HOST
  user_env: INTERNAL_FTP_USER
  pass_env: INTERNAL_FTP_PASS

ftp_paths:
  postavke: "/jednostavni/jednostavni_postavke.xlsx"
  output:   "/jednostavni/jednostavni.xlsx"

field_mapping:
  sifra_original: "id"
  naziv:
    source: "name"
    transforms:
      - type: strip
  nabavna_cijena:
    source: "price"
    transforms:
      - type: round_price
        decimals: 2
      - type: localize_decimal
        decimals: 2
  preporucena_cijena:
    source: "retail_price"
    transforms:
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
  ean:            "ean"
  kategorija1:    "category"

filters:
  - field: nabavna_cijena
    op: gt
    value: 0
  - field: kolicina
    op: gte
    value: 0
```

---

## 5. Korak 3 — Mapiranje polja

### Kompletna tablica svih supplier_name stupaca s uputama

Za svaki interni naziv polja: što znači, gdje ga naći u feedu, i što napraviti.

| Interno ime | Stupac u postavkama | Opis | Uobičajeni izvor | Napomena |
|---|---|---|---|---|
| `sifra_original` | `ŠifraOriginal` | JOIN ključ — mora biti jedinstven | `<sifra>` | Obavezan! Bez ovog pipeline ne radi |
| `naziv` | `Naziv` | Naziv artikla | `<naziv>` | Uvijek `strip`; po potrebi `capitalize` |
| `opis` | `Opis` | Dugački opis (može biti HTML) | `<Dolgi_opis>` | HTML ostaje ako ga ekupi.hr prihvaća |
| `specifikacija` | `Specifikacija` | Tehničke karakteristike | Gradi se iz više polja (`spec_builder`) | Format: `"Brand:X§Težina:Y"` |
| `nabavna_cijena` | `Nabavna cijena` | Nabavna cijena dobavljača | `<VPC>` | Primijeni rabat, zaokruži, localize |
| `preporucena_cijena` | `Preporučena cijena` | Preporučena maloprodajna cijena | `<VPC>` | VPC × marža × PDV, localize |
| `kolicina` | `Količina` | Dostupna količina | `<zaliha>` | `map_value` ako je DA/NE |
| `dobavljivost` | `Dobavljivost` | Dani dobavljivosti | Često `type: static, value: 1` | Ako dobavljač ne šalje, stavi 1 |
| `kategorija1` | `Kategorija1` | Primarna kategorija | `<tipArtiklaNaziv>` | Iz split hijerarhije ili direktno |
| `kategorija2` | `Kategorija2` | Sekundarna kategorija | `<tipGrupeNaziv>` | Opcijsko |
| `kategorija3` | `Kategorija3` | Tercijarna kategorija | — | Opcijsko |
| `kategorija4` | `Kategorija4` | — | — | Opcijsko |
| `kategorija5` | `Kategorija5` | — | — | Opcijsko |
| `oznaka1` | `Oznaka1` | Interna napomena komercijalista | Po dogovoru | ETL piše samo pri kreiranju; merge NIKAD ne dira |
| `oznaka2` | `Oznaka2` | Interna napomena | Po dogovoru | Npr. `"Dob: 0-36 mj"` iz `dobOd`/`dobDo` |
| `oznaka3` | `Oznaka3` | Interna napomena | Po dogovoru | ETL piše samo pri kreiranju |
| `ean` | `EAN` | EAN kod (8–14 znakova) | `<EAN>` | Mora biti string, ne integer (čuva vodeće nule) |
| `barkod` | `Barkod` | Isti kao EAN u većini slučajeva | `<EAN>` | Može biti drugačiji kod nekih dobavljača |
| `partno` | `PartNo` | Proizvođačeva šifra | `<proizodaceva_sifra>` | Korisno za traženje duplikata |
| `porez` | `Porez` | Porezna stopa u % | Obično `type: static, value: 25` | supplier_name šalje `<porez>25,00</porez>` ali i static radi |
| `povratna_naknada` | `Povratna naknada` | Povratna naknada | Obično `type: static, value: 0` | Samo za određene kategorije |
| `tip` | `Tip` | Tip artikla | Obično `type: static, value: "A"` | Pitaj komercijaliste koji tip |
| `slike` | `Slika1`..`Slika10` | URL-ovi slika | Lista tagova ili `;;;`-odvojeni string | Automatski raspored u Slika1..Slika10 |

**Napomene o specijalnim stupcima:**

`sifra_original` je JOIN ključ. Mora biti:
- Jedinstven za svakog artikla od tog dobavljača
- Stabilan između različitih preuzimanja feeda (uvijek isti za isti artikl)
- String (ne integer — čuva vodeće nule)

`Šifra` (interna šifra) se automatski popunjava iz `ŠifraOriginal` ako je nisi mapirala.
Može se ručno prepisati u tablici postavki.

`Oznaka1/2/3` — pipeline ih upiše samo kada kreira novi artikl. Merge NIKAD ne dira
Oznaka stupce. To je prostor za bilješke komercijaliste.

---

## 6. Korak 4 — Transformacije — detaljan vodič

### 1. Direktni mapping (bez transformacija)

**Kada:** Polje dolazi točno u formatu koji je potreban — brojevi su brojevi, stringovi čisti.

**Config:**
```yaml
field_mapping:
  naziv: "ProductName"      # direktan tag
  ean:   "EAN"
  partno: "PartNumber"
# polja bez transformacija ostaju kao jednostavan string
```

**Input/output:**
- XML: `<ProductName>LEGO City Police</ProductName>`
- Output: `"LEGO City Police"` (bez promjene)

---

### 2. Decimal cleanup — konverzija decimalnog separatora

**Kada:** Feed šalje europski format (`"17,84"`) ali trebamo numeričku vrijednost za
daljnje računanje (npr. množenje cijene).

**Config — ISPRAVNO (decimal_cleanup PRIJE numeričkih operacija):**
```yaml
field_mapping:
  nabavna_cijena:
    source: "VPC"
    transforms:
      - type: decimal_cleanup      # "17,84" → "17.84" (string s točkom)
      - type: price_margin         # sada može castati u float: 17.84 × 1.10
        margin_pct: 10
      - type: localize_decimal     # 19.624 → "19,62" (nazad u europski format)
        decimals: 2
```

**Input/output:**
- XML: `<VPC>17,84</VPC>`
- Nakon `decimal_cleanup`: `"17.84"`
- Nakon `price_margin: 10`: `19.624`
- Nakon `localize_decimal`: `"19,62"`

**POZOR:** Ako je separator točka (kao kod supplier_name), `decimal_cleanup` nije potreban.
Polars direktno čita `"17.84"` kao Float64.

---

### 3. Value mapping (string → broj)

**Kada:** Feed šalje textualnu vrijednost (`"DA"`, `"NE"`, `"Y"`, `"N"`, `"true"`)
umjesto broja za količinu/dostupnost.

**Config:**
```yaml
field_mapping:
  kolicina:
    source: "zaliha"
    transforms:
      - type: map_value
        mapping:
          "DA": 100
          "NE": 0
        on_missing: 0         # što napraviti ako vrijednost nije u mapping-u
```

**Input/output:**
- XML: `<zaliha>DA</zaliha>` → `100`
- XML: `<zaliha>NE</zaliha>` → `0`
- XML: `<zaliha>NEPOZNATO</zaliha>` → `0` (jer je `on_missing: 0`)

**Varijante:**
```yaml
# Ako nema on_missing, nepoznate vrijednosti se propuštaju nepromijenjene
mapping: {"Y": 100, "N": 0}

# Za boolean stringove:
mapping: {"true": 50, "false": 0, "True": 50, "False": 0}
```

---

### 4. Formula za nabavnu cijenu

**Kada:** Uvijek — svaki dobavljač ima svoju formulu za nabavnu cijenu.

**Fiksna marža (YAML config):**
```yaml
field_mapping:
  nabavna_cijena:
    source: "Price.Net"
    transforms:
      - type: price_margin
        margin_pct: 15          # +15% marže
      - type: localize_decimal
        decimals: 2
```

**Dinamička marža (iz Params sheeta — supplier_name):**
```yaml
params_lookup:
  kategorija_field: kategorija1
  brand_extract:
    field: specifikacija
    label: "Brand"
    delimiter: "§"

field_mapping:
  nabavna_cijena:
    source: "VPC"
    transforms:
      - type: dynamic_param
        param: rabat_nabavna    # ime retka u Params sheetu
        transform: apply_discount
        param_key: discount_pct
        default: 0              # 0% ako Params sheet ne postoji
      - type: localize_decimal
        decimals: 2
```

Params sheet u `postavke.xlsx`:
```
| Parametar     | Kategorija | Brand | Vrijednost |
| rabat_nabavna |            |       | 5          |  ← 5% rabat za sve
| rabat_nabavna | Igračke    |       | 8          |  ← 8% za kategoriju Igračke
```

**Konverzija valute + marža (Samsung — USD → EUR):**
```yaml
field_mapping:
  nabavna_cijena:
    source: "price_usd"
    transforms:
      - type: convert_currency
        from_currency: "USD"
        to_currency:   "EUR"    # koristi statičke stope (0.92)
      - type: price_margin
        margin_pct: 12
      - type: localize_decimal
        decimals: 2
```

---

### 5. Formula za preporučenu cijenu

**Kada:** Uvijek — preporučena cijena je uvijek s PDV-om.

**supplier_name — preporučena je Price.Recommended + PDV:**
```yaml
field_mapping:
  preporucena_cijena:
    source: "Price.Recommended"
    transforms:
      - type: add_vat
        vat_pct: 25
      - type: localize_decimal
        decimals: 2
```

**supplier_name — VPC × marža × PDV (isti izvor kao nabavna):**
```yaml
field_mapping:
  preporucena_cijena:
    source: "VPC"
    transforms:
      - type: dynamic_param
        param: marza_preporucena
        transform: price_margin
        param_key: margin_pct
        default: 10             # 10% marža ako Params sheet ne postoji
      - type: add_vat
        vat_pct: 25
      - type: localize_decimal
        decimals: 2
```

Input: VPC = 17.84
Output s default parametrima (marža 10%, PDV 25%): 17.84 × 1.10 × 1.25 = `"24,53"`

---

### 6. Multi-source specifikacija (Brand:X§Težina:Y)

**Kada:** Trebamo jedinstven string koji sadrži tehničke karakteristike artikla,
a podaci dolaze iz više različitih tagova.

**Config:**
```yaml
field_mapping:
  specifikacija:
    type: spec_builder
    delimiter: "§"
    items:
      - label: "Brand"
        source: "brand"                 # XML tag <brand>
      - label: "Neto težina"
        source: "teza_neto"             # XML tag <teza_neto>
      - label: "Bruto težina"
        source: "teza_bruto"            # XML tag <teza_bruto>
      - label: "Kategorija"
        source: "tipArtiklaNaziv"
```

**Input:**
```xml
<brand>BUBABA BY FREEON</brand>
<teza_neto>3,20</teza_neto>
<teza_bruto></teza_bruto>              <!-- prazno — preskočit će se -->
<tipArtiklaNaziv>Autosjedalice</tipArtiklaNaziv>
```

**Output:**
```
Brand:BUBABA BY FREEON§Neto težina:3,20§Kategorija:Autosjedalice
```

Prazne vrijednosti se automatski preskaču. Decimale u specifikaciji ostaju u
europskom formatu (`,`) — ne treba `decimal_cleanup`.

**Po-item transformacija (opcijsko):**
```yaml
items:
  - label: "Težina"
    source: "weight"
    transforms:
      - type: decimal_cleanup   # "1,5" → "1.5" unutar spec stringa
      - type: suffix
        value: " kg"            # "1.5" → "1.5 kg"
```

---

### 7. Kombinirano tekstualno polje

**Kada:** Trebamo spojiti dvije vrijednosti iz feeda u jedno polje.

**Template sintaksa:**
```yaml
field_mapping:
  oznaka2:
    type: template
    template: "Dob: {dobOd}-{dobDo} mj"
    required_sources: ["dobOd", "dobDo"]    # ako je jedno prazno, cijeli template = ""
```

**Input:**
```xml
<dobOd>0</dobOd>
<dobDo>36</dobDo>
```

**Output:** `"Dob: 0-36 mj"`

Ako je `dobDo` prazan, `required_sources` osigurava da cijelo polje bude `""` umjesto
`"Dob: 0- mj"`.

---

### 8. Array wildcard za slike

**Kada:** Feed šalje listu URL-ova u nested strukturi.

**supplier_name — `Images[*].URL` sintaksa:**
```yaml
field_mapping:
  slike: "Images[*].URL"
```

XML: `<Images><Image URL="..."/><Image URL="..."/></Images>`

**supplier_name — `split_list` za nested `<img>` tagove:**
```yaml
field_mapping:
  slike:
    type: split_list
    source: "Imgs.img"          # Imgs je parent, img su djeca
```

XML:
```xml
<Imgs>
  <img>https://example.com/img1.jpg</img>
  <img>https://example.com/img2.jpg</img>
</Imgs>
```

**Alternativa — slike kao `;;;`-odvojen string:**
```yaml
field_mapping:
  slike:
    type: split_list
    source: "Slike"
    delimiter: ";;;"
```

XML: `<Slike>url1;;;url2;;;url3</Slike>`

Pipeline automatski rasporedi listu URL-ova u `Slika1`..`Slika10`. Maksimalno 10 slika.
Ako je samo jedna slika (string), `split_list` je normalizira u jednočlanu listu.

---

### 9. Category hierarchy splitting

**Kada:** Dobavljač šalje cijelu hijerarhiju kategorija u jednom stringu.

```yaml
field_mapping:
  kategorija1:
    type: split
    source: "category_path"     # XML tag koji sadrži "Igračke > Lego > Kocke"
    delimiter: " > "
    index: 0                    # 0 = prva razina: "Igračke"
  kategorija2:
    type: split
    source: "category_path"
    delimiter: " > "
    index: 1                    # 1 = druga razina: "Lego"
  kategorija3:
    type: split
    source: "category_path"
    delimiter: " > "
    index: 2                    # 2 = treća razina: "Kocke"
```

**Input:** `<category_path>Igračke > Lego > Kocke</category_path>`

**Output:** kategorija1=`"Igračke"`, kategorija2=`"Lego"`, kategorija3=`"Kocke"`

Ako indeks ne postoji (npr. kategorija ima samo 2 razine), vrijednost je `""` (prazno).

---

### 10. Statične i fallback vrijednosti

**Kada:** Polje nije u feedu ali mora biti popunjeno, ili uvijek ima istu vrijednost.

```yaml
field_mapping:
  porez:
    type: static
    value: 25                   # uvijek 25% PDV

  dobavljivost:
    type: static
    value: 1                    # dostupnost u 1 dan

  tip:
    type: static
    value: "A"                  # tip artikla

  povratna_naknada:
    type: static
    value: 0
```

**Fallback za null vrijednosti:**
```yaml
field_mapping:
  dobavljivost:
    source: "dobavljivost_tag"
    transforms:
      - type: default_if_null
        default: 14               # ako tag postoji ali je prazan → 14 dana
```

---

### 11. Prefix / Suffix

**Kada:** Trebamo dodati fiksni tekst ispred ili iza vrijednosti.

```yaml
field_mapping:
  naziv:
    source: "naziv_iz_feeda"
    transforms:
      - type: strip
      - type: prefix
        value: ""         # "LEGO Kocke" → "LEGO Kocke"
  partno:
    source: "partno_iz_feeda"
    transforms:
      - type: suffix
        value: "-HR"              # "41267" → "41267-HR"
```

---

### 12. Prag količine (quantity_threshold)

**Kada:** Dobavljač šalje konkretne količine ali mi ne želimo prikazivati male
količine (da ne dođe do narudžbi koje ne možemo ispuniti).

**Statički prag u YAML-u:**
```yaml
field_mapping:
  kolicina:
    source: "zaliha"
    transforms:
      - type: map_value
        mapping: {"DA": 100, "NE": 0}
        on_missing: 0
      - type: quantity_threshold
        threshold: 3              # qty ≤ 3 → prikaži kao 0
```

**Dinamički prag iz Params sheeta:**
```yaml
field_mapping:
  kolicina:
    source: "zaliha"
    transforms:
      - type: map_value
        mapping: {"DA": 100, "NE": 0}
        on_missing: 0
      - type: dynamic_param
        param: kolicina_prag
        transform: quantity_threshold
        param_key: threshold
        default: 0                # 0 = disabled (ne primjenjuje prag)
```

Params sheet: `| kolicina_prag | | | 3 |` → sve qty ≤ 3 postaju 0.

---

## 7. Validacije — što se automatski provjerava

Pipeline automatski validira svaki red nakon transformacija. Nevaljani redovi se
**odbacuju** i pišu u CSV log — ne idu u tablicu postavki.

### Pravila validacije

| Polje | Pravilo | Što znači greška |
|---|---|---|
| `sifra_original` | Mora biti neprazan string | Red nema šifru — ne može se upisati u tablicu |
| `naziv` | String duljine 2–500 znakova | Naziv je predugi, prekratak ili prazan |
| `nabavna_cijena` | Broj > 0 (prihvaća "17,84" i "17.84") | Cijena je 0, null, ili nečitljiva |
| `preporucena_cijena` | Broj ≥ 0 | Preporučena cijena je negativna ili nečitljiva |
| `kolicina` | Cijeli broj ≥ 0 (bez decimala) | Količina je "DA" ili 100.5 umjesto 100 |
| `ean` | Null **ili** string duljine 8–14 znakova | EAN ima pogrešan broj znamenki |

Validator prihvaća i europski (`"17,84"`) i standardni (`"17.84"`) decimalni separator
za cijenovna polja — nema potrebe za `decimal_cleanup` samo zbog validacije.

### Abort threshold

Ako je **više od 10%** redova nevaljano, pipeline se **prekida** bez upisivanja
bilo čega u tablicu postavki. Ovo sprječava masovno korumpiranje podataka ako
dobavljač promijeni strukturu feeda.

### Error log

Svaki nevaljani red se logira u CSV fajl:
```
logs/<country>/<supplier>/<supplier>_errors_YYYYMMDD_HHMMSS.csv
```

Kolone u logu: `supplier`, `sifra_original`, `field`, `rule`, `value`, `timestamp`

**Primjer log retka:**
```csv
supplier_name,969837,nabavna_cijena,number_gt_0,0,2024-03-15T14:23:05
supplier_name,,sifra_original,not_null_or_empty,,2024-03-15T14:23:05
```

### Što napraviti kad pipeline abortira

1. Otvori CSV log — pronađi koji `field` i `rule` se ponavljaju
2. Tipični uzroci:
   - `nabavna_cijena: number_gt_0` → decimalni separator problem (dodaj `decimal_cleanup`)
   - `sifra_original: not_null_or_empty` → feed ima redove bez šifre (dodaj filter)
   - `kolicina: integer_gte_0` → kolicina je "DA"/"NE" (dodaj `map_value`)
3. Ispravi `field_mapping` ili `transforms` u YAML-u, ili dodaj filtar

**Detalji:** `docs/troubleshooting.md`

---

## 8. Filteri — izbacivanje nevažećih artikala

Filteri se primjenjuju **nakon** transformacija ali **prije** validacije.
Koriste se za izbacivanje artikala koji nisu relevantni (npr. besplatni artikli,
artikli bez šifre, itd.).

### Konfiguracija

```yaml
filters:
  - field: nabavna_cijena
    op: gt          # gt = veće od (greater than)
    value: 0        # izbaci artikle s cijenom = 0
  - field: kolicina
    op: gte         # gte = veće ili jednako (greater than or equal)
    value: 0
```

### Dostupni operatori

| Operator | Značenje | Primjer |
|---|---|---|
| `gt` | veće od | `nabavna_cijena gt 0` — izbaci besplatne |
| `gte` | veće ili jednako | `kolicina gte 0` |
| `lt` | manje od | `cijena lt 10000` — izbaci preskupe |
| `lte` | manje ili jednako | — |
| `eq` | jednako | `tip eq "A"` — samo tip A |
| `ne` | različito od | `status ne "DISCONTINUED"` |

### Napomene

- Filteri rade s lokaliziranim cijenama (`"17,84"`) — decimalni zarez se automatski
  normalizira prije usporedbe
- Ako nakon filtra ostane 0 redova, pipeline završava bez grešaka ali ništa ne upiše
- Filtar se ne primjenjuje na Params sheet lookup — samo na redove iz feeda

### Primjeri za česte scenarije

```yaml
# Izbaci artikle bez šifre (ako feed ima takve redove)
filters:
  - field: sifra_original
    op: ne
    value: ""

# Izbaci besplatne artikle
filters:
  - field: nabavna_cijena
    op: gt
    value: 0

# Kombinirani filteri (svi moraju biti zadovoljeni)
filters:
  - field: nabavna_cijena
    op: gt
    value: 0
  - field: kolicina
    op: gte
    value: 0
```

---

## 9. Params sheet — dinamički parametri

Params sheet omogućuje komercijalisti da **mijenja rabat, maržu i prag količine
direktno u Excel tablici** — bez pristupa konfiguraciji ili kodu.

### Kako postaviti Params sheet

U `<supplier>_postavke.xlsx` (ista Excel datoteka koja sadrži artikle):
1. Dodaj novi sheet i nazovi ga točno `Params` (s velikim P)
2. Kreiraj stupce: `Parametar`, `Kategorija`, `Brand`, `Vrijednost`
3. Unesi retke prema primjeru ispod

### Format Params sheeta

```
| Parametar         | Kategorija | Brand | Vrijednost |
|-------------------|------------|-------|------------|
| rabat_nabavna     |            |       | 5          |  ← 5% rabat za sve
| rabat_nabavna     | Igračke    |       | 8          |  ← 8% za kategoriju Igračke
| rabat_nabavna     |            | LEGO  | 10         |  ← 10% za brand LEGO
| marza_preporucena |            |       | 12         |  ← 12% marža za sve
| kolicina_prag     |            |       | 3          |  ← qty ≤ 3 → prikaži kao 0
```

**Prioritet:** brand+kategorija > brand > kategorija > default za sve

### YAML konfiguracija za Params sheet

```yaml
params_lookup:
  kategorija_field: kategorija1     # koje interno polje sadrži kategoriju
  brand_extract:                    # kako izvući brand iz specifikacije
    field: specifikacija
    label: "Brand"
    delimiter: "§"
  # Alternativa (brand kao zasebno mapiranje): brand_field: brand

field_mapping:
  nabavna_cijena:
    source: "VPC"
    transforms:
      - type: dynamic_param
        param: rabat_nabavna          # naziv retka u Params sheetu
        transform: apply_discount     # koja transform funkcija se primjenjuje
        param_key: discount_pct       # pod kojim kwarg-om
        default: 0                    # fallback ako Params sheet ne postoji
      - type: localize_decimal
        decimals: 2
```

### Važne napomene

- Sheet se mora zvati **točno** `Params` (s velikim P)
- Kategorija matching je **case-sensitive** — provjeri točan naziv u feedu
- U dry-run modu, Params sheet se čita iz lokalne kopije `data/<country>/<supplier>_postavke.xlsx`
- Ako Params sheet ne postoji, `dynamic_param` koristi `default` vrijednost iz YAML-a

---

## 10. Korak 5 — Kreiranje adaptera

Svaki dobavljač treba adapter u `adapters/<naziv>.py`. U 90% slučajeva to je
minimalan fajl koji delegira na fetcher infrastrukturu:

```python
# adapters/supplier_name.py
"""supplier_name adapter — delegates to the configured fetcher."""

from typing import Any
from adapters.base import BaseAdapter


class supplier_nameAdapter(BaseAdapter):
    """Fetches the supplier_name XML feed from HTTP."""

    def fetch(self) -> list[dict[str, Any]]:
        """Download and parse the supplier_name product feed."""
        from fetchers import get_fetcher
        return get_fetcher(self.config).fetch()
```

**Konvencija naziva klase:** `<Naziv>Adapter` (naziv_dobavljača.capitalize() + "Adapter")
- `supplier_name.py` → `supplier_nameAdapter`
- `supplier_name.py` → `supplier_nameAdapter` (za sve-caps nazive: `supplier.upper() + "Adapter"`)
- `samsung.py` → `SamsungAdapter`

**Registracija adaptera** u `adapters/__init__.py`:
```python
from adapters.supplier_name import supplier_nameAdapter   # dodaj ovu liniju
```

---

## 11. Korak 6 — Testiranje

### Korak 6a — Dry-run bez postavke.xlsx

```bash
python main.py --supplier supplier_name --dry-run
```

Što se dogodi:
- Fetch: preuzima live feed od dobavljača
- Transform: primjenjuje sve transformacije
- Validate: validira redove
- Merge: nema lokalnog `data/supplier_name_postavke.xlsx` → svi artikli su "novi"
- Sprema: `data/raw/supplier_name/supplier_name_dry_run.xlsx` (tablica s nezaključanim artiklima)

**Provjeri u outputu:**
1. Ima li razumnog broja redova (usporedi s brojem artikala u feedu)?
2. Jesu li nazivi ispravni (nema viška whitespace, ispravna slova)?
3. Jesu li cijene razumne (nabavna > 0, preporučena > nabavna)?
4. Jesu li decimale s zarezom (`"17,84"`, ne `"17.84"`)?
5. Je li `Količina` broj (100 ili 0), ne string (`"DA"`)?
6. Je li `ŠifraOriginal` ispravno popunjen (jedinstven za svaki artikl)?
7. Ima li slika (`Slika1` nije prazno)?
8. Je li `Specifikacija` u formatu `"Brand:X§Neto težina:Y"`?
9. Postoje li `Kategorija1` vrijednosti?
10. Nema li NULL ili praznih vrijednosti tamo gdje ne smije biti?

### Korak 6b — Dry-run s lokalnim postavke.xlsx

Kreiraj `data/supplier_name_postavke.xlsx` s nekoliko artikala koji postoje u feedu
(ručno popuni `ŠifraOriginal` i `ZakljucajArtikl = x` za par redova).

```bash
python main.py --supplier supplier_name --dry-run
```

**Provjeri:**
- Zaključani artikli su u outputu?
- Statična polja zaključanog artikla nisu promijenjena?
- Dinamička polja (cijena, količina) zaključanog artikla SU ažurirana?
- Novi artikli (koji su u feedu ali ne u postavke.xlsx) su dodani kao nezaključani?

### Korak 6c — Dry-run s Params sheetom

Dodaj "Params" sheet u `data/supplier_name_postavke.xlsx`:
```
| Parametar         | Kategorija | Brand | Vrijednost |
| rabat_nabavna     |            |       | 5          |
| marza_preporucena |            |       | 12         |
| kolicina_prag     |            |       | 3          |
```

Pokreni dry-run i provjeri:
- Nabavna cijena = VPC × 0.95 (5% rabat)?
- Preporučena = VPC × 0.95 × 1.12 × 1.25?
- Artikli s količinom ≤ 3 imaju Količina = 0?

### Checklist prije produkcijskog runa

```
□ Dry-run završava bez grešaka
□ Log ne pokazuje > 0% nevaljanih redova (logs/supplier_name/)
□ Broj redova u outputu odgovara broju u feedu (±5%)
□ Nabavna cijena > 0 za sve artikle
□ Preporučena cijena > nabavna cijena (logično)
□ Decimale su s zarezom ("17,84") u svim cjenovnim stupcima
□ Količina je cijeli broj (100 ili 0, ne 100.0 ili "DA")
□ Slika1 ima URL za barem 80% artikala
□ Specifikacija ima "Brand:X" segment
□ EAN je string, ne integer (provjeri ima li vodeće nule gdje treba biti)
□ Kategorija1 nije prazna
□ ŠifraOriginal je jedinstven (nema duplikata)
□ Nema redaka s ŠifraOriginal = null ili ""
```

---

## 12. Česti problemi

### Problem: Cijene su 0 ili null

**Simptom:** U outputu su Nabavna cijena = 0 ili prazno.

**Uzroci i rješenja:**

1. **Decimalni separator je zarez u feedu, ali transform čita kao string:**
   XML: `<VPC>17,84</VPC>` → Polars ne može castati `"17,84"` u Float64 → null
   **Rješenje:** Dodaj `decimal_cleanup` ISPRED numeričkih transformacija:
   ```yaml
   field_mapping:
     nabavna_cijena:
       source: "VPC"
       transforms:
         - type: decimal_cleanup   # "17,84" → "17.84"
         - type: price_margin
           margin_pct: 10
         - type: localize_decimal
           decimals: 2
   ```

2. **Pogrešan path u field_mapping:**
   XML ima `<Price><Net>17.84</Net></Price>` ali config kaže `"Price"` (ne `"Price.Net"`)
   **Rješenje:** Korigiraj na `"Price.Net"`

3. **Filter izbacuje sve:**
   Filtar `nabavna_cijena op: gt value: 0` odbacuje redove gdje je cijena null ili 0.
   Provjeri u logu `rows_after_filter` — ako je 0, problem je u filtru.

### Problem: Decimalni separator je točka umjesto zareza

**Simptom:** U outputu piše `"17.84"` umjesto `"17,84"`.

**Uzrok:** Nedostaje `localize_decimal` na kraju transform chain-a.

**Rješenje:**
```yaml
field_mapping:
  nabavna_cijena:
    source: "cijena_iz_feeda"
    transforms:
      - type: price_margin
        margin_pct: 10
      - type: localize_decimal     # ← ovo nedostaje
        decimals: 2
```

### Problem: Zaliha je "True"/"False" string umjesto broja

**Simptom:** U stupcu Količina piše `"True"` ili `"False"` ili `100.0`.

**Uzrok:** `map_value` nije konfiguriran ili koristi pogrešne ključeve.

**Rješenje:**
```yaml
field_mapping:
  kolicina:
    source: "zaliha"
    transforms:
      - type: map_value
        mapping:
          "DA": 100
          "NE": 0
          "True": 100      # dodaj ako feed šalje "True"/"False"
          "False": 0
        on_missing: 0
```

**Ako feed šalje boolean (Python `True`/`False`):** Provjeri u raw rowima što
parser vraća — može biti da treba `"1"/"0"` ili `"true"/"false"` (malo slovo).

### Problem: Slike su prazne iako postoje u feedu

**Simptom:** Slika1..Slika10 su prazni u outputu.

**Uzroci:**

1. **Pogrešan path za slike:**
   XML: `<Imgs><img>url</img></Imgs>` ali config kaže `"Imgs.URL"` (pogrešan tag)
   **Rješenje:** Provjeri točan nested path — npr. `Imgs.img` s `split_list`

2. **Feed šalje jednu sliku kao string, ne listu:**
   `split_list` normalizira string u jednočlanu listu — ali samo ako je value string.
   Provjeri što parser vraća za `Imgs.img` tag.

3. **Lista slika u drugom tagu:**
   supplier_name ima i `<Slike>url1;;;url2</Slike>` kao alternativu `<Imgs>`.
   **Rješenje:** Provjeri koji tag je pouzdan izvor i koristi `split_list` s delimiterom.

### Problem: Opis je kratak ili prazan

**Simptom:** Opis ima samo prvih 50-100 znakova ili je potpuno prazan.

**Uzroci:**

1. **CDATA tag:** XML ima `<Dolgi_opis><![CDATA[...]]></Dolgi_opis>` — lxml to čita
   ispravno, ali provjeri da parser ne truncira

2. **Pogrešan tag:** Feed ima `<kratki_opis>` i `<dugacki_opis>`, a config mapira
   `<kratki_opis>` → **Rješenje:** Promijeni na pravi tag

3. **HTML entiteti:** Opis ima `&amp;`, `&lt;` itd. — odluči hoćeš li ih ukloniti
   ili ostaviti (ekupi.hr platform može to prikazivati ispravno)

### Problem: Specifikacija nema sve segmente

**Simptom:** Specifikacija ima samo `"Brand:LEGO"` ali nedostaju Težina itd.

**Uzroci:**

1. **Prazan tag u feedu:** `<teza_neto></teza_neto>` → spec_builder preskače prazne
   — ovo je ispravno ponašanje, ne bug

2. **Pogrešan tag u items.source:** `source: "weight"` ali XML tag je `<teza_neto>`
   **Rješenje:** Provjeri i korigiraj naziv taga

3. **Decimalna točka vs. zarez:** `<teza_neto>3,20</teza_neto>` ostaje kao `"3,20"`
   u specifikaciji — ovo je ispravno (europski format u specifikaciji je u redu)

### Problem: Duplikati u tablici postavki

**Simptom:** Nakon svakog runa se dodaju novi redovi za iste artikle.

**Uzrok:** ŠifraOriginal se čita iz Excela kao float (`969837.0`) ali feed daje string
(`"969837"`) → JOIN ne pronalazi match → svaki run dodaje novi red.

**Rješenje:** Merger automatski normalizira (uklanja `.0`), ali provjeri da:
- `ŠifraOriginal` stupac u Excelu nije formatiran kao broj s decimalama
- Feed zaista šalje šifru kao string, ne integer

Privremeno rješenje: otvori `postavke.xlsx`, formatiraj stupac `ŠifraOriginal`
kao "Text" i izbrisi lažne duplikate.

### Problem: dynamic_param koristi uvijek YAML default

**Simptom:** Params sheet postoji ali pipeline ignorira vrijednosti.

**Uzroci:**

1. **Sheet ima pogrešno ime:** Mora se zvati točno `Params` (s velikim P)

2. **Pogrešna zaglavlja stupaca:** Moraju biti točno `Parametar`, `Kategorija`, `Brand`, `Vrijednost`

3. **`params_lookup` nije u YAML-u:** Bez `params_lookup` sekcije, pipeline ne
   zna odakle izvući brand/kategoriju za matching

4. **Kategorija se ne poklapa:** Kategorija u Params sheetu je `"Igračke"` ali
   u feedu dolazi `"igračke"` (malo slovo) — matching je case-sensitive!
   **Rješenje:** Provjeri točan naziv kategorije u feedu i korigiraj u Params sheetu

### Problem: Pipeline se prekida s "PipelineAborted"

**Simptom:** Pipeline se prekida i piše "X% of rows invalid".

**Rješenje:**
1. Otvori CSV log: `logs/supplier_name/<naziv>_errors_<timestamp>.csv`
2. Pronađi koji field i koje rule se ponavljaju
3. Najčešće:
   - `sifra_original: not_null_or_empty` → feed ima redove bez šifre (filtriraj ih)
   - `nabavna_cijena: number_gt_0` → cijene su null (decimal_cleanup problem)
   - `naziv: length_2_500` → nazivi su prekratki ili prdugi (trim, truncate)
4. Ispravi field_mapping ili dodaj filtar koji izbacuje problematične redove prije validacije
