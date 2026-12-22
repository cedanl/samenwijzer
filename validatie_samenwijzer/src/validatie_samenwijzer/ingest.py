"""OER-ingestie pipeline: parse → extraheer → sla op in SQLite."""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import time
from pathlib import Path

from validatie_samenwijzer import instellingen

log = logging.getLogger(__name__)
logging.getLogger("pdfminer").setLevel(logging.ERROR)

# ── Bestandsnaam parsen ───────────────────────────────────────────────────────

# Patroon 1 (Da Vinci): crebo direct gevolgd door BOL/BBL (evt. gecombineerd) en jaar
_CREBO_LEERWEG_JAAR = re.compile(
    r"(?<!\d)(\d{5})\s*[-_]?\s*(BOL|BBL)(?:BOL|BBL)?\s*[-_]?\s*(\d{4})", re.IGNORECASE
)
# Losse patronen voor fallback — (?<!\d) en (?!\d) i.p.v. \b om underscores te doorbreken
_CREBO = re.compile(r"(?<!\d)(\d{5})(?!\d)")
_LEERWEG = re.compile(r"\b(BOL|BBL)\b", re.IGNORECASE)
_JAAR = re.compile(r"(?<!\d)(20[2-3]\d)(?!\d)")

_HUIDIG_COHORT = "2025"

# ── Opleidingsnaam afleiden ──────────────────────────────────────────────────

# Standaard prefix die rename_oers.py voor de stem zet (`<crebo>_<leerweg>_<cohort>__`)
_PREFIX_PATROON = re.compile(r"^\d{5}_(?:BOL|BBL)_\d{4}__", re.IGNORECASE)
# Examenplannen leggen de profielnaam expliciet vast op de titelpagina
_OPLEIDING_LIJN = re.compile(
    r"^\s*Kwalificatie\s*\(profiel\)\s*[:\-]?\s*(.+?)\s*$",
    re.IGNORECASE | re.MULTILINE,
)
# Da Vinci-titelpagina, drie varianten op de eerste regel:
#   "Examenplan <NAAM> vanaf cohort <jaar> – crebo <crebo>"
#   "Examenplan <NAAM> – crebo <crebo> vanaf cohort <jaar>"
#   "Examenplan beroepsgerichte examens <crebo> <NAAM> vanaf <jaar>"
# De naam loopt tot het eerste van: 'vanaf cohort', 'vanaf <jaar>', '– crebo',
# 'crebo', of het regeleinde (sommige titels zijn afgekapt zonder cohort-suffix).
_OPLEIDING_LIJN_DAVINCI = re.compile(
    r"^Examenplan\s+(?:beroepsgerichte\s+examens\s+\d{5}\s+)?"
    r"(.+?)"
    r"(?:\s+vanaf\s+cohort|\s+vanaf\s+\d{4}|\s*[–-]\s*crebo|\s+crebo\b|\s*$)",
    re.IGNORECASE,
)
# Generieke woorden die niet als opleidingsnaam tellen — alleen op deze
# overhouden geldt de stem als oninformatief.
_GENERIEKE_OPLEIDINGSWOORDEN = {
    "examenplan",
    "examenplannen",
    "oer",
    "addendum",
    "bol",
    "bbl",
    "mbo",
    "roc",
}


def _stem_heeft_opleidingsnaam(stem: str) -> bool:
    """True als de stem na de metadata-prefix ten minste één opleidingswoord bevat."""
    rest = _PREFIX_PATROON.sub("", stem).lower()
    tokens = [w for w in re.split(r"[_\W]+", rest) if w]
    return any(
        len(w) >= 3 and not w.isdigit() and w not in _GENERIEKE_OPLEIDINGSWOORDEN for w in tokens
    )


def _extraheer_opleiding_uit_pdf(pad: Path) -> str | None:
    """Lees de eerste pagina en haal de profiel-kwalificatienaam op.

    Ondersteunt het ROC Utrecht 'Examenplan' key/value-formaat en het Da Vinci
    titelpagina-formaat ('Examenplan <naam> vanaf cohort … – crebo …'). Geeft
    None als de PDF niet leesbaar is of geen patroon matcht.
    """
    if pad.suffix.lower() != ".pdf":
        return None
    try:
        import pdfplumber

        with pdfplumber.open(str(pad)) as pdf:
            tekst = pdf.pages[0].extract_text() or ""
    except Exception as e:
        log.debug("Kan eerste pagina niet lezen voor '%s': %s", pad.name, e)
        return None
    m = _OPLEIDING_LIJN.search(tekst)
    if m:
        return m.group(1).strip()[:100]
    # Da Vinci: de naam staat op de eerste niet-lege regel.
    eerste_regel = next((ln.strip() for ln in tekst.splitlines() if ln.strip()), "")
    m = _OPLEIDING_LIJN_DAVINCI.match(eerste_regel)
    if m:
        naam = m.group(1).strip()[:100]
        if len(naam) >= 3:
            return naam
    return None


