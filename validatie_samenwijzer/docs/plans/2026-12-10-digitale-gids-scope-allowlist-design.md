# Ontwerp — Scope-afbakening Digitale Gids voor tussenrapportage stuurgroep

**Datum:** 2026-12-10
**Status:** ter goedkeuring
**Context:** Morgen (11-12) wordt De Digitale Gids als tussenrapportage voorgelegd aan de
stuurgroep; eind januari/februari valt het besluit over financiering fase 2. Afspraak met de
deelnemende instellingen (bevestigd in *Presentatie kickoff vervolg SamenWijzer*, slide 10): de
Gids toont in deze fase **1 of 2 opleidingen per instelling, met alle beschikbare gegevens over
die opleiding(en)**. De instellingen hebben zélf hun opleidingen geselecteerd en de documenten
aangeleverd in `~/Downloads/laatste_documenten_samenwijzer/`.

## Intent & waarom

De Gids bevat nu 11 instellingen en honderden opleidingen (o.a. volledige publieke fetches van
Deltion, Rijn IJssel, Landstede). Voor de tussenrapportage moet hij **uitsluitend** de door de
instellingen geleverde opleidingen tonen. Al het overige moet **tijdelijk, omkeerbaar** verborgen
worden — fase 2 breidt later weer uit. De map met geleverde documenten is de **bron van waarheid**.

## Goals

- De publieke opleidingskiezer, de vrije-tekst-match, de intake-instellingenlijst én de ingelogde
  student/mentor-weergave tonen **alleen** de in-scope opleidingen.
- Per in-scope opleiding (crebo) alléén het **nieuwste cohort** ("nieuwe lichting wint, oude valt").
- Volledig **omkeerbaar** zonder data-ingreep: één vlag uit of commit terug = alles weer zichtbaar.
- Live op Fly (`digitale-gids`) vóór de presentatie.

## Non-goals

- Geen her-ingest / geen nieuwe OER's toevoegen vanavond (coverage-gaten → gatenlijst, zie onder).
- Geen wijziging aan `validatie.db` (de allowlist filtert in code; DB blijft ongemoeid).
- Geen wijziging aan de instelling-registry (`instellingen.py` — seed-volgorde-invariant).

## Anti-goals (wat dit een mislukking maakt, ook al "werkt" het)

