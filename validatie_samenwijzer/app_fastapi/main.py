"""FastAPI-POC voor de publieke OER-chat — hergebruikt chat.py ongewijzigd.

Lokaal draaien (naast Streamlit op 8503):
    uv run uvicorn app_fastapi.main:app --port 8504 --reload

``maak_app(deps)`` bouwt de app op een ``AppDeps`` (zie ``deps.py``); de module-level ``app``
is de productie-instantie op ``AppDeps.uit_env()`` (uvicorn/Dockerfile/start.sh). Routes staan
op ``router`` en halen hun afhankelijkheden uit ``request.app.state.deps``.
"""

from __future__ import annotations

import asyncio
import faulthandler
import json
import logging
import os
import signal
import sys
import threading
import time
import traceback
from dataclasses import asdict
from pathlib import Path

import anthropic
from dotenv import load_dotenv
from fastapi import APIRouter, FastAPI, Form, Request, Response
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from app_fastapi import data
from app_fastapi.auth import auth_mentor, auth_student
from app_fastapi.context import ChatContext, laad_context
from app_fastapi.deps import AppDeps, deps_van
from app_fastapi.sessie import bewaar_sessie, bewaar_sessie_als_actueel, get_sessie
from validatie_samenwijzer import db, instellingen, scope
from validatie_samenwijzer.bron_catalogus import resolve_oer_pad
from validatie_samenwijzer.chat import (
    LAGE_RELEVANTIE_BERICHT,
    Status,
    genereer_antwoord,
    genereer_intake_antwoord,
    genereer_vervolgvragen,
    identificeer_oer_kandidaten,
    splits_bronnen,
    status_uit_tekstbegin,
    strip_bronnenregel,
)
from validatie_samenwijzer.opleiding import nette_opleiding_naam

load_dotenv()
# Uvicorn configureert alleen zijn eigen loggers; zonder root-handler verdwijnen INFO-regels
# van de app (o.a. de timing per chatbeurt). No-op als er al een root-handler is.
logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s: %(message)s")
log = logging.getLogger("oer_poc")
log.setLevel(logging.INFO)

# Chat-stream-vangnet (zie tests/test_chat_heartbeat.py). De Fly-proxy sluit een verbinding die
# ~60s geen bytes ziet; een `ping`-event bij stilte houdt 'm open en de browser negeert het.
# Na `AppDeps.chat_max_seconden` (env CHAT_MAX_SECONDEN) zonder nieuw item breken we af met
# `error: timeout` en loggen we waar de vastgelopen thread stond — de httpx-timeout (30s) dekte
# de hang van 2026-10-29 niet. De heartbeat-interval is `AppDeps.chat_heartbeat_seconden`.

# Thread-dump op aanvraag: `kill -USR1 <pid>` op de machine schrijft alle Python-stacks naar
# stderr (→ Fly-logs). Alleen op platforms met SIGUSR1 (niet Windows).
if hasattr(signal, "SIGUSR1"):
    faulthandler.register(signal.SIGUSR1, all_threads=True)


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event)}\n\n"


def _stack_van_thread(thread: threading.Thread) -> str:
    frame = sys._current_frames().get(thread.ident) if thread.ident is not None else None
    return "".join(traceback.format_stack(frame)) if frame else "(geen frame)"


