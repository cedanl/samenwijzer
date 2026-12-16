# Deltion: studiegids als OER + nieuwe-cohort-opleidingen (VP + PW)

Datum: 2026-12-15 · Status: **VP + PW live op prod** (PW als documents-only opleidingen, besluit Ed 15-12)

## Intentie & waarom
Deltion levert geen document met de titel "OER"; hun leidende onderwijsdocument heet **studiegids**
(Verpleegkunde) of is per opleiding vernoemd (Pedagogisch Werk). De huidige gids toont voor deze
opleidingen een oudere **2025**-OER als leidend, terwijl de **2026-2027**-documenten er los onder
hangen (gekoppeld aan crebo 25655/23285 met lege cohort). Dat geeft verouderde/gemengde antwoorden
voor het nieuwe cohort.

Principe (Ed, 15-12): *een oude OER hoort niet bij een nieuw cohort; de OER moet passen bij het
cohort en de geleverde documenten.* En: *bij Deltion heet de OER "studiegids" — het ís de OER, alleen
onder een andere naam.*

## Doelen
- De studiegids wordt de **leidende OER** voor het 2026-2027-cohort, **geciteerd onder zijn echte
  titel** ("Studiegids"), niet als "OER".
- VP (27145) en PW (GPM 25697, OA 25698, kinderopvang 25696) worden kiesbare opleidingen met hun
  2026-2027-documenten.
- Oudere cohorten (25655/23285, cohort 2025) blijven zichtbaar (alle cohorten).
- Additieve prod-uitrol; de 11 docent-logins en sessies blijven intact.

## Non-doelen / anti-doelen
- Geen "nep-OER"-bestand in de `oeren/`-map (zou als Deltion-levering naar Box/reconciliatie lekken).
- Landelijk KD nooit overschrijven.
- PW-kinderopvang en de oude 23285/25655-OER's niet weggooien.
- Niet generaliseren naar andere instellingen in deze pass (KWIC werkt al; alleen Deltion).

## Aanpak (gekozen)
Een geleverd bronmateriaal-document kan worden **aangewezen als de leidende OER** voor
(instelling, crebo, leerweg, cohort), met een eigen bron-label (bv. "Studiegids"). Registratie in
`oer_documenten` + kerntaken (uit de KD-fallback waar de scan zelf geen kerntaken oplevert). Dit is
de herbruikbare bouwsteen voor "geldt vaker".

Overwogen en verworpen:
- Studiegids als document onder de oude 25655/23285-OER laten → de oude OER blijft leidend (= het
  probleem).
- Placeholder/leeg OER-bestand in de map → fabricage, lekt naar Box en reconciliatie.

## Beslissingen (vastgelegd 15-12 met Ed)
- **VP** OER = `Studiegids - actief - 26 - 27145 - Mbo-Verpleegkundige (BOL).pdf` → crebo **27145**,
  BOL, cohort **2026-2027**.
- **PW** (dossier 23285 = twee opleidingen):
  - GPM = **25697** (`Gespecialiseerd pedagogisch medewerker.pdf`)
  - Onderwijsassistent = **25698** (`Onderwijsassistent.pdf`)
  - Kinderopvang = **25696** (`Pedagogisch medewerker kinderopvang.pdf`)
  - Elk de studiegids als OER.
- `Mbo-Verpleegkundige.pdf` (VP) = landelijk KD (Verzorging en Verpleging, 27145) → **niet innemen**
  (KD `27145.md` al aanwezig; landelijk KD nooit overschrijven).
- `Beroepsbeschrijving.pdf` (VP) + `Beroepsbeschrijving_*` (PW) = **informatieve** documenten.
- Uitgesloten: SLB-coach-namen (privacy), `PO - Passend onderwijzen` (privacy), `Links.docx`,
  Format-xlsx, dubbele bestanden (examenplan-dubbel, Verantwoordingsinformatie-trio = 1 uniek),
  en instellingsbrede docs die **byte-identiek** al live staan (examenreglement N26017CvB,
  studentenstatuut).