def _pad_relatief_aan_oeren_root(pad: Path) -> str:
    """Normaliseer naar `oeren/<map>/<bestand>` voor opslag in de DB.

    OEREN_PAD wijst vanuit dit subproject naar `../oeren`; zonder normalisatie
    krijgt de DB `../oeren/...`-paden, en `resolve_oer_pad()` rekent dan een
    map te ver naar boven (`samenwijzer/..` → `projects/`).
    """
    parts = pad.parts
    for i, part in enumerate(parts):
        if part == "oeren":
            return str(Path(*parts[i:]))
    return str(pad)


def _bepaal_opleiding(pad: Path) -> str:
    """Geef de beste opleidingsnaam voor een OER-bestand.

    Default is de bestandsnaam zonder extensie. Wanneer die geen
    opleidingswoord bevat (bv. `25698_BOL_2026__Examenplan - 25698`),
    valt het terug op de profielnaam uit de PDF-titelpagina.
    """
    stem = pad.stem[:100]
    if _stem_heeft_opleidingsnaam(stem):
        return stem
    pdf_naam = _extraheer_opleiding_uit_pdf(pad)
    return pdf_naam or stem


def parseer_bestandsnaam(bestandsnaam: str) -> dict | None:
    """Haal crebo, leerweg en cohort op uit de bestandsnaam.

    Ondersteunt:
    - Da Vinci:     25168BOL2025Examenplan.pdf
    - Rijn IJssel:  content_oer-2024-2025-ci-25651-acteur.pdf
    - Talland:      25180 Kok 24 maanden BBL.pdf
    Geeft None als er geen 5-cijferig crebo gevonden wordt.
    """
    # Patroon 1: crebo + leerweg + jaar aaneengesloten (Da Vinci)
    m = _CREBO_LEERWEG_JAAR.search(bestandsnaam)
    if m:
        return {"crebo": m.group(1), "leerweg": m.group(2).upper(), "cohort": m.group(3)}

    # Patroon 2: losse elementen — crebo verplicht, leerweg en jaar optioneel
    crebo_m = _CREBO.search(bestandsnaam)
    if not crebo_m:
        return None

    crebo = crebo_m.group(1)
    leerweg_m = _LEERWEG.search(bestandsnaam)
    leerweg = leerweg_m.group(1).upper() if leerweg_m else "BOL"
    jaar_m = _JAAR.search(bestandsnaam)
    cohort = jaar_m.group(1) if jaar_m else _HUIDIG_COHORT

    return {"crebo": crebo, "leerweg": leerweg, "cohort": cohort}


# ── Kerntaken extraheren ──────────────────────────────────────────────────────

_KT_PATROON = re.compile(
    r"^\s*[*+\-]?\s*(B\d+-K\d+(?:-W\d+)?|Kerntaak\s+\d+|Werkproces\s+\d+\.\d+)"
    r"\s*[:\-–]?\s*(.+)$",
    re.MULTILINE | re.IGNORECASE,
)


def extraheer_kerntaken(tekst: str) -> list[dict]:
    """Haal kerntaken en werkprocessen uit OER-tekst via regex.

    Filtert garbled fragments (geen complete zin) en dedupliceert binnen
    één document — dezelfde kerntaak komt vaak meerdere keren in een OER
    voor (introductie + tabel + uitwerking).
    """
    if not tekst:
        return []

    seen: set[tuple[str, str, str]] = set()
    resultaten = []
    volgorde = 0

    for m in _KT_PATROON.finditer(tekst):
        code = m.group(1).strip()
        naam = m.group(2).strip()[:200]

        # Filter garbled fragments uit afgevlakte tabellen: een echte beschrijving
        # heeft minstens 12 letters en bevat lowercase tekst (niet alleen codes
        # of cijfers zoals "1", "W2", "TE"). Een pipe verraadt een markdown-tabelrij
        # waarin de code toevallig vooraan staat (bv. "| | Examenonderdeel 1 | ... |").
        if "|" in naam:
            continue
        if sum(1 for c in naam if c.isalpha()) < 12:
            continue
        if not any(c.islower() for c in naam):
            continue

        type_ = (
            "werkproces"
            if "werkproces" in code.lower() or re.match(r"B\d+-K\d+-W\d+", code)
            else "kerntaak"
        )

        sleutel = (type_, code, naam)
        if sleutel in seen:
            continue
        seen.add(sleutel)

        resultaten.append({"code": code, "naam": naam, "type": type_, "volgorde": volgorde})
        volgorde += 1

    return resultaten


# Inhoudsopgaveregels in een KD dragen trailing dotted leaders + paginanummer,
# bv. "Voert preventieve werkzaamheden uit  ...........  6".
_KD_LEADER_PATROON = re.compile(r"\s*\.{2,}\s*\d*\s*$")


def _schoon_kd_naam(naam: str) -> str:
    """Verwijder trailing dotted leaders en paginanummer uit een KD-inhoudsopgaveregel."""
    return _KD_LEADER_PATROON.sub("", naam).strip()


