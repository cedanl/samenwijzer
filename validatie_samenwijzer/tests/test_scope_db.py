"""DB-tests voor scope.zichtbare_oer_ids (filtert oer_ids op de allowlist; alle cohorten)."""

from validatie_samenwijzer import scope


def test_zichtbare_oer_ids_filtert_out_of_scope(conn, seed):
    in_scope = seed.oer(opleiding="Boulanger", crebo="25614", cohort="2025", instelling="curio")
    out_scope = seed.oer(opleiding="Iets", crebo="25749", cohort="2026", instelling="talland")
    assert scope.zichtbare_oer_ids(conn, [in_scope, out_scope]) == [in_scope]


def test_zichtbare_oer_ids_toont_alle_cohorten(conn, seed):
    # Correctie 2026-12-15: alle cohorten van een in-scope opleiding blijven zichtbaar.
    oud = seed.oer(opleiding="Boulanger", crebo="25614", cohort="2024", instelling="curio")
    nieuw = seed.oer(opleiding="Boulanger", crebo="25614", cohort="2025", instelling="curio")
    assert scope.zichtbare_oer_ids(conn, [oud, nieuw]) == [oud, nieuw]


def test_zichtbare_oer_ids_onbekend_id_valt_weg(conn, seed):
    in_scope = seed.oer(crebo="25614", cohort="2025", instelling="curio")
    assert scope.zichtbare_oer_ids(conn, [in_scope, 999999]) == [in_scope]


def test_zichtbare_oer_ids_actief_false_laat_alles(conn, seed):
    a = seed.oer(crebo="25614", cohort="2025", instelling="curio")
    b = seed.oer(crebo="25749", cohort="2026", instelling="talland")
    assert scope.zichtbare_oer_ids(conn, [a, b], actief=False) == [a, b]


def test_zichtbare_oer_ids_behoudt_volgorde(conn, seed):
    a = seed.oer(crebo="25614", cohort="2025", instelling="curio")
    b = seed.oer(crebo="25742", cohort="2026", instelling="curio")
    assert scope.zichtbare_oer_ids(conn, [b, a]) == [b, a]
