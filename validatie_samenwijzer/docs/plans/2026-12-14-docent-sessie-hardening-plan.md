# Docent-sessie hardening — implementatieplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Schone sessie-grenzen voor de docent-test: zichtbare uitlog-knop, opleiding wisselen zonder her-login, auto-logout na 15 min inactiviteit, browser dicht = uit, en alleen docent kan inloggen.

**Architecture:** FastAPI + Jinja + vanilla JS subproject `validatie_samenwijzer/`. Sessies server-side in SQLite (`SessieStore`, cookie draagt alleen `sid`). Login/sessie in `app_fastapi/main.py` + `app_fastapi/sessie.py`; landing + overlay in `templates/index.html` + `static/app.js`; login in `templates/login.html`.

**Tech Stack:** Python 3 / FastAPI / Starlette SessionMiddleware / Jinja2 / vanilla JS. Tests: pytest met `client`/`maak_client`/`seed` fixtures uit `tests/conftest.py` (in-memory DB, TelStore).

**Spec:** `docs/plans/2026-12-14-docent-sessie-hardening-design.md`

## Global Constraints

- Geen echte namen/PII in repo of git (deze wijzigingen bevatten geen PII).
- Geen business logic in `app_fastapi/`; geen raw SQL in routes (DB via `db.py`).
- Opleidingsnamen alleen via `opleiding.py` — niet aanraken in dit plan.
- Eén Fly-machine ⇔ SQLite-sessiestore; niet uitschalen (ongemoeid).
- Lint + tests **lokaal** draaien (geen CI-gate voor dit subproject): `uv run ruff check --fix src/ app_fastapi/ scripts/ && uv run ruff format …` en `uv run python -m pytest`.
- Static-asset-cache: `static_url()` bakt `?v=<mtime>` bij opstart → herstart de app na JS/CSS-only edits (relevant voor de UI-smoke).
- **UI-smoke verplicht** (pagina/sessie/path-wijzigingen): headless Chromium-smoke draaien en groen tonen vóór "klaar".
- Student/mentor-login wordt **verborgen, niet verwijderd** — backend-routes `/student`, `/mentor` en de `rol`-afhandeling in `/login` blijven intact (reversibel).
- Niet committen: Ed's ongerelateerde dirty files (`AGENTS.md`, `CLAUDE.md`, `gebruikers.txt`, verwijderde `.env.example`, untracked `oeren/`/`CONTEXT*`).

## Review Focus

- **Cookie zonder `Max-Age`/`Expires`** (sessie-cookie): een TestClient-response op `/toegang` of `/login` mag géén `Max-Age`/`Expires` op het sessie-cookie zetten → test in Taak 2.
- **Server-TTL-grens**: sessie exact ouder dan 15 min inactief wordt opgeruimd; jonger blijft → test met geïnjecteerde `ttl_seconden` in Taak 2.
- **Keepalive achter de toegangspoort**: `POST /api/ping` zónder toegang → 401; mét toegang → 200/204 en ververst `laatst_gebruikt` → test in Taak 3.
- **Idle-redirect breekt niets**: de idle-timer logt alleen een ingelogde docent uit; op de publieke pagina (geen rol) geen redirect → UI-smoke in Taak 5.
- **Wissel-opleiding wist vorig gesprek**: na wisselen start het nieuwe gesprek leeg (geen context-lek tussen opleidingen) → UI-smoke in Taak 5.

---

### Task 1: Login alleen docent (reversibel)

**Files:**
- Modify: `app_fastapi/templates/login.html`
- Test: `tests/test_fastapi_poc.py` (nieuwe test erbij)

**Interfaces:**
- Consumes: bestaande `POST /login` (ongewijzigd; blijft `rol` ∈ {student,mentor,docent} aan).
- Produces: login-form rendert alleen de docent-ingang.

- [ ] **Step 1: Falende test** — in `tests/test_fastapi_poc.py`:

```python
def test_login_form_alleen_docent(client):
    html = client.get("/login").text
    assert 'value="student"' not in html
    assert 'value="mentor"' not in html
    # docent is de enige (verborgen) rol-waarde
    assert 'value="docent"' in html
```

- [ ] **Step 2: Run → faalt** (`uv run python -m pytest tests/test_fastapi_poc.py::test_login_form_alleen_docent -v`).
- [ ] **Step 3: Pas `login.html` aan**: vervang het `<div class="rolradio">`-blok (3 radios) door één verborgen veld `<input type="hidden" name="rol" value="docent">`; titel/copy en de `identifier`-placeholder → "Inlognaam" (niet meer "Studentnummer of mentornaam"). Laat de link "Verder zonder inloggen" staan. Backend ongemoeid.
- [ ] **Step 4: Run → slaagt**.
- [ ] **Step 5: Commit** (`feat(gids): login beperkt tot docent voor de test (reversibel)`).

