# Česti problemi — Vodič za komercijaliste

## Artikl se ne pojavljuje u outputu

**Uzrok:** Artikl nije zaključan (`ZakljucajArtikl` nije postavljeno na `x`).

**Rješenje:** U `_postavke.xlsx` pronađi red s artiklom i postavi `ZakljucajArtikl = x`.
Novi artikli se dodaju automatski, ali se ne prikazuju dok ih komercijalist ne odobri.

---

## Cijena se vraća na staru vrijednost nakon svakog runa

**Uzrok:** `ZakljucajNabavnuCijenu` ili `ZakljucajPreporucenuCijenu` nisu postavljeni.

**Rješenje:** Postavi `ZakljucajNabavnuCijenu = x` (i/ili `ZakljucajPreporucenuCijenu = x`)
u retku artikla kako bi spriječio automatsko ažuriranje iz feeda.

---

## Količina se ne ažurira

**Uzrok:** `ZakljucajKolicinu = x` je postavljeno za taj artikl.

**Rješenje:** Ukloni `x` iz stupca `ZakljucajKolicinu` ako želiš da pipeline automatski
ažurira zalihe iz dobavljačevog feeda.

---

## Artikl je nestao iz outputa iako postoji u feedu

**Uzrok:** Najvjerojatnije je `ZakljucajArtikl` ostao prazan (ili je izbrisan).

**Rješenje:** Provjeri stupac `ZakljucajArtikl` i postavi `x` ako artikl treba biti vidljiv.

---

## Rabat/marža se ne primjenjuje kako sam postavio

**Uzrok:** Params sheet možda nije ispravno konfiguriran.

**Provjeri:**
1. Sheet se mora zvati točno `Params` (s velikim P)
2. Stupci moraju biti: `Parametar | Kategorija | Brand | Vrijednost`
3. Vrijednost mora biti broj (ne tekst)

**Prioritet lookupa:** brand+kategorija > brand > kategorija > zadana vrijednost dobavljača.
Ako si postavio rabat za kategoriju "Igračke" ali artikl nema kategoriju, primijenit će se
zadana vrijednost.

---

## Dobio sam email o novim artiklima, ali ne mogu ih naći

Novi artikli se dodaju u `_postavke.xlsx` ali nisu vidljivi u outputu dok ih ne zaključaš.
Pretraži postavke fajl po datumu dodavanja ili po `ZakljucajArtikl` = prazno.

---

## Pipeline je prekinut — što sada?

Ako dobiješ obavijest da je pipeline prekinut, najčešći razlozi su:
- **Više od 10% nevaljanih artikala** — dobavljač je promijenio strukturu feeda
- **FTP nedostupan** — problem s internetskom vezom ili FTP serverom
- **Dobavljačev feed je nedostupan** — privremeni kvar na strani dobavljača

U svim slučajevima: kontaktiraj IT ili pričekaj sljedeći automatski run.
Prethodne postavke ostaju nepromijenjene — ništa se ne briše automatski.
