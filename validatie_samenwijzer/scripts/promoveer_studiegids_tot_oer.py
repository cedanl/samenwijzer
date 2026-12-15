"""Promoveer een geleverd document (bv. een studiegids) tot de leidende OER van een opleiding.

Sommige instellingen leveren geen document met de titel "OER"; hun leidende onderwijsdocument heet
anders (bij Deltion Verpleegkunde: de *studiegids*). Dit script tilt zo'n reeds geïngest document
uit de ``documenten``-laag naar de ``oer_documenten``-laag voor een nieuw cohort, en hangt de
bijbehorende 2026-documenten die (verkeerd) aan de oude crebo hingen om naar de nieuwe opleiding.
De oude cohort-OER blijft ongemoeid staan (álle cohorten blijven zichtbaar).

Idempotent: bestaat de OER al, dan wordt alleen ontbrekend werk gedaan. Gebruik ``--dry-run`` om te
zien wat er zou gebeuren zonder te schrijven.

Let op (self-healing): een ``ingest_bronmateriaal.py``-herloop voor dezelfde instelling maakt de
studiegids weer aan als *document* onder de oude crebo. Draai dit script daarna opnieuw; het
herstelt de OER-promotie. Zo verdwijnt de promotie ook niet stil na een volledige prod-re-seed.

Ontwerp: ``docs/plans/2026-12-15-deltion-studiegids-als-oer-design.md``.
"""

from __future__ import annotations

import argparse
import logging
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from validatie_samenwijzer import db
from validatie_samenwijzer.ingest import (
    _kerntaken_uit_kd,
    _pad_kwalificatiedossier,
    extraheer_kerntaken,
)

log = logging.getLogger("promoveer_studiegids")


@dataclass(frozen=True)
class Promotie:
    """Eén document-naar-OER-promotie.

    ``studiegids_bestandspad`` is het ``oer_documenten``/``documenten``-pad (relatief aan de
    oeren-root) van het document dat de OER wordt. ``verplaats_bestandspaden`` zijn documenten die
    van ``oude_crebo`` naar ``crebo`` moeten verhuizen.
    """

    instelling: str
    opleiding: str
    crebo: str
    cohort: str
    leerweg: str
    studiegids_bestandspad: str
    oude_crebo: str
    verplaats_bestandspaden: tuple[str, ...] = field(default_factory=tuple)


def _oeren_root(oeren_pad: Path) -> Path:
    """Repo-root waar ``oeren/...``-paden onder vallen (oeren_pad is .../oeren)."""
    return oeren_pad.resolve().parent


def _kerntaken_voor(tekst: str, crebo: str) -> list[dict]:
    """Kerntaken uit de OER-tekst; valt terug op het landelijke KD als de tekst er geen oplevert."""
    kerntaken = extraheer_kerntaken(tekst)
    if kerntaken:
        return kerntaken
    kd_pad = _pad_kwalificatiedossier(crebo)
    if kd_pad is None:
        return []
    try:
        kd_tekst = kd_pad.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        log.warning("Kan KD niet lezen voor crebo %s: %s", crebo, e)
        return []
    return _kerntaken_uit_kd(kd_tekst)


