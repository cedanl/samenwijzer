"""Leverings-reconciliatie: byte-hash-koppeling, toestanden en onderwijsdekking.

De kernlogica is puur (parameters, geen env): tests bouwen een nep-leveringsmap en een
nep-oeren-boom onder ``tmp_path`` en seeden de in-memory DB via de ``db.*``-helpers.
"""

from pathlib import Path

from validatie_samenwijzer import db
from validatie_samenwijzer.reconciliatie import (
    TOESTAND_GEARCHIVEERD,
    TOESTAND_GEKOPPELD,
    TOESTAND_ONTBREEKT,
    TOESTAND_UITGESLOTEN,
    byte_hash,
    is_uitgesloten,
    onderwijsdekking,
    reconcilieer,
)

CURIO_DIR = "1. Curio"
CURIO_SUB = "curio_oeren"


def _schrijf(pad: Path, inhoud: bytes | str) -> Path:
    """Schrijf een bestand (en zijn oudermappen) weg; bytes of tekst."""
    pad.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(inhoud, bytes):
        pad.write_bytes(inhoud)
    else:
        pad.write_text(inhoud, encoding="utf-8")
    return pad


def _curio(conn) -> int:
    return db.voeg_instelling_toe(conn, "curio", "Curio")


def _toestanden(inst_rapport) -> dict[str, str]:
    """Map: eerste leveringspad -> toestand, voor makkelijke asserts."""
    return {b.relpaden[0]: b.toestand for b in inst_rapport.bestanden}


def _curio_rapport(rec):
    return next(i for i in rec.instellingen if i.dl_naam == CURIO_DIR)


def test_gekoppeld_via_leesbare_oer(tmp_path, conn):
    """Bytes matchen een boom-PDF waarvan het .md-broertje tekst heeft en aan een geïndexeerde
    OER-rij hangt -> gekoppeld. Vangt de env-vs-parameter-resolve-val (bestandspad is relatief)."""
    oeren = tmp_path / "oeren"
    pdf_bytes = b"%PDF-1.4 ruwe bytes van de oer"
    _schrijf(oeren / CURIO_SUB / "kok.pdf", pdf_bytes)
    _schrijf(oeren / CURIO_SUB / "kok.md", "# OER Kok\nLeesbare markdown-tekst.")

    inst = _curio(conn)
    oer_id = db.voeg_oer_document_toe(
        conn, inst, "Kok", "27060", "2025", "BOL", f"oeren/{CURIO_SUB}/kok.pdf"
    )
    db.markeer_geindexeerd(conn, oer_id)

    _schrijf(tmp_path / "levering" / CURIO_DIR / "OER" / "kok.pdf", pdf_bytes)

    rec = reconcilieer(tmp_path / "levering", oeren, conn)
    assert _toestanden(_curio_rapport(rec)) == {str(Path("OER") / "kok.pdf"): TOESTAND_GEKOPPELD}


def test_alleen_gearchiveerd_bij_onleesbare_oer(tmp_path, conn):
    """Een geïndexeerde OER-rij waarvan de PDF onleesbaar is (geen .md, pdfplumber faalt) is GEEN
    bewijs: de geleverde bytes staan wel in de boom maar komen uit als 'alleen gearchiveerd'.
    Daarnaast een los _bronmateriaal-bestand zonder DB-rij (ook alleen gearchiveerd)."""
    oeren = tmp_path / "oeren"
    kapot = b"dit is geen geldige pdf en heeft geen .md broertje"
    _schrijf(oeren / CURIO_SUB / "onleesbaar.pdf", kapot)
    bron = b"los bronmateriaal zonder db-rij"
    _schrijf(oeren / CURIO_SUB / "_bronmateriaal" / "bijlage.pdf", bron)

    inst = _curio(conn)
    oer_id = db.voeg_oer_document_toe(
        conn, inst, "Kok", "27060", "2025", "BOL", f"oeren/{CURIO_SUB}/onleesbaar.pdf"
    )
    db.markeer_geindexeerd(conn, oer_id)

    _schrijf(tmp_path / "levering" / CURIO_DIR / "onleesbaar.pdf", kapot)
    _schrijf(tmp_path / "levering" / CURIO_DIR / "bijlage.pdf", bron)

    rec = reconcilieer(tmp_path / "levering", oeren, conn)
    toestanden = _toestanden(_curio_rapport(rec))
    assert toestanden["onleesbaar.pdf"] == TOESTAND_GEARCHIVEERD
    assert toestanden["bijlage.pdf"] == TOESTAND_GEARCHIVEERD