- Overige documenten onder de juiste crebo('s): examenplannen (+keuzedelen), keuzedelengids,
  BPV-informatiegidsen (BOL + Maatwerk-BBL), globale onderwijsplanning (GPM/OA), curriculum,
  opleidingsplanning, stagegids.

## Bron-labeling
De OER-slot voor deze opleidingen krijgt een echte-titel-label ("Studiegids …") i.p.v. "OER" in de
promptkop én in de citaten (juridische citatieplicht). Kleine aanpassing in `bron_catalogus`
(OER-kop / `_kop_oer`).

## KD's
Landelijk en al geladen (430 `.md`). Aanwezig voor 27145, 25696, 25697, 25698. Geen actie nodig.

## Inbox-workflow (blijvend)
Ed levert per opleiding in `~/Downloads/samenwijzer_instelling_documenten/<N. Instelling>/<Opleiding>/`.
Eenrichtings-sync naar `oeren/<inst>_oeren/_bronmateriaal/<Opleiding>/`. Eén vaste plek; geen derde
locatie.

## Uitrol (additief, prod)
- Code (scope.py, `bron_catalogus`-label, classificatie in `ingest_bronmateriaal.py`) + nieuwe
  `.md` → `flyctl deploy -a digitale-gids --remote-only`.
- DB op het Fly-volume **additief** bijwerken via `db.py`-functies op **natuurlijke sleutels**
  (geen id-SQL; lokale en prod-ids verschillen). **Geen** `--reset`, geen DB-overschrijf
  (anders verdwijnen de 11 docent-logins + sessies).
- Stale 25655/23285-documentrijen (de oude mis-attach, lege cohort) **expliciet verwijderen** op
  `bestandspad`.
- Docenten herkoppelen (additief via `seed_docent_testaccounts.py`, mapping in gitignored
  `data/docent-mapping.json`): de VP-docent → 27145; de PW-docenten → 25697 + 25698 (+ 25696).
  Daarna 11 handles + `mentor_oer`-counts verifiëren.
- Scope-allowlist `deltion` += **27145, 25697, 25698**.

## Verificatie (zoals Check 1)
- Nieuwe opleiding-context bevat de studiegids + examenplan(+keuzedelen) + curriculum + stagegids +
  KD, **géén OER-kop**, **géén 2025-tekst**; het citaat leest "Studiegids…".
- 25655-2025-context bevat **geen** 27145-document meer.
- Eén echte prod-chat met een 2026-specifieke vraag.

## Uitvoering & status (2026-12-15, live)

**VP = af en live op prod.** Uitgevoerd via een idempotente, herbruikbare bouwsteen i.p.v. een
classifier-herschrijving: `scripts/promoveer_studiegids_tot_oer.py` (dataclass `Promotie`, functie
`promoveer`, `--dry-run`). Tilt een reeds geïngest document naar `oer_documenten` + kerntaken
(KD-fallback) en hangt de bijbehorende documenten om op **bestandspad** (natuurlijke sleutel).

Resultaat (geverifieerd op prod, DB op `/data`-volume, back-up `/data/validatie.db.bak-20261215`):
- OER 27145/BOL/**2026** = de studiegids (20.880 tekens, 14 kerntaken via KD-fallback), `geindexeerd=1`;
  `resolve_oer_pad` + `laad_oer_tekst` laden de tekst (eerste regel "# Studiegids Mbo-Verpleegkundige
  BOL (crebo 27145, cohort 2026-2027)").
- 4 documenten omgehangen 25655→27145 (examenplan, examenplan-keuzedelen, curriculum, stagegids);
  onder 25655 (cohort 2025) staan **geen** 27145-documenten meer.
- Scope `deltion` += **27145** (gedeployd). De VP-docent gekoppeld aan 25655 (2025 BOL+BBL) +
  27145 (2026 BOL). 16 mentoren intact (11 docent + 5 talland).
- Bijvangst-fix: `seed_docent_testaccounts` koppelde "nieuwste cohort" terwijl `scope` sinds #325
  álle cohorten teruggeeft (stale docstring + test, geen CI-gate). Rechtgezet naar **alle cohorten**.

**PW = af en live als documents-only opleidingen (besluit Ed 15-12).** Alle drie de PW
"opleiding-vernoemde" PDF's blijken bij tekst-extractie **landelijke kwalificatiedossier-profielen**
("Profiel van kwalificatiedossier: Pedagogisch Werk 23285 » Onderwijsassistent 25698 / Pedagogisch
medewerker kinderopvang 25696 / Gespecialiseerd pedagogisch medewerker", Penvoerder Sectorkamer),
**geen** Deltion-studiegidsen — en er zit **geen** bestand met "studiegids" in de naam in de PW-map.
PW heeft dus **geen geleverde studiegids/OER**. Ed koos: GPM (25697) en OA (25698) als **aparte
documents-only opleidingen** — beantwoord op basis van de aanwezige documenten + het landelijke KD,
zonder verzonnen OER.

Uitgevoerd via herbruikbare bouwsteen `scripts/maak_documenten_only_opleiding.py` (idempotent,
`--dry-run`): een OER-*anker* met een **niet-bestaand** bestandspad (lege OER-tekst → KD-fallback →
de chat toont de "geen leesbare OER"-melding en antwoordt op KD + documenten; géén nep-OER-bestand),
kerntaken uit het landelijke KD (11), en de dossier-documenten **additief gekopieerd** onder de nieuwe
crebo (volledige-rij-kopie, neemt `geindexeerd`/`gereviewd` over; crebo/leerweg=''/cohort overschreven).
Resultaat op prod: 25697 + 25698 kiesbaar onder Deltion BOL 2026, elk 9 documenten in context (eigen
globale onderwijsplanning + gedeelde niveau-4-docs: examenplan(+keuzedelen), keuzedelengids, 2× BPV +
3 instellingsbreed), **geen** kruis-lek tussen GPM/OA, **geen** verzonnen OER-citatie. PW-docenten
gekoppeld aan 25697 + 25698. Scope `deltion` += 25697, 25698.

**Label-polish open.** De bron toont nu nog "OER …" (de bron-`titel` in `bron_catalogus`), niet
"Studiegids …". De studiegids-tekst zelf begint met "# Studiegids Mbo-Verpleegkundige …", dus de
AI citeert in de praktijk de echte titel; de interne kop blijft "OER". Een echte per-OER-labeling
vraagt plumbing (kolom/brontype → loader → `OerInvoer` → `_kop_oer`/bron-titel) en is bewust
uitgesteld (kosten/risico vlak voor de test).

## Open / later (niet in deze pass)
- **Nieuwe PW-documenten in de inbox** (globale onderwijsplanning, BPV-gidsen, beroepsbeschrijvingen
  van 15-12) zijn **nog niet geïngest**; de documents-only opleidingen gebruiken nu de al-geïngeste
  dossier-documenten. Verse levering → `ingest_bronmateriaal.py` + opnieuw `maak_documenten_only…`.
- Curio 27139/27140 (Allround + Leidinggevende facilitaire dienstverlening): geen OER én geen KD →
  buiten scope tot er een levering is.
- Een mismatch-detector (oud-cohort-OER vs nieuwere levering) als los vangnet, bovenop het
  leverings-reconciliatierapport.