def _kerntaken_uit_kd(tekst: str) -> list[dict]:
    """Kerntaken/werkprocessen uit een kwalificatiedossier-markdown.

    Hergebruikt de OER-extractor maar schoont KD-specifieke dotted leaders uit de
    namen en dedupt per (type, code) — de inhoudsopgave noemt elke code één keer
    schoon, de body herhaalt hem soms gewrapt of met trailing prose. Het eerste
    voorkomen wint: de inhoudsopgave staat vóór de body, dus dat is de schone vorm.
    """
    beste: dict[tuple[str, str], dict] = {}
    for kt in extraheer_kerntaken(tekst):
        sleutel = (kt["type"], kt["code"])
        if sleutel not in beste:
            beste[sleutel] = {**kt, "naam": _schoon_kd_naam(kt["naam"])}

    resultaat = sorted(beste.values(), key=lambda k: k["volgorde"])
    for i, kt in enumerate(resultaat):
        kt["volgorde"] = i
    return resultaat


def _pad_kwalificatiedossier(crebo: str | None) -> Path | None:
    """Pad naar <crebo>.md van het kwalificatiedossier, of None als de crebo leeg is
    of het bestand ontbreekt.

    Spiegelt het KD-pad van ``kd_versies.kd_map`` zonder import. Default-pad
    ``<repo-root>/kwalificatiedossiers/pdfs``; override via ``KWALDOSSIERS_PAD``.
    """
    if not crebo:
        return None
    base = os.environ.get("KWALDOSSIERS_PAD")
    if base:
        directory = Path(base).resolve()
    else:
        directory = Path(__file__).resolve().parents[3] / "kwalificatiedossiers" / "pdfs"
    pad = directory / f"{crebo}.md"
    return pad if pad.exists() else None


# ── Tekstextractie per bestandstype ──────────────────────────────────────────

_OCR_DREMPEL = 100  # minimaal aantal tekens voor acceptabele tekst


def _extraheer_tekst_ocr(pad: Path) -> str:
    """Tesseract OCR fallback voor gescande of afbeelding-gebaseerde PDFs."""
    import pytesseract
    from pdf2image import convert_from_path

    paginas = convert_from_path(str(pad), dpi=200)
    return "\n\n".join(
        t for p in paginas if (t := pytesseract.image_to_string(p, lang="nld").strip())
    )


def extraheer_tekst_pdf(pad: Path) -> str:
    """Extraheer tekst uit een PDF via pdfplumber; valt terug op Tesseract OCR bij < 100 tekens."""
    import pdfplumber

    tekst_delen = []
    with pdfplumber.open(str(pad)) as pdf:
        for pagina in pdf.pages:
            t = pagina.extract_text()
            if t:
                tekst_delen.append(t)
    tekst = "\n\n".join(tekst_delen)

    if len(tekst.strip()) < _OCR_DREMPEL:
        log.info("pdfplumber leverde te weinig tekst voor '%s', val terug op OCR.", pad.name)
        tekst = _extraheer_tekst_ocr(pad)

    return tekst


def extraheer_tekst_html(pad: Path) -> str:
    """Extraheer zichtbare tekst uit een HTML-bestand; verwijdert scripts, stijlen en nav."""
    from bs4 import BeautifulSoup

    html = pad.read_text(encoding="utf-8", errors="replace")
    soep = BeautifulSoup(html, "html.parser")
    for tag in soep(["script", "style", "nav", "header", "footer"]):
        tag.decompose()
    return soep.get_text(separator="\n", strip=True)


def extraheer_tekst_md(pad: Path) -> str:
    """Lees een Markdown-bestand."""
    return pad.read_text(encoding="utf-8", errors="replace")


# OCR-backend voor het scan-vangnet (alleen gebruikt als de PDF geen tekstlaag heeft).
# tesseract: systeemdep (tesseract-ocr-nld), reproduceerbaar op elke machine. De benchmark
# tesseract vs ocria-nano kan deze default nog wijzigen; ocria-nano staat alleen lokaal in
# ~/.cache, dus niet hardcoden zonder dat die beschikbaarheid geborgd is.
_OCR_BACKEND = "tesseract"
# Onder deze drempel beschouwen we de vectortekst als afwezig (gescande PDF) en proberen OCR.
_MIN_LITEPARSE_TEKENS = 100


def _liteparse_markdown(pad: Path, *, ocr: bool) -> str:
    """Parse een PDF naar Markdown via liteparse en plak de pagina's aaneen.

    liteparse is layout-/tabel-bewust: kruisjes-tabellen en voorbladen komen als echte
    (HTML-)tabel terug i.p.v. platgeslagen losse cellen. ``ocr=False`` gebruikt alleen de
    tekstlaag (snel, geen OCR-tekenfouten in woordelijke citaten); ``ocr=True`` is het
    vangnet voor gescande PDF's zonder tekstlaag.
    """
    from liteparse import LiteParse

    lp = LiteParse(
        output_format="markdown",
        ocr_enabled=ocr,
        ocr_backend=_OCR_BACKEND if ocr else None,
        ocr_language="nld" if ocr else None,
        quiet=True,
    )
    try:
        resultaat = lp.parse(str(pad))
        delen = [
            pagina.markdown
            for i in range(1, resultaat.num_pages + 1)
            if (pagina := resultaat.get_page(i)) and pagina.markdown
        ]
        return "\n\n".join(delen)
    finally:
        lp.close()


