"""Test voor de documents-only-opleiding-bouwsteen (``scripts/maak_documenten_only_opleiding.py``).

Fake-crebo zonder landelijk KD → KD-kerntaken leeg (deterministisch 0); anker wordt toch gemaakt.
"""

import sys
from pathlib import Path

from validatie_samenwijzer import db

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import maak_documenten_only_opleiding as mko  # noqa: E402


def test_maak_anker_kopieert_docs_en_is_idempotent(conn, seed):
    inst = seed.instelling("deltion", "Deltion College")
    bron_pad = "oeren/deltion_oeren/_documenten/examenplan/ex.md"
    db.voeg_document_toe(
        conn,
        inst,
        "examenplan",
        "Examenplan",
        bron_pad,
        bereik="opleiding",
        crebo="99900",
        zichtbaarheid="publiek",
    )

    o = mko.DocOnly(
        instelling="deltion",
        opleiding="Testopleiding",
        crebo="99902",
        cohort="2026",
        leerweg="BOL",
        bron_crebo="99900",
        anchor_bestandspad="oeren/deltion_oeren/_geen_oer/99902-2026.md",
        kopieer_bestandspaden=(bron_pad,),
    )

    t1 = mko.maak(conn, o)
    assert t1 == {"anker_aangemaakt": 1, "kerntaken": 0, "docs_gekoppeld": 1}

    oer = db.get_oer_document(conn, inst, "99902", "2026", "BOL")
    assert oer is not None and oer["geindexeerd"] == 1
    # origineel blijft onder bron-crebo + kopie onder nieuwe crebo = 2 rijen voor dit bestandspad
    assert (
        conn.execute("SELECT COUNT(*) FROM documenten WHERE bestandspad=?", (bron_pad,)).fetchone()[
            0
        ]
        == 2
    )
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM documenten WHERE crebo='99902' AND bestandspad=?", (bron_pad,)
        ).fetchone()[0]
        == 1
    )

    # tweede run: idempotent
    t2 = mko.maak(conn, o)
    assert t2 == {"anker_aangemaakt": 0, "kerntaken": 0, "docs_gekoppeld": 0}
