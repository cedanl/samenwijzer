import sqlite3
import sys
import types

import pytest

from validatie_samenwijzer.db import (
    get_kerntaken_by_oer_id,
    init_db,
    voeg_instelling_toe,
)
from validatie_samenwijzer.ingest import (
    _OPLEIDING_LIJN_DAVINCI,
    _kerntaken_uit_kd,
    _pad_kwalificatiedossier,
    _schoon_kd_naam,
    _verwerk_bestand,
    _verwerk_instelling_documenten,
    converteer_naar_markdown,
    extraheer_kerntaken,
    parseer_bestandsnaam,
)


def _fake_liteparse(markdown_per_ocr, teller=None):
    """Nep-`liteparse`-module voor sys.modules. ``markdown_per_ocr``: dict {ocr_enabled: md}
    of een callable(ocr_enabled)->md. ``teller`` (optioneel): lijst waarin elke parse-aanroep
    (ocr-waarde) wordt gelogd, om te checken dat er wél/niet opnieuw geparset is."""

    class _Page:
        def __init__(self, md):
            self.markdown = md

    class _Result:
        def __init__(self, md):
            self._md = md

        @property
        def num_pages(self):
            return 1 if self._md else 0

        def get_page(self, i):
            return _Page(self._md) if i == 1 and self._md else None

    class _LP:
        def __init__(self, *, ocr_enabled=False, **kw):
            self._ocr = ocr_enabled

        def parse(self, path):
            if teller is not None:
                teller.append(self._ocr)
            if callable(markdown_per_ocr):
                md = markdown_per_ocr(self._ocr)
            else:
                md = markdown_per_ocr.get(self._ocr, "")
            return _Result(md)

        def close(self):
            pass

    return types.SimpleNamespace(LiteParse=_LP)


def test_converteer_niet_pdf_geeft_pad_ongewijzigd(tmp_path):
    md = tmp_path / "doc.md"
    md.write_text("al markdown", encoding="utf-8")
    assert converteer_naar_markdown(md) == md


def test_converteer_schrijft_liteparse_markdown(tmp_path, monkeypatch):
    pdf = tmp_path / "27065.pdf"
    pdf.write_bytes(b"%PDF-1.4 dummy")
    fake = _fake_liteparse({False: "# Titel\n\n<table></table>"})
    monkeypatch.setitem(sys.modules, "liteparse", fake)
    uit = converteer_naar_markdown(pdf)
    assert uit == tmp_path / "27065.md"
    assert uit.read_text(encoding="utf-8").startswith("# Titel")


def test_converteer_hergebruikt_bestaande_md_zonder_force(tmp_path, monkeypatch):
    pdf = tmp_path / "27065.pdf"
    pdf.write_bytes(b"%PDF-1.4 dummy")
    md = tmp_path / "27065.md"
    md.write_text("OUDE inhoud", encoding="utf-8")
    teller: list[bool] = []
    monkeypatch.setitem(sys.modules, "liteparse", _fake_liteparse({False: "NIEUW"}, teller))
    uit = converteer_naar_markdown(pdf)
    assert uit == md
    assert md.read_text(encoding="utf-8") == "OUDE inhoud"  # niet overschreven
    assert teller == []  # liteparse niet aangeroepen


def test_converteer_force_overschrijft_bestaande_md(tmp_path, monkeypatch):
    pdf = tmp_path / "27065.pdf"
    pdf.write_bytes(b"%PDF-1.4 dummy")
    md = tmp_path / "27065.md"
    md.write_text("OUDE inhoud van markitdown", encoding="utf-8")
    fake = _fake_liteparse({False: "NIEUWE liteparse-inhoud"})
    monkeypatch.setitem(sys.modules, "liteparse", fake)
    uit = converteer_naar_markdown(pdf, force=True)
    assert uit == md
    assert md.read_text(encoding="utf-8") == "NIEUWE liteparse-inhoud"