def _afbeeldingstekst(pad: Path) -> str:
    """Transcriptie van tekst/tabellen die in de PDF als afbeelding staan (vision-model)."""
    from validatie_samenwijzer._ai import transcribeer_afbeelding
    from validatie_samenwijzer.afbeelding_tekst import tekst_uit_afbeeldingen

    return tekst_uit_afbeeldingen(pad, transcribeer_afbeelding)


def pdf_naar_tekst(pad: Path, *, afbeeldingen: bool = False) -> str:
    """PDF → markdown-tekst via liteparse; de enige PDF-converter van het project.

    Vectortekst zonder OCR (geen OCR-tekenfouten in woordelijke citaten); bij een PDF zonder
    leesbare tekstlaag (< ``_MIN_LITEPARSE_TEKENS``) volgt een OCR-herparse en wint de langste.
    Met ``afbeeldingen=True`` wordt tekst die alleen als afbeelding in de PDF staat (bv. een als
    plaatje ingevoegde tabel) door een vision-model getranscribeerd en achteraan toegevoegd.
    """
    tekst = _liteparse_markdown(pad, ocr=False)
    if len(tekst.strip()) < _MIN_LITEPARSE_TEKENS:
        ocr_tekst = _liteparse_markdown(pad, ocr=True)
        if len(ocr_tekst.strip()) > len(tekst.strip()):
            tekst = ocr_tekst
    if afbeeldingen:
        tekst += _afbeeldingstekst(pad)
    return tekst


def converteer_naar_markdown(pad: Path, *, force: bool = False, afbeeldingen: bool = False) -> Path:
    """Converteer een PDF naar Markdown via liteparse (layout-/tabel-bewust).

    Slaat het resultaat op als <stem>.md naast het bronbestand. OCR staat uit voor
    vectortekst (sneller, geen OCR-tekenfouten in citaten); bij een PDF zonder leesbare
    tekstlaag (< ``_MIN_LITEPARSE_TEKENS``) volgt een OCR-herparse. Er wordt atomisch
    geschreven (tmp + ``os.replace``) en de oude .md blijft staan tot de nieuwe geslaagd is.

    Args:
        pad: Pad naar het PDF-bestand.
        force: Hergenereer ook als er al een .md ligt (voor de bulk-herverwerking); zonder
            force wint een bestaande .md, zodat een gewone ingest niets opnieuw parset.

    Returns:
        Pad naar het .md-bestand, of het originele pad bij mislukking of als het geen PDF is.
    """
    if pad.suffix.lower() != ".pdf":
        return pad
    md_pad = pad.with_suffix(".md")
    if md_pad.exists() and not force:
        return md_pad
    try:
        tekst = pdf_naar_tekst(pad, afbeeldingen=afbeeldingen)
        if not tekst.strip():
            raise ValueError("liteparse leverde lege tekst")
        tmp_pad = md_pad.with_name(md_pad.name + ".tmp")
        tmp_pad.write_text(tekst, encoding="utf-8")
        os.replace(tmp_pad, md_pad)
        log.info("PDF geconverteerd naar Markdown (liteparse): '%s'", md_pad.name)
    except Exception as e:
        log.warning("liteparse-conversie mislukt voor '%s': %s", pad.name, e)
        return pad
    return md_pad


def extraheer_tekst(pad: Path) -> str:
    """Extraheer tekst uit PDF, HTML of Markdown."""
    suffix = pad.suffix.lower()
    if suffix == ".pdf":
        return extraheer_tekst_pdf(pad)
    if suffix in {".html", ".htm"}:
        return extraheer_tekst_html(pad)
    if suffix == ".md":
        return extraheer_tekst_md(pad)
    raise ValueError(f"Niet-ondersteund bestandstype: {suffix}")


# ── CLI pipeline ──────────────────────────────────────────────────────────────

# Afgeleid van de instelling-registry (instellingen.py) — voeg nieuwe instellingen
# daar toe, niet hier.
_INSTELLINGEN = {i.naam: i.display_naam for i in instellingen.alle()}
_MAP_NAAM = {i.naam: i.map_naam for i in instellingen.alle()}

_ONDERSTEUNDE_EXTENSIES = {".pdf", ".html", ".htm", ".md"}


