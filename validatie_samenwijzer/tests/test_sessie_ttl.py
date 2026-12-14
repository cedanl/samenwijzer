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


class _Klok:
    """Handmatig voortbewegende klok voor ``SessieStore(klok=...)``."""

    def __init__(self, nu: float = 1_000_000.0) -> None:
        self.nu = nu

    def __call__(self) -> float:
        return self.nu


def test_laad_geeft_verlopen_sessie_niet_terug_zonder_tussentijdse_bewaar(tmp_path):
    klok = _Klok()
    store = SessieStore(tmp_path / "s.db", klok=klok)
    store.bewaar("sid1", Sessie(toegang=True))
    klok.nu += 901  # net voorbij de 15-min-grens; géén bewaar ertussen
    assert store.laad("sid1") is None
    store.sluit()


def test_laad_geeft_sessie_binnen_15_min_nog_terug(tmp_path):
    klok = _Klok()
    store = SessieStore(tmp_path / "s.db", klok=klok)
    store.bewaar("sid1", Sessie(toegang=True))
    klok.nu += 899
    sessie = store.laad("sid1")
    assert sessie is not None
    assert sessie.toegang is True
    store.sluit()


def test_laad_verwijdert_de_verlopen_rij_zodat_bewaar_hem_niet_herleeft(tmp_path):
    klok = _Klok()
    store = SessieStore(tmp_path / "s.db", klok=klok)
    store.bewaar("sid1", Sessie(toegang=True))
    klok.nu += 901
    assert store.laad("sid1") is None
    rij = store._store().execute("SELECT 1 FROM sessies WHERE sid = ?", ("sid1",)).fetchone()
    assert rij is None
    store.sluit()
