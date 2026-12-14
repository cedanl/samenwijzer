"""Sessie-hardening: sessie-cookie (sluit browser → uitgelogd) + rol-afhankelijke server-TTL
(15 min ingelogd, 6 u publiek)."""

from app_fastapi.sessie import _TTL_PUBLIEK, _TTL_SECONDEN, Sessie, SessieStore


def _ingelogd() -> Sessie:
    s = Sessie(toegang=True)
    s.rol = "docent"
    return s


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
    assert _TTL_PUBLIEK == 6 * 3600
    store = SessieStore(tmp_path / "s.db")
    assert store.ttl_seconden == 900
    assert store.ttl_publiek == 6 * 3600
    store.sluit()


def test_sessiestore_laat_ingelogde_sessie_vervallen_na_15_min_inactiviteit(tmp_path):
    store = SessieStore(tmp_path / "s.db")
    store.bewaar("sid1", _ingelogd())
    # kunstmatig verouderen tot net over de grens
    store._store().execute(
        "UPDATE sessies SET laatst_gebruikt = laatst_gebruikt - 901 WHERE sid = ?", ("sid1",)
    )
    store._store().commit()
    store.bewaar("sid2", Sessie())
    assert store.laad("sid1") is None
    assert store.laad("sid2") is not None
    store.sluit()


def test_sessiestore_houdt_recente_ingelogde_sessie_vast(tmp_path):
    store = SessieStore(tmp_path / "s.db")
    store.bewaar("sid1", _ingelogd())
    store._store().execute(
        "UPDATE sessies SET laatst_gebruikt = laatst_gebruikt - 899 WHERE sid = ?", ("sid1",)
    )
    store._store().commit()
    store.bewaar("sid2", Sessie())
    assert store.laad("sid1") is not None
    store.sluit()


def test_bewaar_ruimt_pas_op_de_publieke_grens_op(tmp_path):
    """De bulk-opruiming gebruikt de langste TTL: een publieke rij gaat er niet te vroeg uit."""
    store = SessieStore(tmp_path / "s.db")
    store.bewaar("pub", Sessie(toegang=True))
    store._store().execute(
        "UPDATE sessies SET laatst_gebruikt = laatst_gebruikt - ? WHERE sid = ?",
        (_TTL_PUBLIEK - 60, "pub"),
    )
    store._store().commit()
    store.bewaar("sid2", Sessie())
    assert store._store().execute("SELECT 1 FROM sessies WHERE sid='pub'").fetchone() is not None
    store._store().execute(
        "UPDATE sessies SET laatst_gebruikt = laatst_gebruikt - 120 WHERE sid='pub'"
    )
    store._store().commit()
    store.bewaar("sid3", Sessie())  # nu voorbij ttl_publiek → bulk-opruiming
    assert store._store().execute("SELECT 1 FROM sessies WHERE sid='pub'").fetchone() is None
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
    store.bewaar("sid1", _ingelogd())
    klok.nu += 901  # net voorbij de 15-min-grens; géén bewaar ertussen
    assert store.laad("sid1") is None
    store.sluit()


def test_laad_geeft_sessie_binnen_15_min_nog_terug(tmp_path):
    klok = _Klok()
    store = SessieStore(tmp_path / "s.db", klok=klok)
    store.bewaar("sid1", _ingelogd())
    klok.nu += 899
    sessie = store.laad("sid1")
    assert sessie is not None
    assert sessie.toegang is True
    store.sluit()


def test_laad_verwijdert_de_verlopen_rij_zodat_bewaar_hem_niet_herleeft(tmp_path):
    klok = _Klok()
    store = SessieStore(tmp_path / "s.db", klok=klok)
    store.bewaar("sid1", _ingelogd())
    klok.nu += 901
    assert store.laad("sid1") is None
    rij = store._store().execute("SELECT 1 FROM sessies WHERE sid = ?", ("sid1",)).fetchone()
    assert rij is None
    store.sluit()


def test_publieke_sessie_zonder_rol_vervalt_niet_na_15_min(tmp_path):
    """Publieke / toegang-only sessie (geen rol): 6-uurs-TTL, dus 901 s idle is nog geldig."""
    klok = _Klok()
    store = SessieStore(tmp_path / "s.db", klok=klok)
    store.bewaar("pub", Sessie(toegang=True))
    klok.nu += 901
    assert store.laad("pub") is not None
    klok.nu += _TTL_PUBLIEK  # nu ruim voorbij de publieke grens
    assert store.laad("pub") is None
    rij = store._store().execute("SELECT 1 FROM sessies WHERE sid = ?", ("pub",)).fetchone()
    assert rij is None
    store.sluit()


def test_publieke_sessie_grens_ligt_op_ttl_publiek(tmp_path):
    klok = _Klok()
    store = SessieStore(tmp_path / "s.db", klok=klok)
    store.bewaar("pub", Sessie(toegang=True))
    klok.nu += _TTL_PUBLIEK - 1
    assert store.laad("pub") is not None
    klok.nu += 2  # net voorbij ttl_publiek (laatst_gebruikt is niet ververst door laad)
    assert store.laad("pub") is None
    store.sluit()
