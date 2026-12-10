"""Tijdelijke scope-afbakening van De Digitale Gids voor de tussenrapportage (fase 1).

De Gids toont in deze fase uitsluitend de door de deelnemende instellingen geselecteerde en
aangeleverde opleidingen (allowlist hieronder), en per opleiding alléén het nieuwste cohort
("nieuwe lichting wint, oude valt"). Dit filtert in code; ``validatie.db`` blijft ongemoeid.

Omkeerbaar via ``AppDeps.scope_actief`` (env ``SCOPE_ACTIEF``): staat die uit, dan laat het
filter alles door en gedraagt de Gids zich als vanouds. Zie
``docs/plans/2026-12-10-digitale-gids-scope-allowlist-design.md``.

De sleutel is ``(instelling-key, crebo)`` — crebo's als 27015/27016 zijn in-scope voor de ene
instelling en verborgen voor de andere, dus crebo alleen volstaat niet.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from typing import Any

from validatie_samenwijzer import db

# instelling-key (oer_documenten JOIN instellingen -> kolom ``naam``) -> in-scope crebo's.
ZICHTBARE_OPLEIDINGEN: dict[str, frozenset[str]] = {
    "curio": frozenset(
        {
            "25614",
            "25742",
            "25797",
            "27052",
            "27053",
            "27054",
            "27056",
            "27057",
            "27059",
            "27060",
            "27061",
            "27062",
            "27063",
            "27065",
            "27066",
            "27136",
            "27137",
            "27138",
        }
    ),
    "deltion": frozenset({"23285", "25696", "25655"}),
    "graafschap": frozenset({"25633", "25998", "25999", "27015", "27016", "27110"}),
    "kwic": frozenset({"25122", "25779"}),
    "rijn_ijssel": frozenset({"27015", "27016"}),
}


def _in_allowlist(naam: Any, crebo: Any) -> bool:
    if naam is None or crebo is None:
        return False
    return str(crebo) in ZICHTBARE_OPLEIDINGEN.get(str(naam), frozenset())


def filter_zichtbare_rijen(rijen: Iterable[Any], actief: bool = True) -> list:
    """Behoud de in-scope OER-rijen: ``(naam, crebo)`` in de allowlist én nieuwste cohort.

    ``rijen`` zijn subscriptable (``sqlite3.Row`` of dict) met minstens ``naam``, ``crebo``,
    ``cohort``.
    De nieuwste cohort wordt per ``(naam, crebo)`` bepaald over de meegegeven rijen (cohort is
    een 4-cijferig jaar; lexicale max = nieuwste), zodat alle leerwegen van dat cohort blijven.
    ``actief=False`` → geef alle rijen ongewijzigd terug. Volgorde blijft behouden.
    """
    rijen = list(rijen)
    if not actief:
        return rijen

    nieuwste: dict[tuple[str, str], str] = {}
    for r in rijen:
        if not _in_allowlist(r["naam"], r["crebo"]):
            continue
        sleutel = (str(r["naam"]), str(r["crebo"]))
        cohort = str(r["cohort"]) if r["cohort"] is not None else ""
        if cohort > nieuwste.get(sleutel, ""):
            nieuwste[sleutel] = cohort

    zichtbaar = []
    for r in rijen:
        if not _in_allowlist(r["naam"], r["crebo"]):
            continue
        sleutel = (str(r["naam"]), str(r["crebo"]))
        cohort = str(r["cohort"]) if r["cohort"] is not None else ""
        if cohort and cohort == nieuwste.get(sleutel):
            zichtbaar.append(r)
    return zichtbaar


def zichtbare_oer_ids(
    conn: sqlite3.Connection, oer_ids: list[int], actief: bool = True
) -> list[int]:
    """Filter ``oer_ids`` op de zichtbare OER's (allowlist + nieuwste cohort), volgorde behouden.

    Bepaalt de zichtbare id's over de volledige OER-set (zodat de nieuwste-cohort-regel klopt) en
    geeft de doorsnede met ``oer_ids`` terug. ``actief=False`` → geef ``oer_ids`` ongewijzigd terug.
    Onbekende id's vallen weg.
    """
    if not actief or not oer_ids:
        return list(oer_ids)
    zichtbaar = {r["id"] for r in filter_zichtbare_rijen(db.get_alle_oers_met_instelling(conn))}
    return [i for i in oer_ids if i in zichtbaar]
