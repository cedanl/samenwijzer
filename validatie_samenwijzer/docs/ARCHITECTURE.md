# Architectuur & operationele referentie

Diepe referentie voor `validatie_samenwijzer`. `CLAUDE.md` houdt de dagelijkse essentials +
invarianten; dit bestand bevat de volledige module-rollen, datapipelines en multi-machine-workflow.

> **Frontend-status (juni 2026)**: de Streamlit-frontend (`app/`) is **geretired**; `app_fastapi/`
> (poort 8504) is DE frontend. De Python-kern (`chat.py`, `db.py`, `_ai.py`, `auth.py`) is gedeeld
> en UI-vrij. Een enkele verwijzing naar `app/`/`st.session_state` markeert bewust de geretirede
> Streamlit-laag. Spec/plan: `docs/plans/2026-06-10-fastapi-migratie-*.md`.

## Commando's (volledige catalogus)

Alle commando's vanuit `validatie_samenwijzer/`. De dagelijkse set staat in `CLAUDE.md`; hieronder
de volledige lijst inclusief data-pipelines.

```bash
# App + dev
uv run uvicorn app_fastapi.main:app --port 8504 --reload   # vereist SESSION_SECRET + ALGEMEEN_WACHTWOORD
uv sync --extra dev && uv run python -m pytest
uv run python -m pytest tests/test_ingest.py::test_parseer_bestandsnaam_davinci -v
uv run ruff check src/ app_fastapi/ scripts/
uv run ruff check --fix src/ app_fastapi/
uv run ruff format src/ app_fastapi/ scripts/              # geen CI-gate hier — draai lokaal vóór commit

# Ingestie-pipeline
uv run python -m validatie_samenwijzer.ingest --alles          # nieuw indexeren
uv run python -m validatie_samenwijzer.ingest --alles --reset  # alles herindexeren
uv run python -m validatie_samenwijzer.ingest --bestand oeren/davinci_oeren/25751BBL2025Examenplan.pdf

# Opleidingsnamen helen (records die als "Opleiding <crebo>" renderen → echte naam)
OEREN_PAD=../oeren uv run python scripts/fix_opleiding_namen.py --dry-run
OEREN_PAD=../oeren uv run python scripts/fix_opleiding_namen.py --instelling davinci

# Bestandswatcher (herindexeer + reconcilieer KD/skills automatisch bij wijzigingen in oeren/)
uv run python -m validatie_samenwijzer.watcher          # bewaakt oeren/ (default)
uv run python -m validatie_samenwijzer.watcher --oeren-pad /pad/naar/oeren
# `ingest` en `watcher` zijn ook geregistreerd als project scripts (pyproject.toml) —
# `uv run ingest --alles` en `uv run watcher` werken identiek.

# Seed testdata
uv run python scripts/seed.py        # 3 studenten + 2 mentoren (dev-demo)
uv run python scripts/seed_bulk.py   # ~1700 studenten over geïndexeerde OERs (vereist eerst `ingest --alles`)

# Bestandsnamen aanvullen + indexeren (alles-in-één)
./scripts/verwerk_oers.sh --preview  # droge run
./scripts/verwerk_oers.sh            # hernoem + indexeer

# Multi-machine setup: sync oeren vanuit Box + ingest + bulk-seed
./scripts/bootstrap.sh                  # default = bulk-seed (~1700 studenten)
./scripts/bootstrap.sh --skip-sync      # alleen ingest + seed (oeren/ al lokaal)
./scripts/bootstrap.sh --seed-minimal   # 3+2 dev-demo i.p.v. bulk
./scripts/bootstrap.sh --skip-seed      # geen testdata
./scripts/sync_oeren.sh                 # alleen rclone copy

# Kwalificatiedossiers (aanvullende AI-bron, gemapt op crebo)
uv run --with openpyxl python scripts/download_kwalificatiedossiers.py  # s-bb → kwalificatiedossiers/pdfs/<crebo>.pdf
uv run python scripts/convert_kwalificatiedossiers_md.py                 # PDF → <crebo>.md (markitdown, parallel)
./scripts/sync_kwalificatiedossiers.sh                                   # Box → lokaal
./scripts/sync_kwalificatiedossiers.sh --upload                          # lokaal → Box

# Skills-taxonomie (aanvullende AI-bron, hybride: CompetentNL crebo-direct → ESCO fallback)
uv run python scripts/build_skills_taxonomie.py            # alle ontbrekende crebo's
uv run python scripts/build_skills_taxonomie.py --reset    # alles opnieuw matchen
uv run python scripts/build_skills_taxonomie.py --crebo 25180   # één crebo

# Afgeleide bronnen reconciliëren (KD + skills) — bouwt alleen ontbrekende, idempotent
uv run python -m validatie_samenwijzer.sync_afgeleid --alles      # alle geïndexeerde crebo's
uv run python -m validatie_samenwijzer.sync_afgeleid --crebo 25180 # één crebo

# Crebo→nette opleidingsnaam-asset (voedt de opleidingskiezer + chiplabels) herbouwen
uv run python scripts/build_opleidingsnamen.py            # → data/opleidingsnamen.json
```

Overige scripts in `scripts/` (`seed_rebuild_students.py`, `convert_oers_markdown.py`,
`push_oeren.sh`, `check_bootstrap.sh`) zijn supporting tooling — bekijk de bestanden voor gebruik.

## Multi-machine workflow

**Wat zit waar** (bron → distributiekanaal):

| Bron | In git? | Op Box? | Per machine opgebouwd? |
|---|---|---|---|
| `oeren/` (publieke instellingen, PDF + markitdown-`.md`) | **ja** | ja (`box:samenwijzer/oeren`) | — |
| `oeren/{davinci,kwic,graafschap,deltion}_oeren/` | **nee — gitignored** | **ja — Box-only** | — |
| `kwalificatiedossiers/` | nee (gitignored) | **ja — Box-only** | — |
| `data/skills/` | **ja** (via `.gitignore`-negatie) | — | — |
| `validatie.db` | nee (gitignored) | nee | **ja** (`ingest` uit de oeren-tree) |

