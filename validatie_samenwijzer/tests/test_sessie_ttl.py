"""Sessie-hardening: sessie-cookie (sluit browser → uitgelogd) + 15-min server-TTL."""

from app_fastapi.sessie import _TTL_SECONDEN, Sessie, SessieStore


def test_sessie_cookie_is_session_scoped(maak_client):
    """De cookie heeft geen Max-Age/Expires: de browser gooit hem weg bij sluiten."""
    c = maak_client(toegang=False)
    wachtwoord = c.app.state.deps.algemeen_wachtwoord
    r = c.post("/toegang", data={"wachtwoord": wachtwoord}, follow_redirects=False)
    sc = r.headers.get("set-cookie", "")
    assert "session=" in sc
    assert "max-age" not in sc.lower()
    assert "expires" not in sc.lower()


def test_sessiestore_ttl_default_is_15_min(tmp_path):
    assert _TTL_SECONDEN == 900
    store = SessieStore(tmp_path / "s.db")
    assert store.ttl_seconden == 900
    store.sluit()


def test_sessiestore_ruimt_sessie_op_na_15_min_inactiviteit(tmp_path):
    store = SessieStore(tmp_path / "s.db")
    store.bewaar("sid1", Sessie())
    # kunstmatig verouderen tot net over de grens → opgeruimd bij de volgende bewaar
    store._store().execute(
        "UPDATE sessies SET laatst_gebruikt = laatst_gebruikt - 901 WHERE sid = ?", ("sid1",)
    )
    store._store().commit()
    store.bewaar("sid2", Sessie())  # triggert TTL-opruiming
    assert store.laad("sid1") is None
    assert store.laad("sid2") is not None
    store.sluit()


def test_sessiestore_houdt_recente_sessie_vast(tmp_path):
    store = SessieStore(tmp_path / "s.db")
    store.bewaar("sid1", Sessie())
    store._store().execute(
        "UPDATE sessies SET laatst_gebruikt = laatst_gebruikt - 899 WHERE sid = ?", ("sid1",)
    )
    store._store().commit()
    store.bewaar("sid2", Sessie())
    assert store.laad("sid1") is not None
    store.sluit()
