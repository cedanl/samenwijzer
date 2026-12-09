"""Opleidingsnaam-opschoning — gedeeld tussen UI (styles), ingest en chat.

Leeft los van styles.py zodat backend-modules (chat.py, ingest, scripts) de
opschoning kunnen hergebruiken zonder streamlit te importeren.
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache

_OPLEIDING_DROP = {
    "oer",
    "mjp",
    "examenplan",
    "examenplannen",
    "addendum",
    "vanaf",
    "cohort",
    "vg",
    "zw",
    "tt",
    "def",
    "vastgesteld",
    "concept",
    "maanden",
    "jaar",
}
_OPLEIDING_KLEIN = {"En", "In", "De", "Van", "Het", "Op", "Of", "Met", "Voor", "Naar", "Te"}


def schoon_opleiding_naam(opleiding: str, crebo: str = "") -> str:
    """Leesbare opleidingsnaam uit het ruwe opleiding-/bestandsnaam-veld.

    De strings verschillen sterk per instelling (Aeres 'Examenplannen X 25-26',
    Curio '25581_oer_00_2025_vg_bol_…', Da Vinci '25099BBL2025MJP-MachinistGrondverzet').
    Token-gebaseerde opschoning: split camelCase + cijfergrenzen, gooi structurele
    tokens weg (crebo, leerweg, jaar, cohort, 'examenplan', 'oer', 'mjp', 'vastgesteld',
    niveau-/versie-codes) en houd de mensleesbare naam over. Valt terug op
    'Opleiding {crebo}' als er geen naam overblijft (de crebo staat sowieso als chip).
    """
    s = opleiding or ""
    s = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", s)  # BOLExamenplan → BOL Examenplan
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)  # camelCase → camel Case
    s = re.sub(r"(?<=[A-Za-z])(?=\d)", " ", s)  # Woord2025 → Woord 2025
    s = re.sub(r"(?<=\d)(?=[A-Za-z])", " ", s)  # 2025Examenplan → 2025 Examenplan
    s = s.replace("_", " ").replace("-", " ")

    tokens: list[str] = []
    for t in s.split():
        tl = t.lower()
        if tl in _OPLEIDING_DROP or (crebo and t == crebo):
            continue
        if re.fullmatch(r"(?:bol|bbl)+", tl):  # leerweg (evt. samengevoegd, bv. BOLBBL)
            continue
        if re.fullmatch(r"\d+", t):  # alle pure-cijfer tokens (jaar/crebo/datum/cohort/niveau)
            continue
        if re.fullmatch(r"v\d+|n[1-4]|n", tl):  # versie / niveau (ook losse 'n' na cijfer-split)
            continue
        tokens.append(t)

    naam = re.sub(r"\s+", " ", " ".join(tokens)).strip()
    # ingesloten lowercase instellings-prefix vóór de TitleCase-naam (seed-data)
    naam = re.sub(r"^(?:[a-z]{3,}\s+)+(?=[A-Z])", "", naam).strip()
    if not naam:
        return f"Opleiding {crebo}" if crebo else "Opleiding"
    if naam == naam.lower():  # volledig lowercase → titel-case
        naam = naam.title()
    woorden = naam.split()  # Nederlandse voegwoorden/lidwoorden klein (behalve eerste)
    return " ".join(
        w if i == 0 or w not in _OPLEIDING_KLEIN else w.lower() for i, w in enumerate(woorden)
    )


@lru_cache(maxsize=1)
def laad_crebo_namen(pad: str | None = None) -> dict[str, str]:
    """Autoritatieve crebo → kwalificatie-naam-lookup (gecommit JSON-asset).

    Pad via ``OPLEIDINGSNAMEN_PAD`` (default ``data/opleidingsnamen.json``). Ontbreekt
    het bestand, dan een lege dict — de resolver valt dan terug op de string-opschoner.
    """
    pad = pad or os.environ.get("OPLEIDINGSNAMEN_PAD", "data/opleidingsnamen.json")
    try:
        with open(pad, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def nette_opleiding_naam(crebo: str, opleiding: str = "") -> str:
    """Autoritatieve kwalificatie-naam per crebo; valt terug op ``schoon_opleiding_naam``."""
    naam = laad_crebo_namen().get(str(crebo))
    return naam if naam else schoon_opleiding_naam(opleiding, crebo)


@lru_cache(maxsize=1)
def laad_mbo_niveaus(pad: str | None = None) -> dict[str, int]:
    """Autoritatieve crebo → mbo-niveau (1-4) lookup (gecommit JSON-asset).

    Pad via ``MBO_NIVEAUS_PAD`` (default ``data/mbo_niveaus.json``, gebouwd door
    ``scripts/build_mbo_niveaus.py``). Ontbreekt het bestand, dan een lege dict — de
    chat valt dan terug op het generieke taalregister.
    """
    pad = pad or os.environ.get("MBO_NIVEAUS_PAD", "data/mbo_niveaus.json")
    try:
        with open(pad, encoding="utf-8") as f:
            return {str(k): int(v) for k, v in json.load(f).items()}
    except (FileNotFoundError, json.JSONDecodeError, ValueError, TypeError):
        return {}


def mbo_niveau_voor_crebo(crebo: str | None) -> int | None:
    """Mbo-niveau (1-4) van een crebo, of ``None`` als het niet bekend is."""
    if not crebo:
        return None
    return laad_mbo_niveaus().get(str(crebo))