def _resolveer_oer(
    pad: Path,
    instelling_naam: str,
    conn: sqlite3.Connection,
    *,
    reset: bool,
) -> tuple[int, dict, str] | None:
    """Zoek of maak een OER-record aan; geef (oer_id, meta, huidig_bestandspad) of None.

    Meerdere bestanden met hetzelfde crebo/leerweg/cohort (bijv. OER + examenplan)
    worden allemaal geïndexeerd onder hetzelfde oer_id. ``huidig_bestandspad`` is het
    pad dat nu in de DB staat; ``_verwerk_bestand`` werkt het ná tekstextractie bij,
    zodat alleen een bestand mét leesbare tekst de bestandspad wordt (geen gescande,
    tekstloze PDF terwijl er een tekstrijke variant naast ligt).
    """
    from validatie_samenwijzer.db import (
        get_instelling_by_naam,
        get_oer_document,
        update_oer_opleiding,
        voeg_oer_document_toe,
    )

    meta = parseer_bestandsnaam(pad.name)
    if meta is None:
        log.warning("Kan crebo/leerweg/cohort niet parsen uit '%s' — overgeslagen.", pad.name)
        return None

    inst = get_instelling_by_naam(conn, instelling_naam)
    if inst is None:
        log.error("Instelling '%s' niet gevonden in database.", instelling_naam)
        return None

    opleiding = _bepaal_opleiding(pad)
    bestandspad_db = _pad_relatief_aan_oeren_root(pad)

    oer = get_oer_document(conn, inst["id"], meta["crebo"], meta["cohort"], meta["leerweg"])
    if oer is None:
        oer_id = voeg_oer_document_toe(
            conn,
            instelling_id=inst["id"],
            opleiding=opleiding,
            crebo=meta["crebo"],
            cohort=meta["cohort"],
            leerweg=meta["leerweg"],
            bestandspad=bestandspad_db,
        )
        huidig_bestandspad = bestandspad_db
    else:
        oer_id = oer["id"]
        if bestandspad_db == oer["bestandspad"] and oer["geindexeerd"] and not reset:
            log.info("'%s' al geïndexeerd — overgeslagen.", pad.name)
            return None
        huidig_bestandspad = oer["bestandspad"]
        # Werk de opleidingsnaam bij als de nieuwe variant informatiever is
        # dan wat eerder is opgeslagen (bv. PDF-titelpagina vs. generieke
        # filename als "Examenplan - 25698").
        if (
            opleiding != oer["opleiding"]
            and _stem_heeft_opleidingsnaam(opleiding)
            and not (_stem_heeft_opleidingsnaam(oer["opleiding"]))
        ):
            log.info("Opleiding bijgewerkt: '%s' → '%s'.", oer["opleiding"], opleiding)
            update_oer_opleiding(conn, oer_id, opleiding)

    return oer_id, meta, huidig_bestandspad


def _verwerk_bestand(
    pad: Path,
    instelling_naam: str,
    conn: sqlite3.Connection,
    *,
    reset: bool = False,
) -> None:
    """Verwerk één OER-bestand: parse → extraheer tekst en kerntaken → sla op in SQLite."""
    from validatie_samenwijzer.db import (
        markeer_geindexeerd,
        set_oer_content_hash,
        update_oer_bestandspad,
        voeg_kerntaak_toe,
    )
    from validatie_samenwijzer.oer_catalogus import bereken_content_hash

    result = _resolveer_oer(pad, instelling_naam, conn, reset=reset)
    if result is None:
        return
    oer_id, meta, huidig_bestandspad = result

    log.info("Verwerk '%s' (oer_id=%d)...", pad.name, oer_id)

    if pad.suffix.lower() == ".pdf":
        md_pad = converteer_naar_markdown(pad)
        verwerk_pad = md_pad if md_pad.suffix.lower() == ".md" else pad
    else:
        verwerk_pad = pad

    try:
        tekst = extraheer_tekst(verwerk_pad)
    except Exception as e:
        log.error("Extractie mislukt voor '%s': %s", pad.name, e)
        return

    # Lege OER-tekst (bv. een gescande PDF zonder leesbare tekstlaag) is geen reden om de
    # OER over te slaan: een lege OER levert nul kerntaken, dus val — net als een OER die
    # wél tekst heeft maar geen kerntaakcodes bevat — terug op het kwalificatiedossier.
    tekst_leeg = not tekst.strip()

    if not tekst_leeg:
        # Pas hier — ná bewezen leesbare tekst — de bestandspad aan, met PDF-prioriteit.
        # Zo wordt een OER nooit gekoppeld aan een tekstloze (gescande) PDF terwijl er een
        # tekstrijke variant (bv. MJP naast Examenplan) bestaat die wél tekst oplevert.
        bestandspad_db = _pad_relatief_aan_oeren_root(pad)
        if bestandspad_db != huidig_bestandspad:
            stored_suffix = Path(huidig_bestandspad).suffix.lower()
            if pad.suffix.lower() == ".pdf" or stored_suffix != ".pdf":
                log.info("Bestandspad bijgewerkt naar '%s'.", pad.name)
                update_oer_bestandspad(conn, oer_id, bestandspad_db)

    kerntaken = extraheer_kerntaken(tekst)
    if not kerntaken:
        kd_pad = _pad_kwalificatiedossier(meta["crebo"])
        if kd_pad is not None:
            try:
                kd_tekst = kd_pad.read_text(encoding="utf-8", errors="replace")
            except OSError as e:
                log.warning("Kan KD niet lezen voor '%s': %s", pad.name, e)
                kd_tekst = ""
            kerntaken = _kerntaken_uit_kd(kd_tekst)
            if kerntaken:
                log.info(
                    "Geen kerntaken in OER '%s'; %d kerntaken uit KD %s gehaald.",
                    pad.name,
                    len(kerntaken),
                    meta["crebo"],
                )

    if tekst_leeg and not kerntaken:
        log.warning(
            "'%s' bevat geen extraheerbare tekst en geen KD-kerntaken — overgeslagen.",
            pad.name,
        )
        return

    for kt in kerntaken:
        voeg_kerntaak_toe(
            conn,
            oer_id=oer_id,
            code=kt["code"],
            naam=kt["naam"],
            type=kt["type"],
            volgorde=kt["volgorde"],
        )

    set_oer_content_hash(conn, oer_id, bereken_content_hash(tekst))
    markeer_geindexeerd(conn, oer_id)
    log.info("'%s' geïndexeerd: %d kerntaken.", pad.name, len(kerntaken))


