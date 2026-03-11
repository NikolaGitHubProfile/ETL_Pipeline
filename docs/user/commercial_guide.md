# Korisnički vodič — ETL Pipeline za ekupi.hr

Ovaj dokument objašnjava kako funkcionira ETL pipeline i kako upravljati artiklima
putem tablice postavki — **bez pristupa kodu ili serverima**.

Namijenjen je komercijalistima koji svakodnevno rade s tablicama postavki.

---

## Što pipeline radi

Pipeline je automatiziran program koji svaki dan (ili češće) preuzme cjenik od
dobavljača, preračuna cijene, i ažurira tablicu na serveru. Vi kontrolirate koji
artikli idu na ekupi.hr i koje vrijednosti su zaštićene od automatskih izmjena.

---

## Gdje se nalaze fajlovi

Na internom FTP serveru svaki dobavljač ima svoju mapu:

```
/msan/
    msan_postavke.xlsx    ← tablica postavki (VI UREĐUJETE)
    msan.xlsx             ← finalni output za ekupi.hr (auto-generiran)


```

Spojite se na interni FTP server i otvorite `postavke.xlsx` za željenog dobavljača.

---

## Tablica postavki — stupci

Tablica ima dva dijela: **lock stupci** (lijevo) i **podaci artikla** (desno).

### Lock stupci

| Stupac | Što radi |
|---|---|
| `ŠifraOriginal` | Dobavljačeva šifra — **ne mijenjati!** Ovo je ključ koji veže red na dobavljačev artikl. |
| `ZakljucajArtikl` | Upišite `x` da se artikl pojavi u finalnom outputu. Prazno = ne pojavljuje se. |
| `ZakljucajKolicinu` | Upišite `x` da količina ne bude ažurirana automatski. |
| `ZakljucajNabavnuCijenu` | Upišite `x` da nabavna cijena ne bude ažurirana automatski. |
| `ZakljucajPreporucenuCijenu` | Upišite `x` da preporučena cijena ne bude ažurirana automatski. |
| `ZakljucajDaneDobavljivosti` | Upišite `x` da rok dobavljivosti ne bude ažuriran automatski. |

### Podaci artikla

Stupci od `Šifra` nadalje sadrže podatke koji idu u output: naziv, opis, cijene,
kategorije, slike itd.

Stupci **Oznaka1**, **Oznaka2**, **Oznaka3** su vaše slobodne bilješke — pipeline
ih nikad ne mijenja za postojeće artikle.

---

## Kako zaključati artikl (odobriti za prikaz)

1. Otvorite `postavke.xlsx` za željenog dobavljača
2. Pronađite red s artiklom (tražite po ŠifraOriginal ili Naziv)
3. U stupac **ZakljucajArtikl** upišite slovo `x` (malo x)
4. Pohranite fajl i uploadajte ga na FTP

Artikl će biti uključen u sljedeći finalni output koji se generira.

---

## Što se zaštićuje kad je artikl zaključan

**Statična polja** (Naziv, Opis, Kategorije, Slike, Oznake) — **NE prepisuju se** iz feeda.
Vi ste ih jednom podesili i pipeline ih neće dirati.

**Dinamična polja** (Nabavna cijena, Preporučena cijena, Količina, Dobavljivost) — **jesu ažurirana** automatski, jer se mijenjaju kod dobavljača.

Da biste zaštitili i dinamično polje, upišite `x` u odgovarajući `Zakljucaj*` stupac.

**Primjer:** Dogovorili ste fiksnu nabavnu cijenu s dobavljačem:
1. Stavite `x` u `ZakljucajArtikl`
2. Stavite `x` u `ZakljucajNabavnuCijenu`
3. Ručno upišite željenu cijenu
4. Pipeline više neće mijenjati tu cijenu

---

## Novi artikli — što se događa

Kad dobavljač počne slati novi artikl:

- Pipeline ga automatski **doda** u tablicu s praznim lock stupcima
- Artikl **ne pojavljuje se** u finalnom outputu — ekupi.hr ga ne vidi
- Vi pregledate artikl i, ako je prikladan, stavite `x` u `ZakljucajArtikl`

Neki dobavljači su postavljeni da novi artikli **automatski** dobivaju `x` — pitajte
developera koji dobavljači imaju tu postavku (`auto_lock_new_products`).

---

## Artikli koje dobavljač više ne šalje

Kad dobavljač prestane slati artikl:

