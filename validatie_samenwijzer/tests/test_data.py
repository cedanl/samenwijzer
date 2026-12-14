"""Tests voor ``app_fastapi.data`` (data-helpers voor de ingelogde pagina's)."""

import validatie_samenwijzer.db as db
from app_fastapi import data
from validatie_samenwijzer.opleiding import nette_opleiding_naam


def test_opleidingen_van_docent_alleen_in_scope(conn, seed):
    in_scope = seed.oer(
        "Verzorgende IG",
        crebo="25122",
        cohort="2025",
        leerweg="BOL",
        instelling="kwic",
        display="Koning Willem I College",
    )
    buiten_scope = seed.oer(
        "Kok",
        crebo="99999",
        cohort="2025",
        leerweg="BOL",
        instelling="kwic",
        display="Koning Willem I College",
    )
    mentor_id = seed.mentor("Docent Een", instelling="kwic")
    db.koppel_mentor_oer(conn, mentor_id, in_scope)
    db.koppel_mentor_oer(conn, mentor_id, buiten_scope)

    resultaat = data.opleidingen_van_docent(conn, mentor_id, scope_actief=True)

    assert len(resultaat) == 1
    assert resultaat[0]["oer_id"] == in_scope
    label = resultaat[0]["label"]
    # Autoritatieve naam (zoals de publieke kiezer), niet de ruwe/geschoonde opleidingsstring.
    assert label.startswith(nette_opleiding_naam("25122", "Verzorgende IG"))
    assert "BOL 2025" in label
    assert "Koning Willem I College" in label


def test_opleidingen_van_docent_gesorteerd_op_label(conn, seed):
    z_oer = seed.oer(
        "Zorghulp", crebo="25122", instelling="kwic", display="Koning Willem I College"
    )
    a_oer = seed.oer(
        "Administratie", crebo="25779", instelling="kwic", display="Koning Willem I College"
    )
    mentor_id = seed.mentor("Docent Twee", instelling="kwic")
    db.koppel_mentor_oer(conn, mentor_id, z_oer)
    db.koppel_mentor_oer(conn, mentor_id, a_oer)

    resultaat = data.opleidingen_van_docent(conn, mentor_id, scope_actief=True)

    labels = [r["label"] for r in resultaat]
    assert labels == sorted(labels)
    assert {r["oer_id"] for r in resultaat} == {z_oer, a_oer}
