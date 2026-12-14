"""Sessie-epoch: een late chat-save mag een gelijktijdige sessiewijziging niet overschrijven.

`/api/chat` laadt de sessie bij het begin van de request en schrijft hem post-stream terug.
Wisselt de gebruiker intussen van opleiding, start hij een nieuw gesprek of logt hij uit, dan
bumpt dat de ``epoch``; de late chat-save ziet dat de opgeslagen epoch is veranderd en slaat
niet op.
"""

from types import SimpleNamespace

from app_fastapi.context import ChatContext
from app_fastapi.sessie import (
    Sessie,
    SessieStore,
    bewaar_sessie_als_actueel,
)


def _ctx(systeem: str = "SYS", oer_ids: list[int] | None = None) -> ChatContext:
    return ChatContext(
        systeem=systeem,
        labels=["l"],
        domeinen=[],
        oer_onleesbaar=False,
        melding="",
        oer_ids=oer_ids or [1],
        bron_register=[],
    )


# ── Unit: epoch op Sessie ────────────────────────────────────────────────────────


def test_epoch_start_op_nul():
    assert Sessie().epoch == 0


def test_reset_bumpt_epoch():
    s = Sessie()
    s.reset()
    assert s.epoch == 1


def test_nieuw_gesprek_bumpt_epoch():
    s = Sessie()
    s.nieuw_gesprek()
    assert s.epoch == 1


def test_laad_context_bumpt_epoch():
    s = Sessie()
    s.laad_context(_ctx())
    assert s.epoch == 1


def test_uitloggen_bumpt_epoch():
    s = Sessie(rol="docent", gebruiker={"id": 1, "naam": "Mentor Een"})
    s.uitloggen()
    assert s.epoch >= 1


def test_epoch_roundtrip_en_oude_dict_zonder_epoch():
    s = Sessie()
    s.reset()
    s.reset()
    assert Sessie.uit_dict(s.naar_dict()).epoch == 2
    # oude rij zonder `epoch`-sleutel → default 0
    oud = {k: v for k, v in s.naar_dict().items() if k != "epoch"}
    assert Sessie.uit_dict(oud).epoch == 0


# ── Unit: guarded save ───────────────────────────────────────────────────────────


def _request_met(store: SessieStore, sid: str, sessie: Sessie):
    """Minimale request-dubbel: app.state.deps.sessie_store + request.state.{sid,sessie}."""
    deps = SimpleNamespace(sessie_store=store)
    app = SimpleNamespace(state=SimpleNamespace(deps=deps))
    return SimpleNamespace(app=app, state=SimpleNamespace(sid=sid, sessie=sessie))


def test_guard_slaat_stale_save_over():
    store = SessieStore(":memory:")
    opgeslagen = Sessie()
    opgeslagen.reset()
    opgeslagen.reset()  # epoch 2: gelijktijdige wijziging
    store.bewaar("sid1", opgeslagen)

    stale = Sessie(oer_systeem="A")  # request-kopie uit de tijd van epoch 1
    stale.epoch = 1
    stale.oer_ids = [9]
    bewaard = bewaar_sessie_als_actueel(_request_met(store, "sid1", stale), epoch_start=1)

    assert bewaard is False
    na = store.laad("sid1")
    assert na is not None and na.epoch == 2 and na.oer_systeem is None and na.oer_ids == []
    store.sluit()


def test_guard_slaat_op_bij_gelijke_epoch():
    store = SessieStore(":memory:")
    store.bewaar("sid1", Sessie())  # epoch 0 in de store

    actueel = Sessie(oer_systeem="A")
    actueel.oer_ids = [9]
    bewaard = bewaar_sessie_als_actueel(_request_met(store, "sid1", actueel), epoch_start=0)

    assert bewaard is True
    na = store.laad("sid1")
    assert na is not None and na.oer_systeem == "A" and na.oer_ids == [9]
    store.sluit()