def _verwerk_instelling(
    naam: str,
    oeren_pad: Path,
    conn: sqlite3.Connection,
    *,
    reset: bool = False,
) -> None:
    """Verwerk alle OER-bestanden in de map van de opgegeven instelling."""
    map_naam = _MAP_NAAM.get(naam, naam)
    pad = oeren_pad / map_naam
    if not pad.exists():
        log.warning("Map '%s' niet gevonden.", pad)
        return
    for bestand in pad.iterdir():
        if bestand.suffix.lower() in _ONDERSTEUNDE_EXTENSIES:
            _verwerk_bestand(bestand, naam, conn, reset=reset)


# Instellingsbrede documenten (niet crebo-gebonden): één submap per instelling,
# bestandsnaam-stem == soort (zie db.INSTELLING_SOORTEN). Bewust een aparte submap zodat
# de platte iterdir in _verwerk_instelling deze bestanden niet als OER oppikt.
_INSTELLING_SUBMAP = "_instelling"


def _verwerk_instelling_documenten(
    naam: str,
    oeren_pad: Path,
    conn: sqlite3.Connection,
    *,
    reset: bool = False,
) -> None:
    """Indexeer instellingsbrede documenten (examenreglement, beleid, statuut, …).

    Verwacht ze in `<map>/_instelling/<soort>.<ext>` met de bestandsnaam-stem als soort
    (geldige soorten: db.INSTELLING_SOORTEN). Crebo-loos: alleen markdown-conversie +
    registratie in `documenten`, geen kerntaken-extractie. Onbekende stems
    worden overgeslagen.
    """
    from validatie_samenwijzer.db import (
        INSTELLING_SOORTEN,
        get_instelling_by_naam,
        markeer_document_geindexeerd,
        set_document_content_hash,
        voeg_document_toe,
    )
    from validatie_samenwijzer.oer_catalogus import bereken_content_hash

    map_naam = _MAP_NAAM.get(naam, naam)
    pad = oeren_pad / map_naam / _INSTELLING_SUBMAP
    if not pad.exists():
        return
    inst = get_instelling_by_naam(conn, naam)
    if inst is None:
        log.error("Instelling '%s' niet gevonden in database.", naam)
        return
    for bestand in sorted(pad.iterdir()):
        soort = bestand.stem.lower()
        ondersteund = bestand.suffix.lower() in _ONDERSTEUNDE_EXTENSIES
        if soort not in INSTELLING_SOORTEN or not ondersteund:
            continue
        if reset and bestand.suffix.lower() == ".pdf":
            md_pad = bestand.with_suffix(".md")
            if md_pad.exists():
                md_pad.unlink()
        converteer_naar_markdown(bestand)
        md_pad = bestand.with_suffix(".md")
        verwerk_pad = md_pad if md_pad.exists() else bestand
        try:
            tekst = extraheer_tekst(verwerk_pad)
        except Exception as e:
            log.error("Extractie mislukt voor '%s': %s", bestand.name, e)
            tekst = ""
        titel = f"{INSTELLING_SOORTEN[soort]} {inst['display_naam']}"
        # `_instelling/` wordt door de beheerder aangeleverd: direct gereviewd.
        doc_id = voeg_document_toe(
            conn,
            inst["id"],
            soort,
            titel,
            _pad_relatief_aan_oeren_root(bestand),
            gereviewd=True,
        )
        set_document_content_hash(conn, doc_id, bereken_content_hash(tekst))
        markeer_document_geindexeerd(conn, doc_id)
        log.info("Instellingsbron '%s' geïndexeerd voor %s.", soort, inst["display_naam"])


