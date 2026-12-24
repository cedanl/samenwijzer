"""Leverings-reconciliatie: welke aangeleverde documenten zijn als doorzoekbare chat-bron beland?

Instellingen leveren per opleiding documenten aan. Dit read-only rapport laat per levering
zwart-op-wit zien wat daadwerkelijk een doorzoekbare bron in de Gids is geworden — niet alleen
"op schijf". Het rapport **muteert niets**: de DB wordt read-only geopend, ``content_hash`` blijft
ongemoeid, en ``ingest``/``oer_parsing`` worden niet geraakt.

Zie ``docs/plans/2026-12-15-leverings-reconciliatie.md``.

Vergelijkingsbasis is de **raw-byte SHA256** van elk geleverd bestand (geen markitdown/parsing van
de untrusted leveringsbestanden). Per geleverd bestand vier toestanden:

* ``gekoppeld`` — de bytes matchen een boombestand dat (via stem: zelfde map+naam, ongeacht
  ``.pdf``/``.md``) hoort bij een chat-leesbare bron;
* ``alleen gearchiveerd`` — de bytes staan wél in de oeren-boom, maar niet chat-leesbaar gekoppeld;
* ``ontbreekt`` — de bytes staan nergens in de boom;
* ``bewust uitgesloten`` — allowlist (project-admin-xlsx, PII-namenlijsten).

Een tweede sectie toont de onderwijsdekking per crebo (de harde OER + KD-verplichting).

Gebruik::

    OEREN_PAD=../oeren python -m validatie_samenwijzer.reconciliatie <leveringsmap>
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from validatie_samenwijzer.bron_catalogus import (
    laad_kwalificatiedossier_tekst,
    laad_oer_tekst,
)
from validatie_samenwijzer.kd_versies import kd_map
from validatie_samenwijzer.scope import filter_zichtbare_rijen

# Downloads-mapnaam -> (oeren-subdir, DB ``instellingen.naam``-sleutel). Exact uit het ontwerp.
INSTELLING_MAP: dict[str, tuple[str, str]] = {
    "1. Curio": ("curio_oeren", "curio"),
    "2. Deltion": ("deltion_oeren", "deltion"),
    "3. Graafschap College": ("graafschap_oeren", "graafschap"),
    "4. Koning Willem I College": ("kwic_oeren", "kwic"),
    "5. Rijn IJssel": ("rijn_ijssel_oer", "rijn_ijssel"),
}

# Bestanden die bewust buiten de repo blijven: project-admin en PII-namenlijsten (SLB-coaches).
# Uitbreidbaar: zet een exacte naam in ``UITGESLOTEN_NAMEN`` of een regel in ``is_uitgesloten``.
UITGESLOTEN_NAMEN: frozenset[str] = frozenset(
    {"Format Inventarisatie tussenfases, kansen en risico's use case SamenWijzer.xlsx"}
)

TOESTAND_GEKOPPELD = "gekoppeld"
TOESTAND_GEARCHIVEERD = "alleen gearchiveerd"
TOESTAND_ONTBREEKT = "ontbreekt"
TOESTAND_UITGESLOTEN = "bewust uitgesloten"


def is_uitgesloten(naam: str) -> bool:
    """True voor bestanden die bewust niet in de repo horen (admin-format of PII-namenlijst).

    De bytes van zulke bestanden worden nooit gelezen; de match is puur op bestandsnaam.
    """
    if naam in UITGESLOTEN_NAMEN:
        return True
    low = naam.lower()
    return low.startswith("slb") and "coach namen" in low


def byte_hash(pad: Path) -> str:
    """SHA256 over de ruwe bytes van ``pad`` (streaming, 64 KiB-blokken)."""
    h = hashlib.sha256()
    with open(pad, "rb") as f:
        for blok in iter(lambda: f.read(1 << 16), b""):
            h.update(blok)
    return h.hexdigest()


def _resolve(bestandspad: str, oeren_pad: Path) -> Path:
    """Maak een DB-``bestandspad`` absoluut t.o.v. ``oeren_pad`` (parameter, geen env).

    Bewuste afwijking van ``bron_catalogus.resolve_oer_pad`` (die ``OEREN_PAD`` uit de env leest):
    deze functie neemt ``oeren_pad`` als parameter zodat de kernlogica env-vrij en testbaar is.
    ``__main__`` geeft ``Path(OEREN_PAD)`` door, dus het resultaat is gelijk aan wat de chat ziet.
    """
    p = Path(bestandspad)
    if p.is_absolute():
        return p.resolve()
    return (oeren_pad.resolve().parent / p).resolve()


# ── Resultaat-dataklassen ───────────────────────────────────────────────────────


@dataclass(frozen=True)
class GeleverdBestand:
    """Eén geleverde byte-inhoud (gededupliceerd op hash) met zijn toestand.

    ``relpaden`` bevat elk leveringspad (relatief aan de instellingsmap) met deze bytes:
    meerdere betekent dat hetzelfde bestand in meer dan één submap is aangeleverd.
    ``boom_treffers`` zijn de vindplaatsen in de oeren-boom (relatief aan ``oeren_pad``).
    """

    relpaden: tuple[str, ...]
    sha256: str
    toestand: str
    boom_treffers: tuple[str, ...] = ()


@dataclass(frozen=True)
class CreboDekking:
    """OER + KD-dekking van één opleiding (instelling × crebo)."""

    instelling: str
    crebo: str
    opleiding: str
    oer_leesbaar: bool
    kd_leesbaar: bool


@dataclass(frozen=True)
class InstellingReconciliatie:
    """De documentreconciliatie van één instelling."""

    dl_naam: str
    oeren_sub: str
    db_key: str
    db_gevonden: bool
    bestanden: tuple[GeleverdBestand, ...]


@dataclass(frozen=True)
class Reconciliatie:
    """Het volledige rapport: per-instelling documentreconciliatie + onderwijsdekking per crebo."""

    instellingen: tuple[InstellingReconciliatie, ...]
    dekking: tuple[CreboDekking, ...]


# ── Kernlogica (pure functies: parameters, geen env/globals) ─────────────────────


def _verzamel_geleverd(dir_pad: Path) -> list[tuple[str, Path, int]]:
    """Alle bestanden onder ``dir_pad`` als ``(relpad, abs_pad, grootte)`` (recursief)."""
    uit: list[tuple[str, Path, int]] = []
    for dirpath, _dirs, files in os.walk(dir_pad):
        for f in files:
            p = Path(dirpath) / f
            try:
                grootte = p.stat().st_size
            except OSError:
                continue
            uit.append((os.path.relpath(p, dir_pad), p, grootte))
    return uit


def _boom_index(oeren_pad: Path, groottes: set[int]) -> dict[str, list[Path]]:
    """Hash -> boombestanden, met een size-prefilter: hash alleen bestanden waarvan de grootte
    met een geleverd bestand overeenkomt (byte-identiek impliceert gelijke grootte, dus dit
    verliest niets en voorkomt dat de hele corpus wordt gehasht)."""
    index: dict[str, list[Path]] = defaultdict(list)
    if not oeren_pad.is_dir():
        return index
    for dirpath, _dirs, files in os.walk(oeren_pad):
        for f in files:
            p = Path(dirpath) / f
            try:
                if p.stat().st_size not in groottes:
                    continue
                index[byte_hash(p)].append(p.resolve())
            except OSError:
                continue
    return index


def _leesbare_stems(conn: sqlite3.Connection, oeren_pad: Path) -> dict[Path, list[Path]]:
    """Stem-sleutel (resolved pad zonder extensie) -> resolved bronpaden van chat-leesbare DB-rijen.

    Chat-leesbaar = een OER-rij (``geindexeerd=1``) of een rij uit de ``documenten``-tabel die de
    chat-filter van ``get_documenten_voor_context`` passeert (``instelling_documenten`` is legacy
    en telt niet mee). Deze functie doet geen file-IO; de werkelijke tekst-leesbaarheid wordt lui
    bepaald in :func:`reconcilieer`.
    """
    stems: dict[Path, list[Path]] = defaultdict(list)
    for r in conn.execute("SELECT bestandspad FROM oer_documenten WHERE geindexeerd = 1"):
        p = _resolve(r["bestandspad"], oeren_pad)
        stems[p.with_suffix("")].append(p)
    for r in conn.execute(
        "SELECT bestandspad FROM documenten "
        "WHERE geindexeerd = 1 AND gereviewd = 1 AND gevoeligheid <> 'uitgesloten' "
        "AND zichtbaarheid IN ('publiek', 'ingelogd')"
    ):
        p = _resolve(r["bestandspad"], oeren_pad)
        stems[p.with_suffix("")].append(p)
    return stems


def _oer_leesbaar(bestandspad: str, oeren_pad: Path) -> bool:
    """Levert ``laad_oer_tekst`` niet-lege tekst op voor dit bestand? (geen crash bij fouten)"""
    try:
        return bool(laad_oer_tekst(_resolve(bestandspad, oeren_pad)).strip())
    except Exception:  # noqa: BLE001 — een rapport mag niet omvallen op één onleesbaar bestand
        return False


def onderwijsdekking(conn: sqlite3.Connection, oeren_pad: Path) -> tuple[CreboDekking, ...]:
    """OER + KD-dekking per in-scope opleiding (instelling × crebo).

    Volgt ``dekking.py`` §1: filtert de geïndexeerde OER-rijen met ``filter_zichtbare_rijen``
    (de allowlist bevat precies de vijf leverende instellingen; álle cohorten tellen mee) en
    dedupliceert op ``(instelling, crebo)``. OER-leesbaar = minstens één leesbare OER-rij;
    KD-leesbaar via ``laad_kwalificatiedossier_tekst`` (alleen ``<crebo>.md``, crebo-gedeeld,
    dus gecachet per crebo).
    """
    alle = conn.execute(
        "SELECT o.*, i.naam, i.display_naam "
        "FROM oer_documenten o JOIN instellingen i ON i.id = o.instelling_id "
        "WHERE o.geindexeerd = 1"
    ).fetchall()
    zichtbaar = filter_zichtbare_rijen(alle, actief=True)

    kd_cache: dict[str, bool] = {}
    per: dict[tuple[str, str], dict] = {}
    for r in zichtbaar:
        crebo = str(r["crebo"])
        sleutel = (str(r["naam"]), crebo)
        info = per.setdefault(
            sleutel,
            {"display": r["display_naam"], "opleiding": r["opleiding"], "oer": False, "kd": False},
        )
        if not info["oer"] and _oer_leesbaar(r["bestandspad"], oeren_pad):
            info["oer"] = True
        if crebo not in kd_cache:
            kd_cache[crebo] = bool(laad_kwalificatiedossier_tekst(crebo, r["cohort"]).strip())
        if kd_cache[crebo]:
            info["kd"] = True

    return tuple(
        CreboDekking(naam, crebo, info["opleiding"], info["oer"], info["kd"])
        for (naam, crebo), info in sorted(per.items())
    )


def reconcilieer(
    leveringspad: str | Path, oeren_pad: str | Path, conn: sqlite3.Connection
) -> Reconciliatie:
    """Reconcilieer een leveringsmap tegen de oeren-boom + DB. Read-only; muteert niets.

    Args:
        leveringspad: map met de instellings-submappen ("1. Curio", ...).
        oeren_pad: de ``oeren/``-boom (zoals ``OEREN_PAD`` ernaar wijst).
        conn: open SQLite-verbinding (``row_factory=Row``), bij voorkeur read-only geopend.
    """
    conn.row_factory = sqlite3.Row
    leveringspad = Path(leveringspad)
    oeren_pad = Path(oeren_pad)

    # 1. Verzamel per instelling de geleverde bestanden + de gezamenlijke groottes (voor prefilter).
    geleverd_per_inst: dict[str, list[tuple[str, Path, int]]] = {}
    groottes: set[int] = set()
    for dl_naam in INSTELLING_MAP:
        d = leveringspad / dl_naam
        bestanden = _verzamel_geleverd(d) if d.is_dir() else []
        geleverd_per_inst[dl_naam] = bestanden
        groottes.update(g for _rel, _p, g in bestanden)

    # 2. Hash-index van de oeren-boom (met size-prefilter) + de chat-leesbare stems (lazy tekst).
    boom_index = _boom_index(oeren_pad, groottes)
    stems = _leesbare_stems(conn, oeren_pad)
    leesbaar_cache: dict[Path, bool] = {}

    def _stem_leesbaar(stem: Path) -> bool:
        if stem not in leesbaar_cache:
            leesbaar_cache[stem] = any(laad_oer_tekst(p).strip() for p in stems.get(stem, ()))
        return leesbaar_cache[stem]

    # 3. Classificeer per instelling.
    inst_rapporten: list[InstellingReconciliatie] = []
    oeren_wortel = oeren_pad.resolve()
    for dl_naam, (oeren_sub, db_key) in INSTELLING_MAP.items():
        db_gevonden = (
            conn.execute("SELECT 1 FROM instellingen WHERE naam = ?", (db_key,)).fetchone()
            is not None
        )

        # Uitgesloten bestanden eerst (op naam) — hun bytes worden nooit gelezen.
        uitgesloten: list[str] = []
        te_hashen: list[tuple[str, Path]] = []
        for rel, p, _g in geleverd_per_inst[dl_naam]:
            if is_uitgesloten(p.name):
                uitgesloten.append(rel)
            else:
                te_hashen.append((rel, p))

        # Dedup op byte-hash binnen deze instelling.
        per_hash: dict[str, list[str]] = defaultdict(list)
        for rel, p in te_hashen:
            per_hash[byte_hash(p)].append(rel)

        bestanden: list[GeleverdBestand] = [
            GeleverdBestand((rel,), "", TOESTAND_UITGESLOTEN) for rel in sorted(uitgesloten)
        ]
        for h, relpaden in per_hash.items():
            treffers = boom_index.get(h, [])
            if treffers:
                gekoppeld = any(_stem_leesbaar(t.with_suffix("")) for t in treffers)
                toestand = TOESTAND_GEKOPPELD if gekoppeld else TOESTAND_GEARCHIVEERD
            else:
                toestand = TOESTAND_ONTBREEKT
            boom_rel = tuple(sorted(os.path.relpath(t, oeren_wortel) for t in treffers))
            bestanden.append(GeleverdBestand(tuple(sorted(relpaden)), h, toestand, boom_rel))

        bestanden.sort(key=lambda b: (b.toestand, b.relpaden))
        inst_rapporten.append(
            InstellingReconciliatie(dl_naam, oeren_sub, db_key, db_gevonden, tuple(bestanden))
        )

    return Reconciliatie(tuple(inst_rapporten), onderwijsdekking(conn, oeren_pad))


# ── Rapportage ───────────────────────────────────────────────────────────────────


def rapporteer(rec: Reconciliatie) -> str:
    """Bouw een leesbaar tekstrapport uit een :class:`Reconciliatie`."""
    regels: list[str] = ["LEVERINGS-RECONCILIATIE", "=" * 72, ""]

    for inst in rec.instellingen:
        regels.append(f"{inst.dl_naam}  ->  oeren/{inst.oeren_sub}  (db-key: {inst.db_key})")
        if not inst.db_gevonden:
            regels.append("  !! geen instelling-rij in de DB voor deze key")
        tellingen: dict[str, int] = defaultdict(int)
        for b in inst.bestanden:
            tellingen[b.toestand] += 1
        samenvatting = ", ".join(
            f"{tellingen[t]} {t}"
            for t in (
                TOESTAND_GEKOPPELD,
                TOESTAND_GEARCHIVEERD,
                TOESTAND_ONTBREEKT,
                TOESTAND_UITGESLOTEN,
            )
            if tellingen[t]
        )
        regels.append(f"  {len(inst.bestanden)} unieke bytes-inhouden: {samenvatting or '—'}")
        for b in inst.bestanden:
            hoofd = b.relpaden[0]
            extra = f"  (+{len(b.relpaden) - 1} dubbel)" if len(b.relpaden) > 1 else ""
            regels.append(f"    [{b.toestand}] {hoofd}{extra}")
            for r in b.relpaden[1:]:
                regels.append(f"        = ook geleverd als: {r}")
            if b.toestand == TOESTAND_GEARCHIVEERD and b.boom_treffers:
                regels.append(f"        boom: {', '.join(b.boom_treffers)}")
        regels.append("")

    regels.extend(["ONDERWIJSDEKKING PER CREBO (OER + KD-verplichting)", "=" * 72])
    zonder_oer = [d for d in rec.dekking if not d.oer_leesbaar]
    zonder_kd = [d for d in rec.dekking if not d.kd_leesbaar]
    regels.append(
        f"  {len(rec.dekking)} opleidingen (in-scope, instelling x crebo); "
        f"zonder leesbare OER: {len(zonder_oer)}; zonder KD: {len(zonder_kd)}"
    )
    for d in rec.dekking:
        oer = "OER ok " if d.oer_leesbaar else "OER NEE"
        kd = "KD ok " if d.kd_leesbaar else "KD NEE"
        regels.append(f"    [{oer} | {kd}] {d.instelling} | crebo {d.crebo} | {d.opleiding[:48]}")

    return "\n".join(regels)


# ── CLI ────────────────────────────────────────────────────────────────────────


def _lees_alleen_verbinding(db_path: Path) -> sqlite3.Connection:
    """Open de DB strikt read-only (geen WAL, geen migratie, geen auto-create van een lege DB)."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def main(argv: list[str] | None = None) -> int:
    """CLI-entrypoint: ``python -m validatie_samenwijzer.reconciliatie <leveringsmap>``."""
    import argparse

    from dotenv import load_dotenv

    load_dotenv()

    parser = argparse.ArgumentParser(
        description="Read-only leverings-reconciliatie tegen de oeren-boom + validatie.db."
    )
    parser.add_argument("leveringsmap", help="Map met de aangeleverde instellingsdocumenten")
    args = parser.parse_args(argv)

    leveringspad = Path(args.leveringsmap)
    oeren_pad = Path(os.environ.get("OEREN_PAD", "oeren"))
    db_path = Path(os.environ.get("DB_PATH", "data/validatie.db"))

    fouten: list[str] = []
    if not leveringspad.is_dir():
        fouten.append(f"Leveringsmap niet gevonden: {leveringspad}")
    if not oeren_pad.is_dir():
        fouten.append(f"OER-map niet gevonden: {oeren_pad.resolve()} (zet OEREN_PAD, bv. ../oeren)")
    if not kd_map().is_dir():
        fouten.append(f"KD-map niet gevonden: {kd_map()} (zet KWALDOSSIERS_PAD)")
    if not db_path.is_file():
        fouten.append(f"Database niet gevonden: {db_path.resolve()} (zet DB_PATH)")
    if fouten:
        for f in fouten:
            print(f"FOUT: {f}", file=sys.stderr)
        return 1

    conn = _lees_alleen_verbinding(db_path)
    try:
        rec = reconcilieer(leveringspad, oeren_pad, conn)
    finally:
        conn.close()
    print(rapporteer(rec))
    return 0


if __name__ == "__main__":
    sys.exit(main())