def test_converteer_val_terug_op_ocr_bij_lege_vectortekst(tmp_path, monkeypatch):
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4 dummy")
    teller: list[bool] = []
    # Vectortekst (ocr uit) leeg → OCR-vangnet levert tekst.
    fake = _fake_liteparse({False: "  ", True: "Tekst uit OCR-scan die lang genoeg is."}, teller)
    monkeypatch.setitem(sys.modules, "liteparse", fake)
    uit = converteer_naar_markdown(pdf, force=True)
    assert uit.read_text(encoding="utf-8").startswith("Tekst uit OCR")
    assert teller == [False, True]  # eerst zonder, toen met OCR


def test_converteer_mislukt_geeft_pdf_terug_en_behoudt_oude_md(tmp_path, monkeypatch):
    pdf = tmp_path / "27065.pdf"
    pdf.write_bytes(b"%PDF-1.4 dummy")
    md = tmp_path / "27065.md"
    md.write_text("OUDE inhoud blijft", encoding="utf-8")

    def _kapot(_ocr):
        raise RuntimeError("liteparse crasht")

    monkeypatch.setitem(sys.modules, "liteparse", _fake_liteparse(_kapot))
    uit = converteer_naar_markdown(pdf, force=True)
    assert uit == pdf  # val terug op PDF (pdfplumber in extraheer_tekst)
    assert md.read_text(encoding="utf-8") == "OUDE inhoud blijft"  # oude md onaangetast


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    init_db(c)
    yield c
    c.close()


def _oer_id(conn) -> int:
    return conn.execute("SELECT id FROM oer_documenten").fetchone()[0]


def test_parseer_bestandsnaam_davinci():
    r = parseer_bestandsnaam("25168BOL2025Examenplan-Gastheer-vrouw-cohort-2025.pdf")
    assert r == {"crebo": "25168", "leerweg": "BOL", "cohort": "2025"}


def test_parseer_bestandsnaam_met_spatie():
    r = parseer_bestandsnaam("25655 BBL 2024 OER Verzorgende.pdf")
    assert r == {"crebo": "25655", "leerweg": "BBL", "cohort": "2024"}


def test_parseer_bestandsnaam_geen_match():
    assert parseer_bestandsnaam("Examenplannen Biologisch Dynamische landbouw.pdf") is None


def test_extraheer_kerntaken_herkent_codes():
    tekst = """
    B1-K1 Verpleegkundige zorg verlenen
    Hieronder valt: dagelijkse zorg voor cliënten.

    B1-K1-W1 Zorg plannen en organiseren
    De student plant de zorg zelfstandig.

    B1-K2 Begeleiding bieden
    Tweede kerntaak van de opleiding.
    """
    kt = extraheer_kerntaken(tekst)
    codes = [k["code"] for k in kt]
    assert "B1-K1" in codes
    assert "B1-K1-W1" in codes
    assert "B1-K2" in codes
    assert kt[0]["type"] == "kerntaak"
    assert kt[1]["type"] == "werkproces"


def test_extraheer_kerntaken_herkent_kerntaak_prefix():
    tekst = """
    Kerntaak 1: Werkzaamheden uitvoeren in het bedrijf
    Werkproces 1.1: Plannen van werkzaamheden
    Werkproces 1.2: Uitvoeren van dagelijkse taken
    Kerntaak 2: Rapportages opstellen voor management
    """
    kt = extraheer_kerntaken(tekst)
    typen = [k["type"] for k in kt]
    assert typen.count("kerntaak") >= 2
    assert typen.count("werkproces") >= 2


def test_extraheer_kerntaken_lege_tekst():
    assert extraheer_kerntaken("") == []


def test_extraheer_kerntaken_filtert_garbled_fragments():
    """Tabel-cellen die als losse regels worden afgevlakt mogen niet als
    kerntaak doorkomen. Echte beschrijvingen hebben minstens 12 letters
    en bevatten lowercase tekst."""
    tekst = """
    B1-K1- 1
    B1-K1- W2
    B1-K1- TE
    B1-K1: Verzorgt cliënten in dagelijkse activiteiten
    Kerntaak 2: 4
    Kerntaak 3: Begeleiding bij sociale ontwikkeling
    """
    kt = extraheer_kerntaken(tekst)
    namen = [k["naam"] for k in kt]
    assert "1" not in namen
    assert "W2" not in namen
    assert "TE" not in namen
    assert "4" not in namen
    assert "Verzorgt cliënten in dagelijkse activiteiten" in namen
    assert "Begeleiding bij sociale ontwikkeling" in namen