_TABEL_RE = re.compile(r"<table>.*?</table>", re.DOTALL)
_RIJ_RE = re.compile(r"<tr>(.*?)</tr>", re.DOTALL)
_CEL_RE = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.DOTALL)
# Een genummerd kopLabel ("Periode 1", "Blok 3"), optioneel met een los teken erachter
# ("Periode 2 x"): de uitkomst van een koprij die in een datarij is opgegaan.
_KOPLABEL_RE = re.compile(r"^[^\W\d_]+ \d+(?: \S)?$")


def tabel_signaleringen(tekst: str) -> list[str]:
    """Meld liteparse-tabellen waarvan de koprij in de eerste datarij is opgegaan.

    Faalsignatuur: een ``<table>`` zonder één ``<th>`` waarvan de eerste rij minstens twee
    genummerde koplabels bevat (``Periode 1``, ``Periode 2 x``). Alleen detectie, geen
    reparatie: een student krijgt anders een tabel waarin de koppen als data lezen.

    Returns:
        Eén melding per verdachte tabel, met de eerste cellen van de rij ter herkenning.
    """
    meldingen: list[str] = []
    for nr, tabel in enumerate(_TABEL_RE.findall(tekst), start=1):
        if "<th" in tabel:
            continue
        rijen = _RIJ_RE.findall(tabel)
        if not rijen:
            continue
        cellen = [re.sub(r"<[^>]+>", "", c).strip() for c in _CEL_RE.findall(rijen[0])]
        labels = [c for c in cellen if _KOPLABEL_RE.match(c)]
        if len(labels) >= 2:
            meldingen.append(
                f"tabel {nr}: koprij ontbreekt, koplabels staan in de eerste datarij "
                f"({' | '.join(cellen[:4])} ...)"
            )
    return meldingen


def scan_tabellen(namen: list[str], oeren_pad: Path) -> list[tuple[Path, list[str]]]:
    """Scan de .md-bestanden van de instellingen op ``tabel_signaleringen`` (read-only)."""
    gevonden: list[tuple[Path, list[str]]] = []
    for naam in namen:
        basis = oeren_pad / _MAP_NAAM.get(naam, naam)
        if not basis.exists():
            log.warning("Map '%s' niet gevonden.", basis)
            continue
        bestanden = list(basis.glob("*.md")) + list((basis / _INSTELLING_SUBMAP).glob("*.md"))
        for md in sorted(bestanden):
            meldingen = tabel_signaleringen(md.read_text(encoding="utf-8", errors="ignore"))
            if meldingen:
                gevonden.append((md, meldingen))
    return gevonden


def herparse_markdown(
    namen: list[str],
    oeren_pad: Path,
    crebos: dict[str, frozenset[str]] | None = None,
    afbeeldingen: bool = False,
) -> tuple[int, int]:
    """Herparse de PDF's van de opgegeven instellingen naar .md via liteparse (force=True).

    Alléén markdown-conversie, GEEN database-mutaties: de chat leest de .md runtime via
    ``bron_catalogus``, en de tabel zit niet in de DB. Een betere tabel-parse vereist dus geen
    her-indexatie, en we laten ``validatie.db`` (de sftp-re-seedbron) en de geforceerde
    vg-varianten (27052/27060) met rust. Loopt zowel de crebo-OER's als de
    instellingsdocumenten (``_instelling/``) af.

    Args:
        namen: Instellings-keys (zoals in ``instellingen.alle()``); valt terug op de mapnaam.
        oeren_pad: Root met de ``<instelling>_oeren``-mappen.
        afbeeldingen: Transcribeer ook tekst/tabellen die als afbeelding in de PDF staan.
        crebos: Optioneel per instelling de toegestane crebo's; een crebo-OER daarbuiten wordt
            overgeslagen (instellingsdocumenten zijn crebo-loos en gaan altijd mee).

    Returns:
        ``(aantal_herschreven, aantal_pdfs_gezien)``.
    """
    herschreven = 0
    gezien = 0
    for naam in namen:
        map_naam = _MAP_NAAM.get(naam, naam)
        basis = oeren_pad / map_naam
        if not basis.exists():
            log.warning("Map '%s' niet gevonden.", basis)
            continue
        pdfs = [p for p in basis.iterdir() if p.suffix.lower() == ".pdf"]
        if crebos is not None:
            toegestaan = crebos.get(naam, frozenset())
            pdfs = [
                p for p in pdfs if (m := parseer_bestandsnaam(p.name)) and m["crebo"] in toegestaan
            ]
        submap = basis / _INSTELLING_SUBMAP
        if submap.exists():
            pdfs += [p for p in submap.iterdir() if p.suffix.lower() == ".pdf"]
        for pdf in sorted(pdfs):
            gezien += 1
            resultaat = converteer_naar_markdown(pdf, force=True, afbeeldingen=afbeeldingen)
            if resultaat.suffix.lower() == ".md":
                herschreven += 1
            else:
                log.warning("Herparse mislukt (oude .md behouden): '%s'", pdf.name)
    return herschreven, gezien


