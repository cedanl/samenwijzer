"""Test voor de herbruikbare studiegids→OER-promotie (``scripts/promoveer_studiegids_tot_oer.py``).

Gebruikt fake-crebo's zonder landelijk KD, zodat de KD-fallback leeg blijft en het kerntaken-aantal
deterministisch 0 is (de promotie maakt dan nog steeds de OER aan).
"""

import sys
from pathlib import Path

from validatie_samenwijzer import db

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import promoveer_studiegids_tot_oer as promo  # noqa: E402


def test_promoveer_maakt_oer_verplaatst_docs_en_is_idempotent(conn, seed, tmp_path):
    inst = seed.instelling("deltion", "Deltion College")
    oeren = tmp_path / "oeren"
    sg_pad = "oeren/deltion_oeren/_documenten/studiegids/studiegids.md"
    examen_pad = "oeren/deltion_oeren/_documenten/examenplan/examenplan.md"

    bestand = oeren.parent / sg_pad  # = tmp_path / sg_pad
    bestand.parent.mkdir(parents=True)
    bestand.write_text("# Studiegids Testopleiding", encoding="utf-8")

    db.voeg_document_toe(conn, inst, "studiegids", "Studiegids", sg_pad, crebo="99900")
    db.voeg_document_toe(conn, inst, "examenplan", "Examenplan", examen_pad, crebo="99900")

    p = promo.Promotie(
        instelling="deltion",
        opleiding="Testopleiding",
        crebo="99901",
        cohort="2026",
        leerweg="BOL",
        studiegids_bestandspad=sg_pad,
        oude_crebo="99900",
        verplaats_bestandspaden=(examen_pad,),
    )

    t1 = promo.promoveer(conn, p, oeren)
    assert t1 == {"oer_aangemaakt": 1, "kerntaken": 0, "studiegids_verwijderd": 1, "verplaatst": 1}

    oer = db.get_oer_document(conn, inst, "99901", "2026", "BOL")
    assert oer is not None and oer["geindexeerd"] == 1
    # studiegids-document is weg (nu de OER); examenplan hangt nu aan de nieuwe crebo
    assert (
        conn.execute("SELECT COUNT(*) FROM documenten WHERE bestandspad=?", (sg_pad,)).fetchone()[0]
        == 0
    )
    assert (
        conn.execute("SELECT crebo FROM documenten WHERE bestandspad=?", (examen_pad,)).fetchone()[
            0
        ]
        == "99901"
    )

    # tweede run: idempotent, niets meer te doen
    t2 = promo.promoveer(conn, p, oeren)
    assert t2 == {"oer_aangemaakt": 0, "kerntaken": 0, "studiegids_verwijderd": 0, "verplaatst": 0}
