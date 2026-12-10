"""Mentor-lek: _opleiding_label mag geen out-of-scope instelling/opleiding tonen."""

from app_fastapi import data


def test_opleiding_label_verbergt_out_of_scope_naam(conn, seed):
    oid = seed.oer(
        opleiding="Paardensport", crebo="25749", cohort="2026",
        instelling="talland", display="Talland",
    )  # fmt: skip
    label, _ = data._opleiding_label(conn, oid, scope_actief=True)
    assert "Talland" not in label
    assert "Paardensport" not in label


def test_opleiding_label_toont_in_scope_naam(conn, seed):
    oid = seed.oer(
        opleiding="Kok", crebo="27060", cohort="2026", instelling="curio", display="Curio"
    )
    label, _ = data._opleiding_label(conn, oid, scope_actief=True)
    assert "Curio" in label


def test_opleiding_label_scope_uit_toont_alles(conn, seed):
    oid = seed.oer(
        opleiding="Paardensport", crebo="25749", cohort="2026",
        instelling="talland", display="Talland",
    )  # fmt: skip
    label, _ = data._opleiding_label(conn, oid, scope_actief=False)
    assert "Talland" in label