def test_gereviewd_nul_document_telt_niet_als_gekoppeld(tmp_path, conn):
    """Een documenten-rij met leesbare tekst maar gereviewd=0 leest de chat niet: de geleverde
    bytes komen uit als 'alleen gearchiveerd', niet 'gekoppeld'."""
    oeren = tmp_path / "oeren"
    inhoud = "# Examenreglement\nVolledig leesbare tekst."
    _schrijf(oeren / CURIO_SUB / "examenreglement.md", inhoud)

    inst = _curio(conn)
    doc_id = db.voeg_document_toe(
        conn,
        inst,
        "examenreglement",
        "Examenreglement",
        f"oeren/{CURIO_SUB}/examenreglement.md",
        gereviewd=False,
    )
    db.markeer_document_geindexeerd(conn, doc_id)

    _schrijf(tmp_path / "levering" / CURIO_DIR / "examenreglement.md", inhoud)

    rec = reconcilieer(tmp_path / "levering", oeren, conn)
    assert _toestanden(_curio_rapport(rec)) == {"examenreglement.md": TOESTAND_GEARCHIVEERD}


def test_gereviewd_document_is_gekoppeld(tmp_path, conn):
    """Zelfde document maar wél gereviewd + geïndexeerd -> gekoppeld (positieve tegenhanger)."""
    oeren = tmp_path / "oeren"
    inhoud = "# Examenreglement\nVolledig leesbare tekst."
    _schrijf(oeren / CURIO_SUB / "examenreglement.md", inhoud)

    inst = _curio(conn)
    doc_id = db.voeg_document_toe(
        conn,
        inst,
        "examenreglement",
        "Examenreglement",
        f"oeren/{CURIO_SUB}/examenreglement.md",
        gereviewd=True,
    )
    db.markeer_document_geindexeerd(conn, doc_id)

    _schrijf(tmp_path / "levering" / CURIO_DIR / "examenreglement.md", inhoud)

    rec = reconcilieer(tmp_path / "levering", oeren, conn)
    assert _toestanden(_curio_rapport(rec)) == {"examenreglement.md": TOESTAND_GEKOPPELD}


def test_ontbreekt_als_bytes_nergens_in_de_boom(tmp_path, conn):
    """Bytes die nergens in de oeren-boom staan -> ontbreekt."""
    oeren = tmp_path / "oeren"
    _schrijf(oeren / CURIO_SUB / "iets_anders.pdf", b"andere inhoud")
    _curio(conn)

    _schrijf(tmp_path / "levering" / CURIO_DIR / "nieuw.pdf", b"nooit aangeleverd aan de repo")

    rec = reconcilieer(tmp_path / "levering", oeren, conn)
    assert _toestanden(_curio_rapport(rec)) == {"nieuw.pdf": TOESTAND_ONTBREEKT}


def test_bewust_uitgesloten_beide_predicaten(tmp_path, conn):
    """Admin-format-xlsx en SLB-coachnamenlijsten -> bewust uitgesloten (match op naam)."""
    oeren = tmp_path / "oeren"
    oeren.mkdir(parents=True)
    _curio(conn)

    namen = [
        "Format Inventarisatie tussenfases, kansen en risico's use case SamenWijzer.xlsx",
        "SLB - coach namen.pdf",
        "SLB coach namen (PGL).pdf",
    ]
    for n in namen:
        _schrijf(tmp_path / "levering" / CURIO_DIR / n, b"inhoud maakt niet uit")

    rec = reconcilieer(tmp_path / "levering", oeren, conn)
    toestanden = _toestanden(_curio_rapport(rec))
    assert all(toestanden[n] == TOESTAND_UITGESLOTEN for n in namen)