def main() -> None:
    """CLI-entrypoint voor de OER-ingestie pipeline (--instelling, --bestand, --alles)."""
    import argparse

    from dotenv import load_dotenv

    from validatie_samenwijzer.db import (
        get_connection,
        init_db,
        voeg_ingest_run_toe,
        voeg_instelling_toe,
    )

    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    parser = argparse.ArgumentParser(description="OER-ingestie pipeline")
    parser.add_argument("--instelling", help="Verwerk alle OER's van deze instelling")
    parser.add_argument("--bestand", help="Verwerk één specifiek bestand")
    parser.add_argument("--alles", action="store_true", help="Verwerk alle instellingen")
    parser.add_argument(
        "--reset", action="store_true", help="Herindexeer ook al-geïndexeerde OER's"
    )
    parser.add_argument(
        "--herparse-md",
        action="store_true",
        help="Herparse alleen de PDF's naar .md via liteparse (force), zonder DB-mutaties. "
        "Vereist --instelling of --alles.",
    )
    parser.add_argument(
        "--met-afbeeldingen",
        action="store_true",
        help="Met --herparse-md: transcribeer ook tekst/tabellen die als afbeelding in de PDF "
        "staan (vision-model, kost API-calls).",
    )
    parser.add_argument(
        "--in-scope",
        action="store_true",
        help="Met --herparse-md: alleen de crebo's die de Gids toont (scope.py).",
    )
    parser.add_argument(
        "--scan-tabellen",
        action="store_true",
        help="Meld .md-tabellen met een versmolten koprij (read-only, geen DB). "
        "Vereist --instelling of --alles.",
    )
    args = parser.parse_args()

    db_path = Path(os.environ.get("DB_PATH", "data/validatie.db"))
    oeren_pad = Path(os.environ.get("OEREN_PAD", "oeren"))

    if args.scan_tabellen:
        if args.alles:
            namen = list(_INSTELLINGEN)
        elif args.instelling:
            namen = [args.instelling]
        else:
            parser.error("--scan-tabellen vereist --instelling of --alles")
        gevonden = scan_tabellen(namen, oeren_pad)
        for md, meldingen in gevonden:
            for melding in meldingen:
                print(f"{md.name}: {melding}")
        print(f"Scan klaar: {len(gevonden)} bestand(en) met een verdachte tabel.")
        return

    if args.herparse_md:
        if args.alles:
            namen = list(_INSTELLINGEN)
        elif args.instelling:
            namen = [args.instelling]
        else:
            parser.error("--herparse-md vereist --instelling of --alles")
        crebos = None
        if args.in_scope:
            from validatie_samenwijzer.scope import ZICHTBARE_OPLEIDINGEN

            crebos = dict(ZICHTBARE_OPLEIDINGEN)
        herschreven, gezien = herparse_markdown(namen, oeren_pad, crebos, args.met_afbeeldingen)
        log.info("Herparse-md klaar: %d/%d PDF's herschreven naar .md.", herschreven, gezien)
        return

    db_path.parent.mkdir(parents=True, exist_ok=True)

    conn = get_connection(db_path)
    init_db(conn)

    for naam, display in _INSTELLINGEN.items():
        voeg_instelling_toe(conn, naam, display)

    start = time.monotonic()
    scope: str | None = None
    if args.bestand:
        pad = Path(args.bestand)
        inst = pad.parent.name.replace("_oeren", "").replace("_oer", "")
        _verwerk_bestand(pad, inst, conn, reset=args.reset)
        scope = f"bestand:{pad.name}"
    elif args.instelling:
        _verwerk_instelling(args.instelling, oeren_pad, conn, reset=args.reset)
        _verwerk_instelling_documenten(args.instelling, oeren_pad, conn, reset=args.reset)
        scope = f"instelling:{args.instelling}"
    elif args.alles:
        for naam in _INSTELLINGEN:
            _verwerk_instelling(naam, oeren_pad, conn, reset=args.reset)
            _verwerk_instelling_documenten(naam, oeren_pad, conn, reset=args.reset)
        scope = "alles"
    else:
        parser.print_help()

    if scope is not None:
        from validatie_samenwijzer.kd_versies import controleer_kd_versies

        for melding in controleer_kd_versies(conn):
            log.warning(melding)
        n_oers = conn.execute(
            "SELECT COUNT(*) FROM oer_documenten WHERE geindexeerd = 1"
        ).fetchone()[0]
        n_kerntaken = conn.execute("SELECT COUNT(*) FROM kerntaken").fetchone()[0]
        voeg_ingest_run_toe(
            conn,
            scope=scope,
            n_oers=n_oers,
            n_kerntaken=n_kerntaken,
            duur_seconden=time.monotonic() - start,
        )
        from validatie_samenwijzer.oer_catalogus import genereer_corpus_manifest, manifest_pad

        pad = manifest_pad()
        pad.parent.mkdir(parents=True, exist_ok=True)
        genereer_corpus_manifest(conn, pad)
        log.info("Corpus-manifest bijgewerkt: %s", pad)


if __name__ == "__main__":
    main()