async def _met_heartbeat(gen, *, heartbeat_s: float, max_s: float, bij_timeout=None):
    """Itereer een sync-generator in een eigen thread; yield `ping` bij stilte, breek af na max_s.

    Items komen via een asyncio-queue naar de event-loop. Blijft de generator `heartbeat_s` stil,
    dan gaat er een `{"ping": true}`-event uit. Blijft hij in totaal `max_s` stil sinds het laatste
    item, dan stoppen we met `{"error": "timeout"}` en loggen we de stack van de hangende thread;
    de thread zelf is niet te onderbreken en wordt als daemon losgelaten. ``bij_timeout`` (sync
    callable, optioneel) draait dan in een executor-thread vóór het error-event, zodat de
    afgebroken beurt bewaard is voordat de browser het opnieuw probeert; fouten daarin worden
    gelogd en breken het error-event niet.
    """
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()
    einde = object()
    losgelaten = False

    def werker():
        try:
            for item in gen:
                if losgelaten:
                    return
                loop.call_soon_threadsafe(q.put_nowait, item)
        except BaseException as e:  # noqa: BLE001 — wordt in de async-kant opnieuw geraised
            loop.call_soon_threadsafe(q.put_nowait, e)
        finally:
            if not losgelaten:
                loop.call_soon_threadsafe(q.put_nowait, einde)

    thread = threading.Thread(target=werker, name="chat-stream", daemon=True)
    thread.start()
    laatste = time.monotonic()
    while True:
        try:
            item = await asyncio.wait_for(q.get(), timeout=heartbeat_s)
        except TimeoutError:
            if time.monotonic() - laatste >= max_s:
                losgelaten = True
                log.error(
                    "chat-stream afgebroken na %.0fs stilte; thread stond op:\n%s",
                    max_s,
                    _stack_van_thread(thread),
                )
                if bij_timeout is not None:
                    try:
                        await asyncio.to_thread(bij_timeout)
                    except Exception:
                        log.exception("afgebroken beurt vastleggen mislukt")
                yield _sse({"error": "timeout"})
                return
            yield _sse({"ping": True})
            continue
        if item is einde:
            return
        if isinstance(item, BaseException):
            raise item
        laatste = time.monotonic()
        yield item


_HIER = Path(__file__).resolve().parent
router = APIRouter()


async def _toegangspoort(request: Request, call_next):
    """De hele app zit achter het algemene wachtwoord — sommige instellingen zetten
    hun OER achter een wachtwoord, dus niets is publiek vindbaar zonder de poort."""
    pad = request.url.path
    if pad.startswith("/static"):
        return await call_next(request)
    if pad != "/toegang" and not get_sessie(request).toegang:
        if pad.startswith("/api/"):
            return JSONResponse({"error": "geen toegang"}, status_code=401)
        return RedirectResponse("/toegang", status_code=303)
    response = await call_next(request)
    # Bewaar alleen op mutaterende requests. Een read-only GET zou zijn (stale) kopie
    # terugschrijven en zo een gelijktijdige chat-beurt kunnen overschrijven (lost update).
    # /api/chat bewaart zélf ná de stream (post-turn); de twee mutaterende GET-routes
    # (/uitloggen, /mentor/student/...) bewaren expliciet in hun handler. /api/vervolgvragen
    # is ondanks de POST-methode read-only (geen sessie-mutatie) — dezelfde lost-update-reden.
    if request.method != "GET" and pad not in ("/api/chat", "/api/vervolgvragen"):
        bewaar_sessie(request)
    return response


templates = Jinja2Templates(directory=_HIER / "templates")

_STATIC_DIR = _HIER / "static"
# Eenmalig bij opstart: mtime per static-asset (relatief pad, posix-stijl). `--reload` herstart
# het process en dus deze dict, dus een edit tijdens lokaal ontwikkelen wordt alsnog opgepikt.
_STATIC_VERSIES = {
    str(p.relative_to(_STATIC_DIR).as_posix()): int(p.stat().st_mtime)
    for p in _STATIC_DIR.rglob("*")
    if p.is_file()
}


def static_url(pad: str) -> str:
    """Cache-buster voor `/static/...`-assets: hangt `?v=<mtime>` van het bestand aan
    (berekend bij opstart) — voorkomt dat terugkerende bezoekers oude JS/CSS vasthouden
    zonder hard-refresh."""
    pad = pad.lstrip("/")
    versie = _STATIC_VERSIES.get(pad)
    if versie is None:
        return f"/static/{pad}"
    return f"/static/{pad}?v={versie}"


templates.env.globals["static_url"] = static_url

_MAX_KANDIDATEN = 40

