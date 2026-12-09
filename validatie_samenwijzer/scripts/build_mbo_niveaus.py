"""Bouw data/mbo_niveaus.json: crebo → mbo-niveau (1 t/m 4).

Bron: crebolijst.xlsx (kolommen 'Opleidingscode' + 'Niveau'). Elke crebo heeft precies
één officieel niveau. Crebo's zonder niveau worden weggelaten; de runtime-resolver
(``opleiding.mbo_niveau_voor_crebo``) geeft dan ``None`` en de chat valt terug op het
generieke taalregister. De bron leeft in de parent-repo (build-context = repo-root).

Draai vanuit validatie_samenwijzer/:
    uv run python scripts/build_mbo_niveaus.py
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import openpyxl

KD_PAD = Path(os.environ.get("KD_PAD", "../kwalificatiedossiers"))
UIT = Path(os.environ.get("MBO_NIVEAUS_PAD", "data/mbo_niveaus.json"))


def bouw(xlsx: Path) -> dict[str, int]:
    """crebo → niveau (1-4) uit de crebolijst; alleen eenduidige cijferniveaus."""
    wb = openpyxl.load_workbook(xlsx, read_only=True)
    rijen = list(wb.active.iter_rows(values_only=True))
    kop = next(i for i, r in enumerate(rijen) if r and "Opleidingscode" in r and "Niveau" in r)
    kol = {v: j for j, v in enumerate(rijen[kop]) if v}
    ci, cn = kol["Opleidingscode"], kol["Niveau"]
    out: dict[str, int] = {}
    for r in rijen[kop + 1 :]:
        code = str(r[ci]).strip() if r[ci] is not None else ""
        if not code.isdigit():  # sla titel-/herhaalde kop-rijen en lege regels over
            continue
        ruw = str(r[cn]).strip() if cn < len(r) and r[cn] is not None else ""
        m = re.search(r"[1-4]", ruw)  # 'Niveau 4', '4', 'mbo-4' → 4
        if m:
            out[code] = int(m.group())
    return dict(sorted(out.items()))


if __name__ == "__main__":
    niveaus = bouw(KD_PAD / "crebolijst.xlsx")
    UIT.write_text(json.dumps(niveaus, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(niveaus)} crebo-niveaus geschreven naar {UIT}")