---

### Task 2: Sessie-cookie + server-TTL 15 min

**Files:**
- Modify: `app_fastapi/main.py` (`SessionMiddleware`-registratie in `maak_app`)
- Modify: `app_fastapi/sessie.py` (`_TTL_SECONDEN`)
- Test: `tests/test_fastapi_poc.py` + `tests/test_chatcontext_sessie.py` (of nieuw `tests/test_sessie_ttl.py`)

**Interfaces:**
- Produces: sessie-cookie zonder `Max-Age`; `SessieStore.ttl_seconden` default 900 s.

- [ ] **Step 1: Falende tests**:

```python
# cookie is een sessie-cookie (geen Max-Age/Expires)
def test_sessie_cookie_is_session_scoped(maak_client):
    c = maak_client(toegang=False)
    r = c.post("/toegang", data={"wachtwoord": "test-toegang"}, follow_redirects=False)
    sc = r.headers.get("set-cookie", "")
    assert "session=" in sc
    assert "Max-Age" not in sc and "max-age" not in sc
    assert "expires" not in sc.lower()

# server-TTL grenst op 15 min inactief
def test_sessiestore_ttl_15_min(tmp_path):
    from app_fastapi.sessie import SessieStore, Sessie, _TTL_SECONDEN
    assert _TTL_SECONDEN == 900
    store = SessieStore(str(tmp_path / "s.db"), ttl_seconden=900)
    store.bewaar("sid1", Sessie())
    # kunstmatig verouderen tot net over de grens → opgeruimd bij volgende bewaar
    store._verbinding().execute(
        "UPDATE sessies SET laatst_gebruikt = laatst_gebruikt - 901 WHERE sid=?", ("sid1",)
    )
    store.bewaar("sid2", Sessie())  # triggert TTL-opruiming
    assert store.laad("sid1") is None
    assert store.laad("sid2") is not None
```

(Het `maak_client(toegang=False)`-wachtwoord is wat `conftest` als `ALGEMEEN_WACHTWOORD` zet — gebruik die exacte waarde; kijk in `conftest.py`. De interne verbindingsaccessor heet mogelijk anders dan `_verbinding()` — gebruik de bestaande naam uit `sessie.py`.)

- [ ] **Step 2: Run → falen**.
- [ ] **Step 3: Implementeer**: in `maak_app` `SessionMiddleware(..., max_age=None)` toevoegen (naast bestaande `https_only`, `same_site="lax"`). In `sessie.py` `_TTL_SECONDEN = 15 * 60` met bijgewerkt commentaar.
- [ ] **Step 4: Run → slagen**; draai de volledige suite om regressies op TTL-gedrag te vangen.
- [ ] **Step 5: Commit** (`feat(gids): sessie-cookie + 15-min server-TTL`).

---

### Task 3: Keepalive-route `/api/ping`

**Files:**
- Modify: `app_fastapi/main.py` (nieuwe route)
- Test: `tests/test_fastapi_poc.py`

**Interfaces:**
- Produces: `POST /api/ping` → 204 (achter toegangspoort). Ververst `laatst_gebruikt` door de sessie te bewaren.

- [ ] **Step 1: Falende tests**:

```python
def test_ping_vereist_toegang(maak_client):
    c = maak_client(toegang=False)
    assert c.post("/api/ping").status_code == 401

def test_ping_bewaart_sessie(client):
    store = client.app.state.deps.sessie_store
    voor = len(store.bewaard)            # TelStore telt elke bewaar
    assert client.post("/api/ping").status_code == 204
    assert len(store.bewaard) > voor
```

- [ ] **Step 2: Run → falen**.
- [ ] **Step 3: Implementeer** `@router.post("/api/ping")`: haal sessie op, roep `bewaar_sessie(request)` aan (mutaterende verwerking → expliciet bewaren, net als `/uitloggen`), return `Response(status_code=204)`. `/api/*` valt al onder de toegangspoort (401 zonder toegang) — niets extra's nodig.
- [ ] **Step 4: Run → slagen**.
- [ ] **Step 5: Commit** (`feat(gids): /api/ping keepalive voor idle-sync`).

---

### Task 4: Uitlog-reden + landing-melding + nav/overlay-knoppen

**Files:**
- Modify: `app_fastapi/main.py` (`/uitloggen` accepteert `reden`)
- Modify: `app_fastapi/templates/index.html` (nav-links + overlay-knop + melding)
- Test: `tests/test_fastapi_poc.py`