# ── Beheer (dev-only, achter AppDeps.beheer_enabled / env BEHEER_ENABLED) ─────────
_PROJECT_ROOT = (
    Path(__file__).resolve().parents[1]
)  # subproject-root: scripts/, pyproject + uv-env leven hier; OEREN_PAD=../oeren rekent hierop
# Afgeleid van de instelling-registry (validatie_samenwijzer.instellingen) —
# voeg nieuwe instellingen daar toe, niet hier.
_INSTELLING_KEYS = set(instellingen.namen())
# Vaste commando-allowlist: de browser stuurt alleen een taak-KEY, nooit een commando-string.
_BEHEER_TAKEN: dict[str, list[str]] = {
    "sync_oeren": ["bash", "scripts/sync_oeren.sh"],
    "ingest_alles": ["uv", "run", "python", "-m", "validatie_samenwijzer.ingest", "--alles"],
    "ingest": ["uv", "run", "python", "-m", "validatie_samenwijzer.ingest"],  # vereist --instelling
    "seed_bulk": ["uv", "run", "python", "scripts/seed_bulk.py"],
    "seed_minimal": ["uv", "run", "python", "scripts/seed.py"],
    "kd_sync": ["bash", "scripts/sync_kwalificatiedossiers.sh"],
    "bron_updates": ["uv", "run", "python", "-m", "validatie_samenwijzer.bron_updates"],
    "bron_updates_oer": [
        "uv",
        "run",
        "python",
        "-m",
        "validatie_samenwijzer.bron_updates",
        "--oer",
    ],
}


def _beheer_status(conn) -> dict:
    """OERs per instelling (totaal + geïndexeerd) en de laatste ingest-run."""
    rijen = db.get_oer_status_per_instelling(conn)
    laatste = db.laatste_ingest_run(conn)
    return {
        "per_instelling": [dict(r) for r in rijen],
        "laatste_ingest": dict(laatste) if laatste else None,
    }


@router.get("/toegang")
def toegang_form(request: Request, fout: int = 0):
    return templates.TemplateResponse(request, "toegang.html", {"fout": bool(fout)})


@router.post("/toegang")
def toegang_post(request: Request, wachtwoord: str = Form(...)):
    verwacht = deps_van(request).algemeen_wachtwoord
    if verwacht and wachtwoord == verwacht:
        get_sessie(request).toegang = True
        return RedirectResponse("/", status_code=303)
    return RedirectResponse("/toegang?fout=1", status_code=303)


def _instellingen(request: Request) -> list[str]:
    deps = deps_van(request)
    with deps.verbinding() as conn:
        if not deps.scope_actief:
            return db.get_instelling_display_namen(conn)
        # Alleen instellingen met ≥1 zichtbare (in-scope, geïndexeerde) opleiding.
        geindexeerd = [r for r in db.get_alle_oers_met_instelling(conn) if r["geindexeerd"]]
        zichtbaar = scope.filter_zichtbare_rijen(geindexeerd, actief=True)
        return sorted({r["display_naam"] for r in zichtbaar})


def _context(request: Request, oer_ids: list[int], niveau: str = "publiek") -> ChatContext:
    """Laad de chat-context; out-of-scope oer_ids vallen weg (lege lijst → geen leesbare OER)."""
    deps = deps_van(request)
    with deps.verbinding() as conn:
        oer_ids = scope.zichtbare_oer_ids(conn, oer_ids, actief=deps.scope_actief)
        return laad_context(conn, oer_ids, niveau, oer_blokken=deps.oer_blokken)


async def _json_body(request: Request) -> dict | None:
    """JSON-body veilig parsen; None bij ongeldige/lege body of non-object payload."""
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return body if isinstance(body, dict) else None


@router.get("/")
def index(request: Request):
    s = get_sessie(request)
    rol = s.rol if s.rol == "docent" else None
    opties: list[dict] = []
    if rol == "docent":
        deps = deps_van(request)
        with deps.verbinding() as conn:
            opties = data.opleidingen_van_docent(conn, s.gebruiker["id"], deps.scope_actief)
    return templates.TemplateResponse(request, "index.html", {"rol": rol, "opties": opties})


@router.get("/api/opleidingen")
def api_opleidingen(request: Request) -> JSONResponse:
    """Keuzeboom instelling → leerweg → opleiding → cohort voor de publieke kiezer."""
    deps = deps_van(request)
    with deps.verbinding() as conn:
        return JSONResponse(data.opleidingen_boom(conn, deps.scope_actief))


