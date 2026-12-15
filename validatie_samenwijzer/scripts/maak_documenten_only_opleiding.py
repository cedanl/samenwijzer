"""Maak een *documents-only* opleiding: kiesbaar, maar zonder eigen OER/studiegids.

Sommige opleidingen leveren geen leidend onderwijsdocument (geen OER én geen studiegids), alleen
losse documenten (examenplan, onderwijsplanning, BPV-gids, …). Per Ed's regel wordt zo'n opleiding
dan **beantwoord op basis van de aanwezige documenten + het landelijke KD**, niet op basis van een
(verzonnen) OER. Dit script maakt zulke opleidingen kiesbaar:

1. Een *anker* in ``oer_documenten`` (crebo, cohort, leerweg) met een bestandspad dat bewust **niet
   bestaat** → lege OER-tekst → de chat valt terug op KD + documenten (``_OER_ONLEESBAAR``). Geen
   verzonnen OER-bestand in de ``oeren/``-map. Kerntaken komen uit het landelijke KD.
2. De bijbehorende documenten worden **additief gekopieerd** onder de nieuwe crebo (de originelen
   onder de bron-crebo blijven staan): zo deelt een dossier (bv. Pedagogisch Werk 23285) zijn
   niveau-4-documenten met beide opleidingen (GPM 25697 + OA 25698).

Idempotent; ``--dry-run`` toont zonder te schrijven. Ontwerp:
``docs/plans/2026-12-15-deltion-studiegids-als-oer-design.md``.
"""

from __future__ import annotations

import argparse
import logging
import sqlite3
from dataclasses import dataclass, field

from validatie_samenwijzer import db
from validatie_samenwijzer.ingest import _kerntaken_uit_kd, _pad_kwalificatiedossier

log = logging.getLogger("documenten_only")


@dataclass(frozen=True)
class DocOnly:
    """Eén documents-only opleiding.

    ``anchor_bestandspad`` wijst bewust naar een niet-bestaand pad (lege OER-tekst). ``bron_crebo``
    is waar de te kopiëren documenten nu hangen; ``kopieer_bestandspaden`` worden onder ``crebo``
    gedupliceerd (soort/titel/bereik/zichtbaarheid/gevoeligheid/leerweg/cohort uit de bronrij).
    """

    instelling: str
    opleiding: str
    crebo: str
    cohort: str
    leerweg: str
    bron_crebo: str
    anchor_bestandspad: str
    kopieer_bestandspaden: tuple[str, ...] = field(default_factory=tuple)


def _kd_kerntaken(crebo: str) -> list[dict]:
    kd_pad = _pad_kwalificatiedossier(crebo)
    if kd_pad is None or not kd_pad.exists():
        return []
    return _kerntaken_uit_kd(kd_pad.read_text(encoding="utf-8", errors="replace"))