**Interfaces:**
- Consumes: `rol` in de template-context (al aanwezig).
- Produces: nav toont voor docent "Wissel opleiding" + "Uitloggen"; overlay-kop krijgt een "Wissel opleiding"-knop (`id="ovWissel"`, alleen zinvol bij ≥2 opties); `/uitloggen?reden=inactief` → redirect naar `/?reden=inactief`; landing toont dan een melding.

- [ ] **Step 1: Falende tests**:

```python
def test_uitloggen_reden_naar_landing(client):
    r = client.get("/uitloggen?reden=inactief", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/?reden=inactief"

def test_landing_toont_inactief_melding(client):
    html = client.get("/?reden=inactief").text
    assert "inactiviteit" in html.lower()
```

- [ ] **Step 2: Run → falen**.
- [ ] **Step 3: Implementeer**:
  - `/uitloggen`: parameter `reden: str = ""`; redirect-target `"/?reden=inactief"` als `reden == "inactief"`, anders `"/"` (ongewijzigd gedrag).
  - `index.html` nav: `{% if rol == "docent" %}` → `<a href="/#kiezer" id="navWissel" class="mono">Wissel opleiding</a>` + `<a href="/uitloggen" class="mono">Uitloggen</a>`; `{% else %}` → de bestaande `<a href="/login">Inloggen</a>`.
  - `index.html` overlay-kop (naast `ovReset`): `{% if rol == "docent" %}<button class="ov-reset" id="ovWissel">Wissel opleiding</button>{% endif %}`.
  - Melding boven de kiezer: `{% if request.query_params.get('reden') == 'inactief' %}<div class="alert">Je bent uitgelogd wegens inactiviteit.</div>{% endif %}` (gebruik een bestaande alert/banner-klasse uit `app.css`).
- [ ] **Step 4: Run → slagen**.
- [ ] **Step 5: Commit** (`feat(gids): uitlog-/wissel-knoppen + inactiviteitsmelding`).

---

### Task 5: Client idle-timer + keepalive + wissel-opleiding (app.js) + UI-smoke

**Files:**
- Modify: `app_fastapi/static/app.js`
- Test: handmatige/headless UI-smoke (nieuw script in scratchpad, zoals `smoke_rollout.mjs`)

**Interfaces:**
- Consumes: `window.__GIDS__.rol`, `#docentOpties`, overlay-knoppen `#ovWissel`/`#ovClose`, `werkVraagveldBij`, bestaande reset-aanroep achter `ovReset`.

- [ ] **Step 1: Idle-timer** (alleen als `__GIDS__.rol` gezet, d.w.z. ingelogd): start een timer van **15 min**; reset bij `mousemove`/`keydown`/`scroll`/`click` (throttle het resetten) en bij elke chat-/kies-request. Bij afloop: `location.assign("/uitloggen?reden=inactief")`.
- [ ] **Step 2: Keepalive**: bij activiteit, throttled **max 1×/60 s**, `fetch("/api/ping", {method:"POST"})` (fire-and-forget) zolang er een rol is. Houdt server-`laatst_gebruikt` gelijk met de client-timer.
- [ ] **Step 3: Wissel opleiding**: `#ovWissel` en `#navWissel` → sluit overlay, roep de bestaande reset aan (zoals `ovReset`: `POST /api/reset`) zodat gesprek + OER-context leeg zijn, verwijder `.gekozen` van alle `#docentOpties`-knoppen, scroll naar `#kiezer`. Geen her-login; `rol` blijft.
- [ ] **Step 4: UI-smoke** (headless Chromium, patroon van `smoke_rollout.mjs`): (a) docent met ≥2 opleidingen logt in → knoppen zichtbaar; (b) kies opleiding → overlay opent; (c) "Wissel opleiding" → terug op kiezer, geen selectie, en `GET /api/geschiedenis` leeg; (d) nav toont "Uitloggen"; (e) publieke pagina (geen login) → geen idle-redirect na korte wacht. Toon de smoke groen.
- [ ] **Step 5: Herstart de app** (static-cache) en commit (`feat(gids): idle-logout 15min + keepalive + wissel-opleiding`).

---

## Afsluiting

Na Taak 5: volledige suite groen + `ruff`/`format` schoon + UI-smoke groen. Kritische scenario-walkthrough (idle precies op 15 min, wissel mid-chat, gedeelde werkplek, publieke toegangspoort na cookie-wijziging) + adviseur-check vóór "klaar". Daarna via `finishing-a-development-branch` een PR naar `main` (branch `feat/docent-sessie-hardening`), zonder Ed's ongerelateerde dirty files.