@router.post("/api/vraag")
async def api_vraag(request: Request):
    """Identificeer de OER(s) voor een vraag; bepaal de modus (chat/kies/intake)."""
    body = await _json_body(request)
    if body is None:
        return JSONResponse({"error": "ongeldige json"}, status_code=400)
    vraag = body.get("vraag", "").strip()
    if not vraag:
        return JSONResponse({"modus": "intake"})
    s = get_sessie(request)

    # Al een OER geladen? → direct doorchatten.
    if s.oer_systeem:
        return JSONResponse(
            {
                "modus": "chat",
                "labels": s.oer_labels,
                "oer_onleesbaar": s.oer_onleesbaar,
                "melding": s.melding,
            }
        )

    deps = deps_van(request)
    with deps.verbinding() as conn:
        oers = data.kiesbare_oers(conn, deps.scope_actief)
    # Score op de opgetelde gesprekstekst (eerdere user-beurten + nieuwe vraag), niet op de
    # kale vraag: een vervolgbeurt ("2024", "Tandartsassistent, BOL") heeft de context van
    # eerdere beurten nodig om te matchen. Bij lege historie is dit gelijk aan `vraag`.
    kandidaten = identificeer_oer_kandidaten(oers, s.gesprek.context_tekst(vraag), min_score=1)

    # Eén kandidaat laadt direct — tenzij hij partieel is (de genoemde school biedt de
    # opleiding niet aan; zie identificeer_oer_kandidaten, aanscherping 3): dan kies-modus.
    if len(kandidaten) == 1 and not kandidaten[0]["_partieel"]:
        s.laad_context(_context(request, [kandidaten[0]["id"]]))
        return JSONResponse(
            {
                "modus": "chat",
                "labels": s.oer_labels,
                "oer_ids": s.oer_ids,
                "oer_onleesbaar": s.oer_onleesbaar,
                "melding": s.melding,
            }
        )

    if kandidaten:
        s.wachtende_vraag = vraag
        # Ook opnemen in het gesprek (lege "assistent"-kant, net als een mislukte AI-call —
        # berichten_voor_model() saneert dat al): negeert de gebruiker de picker en typt hij
        # verder, dan telt deze kies-beurt alsnog mee in de opgetelde context_tekst hierboven.
        s.gesprek.voeg_beurt_toe(vraag, "")
        opties = [
            {
                "id": k["id"],
                "label": (
                    f"{k['display_naam']} · "
                    f"{nette_opleiding_naam(str(k.get('crebo') or ''), k['opleiding'])} · "
                    f"{k['leerweg']} {k['cohort']}"
                ),
            }
            for k in kandidaten[:_MAX_KANDIDATEN]
        ]
        return JSONResponse({"modus": "kies", "opties": opties})

    return JSONResponse({"modus": "intake"})


@router.post("/api/kies")
async def api_kies(request: Request):
    """Laad de gekozen OER's als context en geef de wachtende vraag terug."""
    body = await _json_body(request)
    if body is None:
        return JSONResponse({"error": "ongeldige json"}, status_code=400)
    raw_ids = body.get("oer_ids", [])
    deps = deps_van(request)
    with deps.verbinding() as conn:
        oer_ids = data.geldige_oer_ids(
            conn, raw_ids if isinstance(raw_ids, list) else [], deps.scope_actief
        )
    if not oer_ids:
        return JSONResponse({"error": "ongeldige oer_ids"}, status_code=400)
    s = get_sessie(request)
    vraag = s.wachtende_vraag
    s.laad_context(_context(request, oer_ids))  # wist ook wachtende_vraag
    return JSONResponse(
        {
            "labels": s.oer_labels,
            "oer_ids": s.oer_ids,
            "wachtende_vraag": vraag,
            "oer_onleesbaar": s.oer_onleesbaar,
            "melding": s.melding,
        }
    )


# Alleen het begin van het antwoord op een disclaimer-banner controleren (langste banner: 206).
_STATUS_VENSTER = 300


