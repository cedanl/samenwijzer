"""Provisioning van docent-testaccounts (mentor-type) gekoppeld aan hun in-scope OER's.

Draait ADDITIEF na ``seed_bulk`` (geen reset): maakt per handle één mentor-account (idempotent) en
koppelt dat aan de zichtbare OER's van de opgegeven crebo's. De koppeling handle → instelling +
crebo's komt uit een EXTERN, niet-getrackt JSON-bestand; er staan nooit echte namen in de repo.

Mapping-formaat (lijst):

    [{"handle": "docent-x", "instelling": "kwic", "crebos": ["25122", "25779"]}]

``instelling`` is de instelling-key (``instellingen.naam``), geen display-naam.

Gebruik:

    uv run python scripts/seed_docent_testaccounts.py /pad/naar/mapping.json
    DOCENT_MAPPING_PAD=/pad/naar/mapping.json uv run python scripts/seed_docent_testaccounts.py
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import sys
from pathlib import Path

from dotenv import load_dotenv

from validatie_samenwijzer import db, opleiding, scope
from validatie_samenwijzer.auth import hash_wachtwoord

logger = logging.getLogger(__name__)

WACHTWOORD = "Welkom123"


def _nieuwste_crebo_per_opleiding(rijen: list[sqlite3.Row]) -> list[sqlite3.Row]:
    """Houd per opleidingsnaam alleen de rijen van de nieuwste crebo.

    Nieuwste = hoogste cohort (4-cijferig jaar, lexicaal); bij gelijk cohort het hoogste crebo-
    nummer. Alle leerwegen van de winnende crebo blijven; verschillende opleidingsnamen houden
    elk hun eigen crebo.
    """
    per_naam: dict[str, dict[str, list[sqlite3.Row]]] = {}
    for r in rijen:
        naam = opleiding.schoon_opleiding_naam(r["opleiding"], r["crebo"])
        per_naam.setdefault(naam, {}).setdefault(str(r["crebo"]), []).append(r)

    behouden: list[sqlite3.Row] = []
    for naam, per_crebo in per_naam.items():
        winnaar = max(
            per_crebo,
            key=lambda crebo: (max(str(r["cohort"] or "") for r in per_crebo[crebo]), int(crebo)),
        )
        weggelaten = sorted(set(per_crebo) - {winnaar})
        if weggelaten:
            logger.info("Opleiding %r: crebo %s behouden, %s weggelaten", naam, winnaar, weggelaten)
        behouden.extend(per_crebo[winnaar])
    return behouden


def _los_oers_op(conn: sqlite3.Connection, instelling: str, crebos: list[str]) -> list[sqlite3.Row]:
    """In-scope OER-rijen (nieuwste cohort) voor ``instelling`` + ``crebos``, ontdubbeld."""
    gewenst = {str(c) for c in crebos}
    kandidaten = [
        r
        for r in db.get_alle_oers_met_instelling(conn)
        if str(r["naam"]) == instelling and str(r["crebo"]) in gewenst
    ]
    return _nieuwste_crebo_per_opleiding(scope.filter_zichtbare_rijen(kandidaten))


def provision(conn: sqlite3.Connection, mapping: list[dict]) -> None:
    """Maak (idempotent) per mapping-item een mentor-account en koppel de in-scope OER's.

    Een handle zonder enige in-scope OER krijgt geen account (geen wees-accounts).
    """
    wachtwoord_hash = hash_wachtwoord(WACHTWOORD)
    for item in mapping:
        handle = item["handle"]
        rijen = _los_oers_op(conn, item["instelling"], item["crebos"])
        if not rijen:
            logger.warning("Geen in-scope OER's voor handle %s; account overgeslagen", handle)
            continue

        bestaand = db.get_mentor_by_naam(conn, handle)
        if bestaand is not None:
            mentor_id = bestaand["id"]
        else:
            mentor_id = db.voeg_mentor_toe(conn, handle, wachtwoord_hash, rijen[0]["instelling_id"])

        for r in rijen:
            db.koppel_mentor_oer(conn, mentor_id, r["id"])
        logger.info("Handle %s gekoppeld aan %d OER's", handle, len(rijen))


def laad_mapping(pad: Path) -> list[dict]:
    """Lees en valideer het externe mapping-bestand (grens: extern aangeleverde invoer)."""
    data = json.loads(Path(pad).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("Mapping moet een lijst van items zijn")
    for item in data:
        if not isinstance(item, dict):
            raise ValueError("Elk mapping-item moet een object zijn")
        if not (isinstance(item.get("handle"), str) and item["handle"].strip()):
            raise ValueError("Mapping-item mist een niet-lege 'handle'")
        if not (isinstance(item.get("instelling"), str) and item["instelling"].strip()):
            raise ValueError("Mapping-item mist een niet-lege 'instelling'")
        crebos = item.get("crebos")
        if not (isinstance(crebos, list) and all(isinstance(c, str) for c in crebos)):
            raise ValueError("Mapping-item mist 'crebos' als lijst van strings")
    return data


def main() -> None:
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    mapping_pad = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("DOCENT_MAPPING_PAD")
    if not mapping_pad:
        sys.exit("Geef het mapping-bestand als argument of via DOCENT_MAPPING_PAD")

    mapping = laad_mapping(Path(mapping_pad))
    db_pad = Path(os.environ.get("DB_PATH", "data/validatie.db"))
    conn = db.get_connection(db_pad)
    db.init_db(conn)
    provision(conn, mapping)
    conn.close()
    print(f"{len(mapping)} mapping-item(s) gelezen (wachtwoord nieuwe accounts: {WACHTWOORD})")


if __name__ == "__main__":
    main()
