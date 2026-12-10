"""Ingelogde routes lekken geen out-of-scope opleiding via studentenlijst/kerntaken/profiel."""

from app_fastapi import data


def _mentor_met_student(seed, instelling, crebo, display):
    oid = seed.oer(crebo=crebo, cohort="2026", instelling=instelling, display=display)
    mid = seed.mentor(instelling=instelling)
    sn = f"{crebo}001"
    seed.student(sn, oid, mid)
    return mid, sn


def test_mentor_lijst_dropt_out_of_scope_student(conn, seed):
    mid, _ = _mentor_met_student(seed, "talland", "25749", "Talland")
    assert data.studenten_van_mentor(conn, mid, scope_actief=True) == []


def test_mentor_lijst_houdt_in_scope_student(conn, seed):
    mid, _ = _mentor_met_student(seed, "curio", "27060", "Curio")
    lijst = data.studenten_van_mentor(conn, mid, scope_actief=True)
    assert len(lijst) == 1


def test_mentor_lijst_scope_uit_houdt_alles(conn, seed):
    mid, _ = _mentor_met_student(seed, "talland", "25749", "Talland")
    assert len(data.studenten_van_mentor(conn, mid, scope_actief=False)) == 1


def test_profiel_out_of_scope_geeft_none(conn, seed):
    oid = seed.oer(crebo="25749", cohort="2026", instelling="talland", display="Talland")
    mid = seed.mentor(instelling="talland")
    sid = seed.student("25749001", oid, mid)
    assert data.profiel_van_student(conn, sid, scope_actief=True) is None
    assert data.profiel_van_student(conn, sid, scope_actief=False) is not None


def test_voortgang_out_of_scope_zonder_kerntaken_en_neutraal_label(conn, seed):
    oid = seed.oer(
        opleiding="Paardensport", crebo="25749", cohort="2026",
        instelling="talland", display="Talland",
    )  # fmt: skip
    mid = seed.mentor(instelling="talland")
    seed.student("25749002", oid, mid)
    vg = data.voortgang_voor_studentnummer(conn, "25749002", scope_actief=True)
    assert vg["kerntaken"] == []
    assert "Talland" not in vg["opleiding_label"]
    assert "Paardensport" not in vg["opleiding_label"]