@router.post("/api/chat")
async def api_chat(request: Request):
    """Stream een antwoord (chat of intake) als Server-Sent Events."""
    body = await _json_body(request)
    if body is None:
        return JSONResponse({"error": "ongeldige json"}, status_code=400)
    vraag = body.get("vraag", "").strip()
    s = get_sessie(request)
    epoch_start = s.epoch  # wijzigt de opgeslagen epoch tijdens de stream → late save overslaan
    berichten = s.gesprek.berichten_voor_model(vraag)
    beurt = s.gesprek.begin_beurt(vraag)
    systeem = s.oer_systeem
    heeft_oer = bool(s.oer_ids)
    domeinen = s.domeinen or None
    # Alleen de intake-modus gebruikt de lijst; andere modi besparen de OER-tabelscan.
    instellingen = [] if systeem or heeft_oer else _instellingen(request)
    deps = deps_van(request)
    ai_client = deps.ai_client

    def _leg_afgebroken_vast() -> None:
        """Bewaar vraag + gedeeltelijk antwoord als afgebroken beurt (eenmalig, thread-veilig)."""
        if beurt.breek_af():
            bewaar_sessie_als_actueel(request, epoch_start)

    def stream():
        t_start = time.perf_counter()
        ruw = ""
        ttft_s: float | None = None
        status_gemeld = False
        try:
            if systeem:
                modus = "oer"
                gen = genereer_antwoord(
                    ai_client(), systeem, berichten, web_search_domeinen=domeinen
                )
                yield _sse({"status": "lezen"})
            elif heeft_oer:
                # OER('s) toegewezen maar geen bruikbare bron geladen (onleesbaar + geen
                # KD/instellingsbron) → expliciete melding, geen verwarrende intake-modus.
                modus = "lage_relevantie"
                gen = iter([LAGE_RELEVANTIE_BERICHT])
            else:
                modus = "intake"
                gen = genereer_intake_antwoord(ai_client(), berichten, instellingen)
                yield _sse({"status": "intake"})

            def _tap():
                # Bewaart de ruwe (ongestripte) tekst voor historie en bron-/status-detectie.
                nonlocal ruw
                for item in gen:
                    if isinstance(item, str):
                        beurt.voeg_toe(item)
                        ruw += item
                    yield item

            for chunk in strip_bronnenregel(_tap()):
                if isinstance(chunk, Status):
                    yield _sse({"status": chunk.code})
                    continue
                if ttft_s is None and chunk:
                    ttft_s = round(time.perf_counter() - t_start, 2)
                if chunk:
                    yield _sse({"chunk": chunk})
                # Disclaimer-banner staat vooraan: alleen in het begin van het antwoord checken.
                if modus == "oer" and not status_gemeld and len(ruw) < _STATUS_VENSTER:
                    code = status_uit_tekstbegin(ruw)
                    if code:
                        status_gemeld = True
                        yield _sse({"status": code})
            antwoord = beurt.antwoord
            # `or None`: een sessie zonder register (oud of intake) valt terug op de type-check.
            _, bronnen = (
                splits_bronnen(antwoord, s.bron_register or None) if modus == "oer" else ("", [])
            )
            if not beurt.rond_af([asdict(b) for b in bronnen]):
                return  # tijdens het wachten al als afgebroken vastgelegd (heartbeat-timeout)
            bewaar_sessie_als_actueel(request, epoch_start)
            log.info(
                "chat-beurt klaar: modus=%s domeinen=%d ttft_s=%s totaal_s=%.2f "
                "tekens=%d bronnen=%d",
                modus,
                len(domeinen or ()),
                ttft_s,
                time.perf_counter() - t_start,
                len(antwoord),
                len(bronnen),
            )
            if bronnen:
                yield _sse({"bronnen": [asdict(b) for b in bronnen]})
            yield _sse({"done": True})
        except anthropic.APITimeoutError:
            _leg_afgebroken_vast()
            yield f"data: {json.dumps({'error': 'timeout'})}\n\n"
        except anthropic.AuthenticationError:
            # Ongeldige/ingetrokken ANTHROPIC_API_KEY: apart melden, anders is een
            # config-storing in de UI niet te onderscheiden van een willekeurige bug.
            log.error("chat-stream: Anthropic weigert de API-key (401), check ANTHROPIC_API_KEY")
            _leg_afgebroken_vast()
            yield f"data: {json.dumps({'error': 'auth'})}\n\n"
        except Exception:
            log.exception("chat-stream mislukt")
            _leg_afgebroken_vast()
            yield f"data: {json.dumps({'error': 'onbekend'})}\n\n"

    return StreamingResponse(
        _met_heartbeat(
            stream(),
            heartbeat_s=deps.chat_heartbeat_seconden,
            max_s=deps.chat_max_seconden,
            bij_timeout=_leg_afgebroken_vast,
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/vervolgvragen")
def api_vervolgvragen(request: Request):
    """Klikbare vervolgvragen na het laatste antwoord (best-effort, geen sessie-mutatie)."""
    s = get_sessie(request)
    laatste = s.gesprek.laatste_beurt()
    if not s.oer_systeem or laatste is None:
        return JSONResponse({"vragen": []})

    client = deps_van(request).ai_client()
    vragen = genereer_vervolgvragen(client, laatste.vraag, laatste.antwoord, s.oer_labels)
    return JSONResponse({"vragen": vragen})


@router.get("/api/oer/{oer_id}/bestand")
def api_oer_bestand(request: Request, oer_id: int, download: int = 0):
    """Serveer het OER-bronbestand (PDF inline / markdown) voor de viewer.

    Alleen de OER('s) die in de eigen sessie geladen zijn — anders kon men per id
    elke (ook rechten-beperkte) studiegids enumereren/downloaden. ``?download=1``
    serveert als attachment (mobiele fallback wanneer inline-rendering faalt).
    """
    if oer_id not in get_sessie(request).oer_ids:
        return JSONResponse({"error": "geen toegang"}, status_code=403)
    with deps_van(request).verbinding() as conn:
        row = db.get_oer_document_by_id(conn, oer_id)
    if row is None:
        return JSONResponse({"error": "onbekend"}, status_code=404)
    pad = resolve_oer_pad(row["bestandspad"])
    if not pad.exists():
        return JSONResponse({"error": "bestand ontbreekt"}, status_code=404)
    media = "application/pdf" if pad.suffix.lower() == ".pdf" else "text/plain; charset=utf-8"
    if download:
        # filename= zet automatisch Content-Disposition: attachment
        return FileResponse(pad, media_type=media, filename=pad.name)
    return FileResponse(pad, media_type=media)


@router.post("/api/reset")
async def api_reset(request: Request):
    """Wis het gesprek. Publiek: alles. Ingelogd: alleen het gesprek (OER-context blijft),
    tenzij de body ``{"alles": true}`` meegeeft ("Wissel opleiding": OER + gesprek, rol blijft)."""
    body = await _json_body(request) or {}
    alles = body.get("alles") is True
    s = get_sessie(request)
    if s.rol and not alles:
        s.nieuw_gesprek()
    else:
        s.reset()
    return JSONResponse({"ok": True})


@router.post("/api/ping")
def api_ping() -> Response:
    """Keepalive bij gebruikersactiviteit: de middleware bewaart de sessie (niet-GET), wat
    ``laatst_gebruikt`` ververst. Achter de toegangspoort (/api/* → 401 zonder toegang)."""
    return Response(status_code=204)


@router.get("/api/geschiedenis")
def api_geschiedenis(request: Request):
    """Geef de bewaarde gespreksgeschiedenis terug voor rehydratie bij page-load."""
    s = get_sessie(request)
    return JSONResponse({"beurten": s.gesprek.view_voor_ui(s.bron_register or None)})


# ── Login / sessie ─────────────────────────────────────────────────────────────
@router.get("/login")
def login_form(request: Request, fout: int = 0):
    return templates.TemplateResponse(request, "login.html", {"fout": bool(fout)})


@router.post("/login")
def login_post(
    request: Request,
    rol: str = Form(...),
    identifier: str = Form(...),
    wachtwoord: str = Form(...),
):
    s = get_sessie(request)
    if rol == "student":
        with deps_van(request).verbinding() as conn:
            student = auth_student(conn, identifier, wachtwoord)
        if student:
            s.uitloggen()
            s.rol = "student"
            s.gebruiker = {
                "id": student["id"],
                "naam": student["naam"],
                "studentnummer": student["studentnummer"],
            }
            s.laad_context(_context(request, [student["oer_id"]], "student"))
            return RedirectResponse("/student", status_code=303)
    elif rol == "mentor":
        with deps_van(request).verbinding() as conn:
            mentor = auth_mentor(conn, identifier, wachtwoord)
        if mentor:
            s.uitloggen()
            s.rol = "mentor"
            s.gebruiker = {"id": mentor["id"], "naam": mentor["naam"]}
            return RedirectResponse("/mentor", status_code=303)
    elif rol == "docent":
        with deps_van(request).verbinding() as conn:
            mentor = auth_mentor(conn, identifier, wachtwoord)
        if mentor:
            s.uitloggen()
            s.rol = "docent"
            s.gebruiker = {"id": mentor["id"], "naam": mentor["naam"]}
            return RedirectResponse("/", status_code=303)
    return RedirectResponse("/login?fout=1", status_code=303)


@router.get("/uitloggen")
def uitloggen(request: Request, reden: str = ""):
    get_sessie(request).uitloggen()
    bewaar_sessie(request)  # mutaterende GET → expliciet bewaren (middleware slaat GET over)
    return RedirectResponse("/?reden=inactief" if reden == "inactief" else "/", status_code=303)


def _eis(request: Request, rol: str):
    s = get_sessie(request)
    return s if s.rol == rol else None


# ── Student ─────────────────────────────────────────────────────────────────────
@router.get("/student")
def student_home(request: Request):
    s = _eis(request, "student")
    if not s:
        return RedirectResponse("/login", status_code=303)
    return templates.TemplateResponse(
        request,
        "student_assistent.html",
        {
            "rol": "student",
            "naam": s.gebruiker["naam"],
            "labels": s.oer_labels,
            "oer_onleesbaar": s.oer_onleesbaar,
        },
    )


@router.get("/student/studiegids")
def student_studiegids(request: Request):
    s = _eis(request, "student")
    if not s:
        return RedirectResponse("/login", status_code=303)
    return templates.TemplateResponse(
        request,
        "studiegids.html",
        {
            "oer_id": s.oer_ids[0] if s.oer_ids else None,
            "labels": s.oer_labels,
            "rol": "student",
            "naam": s.gebruiker["naam"],
        },
    )


@router.get("/student/voortgang")
def student_voortgang(request: Request):
    s = _eis(request, "student")
    if not s:
        return RedirectResponse("/login", status_code=303)
    deps = deps_van(request)
    with deps.verbinding() as conn:
        vg = data.voortgang_voor_studentnummer(
            conn, s.gebruiker["studentnummer"], deps.scope_actief
        )
    return templates.TemplateResponse(
        request, "voortgang.html", {"rol": "student", "vg": vg, "naam": s.gebruiker["naam"]}
    )


# ── Mentor ──────────────────────────────────────────────────────────────────────
@router.get("/mentor")
def mentor_home(request: Request):
    s = _eis(request, "mentor")
    if not s:
        return RedirectResponse("/login", status_code=303)
    deps = deps_van(request)
    with deps.verbinding() as conn:
        studenten = data.studenten_van_mentor(conn, s.gebruiker["id"], deps.scope_actief)
    return templates.TemplateResponse(
        request,
        "mentor_studenten.html",
        {"rol": "mentor", "studenten": studenten, "naam": s.gebruiker["naam"]},
    )


@router.get("/mentor/student/{student_id}")
def mentor_sessie(request: Request, student_id: int):
    s = _eis(request, "mentor")
    if not s:
        return RedirectResponse("/login", status_code=303)
    deps = deps_van(request)
    with deps.verbinding() as conn:
        # IDOR-guard: een mentor mag alleen z'n eigen studenten openen.
        eigen = {
            st["id"] for st in data.studenten_van_mentor(conn, s.gebruiker["id"], deps.scope_actief)
        }
        prof = (
            data.profiel_van_student(conn, student_id, deps.scope_actief)
            if student_id in eigen
            else None
        )
    if prof is None:
        return RedirectResponse("/mentor", status_code=303)
    s.nieuw_gesprek()
    s.laad_context(_context(request, [prof["oer_id"]], "mentor"))
    bewaar_sessie(request)  # mutaterende GET → expliciet bewaren (middleware slaat GET over)
    return templates.TemplateResponse(
        request,
        "mentor_sessie.html",
        {
            "rol": "mentor",
            "prof": prof,
            "labels": s.oer_labels,
            "naam": s.gebruiker["naam"],
            "oer_onleesbaar": s.oer_onleesbaar,
        },
    )


# ── Beheer (dev-only) ───────────────────────────────────────────────────────────
@router.get("/beheer")
def beheer_home(request: Request):
    deps = deps_van(request)
    if not deps.beheer_enabled:
        return JSONResponse({"error": "uit"}, status_code=404)
    with deps.verbinding() as conn:
        status = _beheer_status(conn)
    return templates.TemplateResponse(
        request,
        "beheer.html",
        {
            "status": status,
            "instellingen": sorted(_INSTELLING_KEYS),
        },
    )


@router.get("/api/beheer/run")
def beheer_run(request: Request, taak: str, reset: int = 0, instelling: str = ""):
    """Stream de stdout van een vaste beheer-taak als SSE. GET → middleware bewaart niet.

    Veiligheid: dubbele gate (BEHEER_ENABLED + algemene poort), vaste commando-allowlist
    (lijst-vorm exec, geen shell), gevalideerde scope, cwd hard op de subproject-root.
    """
    deps = deps_van(request)
    if not deps.beheer_enabled:
        return JSONResponse({"error": "uit"}, status_code=404)
    cmd = list(_BEHEER_TAKEN.get(taak, []))
    if not cmd:
        return JSONResponse({"error": "onbekende taak"}, status_code=400)
    if taak == "ingest":
        if instelling not in _INSTELLING_KEYS:
            return JSONResponse({"error": "ongeldige instelling"}, status_code=400)
        cmd = cmd + ["--instelling", instelling]
    if reset:
        cmd.append("--reset")

    async def stream():
        # Async subprocess: bij een client-disconnect cancellt starlette het await-punt,
        # waardoor de finally wél bereikt wordt — een sync generator die op een blocking
        # readline() zit kan nooit afgemaakt worden en laat het kind als orphan achter.
        # start_new_session + killpg: dood de hele procesgroep (uv run + child), anders
        # overleeft het kind een SIGTERM aan alleen uv.
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(_PROJECT_ROOT),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            while regel := await proc.stdout.readline():
                tekst = regel.decode("utf-8", "replace").rstrip()
                yield f"data: {json.dumps({'regel': tekst})}\n\n"
            await proc.wait()
            deps.oer_blokken.leeg()  # een (re-)ingest kan OER-teksten/-paden veranderd hebben
            yield f"data: {json.dumps({'done': True, 'exit': proc.returncode})}\n\n"
        finally:
            if proc.returncode is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    return StreamingResponse(stream(), media_type="text/event-stream")


def maak_app(deps: AppDeps) -> FastAPI:
    """Bouw de app op ``deps``: middleware, static files en de routes van ``router``."""
    app = FastAPI(title="De digitale gids — POC")
    app.state.deps = deps
    app.middleware("http")(_toegangspoort)
    # SessionMiddleware ná de poort geregistreerd → draait als buitenste laag, zodat
    # request.session (en dus get_sessie) in de poort beschikbaar is.
    app.add_middleware(
        SessionMiddleware,
        secret_key=deps.session_secret,
        https_only=deps.cookie_https_only,
        same_site="lax",
        max_age=None,  # sessie-cookie: de browser gooit hem weg bij sluiten (geen Max-Age)
    )
    app.mount("/static", StaticFiles(directory=_HIER / "static"), name="static")
    app.include_router(router)
    return app


# Productie-instantie (uvicorn `app_fastapi.main:app`); faalt bij import zonder
# SESSION_SECRET / ALGEMEEN_WACHTWOORD (fail-closed, zie AppDeps).
app = maak_app(AppDeps.uit_env())
