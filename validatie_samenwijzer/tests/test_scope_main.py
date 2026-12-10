"""Tests voor scope-afbakening op de intake-instellingenlijst en de ingelogde context."""

import types

import app_fastapi.main as m


def _request(deps):
    return types.SimpleNamespace(
        app=types.SimpleNamespace(state=types.SimpleNamespace(deps=deps))
    )


def test_instellingen_lijst_alleen_in_scope(maak_deps, conn, seed):
    seed.oer(crebo="25614", cohort="2025", instelling="curio", display="Curio")
    seed.oer(crebo="25749", cohort="2026", instelling="talland", display="Talland")
    deps = maak_deps(scope_actief=True)
    namen = m._instellingen(_request(deps))
    assert "Curio" in namen
    assert "Talland" not in namen


def test_instellingen_lijst_scope_uit_toont_alles(maak_deps, conn, seed):
    seed.oer(crebo="25614", cohort="2025", instelling="curio", display="Curio")
    seed.oer(crebo="25749", cohort="2026", instelling="talland", display="Talland")
    deps = maak_deps(scope_actief=False)
    namen = m._instellingen(_request(deps))
    assert {"Curio", "Talland"} <= set(namen)


def test_context_laat_out_of_scope_id_vallen(maak_deps, conn, seed, monkeypatch):
    out = seed.oer(crebo="25749", cohort="2026", instelling="talland", display="Talland", tekst="x")
    gezien: list[list[int]] = []
    monkeypatch.setattr(m, "laad_context", lambda conn, oer_ids, *a, **k: gezien.append(list(oer_ids)))
    deps = maak_deps(scope_actief=True)
    m._context(_request(deps), [out], "student")
    assert gezien == [[]]


def test_context_scope_uit_behoudt_id(maak_deps, conn, seed, monkeypatch):
    out = seed.oer(crebo="25749", cohort="2026", instelling="talland", display="Talland", tekst="x")
    gezien: list[list[int]] = []
    monkeypatch.setattr(m, "laad_context", lambda conn, oer_ids, *a, **k: gezien.append(list(oer_ids)))
    deps = maak_deps(scope_actief=False)
    m._context(_request(deps), [out], "student")
    assert gezien == [[out]]
