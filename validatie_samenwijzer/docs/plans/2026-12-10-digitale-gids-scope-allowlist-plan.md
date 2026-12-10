# Scope-afbakening Digitale Gids — Implementatieplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** De Digitale Gids toont tijdelijk en omkeerbaar uitsluitend de door de instellingen geleverde opleidingen (allowlist), per opleiding alleen het nieuwste cohort.

**Architecture:** Eén pure domeinmodule (`scope.py`) met de allowlist + een rij-filter (in-scope crebo én nieuwste cohort per instelling+crebo). De vijf leespoorten (publieke kiezer, vrije-tekst-match, /api/kies-gate, intake-instellingenlijst, ingelogde student/mentor-context) draaien hun OER-rijen/id's door dat filter, gestuurd door een `AppDeps.scope_actief`-vlag. De `validatie.db` blijft ongemoeid.

**Tech Stack:** Python 3, FastAPI, sqlite3, pytest. `uv` vanuit `validatie_samenwijzer/`.

**Spec:** `docs/plans/2026-12-10-digitale-gids-scope-allowlist-design.md`

## Global Constraints

- Geen business logic in `app_fastapi/`; DB alleen via `db.py`; afhankelijkheden via `AppDeps` (geen module-globals/`os.environ` in `app_fastapi/`, alleen `AppDeps.uit_env()` leest env).
- `validatie.db` niet wijzigen. Allowlist filtert in code.
- `instellingen.py` niet wijzigen (seed-volgorde-invariant).
- Werk op een branch; de dirty files op `main` (`../AGENTS.md`, `.env.example`, `gebruikers.txt`, `CONTEXT*.md`, losse `oeren/*.pdf`) nooit stagen.
- Geen persoonsnamen/e-mails in code, tests, docs of output.
- Lokaal draaien vóór commit: `uv run ruff check src/ app_fastapi/ scripts/ && uv run ruff format --check …`, `uv run python -m pytest`, `uv run ty check`. Geen CI-gate in dit subproject.
- Allowlist (instelling-key → crebo's), verbatim uit de spec:
  - `curio`: 25614, 25742, 25797, 27052, 27053, 27054, 27056, 27057, 27059, 27060, 27061, 27062, 27063, 27065, 27066, 27136, 27137, 27138
  - `deltion`: 23285, 25696, 25655
  - `graafschap`: 25633, 25998, 25999, 27015, 27016, 27110
  - `kwic`: 25122, 25779
  - `rijn_ijssel`: 27015, 27016
- Cohort is een 4-cijferig jaar-string; "nieuwste" = lexicale `max`.
- OER-rijen dragen de instelling-key in kolom `naam` (uit `get_alle_oers_met_instelling` / `get_oer_met_instelling`: `SELECT o.*, i.naam, i.display_naam …`).

## Review Focus

- **Crebo-collisie over instellingen:** 27015/27016 zitten in `curio` (buiten scope), `graafschap` én `rijn_ijssel` (in scope). Het filter MOET op (key, crebo) sleutelen, niet op crebo alleen — anders lekt Curio's 27015/27016. → getest in Task 1.
- **`scope_actief=False` herstelt alles:** de revert-garantie. Filter laat dan elke rij/id door. → getest in Task 1 + Task 2.
- **Out-of-scope oer_id via sessie/ingelogd:** een student/mentor-account gekoppeld aan een verborgen OER mag die niet laden. → `_context` laat het id vallen; getest in Task 4.
- **Lege/onbekende cohort of ontbrekende rij:** een id dat niet bestaat of een rij zonder cohort mag geen crash geven, maar "niet zichtbaar". → getest in Task 2.
- **Instelling zonder zichtbare opleiding verdwijnt uit de intake-lijst:** Aeres/Talland/etc. mogen niet in `_instellingen()` blijven. → getest in Task 4.

---

### Task 1: Pure allowlist-module `scope.py`

**Files:**
- Create: `src/validatie_samenwijzer/scope.py`
- Test: `tests/test_scope.py`

**Interfaces:**
- Produces:
  - `ZICHTBARE_OPLEIDINGEN: dict[str, frozenset[str]]` — allowlist uit Global Constraints.
  - `filter_zichtbare_rijen(rijen: Iterable[Mapping], actief: bool = True) -> list` — behoudt rijen waarvan `(row["naam"], str(row["crebo"]))` in de allowlist zit én `str(row["cohort"])` gelijk is aan de hoogste cohort over de meegegeven rijen voor diezelfde `(naam, crebo)`. `actief=False` → geef alle rijen ongewijzigd terug. Volgorde behouden. Rijen zonder crebo/cohort tellen als niet-zichtbaar.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_scope.py
from validatie_samenwijzer import scope

def _rij(naam, crebo, cohort, id):
    return {"naam": naam, "crebo": crebo, "cohort": cohort, "id": id}

def test_out_of_scope_instelling_valt_weg():
    rijen = [_rij("talland", "25749", "2026", 1), _rij("curio", "25614", "2025", 2)]
    ids = [r["id"] for r in scope.filter_zichtbare_rijen(rijen)]
    assert ids == [2]

def test_crebo_collisie_per_instelling():
    # 27015 is in-scope voor rijn_ijssel/graafschap, niet voor curio
    rijen = [_rij("curio", "27015", "2025", 1), _rij("rijn_ijssel", "27015", "2025", 2)]
    ids = [r["id"] for r in scope.filter_zichtbare_rijen(rijen)]
    assert ids == [2]

def test_alleen_nieuwste_cohort():
    rijen = [_rij("curio", "25614", "2024", 1), _rij("curio", "25614", "2025", 2)]
    ids = [r["id"] for r in scope.filter_zichtbare_rijen(rijen)]
    assert ids == [2]

def test_actief_false_laat_alles_door():
    rijen = [_rij("talland", "25749", "2026", 1), _rij("curio", "25614", "2024", 1)]
    assert len(scope.filter_zichtbare_rijen(rijen, actief=False)) == 2

def test_ontbrekende_crebo_is_niet_zichtbaar():
    assert scope.filter_zichtbare_rijen([_rij("curio", None, None, 1)]) == []
```

- [ ] **Step 2: Run tests, verify they fail** — `uv run python -m pytest tests/test_scope.py -v` → FAIL (module/functie ontbreekt).
- [ ] **Step 3: Implement `scope.py`** — `ZICHTBARE_OPLEIDINGEN` als constante; `filter_zichtbare_rijen` berekent eerst per `(naam, crebo)` de max cohort over de in-allowlist-rijen, daarna behoudt het de rijen op die max cohort. Alleen stdlib/`collections`.
- [ ] **Step 4: Run tests, verify pass.**
- [ ] **Step 5: Commit** — `git add src/validatie_samenwijzer/scope.py tests/test_scope.py && git commit -m "feat(scope): allowlist + rij-filter voor Gids-afbakening"`

---

### Task 2: DB-helper `zichtbare_oer_ids`

**Files:**
- Modify: `src/validatie_samenwijzer/scope.py`
- Test: `tests/test_scope_db.py`

**Interfaces:**
- Consumes: `db.get_alle_oers_met_instelling(conn)` (Task geen; bestaand).
- Produces: `zichtbare_oer_ids(conn, oer_ids: list[int], actief: bool = True) -> list[int]` — laadt de volledige OER-set, bepaalt via `filter_zichtbare_rijen` de zichtbare id's, en geeft de doorsnede met `oer_ids` terug (invoervolgorde behouden). `actief=False` → geef `oer_ids` ongewijzigd terug. Onbekende id's vallen weg.

- [ ] **Step 1: Write the failing test** — gebruik de conftest-seed (`tests/conftest.py`: in-memory validatie-DB + seed-helpers). Seed een in-scope OER (`curio`/`25614`/`2025`) en een out-of-scope OER (`talland`/`25749`/`2026`); assert dat alleen het in-scope id terugkomt, en dat `actief=False` beide teruggeeft.
- [ ] **Step 2: Run test, verify fail.**
- [ ] **Step 3: Implement `zichtbare_oer_ids`** in `scope.py`.
- [ ] **Step 4: Run test, verify pass.**
- [ ] **Step 5: Commit** — `git commit -m "feat(scope): zichtbare_oer_ids DB-helper"`

---

### Task 3: `AppDeps.scope_actief`-vlag

**Files:**
- Modify: `app_fastapi/deps.py`
- Test: `tests/test_deps_scope.py` (of bestaande deps-test uitbreiden)

**Interfaces:**
- Produces: `AppDeps.scope_actief: bool` (default `True`), in `AppDeps.uit_env()` gelezen uit env `SCOPE_ACTIEF` (afwezig/leeg → `True`; `"0"`/`"false"`/`"nee"` → `False`, zelfde parse-stijl als de bestaande bool-velden in `deps.py`).

- [ ] **Step 1: Write the failing test** — `uit_env()` zonder env → `scope_actief is True`; met `SCOPE_ACTIEF=0` → `False`. (monkeypatch env.)
- [ ] **Step 2: Run test, verify fail.**
- [ ] **Step 3: Implement** — veld toevoegen aan de dataclass + regel in `uit_env()`, volg het bestaande patroon van de andere bool-env-velden (bv. `COOKIE_HTTPS_ONLY`/`BEHEER_ENABLED`).
- [ ] **Step 4: Run test, verify pass.**
- [ ] **Step 5: Commit** — `git commit -m "feat(deps): scope_actief-vlag"`

---

### Task 4: Publieke poorten in `data.py`

**Files:**
- Modify: `app_fastapi/data.py` (`kiesbare_oers` L133, `geldige_oer_ids` L141, `opleidingen_boom` L154)
- Modify: `app_fastapi/main.py` (routes `api_opleidingen` L275, `api_vraag` L282, `api_kies` → geven `deps.scope_actief` door)
- Test: `tests/test_scope_routes.py`

**Interfaces:**
- Consumes: `scope.filter_zichtbare_rijen`, `scope.zichtbare_oer_ids` (Task 1/2).
- Produces:
  - `kiesbare_oers(conn, scope_actief: bool = True)` — rijen eerst door `filter_zichtbare_rijen`.
  - `opleidingen_boom(conn, scope_actief: bool = True)` — na de bestaande `geindexeerd`-check de rijen door `filter_zichtbare_rijen`.
  - `geldige_oer_ids(conn, oer_ids, scope_actief: bool = True)` — na `filter_geindexeerde_oer_ids` door `scope.zichtbare_oer_ids`.
  - Routes halen `scope_actief` uit `deps_van(request).scope_actief`.

- [ ] **Step 1: Write failing tests** (met `client`/seed uit conftest): `GET /api/opleidingen` bevat geen verborgen instelling (bv. Talland) en geen out-of-scope crebo; een in-scope opleiding toont alleen het nieuwste cohort; `POST /api/kies` met een out-of-scope oer_id geeft 400/weigert; met `scope_actief=False` (via een deps-override in de test-client) komt alles terug.
- [ ] **Step 2: Run tests, verify fail.**
- [ ] **Step 3: Implement** de drie signatuurwijzigingen + de drie route-doorgiftes.
- [ ] **Step 4: Run tests, verify pass.** Draai ook de volledige suite: `uv run python -m pytest`.
- [ ] **Step 5: Commit** — `git commit -m "feat(scope): publieke poorten afbakenen"`

---

### Task 5: Intake-lijst + ingelogde context in `main.py`

**Files:**
- Modify: `app_fastapi/main.py` (`_instellingen` L249, `_context` L254)
- Test: `tests/test_scope_main.py`

**Interfaces:**
- Consumes: `scope.filter_zichtbare_rijen`, `scope.zichtbare_oer_ids`.
- Produces:
  - `_instellingen(request)` — geeft alleen display-namen van instellingen met ≥1 zichtbare opleiding (afgeleid via `filter_zichtbare_rijen` over `get_alle_oers_met_instelling`), alfabetisch; bij `scope_actief=False` het oude gedrag.
  - `_context(request, oer_ids, niveau)` — filtert `oer_ids` met `scope.zichtbare_oer_ids(conn, oer_ids, deps.scope_actief)` vóór `laad_context`; een lege lijst levert dezelfde "geen leesbare OER"-situatie als nu.

- [ ] **Step 1: Write failing tests** — intake-pad (`POST /api/vraag` met een vraag die geen match geeft → modus `intake`) bevat alleen de 5 in-scope instellingen; `_context` met een out-of-scope id laadt geen context (lege oer_ids). 
- [ ] **Step 2: Run tests, verify fail.**
- [ ] **Step 3: Implement** beide wijzigingen.
- [ ] **Step 4: Run tests, verify pass** + volledige suite groen.
- [ ] **Step 5: Commit** — `git commit -m "feat(scope): intake-lijst + ingelogde context afbakenen"`

---

### Task 6: Verificatie, smoke & gatenlijst

**Files:**
- Create: `docs/plans/2026-12-10-digitale-gids-coverage-gatenlijst.md`

- [ ] **Step 1:** `uv run ruff check src/ app_fastapi/ scripts/ && uv run ruff format --check src/ app_fastapi/ scripts/` → schoon.
- [ ] **Step 2:** `uv run python -m pytest` → volledige suite groen. `uv run ty check` → geen nieuwe fouten.
- [ ] **Step 3: Lokale UI-smoke** — app op :8504 (`SCOPE_ACTIEF` leeg → actief). Doorloop: kiezer-cascade toont alleen de 5 instellingen + in-scope opleidingen (nieuwste cohort); een vrije vraag over een verborgen opleiding valt niet in scope; intake-lijst toont alleen de 5. Gebruik het headless-Chromium-script uit het geheugen (`browser-smoke-headless-chromium`).
- [ ] **Step 4: Gatenlijst** schrijven per instelling (ontbrekende/oudere documenten, niet-ingestbare `.docx`/`.xlsx`/`.xlsm`, Verpleegkunde-27145-zonder-OER, demo-accounts op out-of-scope OER's). Geen persoonsnamen. Materiaal voor de tussenrapportage.
- [ ] **Step 5:** Open PR via `gh pr create`; self-review; merge via `gh api -X PUT repos/cedanl/samenwijzer/pulls/N/merge -f merge_method=squash`.
- [ ] **Step 6: STOP — wacht op Ed's expliciete "ja"** vóór `flyctl deploy -a digitale-gids --remote-only` (vanuit repo-root). Daarna prod-smoke op https://digitale-gids.fly.dev. Revert-pad: `SCOPE_ACTIEF=0` + redeploy, of PR terugdraaien.

## Self-review

- **Spec coverage:** allowlist (Task 1), nieuwste-cohort (Task 1), 5 poorten (Task 4+5), AppDeps-vlag/omkeerbaar (Task 3, overal gated), DB ongemoeid (geen DB-taak), gatenlijst (Task 6), rollout (Task 6). Gedekt.
- **Review Focus:** crebo-collisie (T1), revert (T1/T2), out-of-scope id ingelogd (T5), lege cohort/onbekend id (T2), instelling verdwijnt uit intake (T5). Elk heeft een test.
- **Type-consistentie:** `filter_zichtbare_rijen(rijen, actief)` en `zichtbare_oer_ids(conn, oer_ids, actief)` consistent gebruikt in T4/T5; routes geven steeds `deps.scope_actief` door.
- **Proportie:** plan beschrijft beslissingen (signaturen, allowlist-waarden, testnamen), geen codetranscriptie.
