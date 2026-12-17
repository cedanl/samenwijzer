# CLAUDE.md

Guidance for Claude Code in deze repo. Dagelijkse essentials + harde invarianten staan hier; de
volledige laagbeschrijving en module-rollen staan in **`ARCHITECTURE.md`** + **`AGENTS.md`**,
UI-conventies in **`docs/FRONTEND.md`**, lokale opstart in **`INSTRUCTIONS.md`**, privacy/AVG in
**`docs/SECURITY.md`**.

Werkstijl: vraag bij twijfel vóór je begint; lever de kleinste oplossing die het probleem afdekt;
raak alleen aan wat de taak vereist (geen ongevraagde refactors); definieer per taak een
verifieerbaar success-criterium. Volledige agent-regels: `AGENTS.md`.

## Werkwijze

- **Denk eerst:** benoem aannames; bij meerdere interpretaties leg ze voor; bij onduidelijkheid stoppen en vragen.
- **Eenvoud:** minimale code, niets speculatiefs, geen abstractie voor eenmalig gebruik.
- **Chirurgisch:** raak alleen aan wat nodig is; ruim alleen je eigen rommel op; meld ongerelateerde dode code i.p.v. te verwijderen.
- **Doelgericht:** bug → eerst falende test; refactor → tests vóór en na groen. Bij meerstapstaken: kort plan met `stap → verify`.

### Modelrouting

- Hoofdsessie: Opus 4.8 (schrijft alle code). Fable 5.2 is de adviseur en ziet de hele conversatie.
- Alleen-lezen subagents (Haiku 5.5) in `.claude/agents/`: `search`, `grep`, `docs`. Delegeer
  zoek- en leeswerk daarheen — gebruik ze bij voorkeur **bóven** de ingebouwde `Explore`/`Plan`/
  `general-purpose`, die het (dure) sessiemodel erven.
- Verbrand geen Fable of Opus aan werk dat een goedkoper model net zo goed doet.
- Raadpleeg de adviseur vóór een plan, na dezelfde fout twee keer, vóór "af", en op verzoek.
  Zie: https://code.claude.com/docs/en/advisor

## Overview

Python-app die AI + data gebruikt om MBO-studenten te ondersteunen. Frontend migreert van Streamlit
(`app/`, poort 8501, legacy) naar FastAPI + Jinja (`app_fastapi/`, poort 8505); beide delen
business-logic in `src/samenwijzer/`. Doelgroepen: studenten en docenten. Details + CEDA-standards:
`ARCHITECTURE.md`.

## Tech & tooling

`uv` (packages), `ruff` (lint/format), `ty` (types — lokaal; **CI-gate = alleen `ruff check`,
`ruff format --check`, `pytest`**, dus draai `ty check` zelf vóór een PR). **pandas, niet polars**
(bewust: Altair/Streamlit verwachten pandas).

## Commands

```bash
uv sync                                                    # Install
uv run streamlit run app/main.py                           # Streamlit-frontend (poort 8501, legacy)
SESSION_SECRET=dev uv run uvicorn app_fastapi.main:app --port 8505 --reload  # FastAPI-frontend (nieuw)
uv run uvicorn app.webhook:app --host 0.0.0.0 --port 8502  # WhatsApp-webhook
uv run pytest                                              # Tests + coverage
uv run pytest tests/test_analyze.py::test_leerpad_niveau   # Eén test
uv run ruff check --fix src/ app/ app_fastapi/ && uv run ruff format src/ app/ app_fastapi/
uv run ty check
uv run python scripts/build_oer_catalog.py                 # Herbouw oeren.db uit oeren/
uv run python scripts/generate_synthetisch_data.py         # Regenereer dataset (vereist oeren.db)
uv run python scripts/generate_synthetisch_welzijn.py      # Regenereer welzijn-data
```

`validatie_samenwijzer/` is een **zelfstandig subproject** (eigen `pyproject.toml`, `.venv`,
`CLAUDE.md`, poort) — draai `uv`/`pytest`/`ruff` altijd vanuit de juiste projectroot. Deploy
(`flyctl deploy -a digitale-gids --remote-only`, vanuit repo-root) + environment: `AGENTS.md` /
`INSTRUCTIONS.md`.

## Architectuur-invarianten (niet breken)

Volledige laagbeschrijving + mechaniek: **`ARCHITECTURE.md`**. De regels die een wijziging niet mag
overtreden:

- **Dependency-richting strikt**: `prepare → transform → analyze → feature-laag → app` — nooit
  omgekeerd (afgedwongen in `tests/test_architecture.py`; breekt CI).
- **Geen business logic in `app/` / `app_fastapi/`**; geen raw SQL in pagina's/routes.
- **AI-isolatie**: Anthropic-calls alleen in `tutor.py`, `coach.py`, `outreach.py`, `welzijn.py`,
  `whatsapp.py`, **altijd** via `_ai._client()` — nooit eigen `anthropic.Anthropic()`.
- **SQLite-isolatie**: writes alleen via de store-module (`outreach_store.py`, `whatsapp_store.py`,
  `groei_store.py`; read-only `oeren.db` via `oer_store.py`); alle DBs gitignored.
- **Bewijsstukken** via `bewijsstuk_store.py` — `app/` schrijft niet direct naar filesystem.
- **Groeidossier**: alleen `goedgekeurde_score` telt mee (status-workflow + overlay: `ARCHITECTURE.md`).
- **OER-parsing-sync**: `oer_parsing.py` is gesynchroniseerd uit
  `validatie_samenwijzer/src/validatie_samenwijzer/ingest.py` — wijzig beide samen.

## UI & auth (samenvatting)

Volledige conventies: **`docs/FRONTEND.md`**; auth-/sessiedetail in `ARCHITECTURE.md`. Kort: gebruik
de `styles.py`-helpers i.p.v. inline HTML (anders bewegen de student-/docent-thema's niet mee).
Wachtwoord student én docent: **Welkom123**. Rol-guards: Streamlit `auth.vereist_docent()`; FastAPI
`app_fastapi/auth.eis_rol(request, "docent")`.

**UI-smoke-test verplicht** bij wijzigingen aan pagina's, navigatie, sessie-state of file-paths:
pytest groen ≠ feature werkt. Start de app, log in met een account uit `gebruikers.txt` dat het
gewijzigde scenario raakt, en doorloop de feature vóór je "klaar" claimt.

## Privacy (hard — detail in `docs/SECURITY.md`)

- Vrije-tekst studentreacties **nooit** in geaggregeerde dashboards; alleen de toegewezen mentor
  ziet individuele check-details. Urgentie 3 = directe mentor-actie.
- WhatsApp: telefoonnummers Fernet-versleuteld; gesprekshistorie **max 30 dagen** (lazy gewist).

## Kennisbank

| Onderwerp | Bestand |
|---|---|
| Lokale opstart (alle services) | `INSTRUCTIONS.md` |
| Architectuur & module-rollen | `ARCHITECTURE.md`, `AGENTS.md` |
| Frontend- & UI-conventies | `docs/FRONTEND.md` |
| Productvision & features | `docs/PRODUCT_SENSE.md` |
| Ontwerpbeslissingen | `docs/designs/index.md` |
| Uitvoeringsplannen | `docs/plans/active/`, `docs/plans/completed/` |
| Product specs | `docs/specs/index.md` |
| Kwaliteit / Beveiliging / Betrouwbaarheid | `docs/QUALITY_SCORE.md`, `docs/SECURITY.md`, `docs/RELIABILITY.md` |
| Tech debt | `docs/plans/tech-debt-tracker.md` |
| Test-accounts | `gebruikers.txt` |
| OER-chat subproject | `validatie_samenwijzer/` — eigen `CLAUDE.md` + `docs/ARCHITECTURE.md` |
| Presentatie (Slidev, poort 3030) | `validatie_samenwijzer/presentatie/` — CEDA/Npuls-deck; `./start.sh` |

**Doc-locatie-conventie** (overschrijft skill-defaults): specs in `docs/specs/`, plannen in
`docs/plans/{active,completed}/`, ontwerpbeslissingen in `docs/designs/`. Schrijf **niet** naar
`docs/superpowers/` (opgeheven). In `validatie_samenwijzer/` geldt `docs/plans/` voor specs én plannen.

## Agent rules

Volledig in **`AGENTS.md`**. Niet-triviaal (staat nergens anders): **nooit direct naar `main`** —
PR via `gh pr create`; `gh pr edit`/`gh pr merge` falen (Projects classic GraphQL), gebruik `gh api`
REST (`PATCH /pulls/N`, `PUT /pulls/N/merge` met squash).