def test_is_uitgesloten_predikaat():
    assert is_uitgesloten("SLB - coach namen.pdf")
    assert is_uitgesloten("SLB coach namen (PGL).pdf")
    assert is_uitgesloten(
        "Format Inventarisatie tussenfases, kansen en risico's use case SamenWijzer.xlsx"
    )
    assert not is_uitgesloten("27060_oer_kok.pdf")
    assert not is_uitgesloten("SLB informatiebrochure.pdf")  # geen namenlijst


def test_hash_dedup_zelfde_bytes_twee_mappen(tmp_path, conn):
    """Hetzelfde bestand in twee submappen -> één entry met beide leveringspaden."""
    oeren = tmp_path / "oeren"
    pdf_bytes = b"%PDF dezelfde bytes overal"
    _schrijf(oeren / CURIO_SUB / "kok.pdf", pdf_bytes)
    _schrijf(oeren / CURIO_SUB / "kok.md", "# OER Kok\ntekst")

    inst = _curio(conn)
    oer_id = db.voeg_oer_document_toe(
        conn, inst, "Kok", "27060", "2025", "BOL", f"oeren/{CURIO_SUB}/kok.pdf"
    )
    db.markeer_geindexeerd(conn, oer_id)

    _schrijf(tmp_path / "levering" / CURIO_DIR / "OER" / "kok.pdf", pdf_bytes)
    _schrijf(tmp_path / "levering" / CURIO_DIR / "backup" / "kok.pdf", pdf_bytes)

    rec = reconcilieer(tmp_path / "levering", oeren, conn)
    bestanden = _curio_rapport(rec).bestanden
    assert len(bestanden) == 1
    b = bestanden[0]
    assert b.toestand == TOESTAND_GEKOPPELD
    assert set(b.relpaden) == {
        str(Path("OER") / "kok.pdf"),
        str(Path("backup") / "kok.pdf"),
    }


def test_byte_hash_is_stabiel_en_byte_gebaseerd(tmp_path):
    import hashlib

    inhoud = b"willekeurige bytes \x00\x01\x02"
    pad = _schrijf(tmp_path / "x.bin", inhoud)
    assert byte_hash(pad) == hashlib.sha256(inhoud).hexdigest()


def test_onderwijsdekking_kd_ontbreekt(tmp_path, conn, monkeypatch):
    """Twee in-scope Curio-crebo's met leesbare OER; crebo met <crebo>.md heeft KD, de andere niet.

    De driver is scope-gebaseerd (dekking.py §1), dus we gebruiken crebo's uit de echte allowlist
    (27060 met KD, 27052 zonder)."""
    kd_dir = tmp_path / "kd"
    kd_dir.mkdir()
    (kd_dir / "27060.md").write_text("# KD Kok\ninhoud", encoding="utf-8")  # 27052.md ontbreekt
    monkeypatch.setenv("KWALDOSSIERS_PAD", str(kd_dir))

    inst = _curio(conn)
    for crebo, opl in (("27060", "Kok"), ("27052", "Gastheer")):
        pad = _schrijf(tmp_path / f"oer_{crebo}.md", f"# OER {opl}\nleesbare tekst")
        oer_id = db.voeg_oer_document_toe(conn, inst, opl, crebo, "2025", "BOL", str(pad))
        db.markeer_geindexeerd(conn, oer_id)

    dekking = {d.crebo: d for d in onderwijsdekking(conn, tmp_path)}
    assert dekking["27060"].oer_leesbaar is True
    assert dekking["27060"].kd_leesbaar is True
    assert dekking["27052"].oer_leesbaar is True
    assert dekking["27052"].kd_leesbaar is False