> De `oeren/`-regel in `validatie_samenwijzer/.gitignore` dekt alléén een (niet-bestaande)
> `validatie_samenwijzer/oeren/`, niet de root-tree die de app via `OEREN_PAD=../oeren` gebruikt —
> die staat dus **wél** in versiebeheer. **Uitzondering (rechten, PR #143):** Da Vinci, KWIC,
> Graafschap en Deltion publiceren hun OER's niet zelf; hun mappen zijn via de **root-`.gitignore`**
> Box-only gemaakt (mogen niet publiek vindbaar zijn, alleen via de app). Box blijft de centrale
> grote-bestanden-store/back-up náást git. De feitelijke verwijdering uit de git-**historie** (Fase 2)
> is een geplande teamactie — zie `docs/plans/2026-06-04-fase2-history-purge-runbook.md` en het
> beslisdocument `2026-06-04-opslagstrategie-data-en-deployment.md`.

**Eenmalige setup per machine.** Een fresh `git clone` bevat de **oeren-tree** uit git (op de vier
niet-publieke instellingen ná — die komen alleen van Box), maar **niet** de kwalificatiedossiers
(Box-only). rclone + Box blijft dus nodig voor de KD's én die vier instellingen:

```bash
# 1. Installeer rclone
curl https://rclone.org/install.sh | sudo bash
# 2. Configureer Box-remote (OAuth-flow in browser)
rclone config       # type "n", naam "box", storage "box", default-flags
# 3. Clone repo
git clone git@github.com:cedanl/samenwijzer.git
cd samenwijzer/validatie_samenwijzer
# 4. Bootstrap: sla de overbodige oeren-sync over (git leverde die al),
#    haal wél de KD's van Box, en draai ingest + seed
./scripts/bootstrap.sh --skip-oeren-sync
```

`bootstrap.sh` zónder vlag werkt ook — de oeren-sync is dan een idempotente `rclone copy` die
identieke bestanden overslaat, bovenop wat git al leverde. Draai de volle sync alleen als je oeren
níet via git hebt. (`--skip-sync` slaat óók de KD-sync over → gebruik dat alleen als beide trees al
lokaal staan, niet na een verse clone.)

**Nieuwe OER-bestanden toevoegen** gaat naar **beide** kanalen, anders mist git-cloners óf
Box-syncers ze stil:

```bash
git add oeren/<instelling>_oeren/... && git commit   # in versiebeheer
./scripts/push_oeren.sh                               # naar Box (rclone copy — verwijdert niets)
```

Override de remote/pad via env-vars als je een andere Box-locatie of remote-naam hebt:

```bash
RCLONE_REMOTE=mijnbox RCLONE_OEREN_PAD=team/oeren ./scripts/sync_oeren.sh
```

## Beheerpagina

Route `GET /beheer` (template `beheer.html`) + `GET /api/beheer/run` in `app_fastapi/main.py`
bundelen re-ingest, seed en DB-status. Bereikbaar als `BEHEER_ENABLED=true` staat in `.env` —
anders geeft de route 404. Taken draaien als subprocess op de host; de stdout wordt live als SSE
(`text/event-stream`) naar de pagina gestreamd. Niet aanzetten op gedeelde servers — de allowlist
omvat rclone-sync, ingest en seed-scripts.

Veiligheid van `/api/beheer/run`: dubbele gate (`BEHEER_ENABLED` + de algemene toegangspoort),
een vaste commando-allowlist (`_BEHEER_TAKEN`, lijst-vorm `Popen` zonder shell), instelling-scope
gevalideerd tegen `_INSTELLING_KEYS`, en `cwd` hard op de repo-root.

De pagina toont DB-status (`_beheer_status()`: # OERs per instelling, # geïndexeerd, laatste
ingest-run uit tabel `ingest_runs`) en draait de allowlist-taken `_BEHEER_TAKEN`: `sync_oeren` +
`kd_sync` (rclone vanaf Box), `ingest_alles`/`ingest` (per instelling, + optionele `--reset`) en
`seed_bulk`/`seed_minimal`.

## Data-laag

**`db.py`** — SQLite schema en alle queries als losse functies, geen ORM. Schema: `instellingen`,
`oer_documenten`, `kerntaken`, `mentoren`, `mentor_oer`, `studenten`, `student_kerntaak_scores`,
`ingest_runs`, `instelling_documenten` (instellingsbrede regelingen — zie hieronder).
`INSTELLING_SOORTEN` (module-constante) is de **enige bron van waarheid** voor de bekende
instellingsbrede document-soorten → citeer-label; een nieuwe soort toevoegen = één regel daar,
geen schema-migratie (soort-validatie staat in `voeg_instelling_document_toe`, niet in een DB-CHECK).
Verbinding via `get_connection()` met WAL-modus en `check_same_thread=False`.

**Verbinden vanuit de app**: routes openen de DB via `with deps_van(request).verbinding() as conn:`
(`AppDeps.validatie_db`, een `ValidatieDb` op `DB_PATH`: per blok een eigen verbinding die daarna
sluit, en één keer per instantie `init_db` als migratie). `context.py`, `data.py` en `auth.py` krijgen
die `conn` als eerste parameter. Scripts en tests gebruiken `db.get_connection()` of `ValidatieDb`
direct; `ValidatieDb(":memory:")` houdt één gedeelde verbinding open (tests). (De geretirede
Streamlit-wrapper `_db.py` met `@st.cache_resource` bestaat niet meer.)

## Ingestie-pipeline (`ingest.py`)

```
bestandsnaam → parseer_bestandsnaam()    → crebo/leerweg/cohort
bestand      → converteer_naar_markdown()→ <stem>.md naast bron (markitdown)
bestand      → extraheer_tekst()         → tekst (pdfplumber → Tesseract OCR als < 100 tekens)
tekst        → extraheer_kerntaken()     → kerntaken/werkprocessen in SQLite
oer_id       → markeer_geindexeerd()     → geindexeerd=1
```

Geen chunking, geen embeddings, geen vector store. De volledige OER-tekst wordt op
chat-tijd geladen door `bron_catalogus.laad_oer_tekst()` (voorkeur: `<stem>.md` van markitdown,
fallback: pdfplumber over de PDF).

**KD-fallback (issue #53)**: levert de OER nul kerntaken op (bv. Aeres/Rijn IJssel-examenplannen
die de kwalificatiestructuur niet uitschrijven), dan draait `_verwerk_bestand` dezelfde extractor
over het kwalificatiedossier van die crebo (`_kerntaken_uit_kd` over `<crebo>.md`, pad via
`_pad_kwalificatiedossier`). **Fire-at-zero + supplement-never-replace**: vuurt uitsluitend bij
nul OER-kerntaken, dus instellingen die hun kerntaken wél in de OER hebben blijven OER-bron.

`parseer_bestandsnaam()` kent twee patronen:
1. Da Vinci-stijl: `25168BOL2025Examenplan.pdf` — crebo+leerweg+jaar aaneengesloten
2. Fallback: 5-cijferig getal als crebo, BOL/BBL en jaar los — dekt Rijn IJssel en Talland

Bestanden zonder crebo in naam (Aeres, Utrecht) worden hernoemd via `scripts/rename_oers.py`
dat de titelpagina uitleest.

**Deltion = gestructureerde markdown** (`scripts/fetch_deltion.py`): de Deltion-studiegidsen komen
uit de SQill-publisher-API als rijke HTML en worden via **markitdown** naar gestructureerde
markdown (koppen, tabellen, lijsten, links, logo) geschreven — niet meer platgeslagen met
BeautifulSoup `get_text`. Daarom tolereert `_KT_PATROON` nu een optionele markdown lijst-marker
(`* `/`+ `/`- `), zodat de `B1-K1-W1`-codes in lijstitems blijven extracten; en weert
`extraheer_kerntaken` namen met een `|` (markdown-tabelrij waar de code toevallig vooraan staat).

**Bestandspad-selectie**: bij meerdere bestanden per crebo/leerweg/cohort (bv. Da Vinci's gescande
Examenplan náást een tekstrijke MJP) werkt `_resolveer_oer` de `bestandspad` pas bij **ná bewezen
leesbare tekst** (PDF-prioriteit behouden) — een tekstloze, gescande PDF wordt dus nooit de bron
als er een tekstrijke variant bestaat.

**Opleidingsnaam-afleiding**: primair de bestandsnaam-stem; bevat die geen naam (bv. de kale
Da Vinci `25882BOL2025Examenplan.pdf`), dan leest `_extraheer_opleiding_uit_pdf` de titelpagina —
herkent zowel het ROC Utrecht-format (`Kwalificatie (profiel): …`) als de drie Da Vinci-formaten
(`Examenplan <naam> vanaf cohort … – crebo …`, via `_OPLEIDING_LIJN_DAVINCI`). De ruwe waarde wordt
op de read-boundary opgeschoond door `opleiding.schoon_opleiding_naam` — een **UI-loze module**
(`src/validatie_samenwijzer/opleiding.py`) zodat ingest, `chat.py` (injectie in de system-prompt)
én scripts 'm delen; `styles.py` her-exporteert voor bestaande UI-callers. Bestaande DB-records die
nog als "Opleiding <crebo>" renderen heel je met `scripts/fix_opleiding_namen.py` (bron-volgorde:
eigen bestand — sibling-bestandsnaam of titelpagina, kwaliteit-gekozen — dan crebo-leen van een
ander record met dezelfde landelijke opleidingscode; idempotent, `--dry-run`). Dit is een
**data-heal op de gebakken DB**, dus draai 'm vóór een Fly-deploy als de namen wijzigen.

**Autoritatieve crebo→naam-laag**: `opleiding.nette_opleiding_naam(crebo, opleiding)` geeft de
officiële kwalificatie-naam ("Kapper", "Pedagogisch medewerker kinderopvang") uit
`data/opleidingsnamen.json` (gebouwd door `scripts/build_opleidingsnamen.py` uit
`kwalificatiedossiers/crebolijst.xlsx` + `mapping.json`, ~93% dekking; gitignored **mét** exceptie
zodat de Fly-image 'm bevat). Ontbreekt de crebo, dan valt het terug op `schoon_opleiding_naam`. Dit
voedt de opleidingskiezer (`data.opleidingen_boom()`) én het chiplabel in `context.laad_context`,
zodat het label matcht met wat de student in de dropdown koos.

> **Sync met de parent-monorepo**: de parse-helpers in `ingest.py` (`parseer_bestandsnaam`,
> `extraheer_kerntaken`, opleidingsnaam/niveau-regex) zijn de **bron** die bewust gespiegeld wordt
> naar `src/samenwijzer/oer_parsing.py` in de parent. Wijzig je ze hier, werk dan de parent-kopie
> mee bij (en omgekeerd) — ze moeten functioneel gelijk blijven.

## Sessiemodel

Server-side sessie in `app_fastapi/sessie.py`: een `Sessie`-dataclass per gebruiker, bewaard in
een `SessieStore` (SQLite op `SESSIE_DB_PATH`, default `data/sessies.db`, idle-TTL rol-afhankelijk: 15 min ingelogd / 6 u publiek; één per app via
`AppDeps.sessie_store`, `":memory:"` in tests) die proces-restarts overleeft. De browser houdt alleen de door
`SESSION_SECRET` ondertekende `SessionMiddleware`-cookie vast met daarin een `sid`-sleutel; die
`sid` wijst naar het server-side `Sessie`-object. `get_sessie(request)` laadt/maakt het object,
write-through naar de store gebeurt via middleware (mutaterende GET-routes roepen `bewaar_sessie()`
expliciet aan). `/api/chat` bewaakt met een sessie-`epoch` (telt elke wissel/kies/reset/uitlog): een
mid-stream save overschrijft geen gelijktijdige wijziging.

Relevante velden: `toegang` (algemene poort gepasseerd), `rol` (`"student"`/`"mentor"`/`None`),
`gebruiker` (`{id, naam, studentnummer?}`), `oer_ids` + `oer_systeem` (geladen context),
`oer_labels`, `domeinen`, `oer_onleesbaar`, `melding`, `bron_register`, `gesprek`. De context-velden zet alleen
`Sessie.laad_context(ctx)` (neemt een `ChatContext` over en wist `wachtende_vraag`); `nieuw_gesprek()`
wist het Gesprek, `reset()`/`uitloggen()` alles. Login, `/api/vraag`, `/api/kies` en
`/mentor/student/{id}` gebruiken uitsluitend die twee methoden. `laad()` negeert onbekende velden in
oude `sessies.db`-rijen.

**Gesprek** (`src/validatie_samenwijzer/gesprek.py`, UI-vrij): bezit als enige de gesprekshistorie.
De invariant — per beurt de **ruwe** modeltekst mét `<!-- bronnen: … -->`-marker, strippen pas aan
de leesrand — leeft alleen daar. Interface: `voeg_beurt_toe` (met cap `MAX_GESCHIEDENIS`),
`berichten_voor_model(vraag)`, `view_voor_ui(register)`, `laatste_beurt()`, `context_tekst(vraag)`,
`reset()`, `naar_lijst()`/`van_lijst()` en `begin_beurt(vraag)` → `LopendeBeurt`. Opslagvorm in
`sessies.db` blijft de JSON-lijst onder de sleutel `chat_history` (`Sessie.naar_dict`/`uit_dict`);
oude rijen laden ongewijzigd. Routes en `chat.py` raken de dict-lijst niet aan.

**Bronnen per beurt**: `/api/chat` geeft de bij die beurt geresolvede bronnen (`asdict(Bron)`) aan
`rond_af(bronnen)`/`voeg_beurt_toe(…, bronnen=…)`; de assistant-beurt krijgt dan de sleutel
`"bronnen": [...]` (naast `content`, het model ziet hem niet). `view_voor_ui(register)` gebruikt
die lijst als hij er is (ook als hij leeg is) en resolvet alleen oude beurten zonder `bronnen`
alsnog tegen het register van dat moment. Zo blijven chips van eerdere beurten kloppen na
`Sessie.laad_context()` met een andere studiegids. Afgebroken en kies-beurten hebben geen `bronnen`.

**Afgebroken beurten**: een beurt die niet af komt (heartbeat-timeout, `APITimeoutError`, andere
fout) verdwijnt niet stil. `LopendeBeurt` (`rond_af()`/`breek_af()`, onder één lock) legt hem
precies één keer vast: vraag + gedeeltelijk antwoord, marker (of begin ervan) eruit geknipt, met
`"afgebroken": true` op de assistant-beurt. `_met_heartbeat(..., bij_timeout=…)` draait de
callback via `asyncio.to_thread` vóór het `error: timeout`-event; de `except`-takken in
`/api/chat` doen hetzelfde. Een losgelaten worker die later alsnog afrondt krijgt `False` en
voegt niets toe. De UI toont zo'n beurt bij rehydratie als afgebroken; het model krijgt het
deel met `[antwoord afgebroken]` erachter (zonder deel telt de beurt als onbeantwoord).

Rolbewaking: de `_eis(request, rol)`-helper in `main.py` redirect naar `/login` als de rol niet
klopt; mentor-routes checken bovendien IDOR (`/mentor/student/{id}` weigert studenten buiten de
eigen koppeling).

## Authenticatie

Wachtwoorden opgeslagen als PBKDF2-HMAC-SHA256 (`salt_hex:hash_hex`). Legacy bare-SHA-256 hashes
worden nog geaccepteerd en bij volgende login automatisch gemigreerd. Seed-wachtwoord voor alle
test-accounts: **Welkom123**. Login: studenten op studentnummer, mentoren op naam.

## Routes & frontend (`app_fastapi/`)

De volledige route-tabel (publieke OER-vraag, login, student-, mentor- en beheer-routes) staat in
`README.md`. De geretirede Streamlit-pagina's (`app/pages/*.py`) zijn vervangen; verwijzingen ernaar
elders in dit document beschrijven de gedeelde Python-kern, niet een bestaande UI-laag.

## FastAPI-frontend (`app_fastapi/`)

DE frontend sinds juni 2026. Vervangt **alleen de UI-schil** en hergebruikt de Python-laag
(`chat.py`, `db.py`, `_ai.py`, `auth.py`) **ongewijzigd** — die importeren geen streamlit.

- `deps.py` (`AppDeps`: config uit env via `AppDeps.uit_env()` — fail-closed op `SESSION_SECRET`/
  `ALGEMEEN_WACHTWOORD` —, `ValidatieDb`, `SessieStore`, `ai_client`, OER-cache `OerBlokken`; zie
  hieronder), `main.py` (`maak_app(deps)` + routes op een `APIRouter` + SSE-chat; module-level
  `app = maak_app(AppDeps.uit_env())` voor uvicorn), `context.py` (OER-context-orchestrator: OER + KD + skills +
  instellingsdocumenten per rol via `PUBLIEK/STUDENT/MENTOR_SOORTEN` + web-zoek-domeinen),
  `auth.py` (login-hergebruik), `data.py` (voortgang/studenten/profiel), `sessie.py` (server-side
  sessie via signed-cookie `sid`; bewaart een `Gesprek` uit `gesprek.py`), `static/chat.js` (escapende markdown-renderer + SSE + viewer —
  één plek voor de security-gevoelige rendering), templates.
- **Toegangspoort**: de hele app achter `ALGEMEEN_WACHTWOORD` (`.env`); login student/mentor erachter.
- Streaming via `text/event-stream`; dezelfde `_ai._client()` → prompt-cache blijft werken.
- **App-factory + deps**: `maak_app(deps)` registreert de toegangspoort, `SessionMiddleware`
  (`deps.session_secret`, `deps.cookie_https_only`), `/static` en de router, en zet
  `app.state.deps`. Routes halen alles via `deps_van(request)` (sessie: `get_sessie(request)` leest
  `request.app.state.deps.sessie_store`); er zijn geen module-globals of env-reads meer in
  `app_fastapi/`. `OerBlokken` (LRU, max 64 OER-teksten) hangt aan de deps, dus een herstart begint
  leeg, twee app-instanties delen niets en een beheer-taak (bv. re-ingest) leegt hem na afloop.
- Tests: `tests/test_fastapi_poc.py` e.a. bouwen per test een `AppDeps` (fixtures `maak_deps`,
  `maak_client`, `client`, `seed`, `conn` in `tests/conftest.py`): in-memory validatie-DB met
  seed-helpers, `TelStore` (in-memory sessie-store die bewaar-aanroepen telt en optioneel één vaste
  `Sessie` laadt) en een nep-`ai_client`. Alleen gedrag (`genereer_*`, `laad_context` via
  `stub_context`) wordt nog gemonkeypatcht.
- Productie-`digitale-gids` draait `Dockerfile.fastapi` op Fly; vereist Fly-secret `SESSION_SECRET`.
  Plan: `docs/plans/2026-06-08-fastapi-poc-publieke-oer-chat.md` + `2026-06-10-fastapi-migratie-*.md`.

## AI-isolatie (detail)

Alle Anthropic-calls lopen via `_ai._client()`. `chat.py` is de enige module met streaming-aanroepen.
Nooit `anthropic.Anthropic()` direct instantiëren. De client wordt gebouwd met
`_CLIENT_OPTS = {timeout: httpx.Timeout(30.0, connect=10.0), max_retries: 2}` zodat het 30s-contract
écht wordt afgedwongen (de SDK-default read is 600s); bij streaming is de read-timeout per
inter-event, dus een lang antwoord wordt niet afgebroken — alleen een vastgelopen stream.

## OER-chat-flow

`bron_catalogus.py` laadt de chat-bronnen en kent hun namen; `chat.bouw_prompt()` bouwt de
system-prompt; `app_fastapi/context.py:laad_context()` (geeft één frozen `ChatContext`: `systeem`,
`labels`, `domeinen`, `oer_onleesbaar`, `melding`, `oer_ids`, `bron_register`) is de UI-loze
orchestrator die alle chat-routes (publiek `/`, `/student`, `/mentor/student/{id}`) gebruiken:

1. **Context bouwen** — `laad_context()` laadt per gekozen OER (max 3) de volledige
   tekst + KD + skills, haalt de documenten uit `documenten.selecteer_documenten()` en bouwt daaruit
   één `BronCatalogus` (`OerInvoer` per OER). `bouw_prompt(catalogus)` kiest zelf de modus (één OER,
   meerdere OER's, OER-onleesbaar) in één template met modus-fragmenten en neemt het
   webzoek-besluit (schooldomeinen uit de instellingen van de catalogus; vacaturesites altijd);
   het geeft `Prompt(systeem, web_domeinen)` terug; `laad_context()` bundelt dat met labels,
   melding en `catalogus.register()` in één `ChatContext`, die `Sessie.laad_context()` overneemt.
   **Bron-catalogus**: één module kent de naam van een chat-bron. De catalogus rendert de
   blokkoppen in één formaat voor elke modus (`=== OER i: instelling · opleiding · leerweg cohort ===`,
   `=== EXAMENREGLEMENT i (instelling) ===`, `=== KWALIFICATIEDOSSIER i (Crebo x) ===`; i is het OER-volgnummer,
   ook bij één OER), zet onder elke kop van een citeerbare bron de regel `Bronvermelding: type|titel`
   (de letterlijke markertitel; bij skills onder de eigen `=== SKILLS-TAXONOMIE … ===`-kop), geeft elke
   citeerbare bron een unieke markertitel (bij botsing aangevuld met instelling, dan `OER i`) die
   de BRONNENREGEL letterlijk opsomt, en levert `register()`: JSON (type, titel, `oer_id`,
   `doc_id`, `crebo`, plus de webdomeinen) voor de sessie. `BronRegister.uit_dicts(register)`
   herleidt daarmee later modeltitels zonder de teksten te laden; `splits_bronnen(tekst, register)`
   wijst onbekende titels af en zet de identifiers (zonder register: alleen de type-check).
   `resolve` vergelijkt via `_norm` (hetzelfde als de uniciteitscontrole van de catalogus): hoofdletters,
   NFKC, streepjes, `&`=`en`, afsluitende `.`/`:` en een type-prefix ("Studiegids: …") tellen niet mee;
   een website-bron herkent ook de schoolnaam uit `instellingen.py` ("Curio" → `curio.nl`) en `www.`.
   `static/chat.js` linkt een studiegids-chip met `oer_id` naar `/api/oer/{id}/bestand`; documenten
   hebben (nog) geen download-route en blijven een label.
2. **Intake** (`genereer_intake_antwoord` + `identificeer_oer_kandidaten`) — fallback in
   `POST /api/vraag` zolang nog geen OER gekozen is. `identificeer_oer_kandidaten()` scoort op
   crebo (+3), leerweg (+2), cohort (+2), opleidingswoorden (+1, max 2), instelling (+1) en
   bepaalt de modus (`chat` bij één match, `kies` bij meer, `intake` bij geen). Alleen geïndexeerde
   OER's doen mee (`data.kiesbare_oers()`).
3. **Opleidingskiezer** (`kies`-modus + optionele shortcut op de landing) — bij meerdere kandidaten
   toont de frontend géén platte lijst maar een **cascade** instelling → leerweg → opleiding →
   cohort, gevoed door `GET /api/opleidingen` (`data.opleidingen_boom()`, alleen geïndexeerde OER's,
   schone namen). De keuze laadt via het bestaande `POST /api/kies` (id's gefilterd op bestaande, geïndexeerde OER's
   via `data.geldige_oer_ids`, max. 3; niets geldigs → 400); een opleidingsnaam die meerdere
   crebo's dekt laadt de siblings samen (gecapt op 3). Vrije tekst blijft de primaire start.

`bron_catalogus.laad_oer_tekst()` voorkeursvolgorde: `<stem>.md` (markitdown-output) → bron-`.md` →
pdfplumber over PDF. Hard cap: `_MAX_OER_TEKST_TEKENS = 500_000` tekens (parameter `cap`).
Alle bronladers en caps staan in `bron_catalogus.py`.

**Gespreksgeschiedenis & caching**: `Gesprek.berichten_voor_model()` saneert de historie (lege/mislukte beurten
weg, alternerende rollen, onbeantwoorde laatste user-beurt vervangen) zodat één gefaalde AI-call de
sessie niet kan blokkeren met een API 400. `genereer_antwoord()` zet `cache_control` met **1h-TTL**
op het system-blok én een cache-breakpoint op de laatste beurt (`_messages_met_cache`), zodat de
volledige OER-context én de gespreksgeschiedenis bij vervolgvragen uit de prompt-cache worden gelezen
i.p.v. elke beurt vol betaald — overleeft leespauzes >5 min tussen vragen.

**Antwoord-rendering**: het AI-antwoord streamt als SSE naar `app_fastapi/static/chat.js`, dat de
markdown client-side rendert via een **escapende** renderer — één plek voor de security-gevoelige
weergave, zodat een letterlijke `<`, code of HTML in het antwoord niet als markup uitvoert.
Markdown-blockquotes worden als citaat-pull-quotes gestyled (`app.css`).

`laad_kwalificatiedossier_tekst(crebo)` leest `kwalificatiedossiers/pdfs/<crebo>.md` (hard cap
`_MAX_DOSSIER_TEKST_TEKENS = 300_000`), of de cohortversie via `kd_versies.kies_kd_pad`. Map via
`kd_versies.kd_map()`: default `<repo>/kwalificatiedossiers/pdfs`, override via env-var
`KWALDOSSIERS_PAD`. Lege
string als de crebo geen KD heeft — de chat werkt dan OER-only.

`laad_skills_tekst(crebo)` leest het skills-artefact `data/skills/<crebo>.json` (hard cap
`_MAX_SKILLS_TEKST_TEKENS = 50_000`) en formatteert beroep + essentiële/optionele skills tot een
tekstblok. Pad-resolutie via `pad_skills(crebo)`: default `<subproject>/data/skills`, override via
env-var `SKILLS_PAD`. Lege string als de crebo geen artefact of geen gematcht beroep heeft — de
chat werkt dan zonder skills. Zie de Skills-taxonomie-sectie verderop.

`documenten.selecteer_documenten()` leest instellingsbrede en opleidingsgebonden documenten
(examenreglement, begeleidingsbeleid, studentenstatuut, protocollen …) met
`laad_oer_tekst(pad, cap=_MAX_INSTELLING_TEKST_TEKENS)` (300_000), binnen het documentbudget en
gefilterd op niveau; de kop komt uit `bron_catalogus.document_kop()`. De `BronCatalogus` zet ze
als blokken `=== KOP i (instelling) ===` in de system prompt. Zie de Instellingsbrede-bron-sectie
verderop.

**OER-onleesbaar-modus**: is de OER-fulltext leeg (gescande PDF zonder tekstlaag), dan bouwt
`bouw_prompt` (bij één OER) de prompt in een aangepaste modus die het kwalificatiedossier + instellingsregelingen
als hoofdbron neemt (i.p.v. de OER) en de citatie-instructie daarop aanpast (template-varianten
`_PRIMAIRE_BRON_*`, `_KD_INSTRUCTIE_*`). De `BronCatalogus` neemt de OER tóch op zolang er een KD
óf document is (de OER zelf is dan geen citeerbare bron) en zet `oer_onleesbaar=True`; de route geeft die
vlag door aan de template → banner dat de OER niet machine-leesbaar is. Alleen zónder enige bron
geeft `laad_context` een lege system-prompt terug en volgt `LAGE_RELEVANTIE_BERICHT`. Spec/plan:
`docs/plans/2026-06-09-chat-kd-fallback-onleesbare-oer.md`.

Toon `LAGE_RELEVANTIE_BERICHT` wanneer `bron_catalogus.laad_oer_tekst()` een lege string teruggeeft én er geen
KD/instellingsbron is (bestand ontbreekt of niet leesbaar, zonder aanvullende bron).

**Juridische citatieplicht**: `_SYSTEEM_TEMPLATE` (in elke modus) eist per
claim drie elementen: **bron** ("Volgens de OER", "Volgens het kwalificatiedossier" of "Volgens
het [examenreglement/studentenstatuut/…]"), **vindplaats** (sectie-nummer, kopje, artikel of
paginanummer) en een **woordelijk citaat tussen dubbele aanhalingstekens**. Reden: een OER is een
juridisch document — antwoorden moeten verifieerbaar zijn. De OER is leidend; het KD wordt alleen
geraadpleegd als de OER het onderwerp niet of onvoldoende behandelt, met de inleider "De OER
beschrijft dit niet; volgens het kwalificatiedossier…". Instellingsbrede regelingen zijn een
**eigen bron** in de citatie (een examenreglement is even juridisch bindend als de OER). Voor de
**skills-taxonomie** geldt een **aangepaste citatie** (een taxonomie heeft geen secties of pagina's):
bron + beroep + categorie + exacte skill-naam, bijv. *Volgens de ESCO-skillstaxonomie hoort bij het
beroep "kok" de essentiële skill "kooktechnieken gebruiken"*. Het template verbiedt expliciet
verzonnen paginanummers bij skills. Markdown-blockquotes uit het AI-antwoord renderen via CSS als
pull-quote citaten. Spec: `docs/specs/2026-05-06-publieke-oer-citaten-en-pdf-design.md` (vanuit repo-root).

**OER-bestand bekijken/downloaden**: de viewer in `static/chat.js` haalt het bronbestand op via
`GET /api/oer/{oer_id}/bestand` (FastAPI `FileResponse`). Dezelfde route bedient zowel de publieke
vraag als de student-studiegids; toegang loopt via de sessie-`oer_ids`, niet via een vrij
bestandspad.

## OER-bestanden

`oeren/` (root-tree, via `OEREN_PAD=../oeren`) is grotendeels **getrackt in git** — behalve de vier
niet-publieke instellingen (`davinci_oeren/`, `kwic_oeren/`, `graafschap_oeren/`, `deltion_oeren/`),
die via de root-`.gitignore` **Box-only** zijn (rechten — zie Multi-machine workflow). Structuur: één
submap per instelling (`davinci_oeren/`, `rijn_ijssel_oer/`,
`talland_oeren/`, `aeres_oeren/`, `utrecht_oeren/`, `kwic_oeren/` = Koning Willem I College).
Daarnaast `oer_algemeen/` voor instelling-overstijgende documenten. De instelling-keys leven in
**de instelling-registry `src/validatie_samenwijzer/instellingen.py`** (dataclass `Instelling`:
naam, display_naam, map_naam, web_domein, klas_prefix, crawlbaar, diff_velden); consumenten
(`ingest._INSTELLINGEN`/`_MAP_NAAM`, `scripts/seed_bulk.py:INSTELLINGEN`,
`app_fastapi/main.py:_INSTELLING_KEYS`, `chat._INSTELLING_DOMEINEN`, `bron_updates`-crawlbaarheid
en `oer_catalogus._DIFF_SLEUTEL_VELDEN`) leiden hun mapping daarvan af. Guard:
`tests/test_instelling_lijsten_sync.py` bewaakt dat de afgeleide mappings de registry dekken —
ontbreekt een nieuwe instelling in de registry, dan krijgt ze stil 0 studenten én geen
webzoek-fallback. De registry-volgorde is de **seed-volgorde** (één gedeelde `Random(2026)`):
append nieuwe instellingen alléén aan het eind. Geïndexeerde OERs staan als
`geindexeerd=1` in `oer_documenten`. Studenten met `oer_id` naar niet-geïndexeerde OERs krijgen
geen chatantwoorden.

Per instelling kan een `_instelling/`-submap (`oeren/<inst>_oeren/_instelling/<soort>.{pdf,md}`)
de instellingsbrede regelingen bevatten; de bestandsnaam-stem is de `soort` (moet in
`db.INSTELLING_SOORTEN` staan). `ingest._verwerk_instelling_documenten` indexeert die apart van de
gewone OER-iteratie (`_INSTELLING_SUBMAP` wordt overgeslagen door de platte OER-loop).

Uitgebreid okt 2026 met `privacyreglement`, `pestprotocol`, `meldcode`, `ict_reglement` en
`gedragsregeling` (KWIC-regelingen; ook in `STUDENT_SOORTEN`/`MENTOR_SOORTEN` in
`app_fastapi/context.py`, via `GENERIEKE_REGELINGEN` ook in de publieke route). Het zijn generieke
concepten voor alle instellingen; alleen KWIC heeft nu inhoud. Per soort is er één document per instelling. Overig aangeleverd
materiaal (examenplannen, NML's, Curio-KD-kopieën, onderwijsschema's, ICT-/veiligheidsplannen)
staat in `oeren/<inst>_oeren/_bronmateriaal/`: wel in Box, niet geïndexeerd en niet in git.

## Instellingsbrede bron (aanvullende bron)

Naast de OER, het KD en skills is er een **vierde chat-bron**: instellingsbrede regelingen
(examenreglement, begeleidings-/welzijnsbeleid, studentenstatuut, algemene informatie). Anders dan
KD/skills (crebo-gekoppeld) hangt deze bron aan de **instelling**, dus elke student/mentor van die
school krijgt ze automatisch mee. Soorten staan in `db.INSTELLING_SOORTEN` en zijn **uitbreidbaar
met één regel** (geen schema-migratie). Documenten leven in `oeren/<inst>_oeren/_instelling/`,
worden geïndexeerd in `instelling_documenten` en in de chat als eigen blok + eigen citatie-bron
opgenomen (zie OER-chat-flow en de Juridische citatieplicht hierboven). Plan/onderbouwing:
`docs/plans/2026-06-02-instellingsbrede-bron.md`.

## Kwalificatiedossiers (aanvullende bron)

`kwalificatiedossiers/` (in repo-root, gitignored) bevat de landelijke kwalificatiedossiers
gemapt op crebo:

```
kwalificatiedossiers/
├── pdfs/<crebo>.pdf      # 240 PDFs, gedownload van s-bb.nl
├── pdfs/<crebo>.md       # markitdown-conversie naast iedere PDF (chat-bron)
├── lijsten/crebo_*.xlsx  # s-bb crebolijsten 2017-2026 (download-bron-mapping)
├── *.zip                 # 4 alfabetische bron-zips van s-bb
├── mapping.json
└── download_rapport.json # audit: welke crebo's gemapt, welke niet
```

**Multi-machine sync** verloopt via Box (`box:samenwijzer/kwalificatiedossiers/`, parallel aan
`oeren/`):

```bash
./scripts/sync_kwalificatiedossiers.sh           # Box → lokaal (default)
./scripts/sync_kwalificatiedossiers.sh --upload  # lokaal → Box (skipt *.zip)
```

**Opnieuw opbouwen** (alleen op de master-machine; andere machines syncen):

```bash
uv run --with openpyxl python scripts/download_kwalificatiedossiers.py
uv run python scripts/convert_kwalificatiedossiers_md.py
```

Het download-script bouwt crebo→dossier-mapping uit de s-bb crebolijsten (Complete lijst +
Vervallen/Wijzigingen-sheets) en handmatige overrides voor de recente "Gewijzigd 2024"-
herziening die nog niet in de lijsten staat. Coverage: 240/247 (97%) van de unieke crebo's in
`validatie.db`; de 7 missende crebo's zijn school-interne codes of opleidingsdomein-codes die
niet in het s-bb register voorkomen.

Conversie naar markdown gebruikt dezelfde markitdown-pipeline als de OER-conversie
(`ingest.converteer_naar_markdown`); de bulk-converter parallelliseert met 8 workers (~5min
voor 240 PDFs). Bij een ontbrekende `<crebo>.md` geeft `laad_kwalificatiedossier_tekst("")`
terug en werkt de chat OER-only — geen errors.

**Kosten-impact** (Sonnet 4.6, gemeten 2026-05 op crebo 25656 / VIG BBL FLEX, 3 typische
vragen): KD voegt ~40K extra prompt-tekens toe (mediane KD ≈ 85K tekens, range 26K-394K).
Eerste vraag in een sessie: ~$0.09 (OER-only) → ~$0.14 (OER+KD); vervolgvragen halen
prompt-cache en kosten ~$0.013 → ~$0.018. Totaal per sessie ≈ +47% (~$0.05). De
`_MAX_DOSSIER_TEKST_TEKENS = 300_000`-cap snijdt 7 van de 240 KDs af (3%); er is geen
aanleiding deze cap nu te verlagen. Herhaal de meting met `scripts/meet_token_kosten.py`.

## Skills-taxonomie (aanvullende bron)

Een OER leidt op voor een beroep; van dat beroep willen we de benodigde **skills** kunnen tonen
("welke skills heb ik nodig voor het beroep Kok?"). De skills-build is **hybride met twee bronnen**
en een uniform, bron-agnostisch artefact per crebo.

**Bron 1 — CompetentNL** (`competentnl_bron.py`, voorkeur): de gecureerde NL skills-set áchter het
UWV-skills-dashboard. **Crebo-direct**, geen beroep-matching: een `cnlo:EducationalNorm` met
`ksmo:opleidingscode = <crebo>` verwijst via `prescribesHATEssential` / `prescribesHATImportant`
rechtstreeks naar skills (`humancapability` + `knowledgearea`) → categorieën `essentieel` /
`belangrijk`. SPARQL-endpoint `https://sparql.competentnl.nl/v1`, header `apikey` =
`COMPETENTNL_API_KEY`. Zonder key (of crebo niet in CompetentNL, ~58% dekking) → `None` → val terug
op ESCO. `prescribesHATImportant` kan ook naar `LanguageProficiency`-nodes wijzen (taalvereisten
zonder prefLabel); die worden overgeslagen.

**Bron 2 — ESCO** (`skills_bron.py`, fallback): de keyless REST-API `https://ec.europa.eu/esco/api`.
Geen crebo-sleutel, dus **OER → beroep → skills** via tekstmatching → categorieën `essentieel` /
`optioneel`:
```
opleidingsnaam → schoon_opleidingsnaam()  → beroep-zoekterm (strip crebo/jaar/leerweg/OER-ruis)
zoekterm+KD-domein → zoek_esco_beroepen() → kandidaat-beroepen (ESCO occupation-search, nl)
kandidaten     → _kies_met_llm()          → beste beroep, of "GEEN" (Haiku; brede opl. → GEEN)
beroep-uri     → haal_esco_beroep_details()→ definitie + essentiële/optionele skills
```
De **LLM-keuze** is essentieel: ESCO's top-1 is onbetrouwbaar (`chauffeur wegvervoer` →
"chauffeur gevaarlijke stoffen" i.p.v. "vrachtwagenchauffeur"). Claude kiest uit de kandidaten
met de opleidingsnaam **én het KD-domein** als context; brede instroomopleidingen (zoals
"Entree") krijgen bewust "GEEN" i.p.v. een willekeurig beroep.

**Hybride build** (`scripts/build_skills_taxonomie.py`): per crebo eerst CompetentNL, anders ESCO;
het `bron`-veld in elk `data/skills/<crebo>.json` toont welke gebruikt is. Plus een reviewbare
`data/skills/_match_overzicht.csv` (met `bron`-kolom). Anders dan de rest van `data/` (gitignored)
is **`data/skills/` wél getrackt** (via `.gitignore`-negatie): de artefacten zijn klein +
open-license, dus de gecureerde matches zitten in de repo en werken op elke machine zonder rebuild.
**Idempotent**: bestaande bestanden worden overgeslagen (de ESCO-LLM-match is niet-deterministisch
en wordt zo gepind); `--reset` forceert herbouw. De review-CSV is bedoeld voor **handmatige
eyeballing** — vooral de ESCO-matches (een match-score is geen correctheidscheck; taxonomiegaten
zoals "mediamaker" passeren stil). CompetentNL-matches zijn crebo-direct en betrouwbaar.

## Afgeleide bronnen automatisch bijwerken (reconciliatie)

Zodra OER's wijzigen (nieuwe OER's, updates, nieuwe instellingen) moeten KD + skills meebewegen.
De motor is **desired-state reconciliatie** (`sync_afgeleid.py` → `werk_afgeleide_bronnen_bij`):
vergelijk de geïndexeerde crebo's met de bestaande artefacten en bouw alleen wat ontbreekt.
Idempotent; **working-tree only** (raakt git/Box niet aan) en rapporteert wat te distribueren —
nieuwe skills (→ commit/PR), nieuwe KD (→ Box-sync), plus **KD-gaten** (geen dossier in de
s-bb-bundle) én **skills-gaten** (crebo zonder passend beroep).

```bash
uv run python -m validatie_samenwijzer.sync_afgeleid --alles       # alle crebo's
uv run python -m validatie_samenwijzer.sync_afgeleid --crebo 25180  # één crebo
```

Drie aanroepers: **`bootstrap.sh`** (stap 6, `--alles` ná ingest+seed; `--skip-derived` om over te
slaan), de **watcher** (per crebo ná een succesvolle ingest — latency-optimalisatie, draait inline
in de event-loop) en handmatig. De asymmetrie: **skills** zijn live per crebo (CompetentNL/ESCO,
altijd bouwbaar); **KD** komt uit de lokale s-bb-bundle, dus KD-reconciliatie werkt alleen op een
machine mét die bundle (master) — andere machines syncen KD via Box. Een OER-inhoudswijziging met
ongewijzigde crebo triggert niets (beide bronnen zijn crebo-gekoppeld). Volledig plan + fasering:
`docs/plans/auto-sync-afgeleide-bronnen.md` (Fase 1+2 geïmplementeerd; Fase 3 — `--refresh-fallbacks`
+ s-bb-bundle-refresh — staat nog open).

## Presentatie

`presentatie/` bevat een **zelfstandige Slidev-deck** (CEDA/Npuls-huisstijl) over de evolutie
van vector store/RAG naar full-document context. Thema en assets zijn ingesloten, dus geen
externe repo nodig. Vereist Node:

```bash
cd presentatie
./start.sh        # = npm install (indien nodig) + npm run dev → http://localhost:3030
```

`node_modules/`, `dist/` en geëxporteerde PDF's zijn gegitignored; de slides, het thema en de
assets (incl. `public/screenshots/`) worden wél meegesynct.

> **Pin niet bumpen**: `@slidev/cli` staat vast op **52.14.1**. Vanaf 52.15.2 weigert de
> `slide-guard`-check de `public/`-assets omdat de deck genest in de samenwijzer-repo draait
> (dev-server geeft dan 500 op elke slide). Verifieer een versie-bump altijd in de **browser**,
> niet alleen via HTTP 200 of `slidev export` — die paden raken de bug niet.