def test_extraheer_kerntaken_dedupt_binnen_document():
    """Dezelfde kerntaak komt vaak meerdere keren voor in een OER (introductie,
    tabel, uitwerking). Extractor levert per OER unieke records."""
    tekst = """
    B1-K1: Bieden van zorg en ondersteuning in het verpleegkundig proces
    ergens later in het document...
    B1-K1: Bieden van zorg en ondersteuning in het verpleegkundig proces
    en nog een keer:
    B1-K1: Bieden van zorg en ondersteuning in het verpleegkundig proces
    """
    kt = extraheer_kerntaken(tekst)
    namen = [k["naam"] for k in kt]
    assert namen.count("Bieden van zorg en ondersteuning in het verpleegkundig proces") == 1


def test_kerntaken_uit_kd_schoont_en_dedupt_per_code():
    # TOC-regel (schoon, lang) + body-herhaling (gewrapt, korter, geen dubbelepunt).
    kd_tekst = """
    B1-K1:  Brengt de modewereld in beeld en ontwikkelt een modeconcept  ......  9
    B1-K1-W1:  Verzamelt en verwerkt informatie over ontwikkelingen in de mode  ..  10

    later in het document:
    B1-K1 Brengt de modewereld in beeld en
    """
    kt = _kerntaken_uit_kd(kd_tekst)
    per_code = {k["code"]: k for k in kt}
    assert sorted(per_code) == ["B1-K1", "B1-K1-W1"]
    verwachte_naam = "Brengt de modewereld in beeld en ontwikkelt een modeconcept"
    assert per_code["B1-K1"]["naam"] == verwachte_naam
    assert per_code["B1-K1"]["type"] == "kerntaak"
    assert per_code["B1-K1-W1"]["type"] == "werkproces"
    assert sorted(k["volgorde"] for k in kt) == [0, 1]


def test_kerntaken_uit_kd_inhoudsopgave_wint_van_langere_body_regel():
    # Een body-regel voor dezelfde code is LANGER dan de inhoudsopgave; de schone
    # inhoudsopgave (eerste voorkomen) moet toch winnen — niet de langste naam.
    kd_tekst = """
    B1-K1:  Voert preventieve werkzaamheden uit  ......  6

    verderop in het document, met trailing prose op dezelfde regel:
    B1-K1: Voert preventieve werkzaamheden uit met allerlei aanvullende uitleg en context
    """
    per_code = {k["code"]: k for k in _kerntaken_uit_kd(kd_tekst)}
    assert per_code["B1-K1"]["naam"] == "Voert preventieve werkzaamheden uit"


def test_schoon_kd_naam_verwijdert_dotted_leaders():
    ruw = "Uitvoeren metingen leefomgeving en rapporteren resultaten  ...........  6"
    assert _schoon_kd_naam(ruw) == "Uitvoeren metingen leefomgeving en rapporteren resultaten"


def test_schoon_kd_naam_zonder_leaders_blijft_gelijk():
    assert _schoon_kd_naam("Voert toegangscontroles uit") == "Voert toegangscontroles uit"


def test_pad_kwalificatiedossier_via_env(tmp_path, monkeypatch):
    (tmp_path / "25690.md").write_text("x", encoding="utf-8")
    monkeypatch.setenv("KWALDOSSIERS_PAD", str(tmp_path))
    pad = _pad_kwalificatiedossier("25690")
    assert pad is not None and pad.name == "25690.md"


def test_pad_kwalificatiedossier_ontbrekend_bestand(tmp_path, monkeypatch):
    monkeypatch.setenv("KWALDOSSIERS_PAD", str(tmp_path))
    assert _pad_kwalificatiedossier("99999") is None


def test_pad_kwalificatiedossier_lege_crebo(tmp_path, monkeypatch):
    monkeypatch.setenv("KWALDOSSIERS_PAD", str(tmp_path))
    assert _pad_kwalificatiedossier(None) is None


