"""Tekst en tabellen die in een PDF als afbeelding staan (en dus niet in de tekstlaag zitten).

liteparse leest alleen de tekstlaag. Een tabel die als plaatje in de PDF zit (bv. de stage-urentabel
in de Deltion-Stagegids) verdwijnt daardoor uit de ``.md``. Deze module vindt de pagina's met zo'n
afbeelding, knipt die uit en laat een vision-model (via ``_ai``) woordelijk transcriberen.
Decoratie (foto's, logo's, volle-pagina-achtergronden) wordt door het model afgekeurd.
"""

from __future__ import annotations

import io
import logging
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)

_MIN_OPPERVLAK = 0.10  # kleiner = logo/icoon
_MAX_OPPERVLAK = 0.80  # groter = achtergrond
_MAX_BREEDTE = 0.95  # paginabrede banner/achtergrond
_SCHAAL = 2.5  # renderresolutie voor het vision-model
GEEN_INHOUD = "GEEN"


def is_inhoudsafbeelding(im: dict, pagina_breedte: float, pagina_hoogte: float) -> bool:
    """Kan deze afbeelding tekst/tabelinhoud bevatten (en is het dus geen achtergrond of logo)?"""
    breedte = im["x1"] - im["x0"]
    hoogte = im["bottom"] - im["top"]
    oppervlak = (breedte * hoogte) / (pagina_breedte * pagina_hoogte)
    return _MIN_OPPERVLAK < oppervlak < _MAX_OPPERVLAK and breedte < _MAX_BREEDTE * pagina_breedte


def afbeelding_kandidaten(pdf: Path) -> list[tuple[int, bytes]]:
    """``(paginanummer, png-bytes)`` van elke inhoudsafbeelding, uitgesneden uit de pagina."""
    import pdfplumber
    import pypdfium2

    kandidaten: list[tuple[int, bytes]] = []
    doc = pypdfium2.PdfDocument(str(pdf))
    with pdfplumber.open(pdf) as plumber:
        for nr, pagina in enumerate(plumber.pages, start=1):
            plaatjes = [
                im for im in pagina.images if is_inhoudsafbeelding(im, pagina.width, pagina.height)
            ]
            if not plaatjes:
                continue
            beeld = doc[nr - 1].render(scale=_SCHAAL).to_pil()
            for im in plaatjes:
                vak = tuple(int(v * _SCHAAL) for v in (im["x0"], im["top"], im["x1"], im["bottom"]))
                buf = io.BytesIO()
                beeld.crop(vak).save(buf, format="PNG")
                kandidaten.append((nr, buf.getvalue()))
    return kandidaten


def tekst_uit_afbeeldingen(pdf: Path, transcribeer: Callable[[bytes], str]) -> str:
    """Markdown-sectie(s) met de transcriptie van elke inhoudsafbeelding; leeg als er geen is.

    Een fout bij één afbeelding wordt gelogd en stopt de rest niet.
    """
    delen: list[str] = []
    for nr, png in afbeelding_kandidaten(pdf):
        try:
            tekst = transcribeer(png).strip()
        except Exception:  # noqa: BLE001 — best-effort per afbeelding
            log.warning("Transcriptie van afbeelding op pagina %d van '%s' mislukt", nr, pdf.name)
            continue
        if not tekst or tekst.upper() == GEEN_INHOUD:
            continue
        delen.append(f"## Tekst uit afbeeldingen (pagina {nr})\n\n{tekst}")
    return "\n\n" + "\n\n".join(delen) if delen else ""