def maak(conn: sqlite3.Connection, o: DocOnly, *, dry_run: bool = False) -> dict[str, int]:
    """Maak de opleiding + koppel de documenten. Idempotent; geeft een telling terug."""
    inst = db.get_instelling_by_naam(conn, o.instelling)
    if inst is None:
        raise RuntimeError(f"Instelling {o.instelling!r} niet gevonden.")
    inst_id = inst["id"]
    telling = {"anker_aangemaakt": 0, "kerntaken": 0, "docs_gekoppeld": 0}

    bestaand = db.get_oer_document(conn, inst_id, o.crebo, o.cohort, o.leerweg)
    if bestaand is None:
        kerntaken = _kd_kerntaken(o.crebo)
        log.info(
            "Anker %s/%s %s %s (geen OER, %d KD-kerntaken)%s",
            o.instelling,
            o.crebo,
            o.leerweg,
            o.cohort,
            len(kerntaken),
            " [dry-run]" if dry_run else "",
        )
        telling["anker_aangemaakt"] = 1
        telling["kerntaken"] = len(kerntaken)
        if not dry_run:
            oer_id = db.voeg_oer_document_toe(
                conn, inst_id, o.opleiding, o.crebo, o.cohort, o.leerweg, o.anchor_bestandspad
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
            "Anker %s/%s %s %s bestaat al (id=%s).",
            o.instelling,
            o.crebo,
            o.leerweg,
            o.cohort,
            bestaand["id"],
        )

    for pad in o.kopieer_bestandspaden:
        al = conn.execute(
            "SELECT 1 FROM documenten WHERE instelling_id=? AND crebo=? AND bestandspad=?",
            (inst_id, o.crebo, pad),
        ).fetchone()
        if al is not None:
            continue
        bron = conn.execute(
            "SELECT * FROM documenten WHERE instelling_id=? AND crebo=? AND bestandspad=?",
            (inst_id, o.bron_crebo, pad),
        ).fetchone()
        if bron is None:
            log.warning("Bron-document niet gevonden onder crebo %s: %s", o.bron_crebo, pad)
            continue
        log.info("Koppel '%s' aan %s%s", bron["titel"], o.crebo, " [dry-run]" if dry_run else "")
        telling["docs_gekoppeld"] += 1
        if not dry_run:
            # Volledige-rij-kopie: neemt geindexeerd/gereviewd/content_hash van de (al gereviewde)
            # bronrij over, zodat get_documenten_voor_context de kopie ook serveert. Alleen crebo
            # (nieuwe opleiding), leerweg ('' = elke leerweg) en cohort worden overschreven.
            waarden = {k: bron[k] for k in bron.keys() if k != "id"}
            waarden["crebo"] = o.crebo
            waarden["leerweg"] = ""
            waarden["cohort"] = o.cohort
            kolommen = list(waarden)
            conn.execute(
                f"INSERT INTO documenten ({','.join(kolommen)}) "
                f"VALUES ({','.join('?' for _ in kolommen)})",
                [waarden[k] for k in kolommen],
            )

    if not dry_run:
        conn.commit()
    return telling


# ── Concrete opleidingen ─────────────────────────────────────────────────────

_D = "oeren/deltion_oeren/_documenten"
_PW_GEDEELD = (
    f"{_D}/examenplan/23285-examenplan-2026-23285.md",
    f"{_D}/examenplan/23285-examenplan-keuzedelen-2026-23285.md",
    f"{_D}/keuzedelen/keuzedelengids-pw-23285.md",
    f"{_D}/studiegids/informatiegids-bpv-pw-bbl-23285.md",
    f"{_D}/studiegids/informatiegids-bpv-pw-bol-23285.md",
)
_DELTION_GPM = DocOnly(
    instelling="deltion",
    opleiding="Gespecialiseerd pedagogisch medewerker",
    crebo="25697",
    cohort="2026",
    leerweg="BOL",
    bron_crebo="23285",
    anchor_bestandspad="oeren/deltion_oeren/_geen_oer/25697-2026.md",
    kopieer_bestandspaden=_PW_GEDEELD + (f"{_D}/onderwijsplan/onderwijsplanning-gpm-23285.md",),
)
_DELTION_OA = DocOnly(
    instelling="deltion",
    opleiding="Onderwijsassistent",
    crebo="25698",
    cohort="2026",
    leerweg="BOL",
    bron_crebo="23285",
    anchor_bestandspad="oeren/deltion_oeren/_geen_oer/25698-2026.md",
    kopieer_bestandspaden=_PW_GEDEELD + (f"{_D}/onderwijsplan/onderwijsplanning-oa-23285.md",),
)

OPLEIDINGEN: dict[str, DocOnly] = {"deltion-gpm": _DELTION_GPM, "deltion-oa": _DELTION_OA}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "opleiding", nargs="+", choices=sorted(OPLEIDINGEN), help="Welke opleiding(en) maken."
    )
    parser.add_argument("--db", default="data/validatie.db")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    for sleutel in args.opleiding:
        t = maak(conn, OPLEIDINGEN[sleutel], dry_run=args.dry_run)
        print(f"{'[dry-run] ' if args.dry_run else ''}{sleutel}: {t}")


if __name__ == "__main__":
    main()