def promoveer(
    conn: sqlite3.Connection, p: Promotie, oeren_pad: Path, *, dry_run: bool = False
) -> dict[str, int]:
    """Voer één promotie uit. Geeft een telling terug van wat er is (of zou worden) gedaan.

    Stappen (alle idempotent):
      1. OER-rij aanmaken voor (instelling, crebo, cohort, leerweg) → bestandspad = de studiegids,
         met kerntaken (uit de tekst, anders uit het KD) en geindexeerd=1.
      2. De studiegids-documentrij verwijderen (hij is nu de OER, niet langer een los document).
      3. ``verplaats_bestandspaden`` van ``oude_crebo`` naar ``crebo`` omhangen.
    """
    inst = db.get_instelling_by_naam(conn, p.instelling)
    if inst is None:
        raise RuntimeError(f"Instelling {p.instelling!r} niet gevonden.")
    telling = {"oer_aangemaakt": 0, "kerntaken": 0, "studiegids_verwijderd": 0, "verplaatst": 0}

    bestaand = db.get_oer_document(conn, inst["id"], p.crebo, p.cohort, p.leerweg)
    if bestaand is None:
        tekst_pad = _oeren_root(oeren_pad) / p.studiegids_bestandspad
        tekst = (
            tekst_pad.read_text(encoding="utf-8", errors="replace") if tekst_pad.exists() else ""
        )
        if not tekst:
            raise RuntimeError(f"Studiegids-tekst niet leesbaar: {tekst_pad}")
        kerntaken = _kerntaken_voor(tekst, p.crebo)
        log.info(
            "OER %s/%s %s %s ← %s (%d kerntaken)%s",
            p.instelling,
            p.crebo,
            p.leerweg,
            p.cohort,
            p.studiegids_bestandspad,
            len(kerntaken),
            " [dry-run]" if dry_run else "",
        )
        telling["oer_aangemaakt"] = 1
        telling["kerntaken"] = len(kerntaken)
        if not dry_run:
            oer_id = db.voeg_oer_document_toe(
                conn,
                inst["id"],
                p.opleiding,
                p.crebo,
                p.cohort,
                p.leerweg,
                p.studiegids_bestandspad,
            )
            for kt in kerntaken:
                db.voeg_kerntaak_toe(
                    conn,
                    oer_id=oer_id,
                    code=kt["code"],
                    naam=kt["naam"],
                    type=kt["type"],
                    volgorde=kt["volgorde"],
                )
            db.markeer_geindexeerd(conn, oer_id)
    else:
        log.info(
            "OER %s/%s %s %s bestaat al (id=%s) — overslaan.",
            p.instelling,
            p.crebo,
            p.leerweg,
            p.cohort,
            bestaand["id"],
        )

    # 2. studiegids-documentrij verwijderen (nu OER, geen los document meer)
    rij = conn.execute(
        "SELECT id FROM documenten WHERE instelling_id=? AND bestandspad=?",
        (inst["id"], p.studiegids_bestandspad),
    ).fetchone()
    if rij is not None:
        log.info(
            "Studiegids-document id=%s verwijderen%s", rij["id"], " [dry-run]" if dry_run else ""
        )
        telling["studiegids_verwijderd"] = 1
        if not dry_run:
            conn.execute("DELETE FROM documenten WHERE id=?", (rij["id"],))

    # 3. bijbehorende documenten omhangen oude_crebo → crebo
    for pad in p.verplaats_bestandspaden:
        rij = conn.execute(
            "SELECT id, crebo FROM documenten WHERE instelling_id=? AND bestandspad=?",
            (inst["id"], pad),
        ).fetchone()
        if rij is None:
            log.warning("Te verplaatsen document niet gevonden: %s", pad)
            continue
        if str(rij["crebo"]) == p.crebo:
            continue  # al goed
        log.info(
            "Document id=%s crebo %s→%s (%s)%s",
            rij["id"],
            rij["crebo"],
            p.crebo,
            pad,
            " [dry-run]" if dry_run else "",
        )
        telling["verplaatst"] += 1
        if not dry_run:
            conn.execute("UPDATE documenten SET crebo=? WHERE id=?", (p.crebo, rij["id"]))

    if not dry_run:
        conn.commit()
    return telling


# ── Concrete promoties ───────────────────────────────────────────────────────

_DELTION_VP = Promotie(
    instelling="deltion",
    opleiding="Mbo-Verpleegkundige",
    crebo="27145",
    cohort="2026",
    leerweg="BOL",
    studiegids_bestandspad=(
        "oeren/deltion_oeren/_documenten/studiegids/studiegids-27145-bol-2026-25655.md"
    ),
    oude_crebo="25655",
    verplaats_bestandspaden=(
        "oeren/deltion_oeren/_documenten/examenplan/27145-examenplan-2026-25655.md",
        "oeren/deltion_oeren/_documenten/examenplan/27145-examenplan-keuzedelen-2026-25655.md",
        "oeren/deltion_oeren/_documenten/onderwijsplan/curriculum-verpleegkunde-bol-2026-25655.md",
        "oeren/deltion_oeren/_documenten/studiegids/stagegids-verpleegkunde-25655.md",
    ),
)

PROMOTIES: dict[str, Promotie] = {"deltion-vp": _DELTION_VP}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("promotie", choices=sorted(PROMOTIES), help="Welke promotie uitvoeren.")
    parser.add_argument("--db", default="data/validatie.db", help="Pad naar validatie.db.")
    parser.add_argument("--oeren", default="../oeren", help="Pad naar de oeren-map.")
    parser.add_argument("--dry-run", action="store_true", help="Toon zonder te schrijven.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    telling = promoveer(conn, PROMOTIES[args.promotie], Path(args.oeren), dry_run=args.dry_run)
    print(f"{'[dry-run] ' if args.dry_run else ''}resultaat: {telling}")


if __name__ == "__main__":
    main()
