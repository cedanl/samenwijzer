# Coverage-gatenlijst Digitale Gids — geleverde documenten vs. Gids-inhoud

**Datum:** 2026-12-10 · **Bron:** `~/Downloads/laatste_documenten_samenwijzer/` (5 instellingen)
**Doel:** naast de afbakening (allowlist) vastleggen wat van de geleverde "laatste versies" wél/niet
in de Gids zit. Materiaal voor de tussenrapportage. **Geen persoonsnamen** (bewuste PII-lijn).

## Niveau van deze check

- **OER-opleidingen (crebo):** volledig vergeleken — zie de allowlist in het ontwerpdoc. Alle in de
  mappen geleverde OER-opleidingen zijn als opleiding zichtbaar in de Gids (nieuwste cohort).
- **Schooldocumenten:** op soort-niveau per instelling vergeleken (hieronder), niet bestand-voor-
  bestand op versie-hash. Een diepere versie-reconciliatie ("is de geïndexeerde versie écht de
  laatste aangeleverde?") is **niet** vanavond gedaan en staat als aanbeveling onderaan.

## Structurele gaten (bewust, ter info voor de stuurgroep)

1. **Geen losse OER-bestanden geleverd door Deltion, Graafschap en KWI College.** Hun OER-opleidingen
   in de Gids leunen op eerder (publiek) opgehaalde OER-teksten; Graafschap leverde de OER als twee
   cluster-`.docx`'s (ICT & Mediavormgeving), KWI College gebruikt examenplannen i.p.v. een OER.
2. **Deltion Verpleegkunde:** aangeleverd als nieuw crebo **27145**, maar **zonder OER-bestand**
   (alleen examenplan/studiegids/curriculum/examenreglement). De Gids toont Verpleegkunde daarom als
   bestaand crebo **25655** (cohort 2025). Follow-up: 27145 als OER opnemen zodra beschikbaar.
3. **Curio 27139/27140** (Allround/Leidinggevende facilitaire dienstverlening): wel in
   examenreglement/NML, **geen OER** in de map → niet als OER-opleiding zichtbaar.
4. **Niet-ingestbare aanleveringen** (ingest neemt alleen pdf/html/md):
   - Graafschap: onderwijsschema `.xlsm`, examenplannen `.xlsm`, keuzedelen-overzicht `.xlsx`.
   - Deltion: keuzedeelgids PW `.docx`, `Links.docx`.
   - KWI College: module-overzicht `.xlsx`, onderwijsplan DBL `.docx`.
   - Alle instellingen: `Format Inventarisatie … .xlsx` = projectadministratie, **bewust uitgesloten**.
   - KWI College: `SLB coach namen`-PDF's = persoonsnamen, **bewust niet in de Gids** (PII).

## Schooldocumenten per in-scope instelling (soort × aantal, nu in de Gids)

- **Curio:** examenplan×28, nominale_lijn×29, bindend_studieadvies×2, begeleidingsbeleid×1,
  examenreglement×1, klachtenregeling×1, praktijkovereenkomst×1, protocol×1, schoolkosten×1,
  studentenstatuut×1, studiekeuzegids×1, veiligheidsplan×1. → breed gedekt.
- **Deltion:** studiegids×6, examenplan×6, onderwijsplan×3, keuzedelen×2, examenreglement×1,
  klachtenregeling×1, studentenstatuut×1. → **mogelijke gaten:** BPV-/stagegids en "Passend
  onderwijzen" niet als apart soort zichtbaar; controleren of die mee moeten.
- **Graafschap:** examenplan×12, keuzedelen×1, gedragscode×1, studentenstatuut×1. → OER-cluster-
  `.docx` 2026-2027: controleren of de nieuwste versie de geïndexeerde tekst is.
- **KWI College:** studentenstatuut×2, onderwijsplan×3, privacyreglement×2, begeleidingsbeleid×1,
  bindend_studieadvies×1, examenreglement×1, gedragsregeling×1, ict_reglement×1, klachtenregeling×1,
  meldcode×1, pestprotocol×1. → breed gedekt.
- **Rijn IJssel:** examenreglement×1, begeleidingsbeleid×1, klachtenregeling×1, studentenstatuut×1.
  → alleen ICT-OER + algemene docs; smal maar conform de aanlevering (1 opleiding).

## Demo-/testaccounts (ingelogde routes)

De lokale `validatie.db` heeft testaccounts gekoppeld aan een **out-of-scope** opleiding
(talland 25749). Met scope aan laadt zo'n ingelogd account geen leesbare OER. Vóór een ingelogde
demo: her-seeden met in-scope opleidingen, óf de demo op de publieke kiezer houden. (De productie-DB
kan afwijken; daar verifiëren.)

## Aanbeveling voor fase 2

Een bestand-voor-bestand versie-reconciliatie van de geleverde "laatste versies" tegen de
geïndexeerde teksten (hash-vergelijking), plus het converteren/ingesten van de nu niet-ingestbare
`.docx`/`.xlsx`/`.xlsm`-aanleveringen waar die inhoudelijk relevant zijn.