def test_guard_slaat_niet_op_als_sessie_uit_store_verdwenen_is():
    store = SessieStore(":memory:")  # sid1 bestaat niet (verlopen / opgeruimd)
    bewaard = bewaar_sessie_als_actueel(_request_met(store, "sid1", Sessie()), epoch_start=0)

    assert bewaard is False
    assert store.laad("sid1") is None
    store.sluit()


# ── App-niveau: gelijktijdige wijziging midden in de stream ──────────────────────


def _gelijktijdig_reset(c, bij_chunk, na_wijziging):
    """Generator-factory: tijdens de stream muteert een 'andere request' de opgeslagen sessie
    (reset → epoch bump) en gaat daarna door met ``na_wijziging`` (yield of raise)."""
    store = c.app.state.deps.sessie_store

    def _gen(*a, **k):
        yield bij_chunk
        sid = store.bewaard[-1]
        andere = store.laad(sid)
        assert andere is not None
        andere.reset()  # bv. /api/reset: wissel van opleiding
        store.bewaar(sid, andere)
        yield from na_wijziging()

    return _gen


def test_stale_chat_save_overschrijft_gelijktijdige_reset_niet(client, monkeypatch, stub_context):
    import app_fastapi.main as m

    stub_context(systeem="SYSTEEM-A")
    c = client
    c.post("/api/kies", json={"oer_ids": [1]})
    monkeypatch.setattr(
        m, "genereer_antwoord", _gelijktijdig_reset(c, "Antwoord A. ", lambda: iter(["Rest."]))
    )

    r = c.post("/api/chat", json={"vraag": "vraag over A?"})
    assert r.status_code == 200

    store = c.app.state.deps.sessie_store
    na = store.laad(store.bewaard[-1])
    assert na is not None
    assert na.oer_systeem is None and na.oer_ids == []  # reset-staat, niet A's context
    assert na.gesprek.naar_lijst() == []  # A's beurt is niet teruggeschreven
    assert na.epoch == 2  # kies (1) + reset (2)


def test_stale_afgebroken_beurt_overschrijft_gelijktijdige_reset_niet(
    client, monkeypatch, stub_context
):
    import app_fastapi.main as m

    stub_context(systeem="SYSTEEM-A")
    c = client
    c.post("/api/kies", json={"oer_ids": [1]})

    def _stuk():
        raise RuntimeError("stream kapot")
        yield  # pragma: no cover — maakt dit een generator

    monkeypatch.setattr(m, "genereer_antwoord", _gelijktijdig_reset(c, "Half. ", _stuk))

    c.post("/api/chat", json={"vraag": "vraag over A?"})

    store = c.app.state.deps.sessie_store
    na = store.laad(store.bewaard[-1])
    assert na is not None
    assert na.oer_systeem is None and na.oer_ids == []
    assert na.gesprek.naar_lijst() == []  # afgebroken A-beurt niet teruggeschreven
    assert na.epoch == 2


def test_chat_zonder_gelijktijdige_wijziging_bewaart_beurt_nog_steeds(
    client, monkeypatch, stub_context
):
    """Controle (happy path): zonder gelijktijdige wijziging wordt de beurt gewoon bewaard."""
    import app_fastapi.main as m

    stub_context(systeem="SYSTEEM-A")
    c = client
    c.post("/api/kies", json={"oer_ids": [1]})
    monkeypatch.setattr(m, "genereer_antwoord", lambda *a, **k: iter(["Hallo ", "wereld"]))

    r = c.post("/api/chat", json={"vraag": "vraag?"})
    assert r.status_code == 200

    store = c.app.state.deps.sessie_store
    na = store.laad(store.bewaard[-1])
    assert na is not None
    assert na.oer_ids == [1] and na.oer_systeem == "SYSTEEM-A"
    assert na.epoch == 1  # alleen de kies-bump; de chat-beurt bumpt niet
    lijst = na.gesprek.naar_lijst()
    assert [b["role"] for b in lijst] == ["user", "assistant"]
    assert lijst[-1]["content"] == "Hallo wereld"