- Een niet-scope opleiding/instelling die tóch opduikt in welke route dan ook tijdens de demo.
- Persoonsnamen/e-mails van de aangeleverde contactlijsten die ergens terechtkomen (PII — de
  "SLB coach namen"-PDF's van KWI College staan bewust niet in de Gids; dat blijft zo).
- Een gebroken build/deploy vlak voor de presentatie.

## Constraints

- **Geen business logic in `app_fastapi/`**; DB alleen via `db.py`; afhankelijkheden via `AppDeps`.
- `validatie.db` + `data/skills` zitten in het Fly-image → live zetten vereist een **redeploy**
  (bouwt een nieuw image met de code). Deploy gebeurt alleen na Ed's expliciete "ja".
- Eén Fly-machine, server-side sessies (ongewijzigd).
- Werk op een branch; de ongerelateerde dirty files op `main` (../AGENTS.md, .env.example,
  gebruikers.txt, CONTEXT*.md, losse oeren/*.pdf) **nooit** stagen.

## Scope — de autoritatieve allowlist

Afgeleid uit de geleverde mappen (crebo's), per instelling. Zichtbaar = `(instelling, crebo)` in
deze lijst **én** cohort == nieuwste cohort dat voor die (instelling, crebo) in de DB staat.

| Instelling (key) | Opleiding(en) | In-scope crebo's |
|---|---|---|
| `curio` | Brood & banket + Keuken/Hospitality | 25614, 25742, 25797, 27052, 27053, 27054, 27056, 27057, 27059, 27060, 27061, 27062, 27063, 27065, 27066, 27136, 27137, 27138 |
| `deltion` | Pedagogisch Werk ×2 + Verpleegkunde | 23285, 25696, 25655 |
| `graafschap` | ICT & Mediavormgeving | 25633, 25998, 25999, 27015, 27016, 27110 |
| `kwic` | Werkvoorbereider fabricage + PB maatschappelijke zorg | 25122, 25779 |
| `rijn_ijssel` | ICT Support & Systems | 27015, 27016 |

**Verborgen:** alle overige instellingen (`aeres`, `davinci`, `talland`, `utrecht`, `landstede`,
`nijmegen`) en alle niet-genoemde crebo's binnen de 5 behouden instellingen.

**Besliste punten (door Ed, 10-12):**
- Aanpak = config-allowlist in code (niet DB-vlag). Overal dichttimmeren. Verbergen eerst +
  gatenlijst.
- **Verpleegkunde** = bestaande OER crebo `25655` tonen. De map levert Verpleegkunde als nieuw
  crebo `27145` maar **zonder OER-bestand** (alleen examenplan/studiegids/curriculum), dus de regel
  "nieuwe lichting wint" vuurt hier niet; 25655 blijft de getoonde Verpleegkunde-OER.
- **Curio 27139/27140** (facilitaire dienstverlening): géén OER in de map → geen OER-opleiding,
  valt buiten scope (dit was geen echte coverage-gap).
- "Nieuwste cohort wint" is mijn interpretatie van "nieuwe lichting gebruiken, oude laten vallen";
  de nieuwste cohorten uit de map (Curio 2025/2026, Rijn IJssel 2025) zitten al in de DB.

## Approaches (overwogen)

- **A — DB-vlag (`geindexeerd=0`) omzetten.** Snelst, geen code. Verworpen: een her-ingest of de
  beheer-UI zet het stil terug; dekt de instellingenlijst en ingelogde routes niet; prod-row-id's
  kunnen afwijken; minder reviewbaar.
- **B — config-allowlist in code (GEKOZEN).** Expliciete witte lijst `(instelling-key → crebo's)`
  achter een `AppDeps`-vlag, toegepast op alle leespoorten. Robuust (overleeft her-ingest, werkt op
  crebo i.p.v. row-id dus prod-onafhankelijk), reviewbaar, omkeerbaar via vlag/commit. DB ongemoeid.
- **C — instelling uit de registry halen.** Verworpen: breekt seed-volgorde + guard-tests.

## Implementatie (hoofdlijnen — detail volgt in het plan)

1. **`src/validatie_samenwijzer/scope.py`** (nieuw, pure module, testbaar):
   - `ZICHTBARE_OPLEIDINGEN: dict[str, frozenset[str]]` = de allowlist hierboven.
   - Helper die, gegeven OER-rijen (met instelling-key + crebo + cohort), filtert op in-scope
     crebo én nieuwste cohort per (key, crebo). Mapping `display_naam → key` via de
     instelling-registry (`instellingen.py`), die beide velden kent.
   - Een per-id check (voor losse oer_ids) die ook de nieuwste-cohort-regel toepast.
2. **`AppDeps`** (`app_fastapi/deps.py`): veld `scope_actief: bool` (default `True`), gelezen in
   `uit_env()` uit env `SCOPE_ACTIEF` (afwezig → True). De globale uit-schakelaar / makkelijke revert.
3. **Gates** (filter alleen toepassen als `deps.scope_actief`):
   - `data.opleidingen_boom` — publieke kiezer.
   - `data.kiesbare_oers` — vrije-tekst-match-input.
   - `data.geldige_oer_ids` — /api/kies-poort (weigert out-of-scope id's).
   - `main._instellingen()` — intake-instellingenlijst → alleen in-scope instellingen.
   - `main._context()` — centraal punt voor alle contextladingen; out-of-scope oer_ids vallen weg,
     student/mentor krijgt dan een nette "geen leesbare OER"-situatie (bestaande `oer_onleesbaar`).
   De drie data.py-functies krijgen de `scope_actief`-vlag mee vanuit de route (geen module-global).
4. **Demo-accounts**: verifiëren dat de student/mentor-testaccounts (`gebruikers.txt`, seed) aan
   in-scope OER's hangen; zo niet, melden (niet stilletjes herzaaien).

## Tests (lokaal — geen CI-gate in dit subproject)

Eén test per poort: kiezer-boom bevat geen verborgen instelling/opleiding; `kiesbare_oers` en
`geldige_oer_ids` weigeren out-of-scope; intake-instellingenlijst bevat alleen de 5; `_context`
laat een out-of-scope oer_id vallen; nieuwste-cohort-regel laat oude cohorten weg. Plus een test
dat `scope_actief=False` alles weer toont (revert-garantie). Bestaande suite blijft groen.

## Coverage-gatenlijst (uitgesteld — materiaal voor de tussenrapportage)

Wordt als aparte notitie opgeleverd (per instelling), o.a.: Deltion/Graafschap/KWI College leverden
geen losse OER-bestanden (OER's in de Gids komen uit publieke bron); Verpleegkunde nieuw crebo 27145
nog zonder OER; niet-ingestbare aanleveringen (`.docx`/`.xlsx`/`.xlsm` examenplannen, keuzedeelgids,
onderwijsplan); oudere documentversies t.o.v. de geleverde "laatste versies". Geen persoonsnamen.

## Rollout

1. Branch vanaf `main` (geen dirty files stagen). Back-up `data/validatie.db` voor de zekerheid
   (hoewel B de DB niet raakt).
2. Code + tests; `ruff check/format` + `pytest` lokaal groen; `ty check`.
3. **Lokale UI-smoke** (verplicht): app op :8504, kiezer-cascade + vrije tekst + een in-scope en een
   out-of-scope poging + één ingelogd account doorlopen (headless-Chromium-script uit geheugen).
4. PR via `gh pr create`; self-review; mergen via `gh api -X PUT .../merge -f merge_method=squash`.
5. **Deploy na Ed's expliciete "ja"** (classifier-blokkade → zelf opnieuw proberen, Ed niet laten
   typen): `flyctl deploy -a digitale-gids --remote-only` vanuit repo-root. Daarna prod-smoke.
6. **Revert-pad:** `SCOPE_ACTIEF=0` (+ redeploy) of de PR terugdraaien → alles weer zichtbaar.

## Wat aan de bouwer wordt overgelaten

Exacte signaturen/plaatsing van de helpers, de precieze `display_naam → key`-mapping, en de vorm
van de graceful "geen in-scope OER"-afhandeling in de ingelogde routes — binnen bovenstaande kaders.