- Artikl **ostaje** u vašoj tablici zauvijek — nikad se ne briše automatski
- Ako je bio zaključan, ostaje u outputu s posljednjim poznatim podacima
- Vi odlučujete što učiniti: ostaviti, deaktivirati, ili ukloniti ručno

---

## Params sheet — dinamički parametri

**Params sheet** je drugi sheet u `postavke.xlsx` (kartica `Params`). Možete mijenjati
poslovne parametre — rabat, maržu, prag zalihe — bez IT-a.

### Format

| Parametar | Kategorija | Brand | Vrijednost |
|---|---|---|---|
| rabat_nabavna | | | 5 |
| rabat_nabavna | Igračke | | 8 |
| rabat_nabavna | | LEGO | 10 |
| marza_preporucena | | | 12 |
| kolicina_prag | | | 3 |

### Značenje redaka

- **`rabat_nabavna` bez kategorije/branda** → 5% rabat za sve artikle
- **`rabat_nabavna` s kategorijom `Igračke`** → 8% za Igračke (nadjačava 5%)
- **`rabat_nabavna` s brandom `LEGO`** → 10% za LEGO (nadjačava kategorijsku i globalnu vrijednost)

Redoslijed prioriteta: **brand + kategorija > brand > kategorija > sve**

### Dostupni parametri

| Parametar | Opis |
|---|---|
| `rabat_nabavna` | Rabat koji se oduzima od dobavljačeve cijene (%) |
| `marza_preporucena` | Marža za preporučenu prodajnu cijenu (%) |
| `kolicina_prag` | Artikli s količinom ≤ ovom broju prikazuju se kao 0 (nedostupno) |

Ako sheet ne postoji ili parametar nije naveden, koristi se defaultna vrijednost
iz konfiguracije (definira developer).

### Napomena o kategorijama

Kategorija u Params sheetu mora se **točno podudarati** s kategorijom iz dobavljačevog
feeda — uključujući velika/mala slova. Ako ne znate točan naziv, pitajte developera
ili pogledajte stupac `Kategorija1` u tablici artikala.

---

## Email obavijesti

Pipeline može automatski slati email obavijesti o važnim poslovnim događajima.

### Što možete dobiti

- **Novi artikli** — kad dobavljač pošalje artikle kojih još nema u tablici
- **Nestali artikli** — kad zaključani artikl nestane iz dobavljačevog feeda
- **Promjene cijena** — kad se nabavna ili preporučena cijena promijeni za više od X%
- **Nestanak zalihe** — kad količina zaključanog artikla padne na 0

### Kako uključiti

Obratite se developeru da doda vašu email adresu i odabere koje događaje pratiti.
Konfigurira se po dobavljaču — možete imati različite postavke za Apollo i MSAN.

---

## Česti scenariji

### "Artikl se ne pojavljuje na ekupi.hr"

Provjerite stupac `ZakljucajArtikl` — mora biti `x`. Ako je prazno, artikl neće
biti u outputu bez obzira na ostale podatke.

### "Cijena se vraća na staru vrijednost"

Pipeline prepisuje cijene pri svakom runu. Da biste zadržali svoju:
1. Stavite `x` u `ZakljucajNabavnuCijenu` ili `ZakljucajPreporucenuCijenu`
2. Upišite željenu cijenu u odgovarajući stupac

### "Promijeni li naziv/opis ali se vraća"

Za statična polja (naziv, opis, kategorije, slike) dovoljno je:
1. Staviti `x` u `ZakljucajArtikl`
2. Promijeniti naziv/opis

Statična polja su automatski zaštićena čim je artikl zaključan.

### "Dobavljač je poslao krivi podatak"

1. Popravite vrijednost ručno u tablici
2. Zaključajte odgovarajući stupac da bi vaša vrijednost ostala
3. Obavijestite developera da ispravi konfiguraciju

---

## Što NE mijenjati

- **Stupac `ŠifraOriginal`** — promjena će stvoriti duplikat ili izgubiti vezu s artiklom
- **Nazive stupaca u zaglavlju** — pipeline čita prema točnim nazivima
- **Naziv Params sheeta** — mora se zvati točno `Params`
- **Format cijena** — koristite zareze za decimale (`17,84`), ne točku

---

## Dodavanje novog dobavljača

Dodavanje novog dobavljača zahtijeva razvojni rad. Kontaktirajte developera s:

1. Dokumentacijom API-ja ili primjerom XML/JSON feeda
2. Formulama za preračun cijene (rabat, marža, PDV)
3. Pravilima kategorizacije
4. Vašom email adresom za obavijesti

Tehnički vodič za developere: `docs/adding_a_supplier.md`
