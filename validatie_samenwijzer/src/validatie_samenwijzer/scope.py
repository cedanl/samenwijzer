"""Scope-afbakening van De Digitale Gids: tonen wat de instellingen aanleverden.

De Gids toont uitsluitend de door de deelnemende instellingen aangeleverde opleidingen
(allowlist hieronder). Per opleiding blijven **álle cohorten** zichtbaar: in dit project tellen
alle geleverde cohorten en documenten mee (correctie 2026-12-15 — de eerdere "nieuwste cohort
wint"-regel was een foute aanname, overgenomen uit project SkillsRadar). Dit filtert in code;
``validatie.db`` blijft ongemoeid.

Omkeerbaar via ``AppDeps.scope_actief`` (env ``SCOPE_ACTIEF``): staat die uit, dan laat het
filter alles door (ook landelijke catalogus-ruis die niet geleverd is). Zie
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
    "deltion": frozenset({"23285", "25696", "25655", "27145", "25697", "25698"}),
    "graafschap": frozenset({"25633", "25998", "25999", "27015", "27016", "27110"}),
    "kwic": frozenset({"25122", "25779"}),
    "rijn_ijssel": frozenset({"27015", "27016"}),
}


def _in_allowlist(naam: Any, crebo: Any) -> bool:
    if naam is None or crebo is None:
        return False
    return str(crebo) in ZICHTBARE_OPLEIDINGEN.get(str(naam), frozenset())


def filter_zichtbare_rijen(rijen: Iterable[Any], actief: bool = True) -> list:
    """Behoud de in-scope OER-rijen: ``(naam, crebo)`` in de allowlist.

    ``rijen`` zijn subscriptable (``sqlite3.Row`` of dict) met minstens ``naam``, ``crebo``,
    ``cohort``. Álle cohorten (en alle leerwegen) van een in-scope opleiding blijven zichtbaar;
    een leeg of ontbrekend cohortveld doet een verder in-scope rij niet wegvallen. ``actief=False``
    → geef alle rijen ongewijzigd terug. Volgorde blijft behouden.
    """
    rijen = list(rijen)
    if not actief:
        return rijen
    return [r for r in rijen if _in_allowlist(r["naam"], r["crebo"])]


def zichtbare_oer_ids(
    conn: sqlite3.Connection, oer_ids: list[int], actief: bool = True
) -> list[int]:
    """Filter ``oer_ids`` op de zichtbare OER's (allowlist), volgorde behouden.

    Bepaalt de zichtbare id's over de volledige OER-set en geeft de doorsnede met ``oer_ids`` terug.
    ``actief=False`` → geef ``oer_ids`` ongewijzigd terug. Onbekende id's vallen weg.
    """
    if not actief or not oer_ids:
        return list(oer_ids)
    zichtbaar = {r["id"] for r in filter_zichtbare_rijen(db.get_alle_oers_met_instelling(conn))}
    return [i for i in oer_ids if i in zichtbaar]