def test_verwerk_bestand_valt_terug_op_kd_bij_nul_oer_kerntaken(tmp_path, monkeypatch, conn):
    voeg_instelling_toe(conn, "talland", "Talland")
    oer = tmp_path / "25690_BOL_2025__Beveiliger.md"
    oer.write_text("Algemene inleiding zonder enige kerntaakcode.\n", encoding="utf-8")
    kd_dir = tmp_path / "kd"
    kd_dir.mkdir()
    (kd_dir / "25690.md").write_text(
        "B1-K1:  Voert preventieve werkzaamheden uit ten behoeve van veiligheid  ....  6\n"
        "B1-K1-W1:  Voert toegangs- en uitgangscontroles uit  ..........  7\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("KWALDOSSIERS_PAD", str(kd_dir))

    _verwerk_bestand(oer, "talland", conn)

    kt = get_kerntaken_by_oer_id(conn, _oer_id(conn))
    codes = {r["code"] for r in kt}
    assert {"B1-K1", "B1-K1-W1"} <= codes
    namen = {r["naam"] for r in kt}
    assert "Voert preventieve werkzaamheden uit ten behoeve van veiligheid" in namen


def test_verwerk_bestand_negeert_kd_als_oer_kerntaken_heeft(tmp_path, monkeypatch, conn):
    voeg_instelling_toe(conn, "talland", "Talland")
    oer = tmp_path / "25690_BOL_2025__Beveiliger.md"
    oer.write_text("B1-K1: Voert preventieve werkzaamheden uit ten behoeve\n", encoding="utf-8")
    kd_dir = tmp_path / "kd"
    kd_dir.mkdir()
    (kd_dir / "25690.md").write_text(
        "B9-K9: Heel ander kerntaakprofiel uit het KD\n", encoding="utf-8"
    )
    monkeypatch.setenv("KWALDOSSIERS_PAD", str(kd_dir))

    _verwerk_bestand(oer, "talland", conn)

    codes = {r["code"] for r in get_kerntaken_by_oer_id(conn, _oer_id(conn))}
    assert "B1-K1" in codes
    assert "B9-K9" not in codes


def test_extraheer_kerntaken_weert_tabelfragmenten():
    """Een markdown-tabelrij waar de code vooraan staat is geen echte kerntaaknaam."""
    tekst = (
        "B1-K1 - Begeleidt de client bij dagelijkse activiteiten\n"
        "B1-K1-W4 |        | Examenonderdeel 1  |     | Cijfer  30%  |\n"
    )
    resultaten = extraheer_kerntaken(tekst)
    codes = {r["code"] for r in resultaten}
    assert "B1-K1" in codes  # echte naam blijft
    assert "B1-K1-W4" not in codes  # tabelfragment wordt geweerd


def test_verwerk_bestand_kiest_tekstrijk_bestand_als_bestandspad(tmp_path, conn):
    """Een tekstloos bestand (bv. gescande Examenplan-PDF) mag de bestandspad niet
    worden als er voor dezelfde crebo/leerweg/cohort een tekstrijke variant (MJP) is."""
    voeg_instelling_toe(conn, "davinci", "Da Vinci College")
    leeg = tmp_path / "25690_BOL_2025__Examenplan-leeg.md"
    leeg.write_text("", encoding="utf-8")
    vol = tmp_path / "25690_BOL_2025__MJP-met-tekst.md"
    vol.write_text("B1-K1: Voert beveiligingswerkzaamheden uit in de praktijk\n", encoding="utf-8")

    def _bestandspad() -> str:
        return conn.execute(
            "SELECT bestandspad FROM oer_documenten WHERE id = ?", (_oer_id(conn),)
        ).fetchone()[0]

    # Leeg eerst, dan tekstrijk: de bestandspad upgradet naar het tekstrijke bestand.
    _verwerk_bestand(leeg, "davinci", conn)
    _verwerk_bestand(vol, "davinci", conn)
    assert _bestandspad().endswith("MJP-met-tekst.md")

    # Het lege bestand opnieuw verwerken mag de tekstrijke bestandspad niet overschrijven.
    _verwerk_bestand(leeg, "davinci", conn)
    assert _bestandspad().endswith("MJP-met-tekst.md")


def test_verwerk_bestand_lege_oer_valt_terug_op_kd(tmp_path, monkeypatch, conn):
    """Een OER zonder leesbare tekst (bv. een gescande PDF) wordt niet overgeslagen maar
    via het kwalificatiedossier alsnog geïndexeerd met kerntaken."""
    voeg_instelling_toe(conn, "davinci", "Da Vinci College")
    oer = tmp_path / "25168_BOL_2025__Examenplan-gescand.md"
    oer.write_text("", encoding="utf-8")  # geen leesbare tekstlaag
    kd_dir = tmp_path / "kd"
    kd_dir.mkdir()
    (kd_dir / "25168.md").write_text(
        "B1-K1:  Bereidt gerechten voor  ....  6\n"
        "B1-K1-W1:  Neemt bestellingen op  ..........  7\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("KWALDOSSIERS_PAD", str(kd_dir))

    _verwerk_bestand(oer, "davinci", conn)

    codes = {r["code"] for r in get_kerntaken_by_oer_id(conn, _oer_id(conn))}
    assert {"B1-K1", "B1-K1-W1"} <= codes
    geindexeerd = conn.execute(
        "SELECT geindexeerd FROM oer_documenten WHERE id = ?", (_oer_id(conn),)
    ).fetchone()[0]
    assert geindexeerd == 1


def test_verwerk_bestand_lege_oer_zonder_kd_blijft_overgeslagen(tmp_path, monkeypatch, conn):
    """Lege OER-tekst én geen KD-kerntaken: niets te indexeren, dus geindexeerd blijft 0."""
    voeg_instelling_toe(conn, "davinci", "Da Vinci College")
    oer = tmp_path / "99999_BOL_2025__Examenplan-gescand.md"
    oer.write_text("", encoding="utf-8")
    kd_dir = tmp_path / "kd"
    kd_dir.mkdir()  # geen 99999.md
    monkeypatch.setenv("KWALDOSSIERS_PAD", str(kd_dir))

    _verwerk_bestand(oer, "davinci", conn)

    geindexeerd = conn.execute(
        "SELECT geindexeerd FROM oer_documenten WHERE id = ?", (_oer_id(conn),)
    ).fetchone()[0]
    assert geindexeerd == 0


def test_verwerk_instelling_documenten_indexeert_bekende_soorten(tmp_path, conn):
    voeg_instelling_toe(conn, "rijn_ijssel", "Rijn IJssel")
    inst_map = tmp_path / "rijn_ijssel_oer" / "_instelling"
    inst_map.mkdir(parents=True)
    (inst_map / "examenreglement.md").write_text("Artikel 6.3 Herkansingen\n", encoding="utf-8")
    (inst_map / "begeleidingsbeleid.md").write_text("Beleid studiebegeleiding\n", encoding="utf-8")
    # Onbekende stem → moet genegeerd worden.
    (inst_map / "README.md").write_text("niet relevant\n", encoding="utf-8")

    _verwerk_instelling_documenten("rijn_ijssel", tmp_path, conn)

    inst_id = conn.execute("SELECT id FROM instellingen WHERE naam = 'rijn_ijssel'").fetchone()[0]
    reglement = conn.execute(
        "SELECT * FROM documenten WHERE instelling_id = ? AND soort = 'examenreglement'", (inst_id,)
    ).fetchone()
    assert reglement is not None
    assert reglement["gereviewd"] == 1
    assert reglement["geindexeerd"] == 1
    assert reglement["titel"] == "Examenreglement Rijn IJssel"
    assert reglement["bestandspad"].endswith("_instelling/examenreglement.md")
    assert (
        conn.execute(
            "SELECT 1 FROM documenten WHERE instelling_id = ? AND soort = 'begeleidingsbeleid'",
            (inst_id,),
        ).fetchone()
        is not None
    )
    # Geen rij voor de onbekende stem.
    n = conn.execute("SELECT COUNT(*) FROM documenten").fetchone()[0]
    assert n == 2


def test_verwerk_instelling_documenten_zonder_submap_doet_niets(tmp_path, conn):
    voeg_instelling_toe(conn, "rijn_ijssel", "Rijn IJssel")
    (tmp_path / "rijn_ijssel_oer").mkdir(parents=True)  # geen _instelling-submap

    _verwerk_instelling_documenten("rijn_ijssel", tmp_path, conn)

    assert conn.execute("SELECT COUNT(*) FROM documenten").fetchone()[0] == 0


# Echte Da Vinci-titelpagina's (eerste regel) — de drie formaten plus de afgekapte
# variant. De bestandsnaam bevat hier alleen crebo/leerweg/jaar, dus de naam moet
# van de titelpagina komen.
@pytest.mark.parametrize(
    "regel,verwacht",
    [
        (
            "Examenplan Eerste monteur service en onderhoud werktuigbouw "
            "vanaf cohort 2021– crebo 25306",
            "Eerste monteur service en onderhoud werktuigbouw",
        ),
        (
            "Examenplan Mediaredactiemedewerker vanaf cohort 2023 – Crebo 25882",
            "Mediaredactiemedewerker",
        ),
        ("Examenplan Productietechnicus – crebo 25896 vanaf cohort 2023", "Productietechnicus"),
        (
            "Examenplan beroepsgerichte examens 25928 Ondernemend meubelmaker vanaf cohort 2024",
            "Ondernemend meubelmaker",
        ),
        (
            "Examenplan beroepsgerichte examens 25308 Monteur service en "
            "onderhoud installaties en systemen",
            "Monteur service en onderhoud installaties en systemen",
        ),
    ],
)
def test_opleiding_lijn_davinci_matcht_titelpagina(regel, verwacht):
    m = _OPLEIDING_LIJN_DAVINCI.match(regel)
    assert m is not None
    assert m.group(1).strip() == verwacht


@pytest.mark.parametrize("regel", ["EXAMENPLAN", "Opleidingsplanning", "Inhoudsopgave"])
def test_opleiding_lijn_davinci_negeert_naamloze_kop(regel):
    """Cover-pagina's zonder opleidingsnaam mogen geen valse match geven."""
    m = _OPLEIDING_LIJN_DAVINCI.match(regel)
    assert m is None or len(m.group(1).strip()) < 3


def test_verwerk_bestand_slaat_content_hash_op(conn, tmp_path, monkeypatch):
    """Na ingest heeft de OER-rij de hash van de geëxtraheerde tekst."""
    from validatie_samenwijzer import ingest
    from validatie_samenwijzer.db import voeg_instelling_toe
    from validatie_samenwijzer.oer_catalogus import bereken_content_hash

    voeg_instelling_toe(conn, "deltion", "Deltion")
    map_ = tmp_path / "deltion_oeren"
    map_.mkdir()
    tekst = "Kerntaak B1-K1 Bereidt gerechten voor. Crebo 25180."
    bestand = map_ / "25180_BOL_2025__studiegids.md"
    bestand.write_text(tekst, encoding="utf-8")
    monkeypatch.setenv("OEREN_PAD", str(tmp_path))

    ingest._verwerk_bestand(bestand, "deltion", conn)

    rij = conn.execute("SELECT content_hash FROM oer_documenten WHERE crebo='25180'").fetchone()
    assert rij["content_hash"] == bereken_content_hash(tekst)


def test_herparse_markdown_forceert_en_dekt_instellingsdocumenten(tmp_path, monkeypatch):
    """md-only herparse roept converteer met force=True aan voor élke PDF (OER + _instelling),
    herschrijft een bestaande .md en raakt de database niet aan."""
    from validatie_samenwijzer import ingest

    basis = tmp_path / "curio_oeren"
    (basis / "_instelling").mkdir(parents=True)
    oer_pdf = basis / "27065_oer_00_2026_vg_bol-bbl_x.pdf"
    oer_pdf.write_bytes(b"%PDF-1.4 nep")
    oer_pdf.with_suffix(".md").write_text("OUDE platgeslagen tabel", encoding="utf-8")
    reg_pdf = basis / "_instelling" / "examenreglement.pdf"
    reg_pdf.write_bytes(b"%PDF-1.4 nep")

    calls: list[tuple[str, bool]] = []

    def _fake_converteer(pad, *, force=False, afbeeldingen=False):
        calls.append((pad.name, force))
        md = pad.with_suffix(".md")
        md.write_text("NIEUW <table></table>", encoding="utf-8")
        return md

    monkeypatch.setattr(ingest, "converteer_naar_markdown", _fake_converteer)

    herschreven, gezien = ingest.herparse_markdown(["curio_oeren"], tmp_path)

    assert gezien == 2
    assert herschreven == 2
    assert all(force is True for _, force in calls)
    assert {naam for naam, _ in calls} == {
        "27065_oer_00_2026_vg_bol-bbl_x.pdf",
        "examenreglement.pdf",
    }
    assert oer_pdf.with_suffix(".md").read_text(encoding="utf-8") == "NIEUW <table></table>"


def test_herparse_markdown_telt_mislukte_conversie_niet_als_herschreven(tmp_path, monkeypatch):
    """Bij een mislukte conversie (PDF-pad terug) blijft de oude .md staan en telt 'gezien'
    wel maar 'herschreven' niet."""
    from validatie_samenwijzer import ingest

    basis = tmp_path / "curio_oeren"
    basis.mkdir(parents=True)
    pdf = basis / "27065_oer_00_2026_vg_bol-bbl_x.pdf"
    pdf.write_bytes(b"%PDF-1.4 nep")

    monkeypatch.setattr(
        ingest, "converteer_naar_markdown", lambda pad, *, force=False, afbeeldingen=False: pad
    )

    herschreven, gezien = ingest.herparse_markdown(["curio_oeren"], tmp_path)

    assert gezien == 1
    assert herschreven == 0


def test_cli_herparse_md_raakt_db_niet(tmp_path, monkeypatch):
    """De CLI-vlag --herparse-md draait de md-conversie zonder de database te openen."""
    from validatie_samenwijzer import ingest

    aangeroepen: dict = {}

    def _fake_herparse(namen, oeren_pad, crebos=None, afbeeldingen=False):
        aangeroepen["namen"] = namen
        aangeroepen["pad"] = oeren_pad
        return (0, 0)

    monkeypatch.setattr(ingest, "herparse_markdown", _fake_herparse)

    def _boom(*a, **k):
        raise AssertionError("DB mag niet geopend worden tijdens --herparse-md")

    monkeypatch.setattr("validatie_samenwijzer.db.get_connection", _boom)
    monkeypatch.setenv("OEREN_PAD", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["ingest", "--herparse-md", "--instelling", "curio"])

    ingest.main()

    assert aangeroepen["namen"] == ["curio"]


_TABEL_VERSMOLTEN = """<table>
<tr>
<td rowspan="10">Periodeplanning Leerjaar 1</td>
<td>Vaktheorie</td>
<td>Periode 1</td>
<td>Periode 2 x</td>
<td>Periode 3 x</td>
</tr>
<tr><td>BPV</td><td>x</td><td>x</td><td>x</td></tr>
</table>"""

_TABEL_SCHOON = """<table>
<tr><th>Periodeplanning</th><th>Periode 1</th><th>Periode 2</th></tr>
<tr><td>Bpv</td><td></td><td>x</td></tr>
</table>"""

_TABEL_SLEUTEL_WAARDE = """<table>
<tr><td>Kwalificatie</td><td>Soort opleiding</td><td>Uren</td></tr>
<tr><td>Niveau 1</td><td>Entree</td><td>240</td></tr>
</table>"""


def test_tabel_signaleringen_vlagt_versmolten_koprij():
    from validatie_samenwijzer.ingest import tabel_signaleringen

    gevonden = tabel_signaleringen(_TABEL_VERSMOLTEN)
    assert len(gevonden) == 1
    assert "koprij" in gevonden[0]


def test_tabel_signaleringen_laat_tabel_met_th_met_rust():
    from validatie_samenwijzer.ingest import tabel_signaleringen

    assert tabel_signaleringen(_TABEL_SCHOON) == []


def test_tabel_signaleringen_vlagt_geen_gewone_tabel_zonder_kop():
    from validatie_samenwijzer.ingest import tabel_signaleringen

    assert tabel_signaleringen(_TABEL_SLEUTEL_WAARDE) == []


def test_tabel_signaleringen_telt_per_tabel_in_een_document():
    from validatie_samenwijzer.ingest import tabel_signaleringen

    tekst = (
        "tekst\n\n" + _TABEL_SCHOON + "\n\n" + _TABEL_VERSMOLTEN + "\n\n" + _TABEL_SLEUTEL_WAARDE
    )
    assert len(tabel_signaleringen(tekst)) == 1


def test_cli_scan_tabellen_leest_alleen_en_opent_geen_db(tmp_path, monkeypatch, capsys):
    from validatie_samenwijzer import ingest

    map_ = tmp_path / "curio_oeren"
    map_.mkdir()
    (map_ / "27060_st.md").write_text(_TABEL_VERSMOLTEN, encoding="utf-8")
    (map_ / "27060_vg.md").write_text(_TABEL_SCHOON, encoding="utf-8")

    def _boom(*a, **k):
        raise AssertionError("DB mag niet geopend worden tijdens --scan-tabellen")

    monkeypatch.setattr("validatie_samenwijzer.db.get_connection", _boom)
    monkeypatch.setenv("OEREN_PAD", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["ingest", "--scan-tabellen", "--instelling", "curio"])

    ingest.main()

    uit = capsys.readouterr().out
    assert "27060_st.md" in uit
    assert "27060_vg.md" not in uit


def test_pdf_naar_tekst_gebruikt_liteparse_en_valt_terug_op_ocr(tmp_path, monkeypatch):
    """Eén gedeelde converter: vectortekst zonder OCR, OCR-herparse bij (bijna) lege tekst."""
    from validatie_samenwijzer.ingest import pdf_naar_tekst

    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4 nep")
    teller: list[bool] = []
    fake = _fake_liteparse({False: "  ", True: "Tekst uit OCR-scan die lang genoeg is."}, teller)
    monkeypatch.setitem(sys.modules, "liteparse", fake)

    assert pdf_naar_tekst(pdf) == "Tekst uit OCR-scan die lang genoeg is."
    assert teller == [False, True]


def test_herparse_markdown_filtert_op_crebo(tmp_path, monkeypatch):
    """Met ``crebos`` worden alleen PDF's van die crebo's herparset; de rest blijft staan."""
    from validatie_samenwijzer import ingest

    basis = tmp_path / "curio_oeren"
    basis.mkdir()
    erin = basis / "27060_oer_00_2026_vg_bol-bbl_kok.pdf"
    eruit = basis / "99999_oer_00_2026_vg_bol-bbl_andere.pdf"
    for pdf in (erin, eruit):
        pdf.write_bytes(b"%PDF-1.4 nep")
    calls: list[str] = []

    def _fake(pad, *, force=False, afbeeldingen=False):
        calls.append(pad.name)
        return pad.with_suffix(".md")

    monkeypatch.setattr(ingest, "converteer_naar_markdown", _fake)

    ingest.herparse_markdown(
        ["curio_oeren"], tmp_path, crebos={"curio_oeren": frozenset({"27060"})}
    )

    assert calls == [erin.name]


def test_herparse_markdown_geeft_afbeeldingen_door(tmp_path, monkeypatch):
    from validatie_samenwijzer import ingest

    basis = tmp_path / "curio_oeren"
    basis.mkdir()
    (basis / "27060_oer_00_2026_vg_bol-bbl_kok.pdf").write_bytes(b"%PDF-1.4 nep")
    gezien: list[bool] = []

    def _fake(pad, *, force=False, afbeeldingen=False):
        gezien.append(afbeeldingen)
        return pad.with_suffix(".md")

    monkeypatch.setattr(ingest, "converteer_naar_markdown", _fake)
    ingest.herparse_markdown(["curio_oeren"], tmp_path, afbeeldingen=True)
    assert gezien == [True]
