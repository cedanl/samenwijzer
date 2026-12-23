"""Tests voor scripts/ingest_bronmateriaal.py: classificatie op bestandsnaam, geen conversie."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import ingest_bronmateriaal as ib  # noqa: E402  (scripts/ is geen package)


def _per_bestand(items: list[ib.Item]) -> dict[str, ib.Item]:
    return {i.bestand: i for i in items}


def test_curio_examenregelement_alle_versies_byte_dup_eruit():
    bestanden = [
        "Examenregelement/Keuken/Kok-27060-2026 v1.0.pdf",
        "Examenregelement/Keuken/Kok-27060-2026 v1.0 (1).pdf",
        "Examenregelement/Keuken/Leidinggevende facilitaire dienstverlening-27140-2026 v1.0.pdf",
        "Examenregelement/Keuken/Leidinggevende facilitaire dienstverlening-27140-2026 v2.0.pdf",
        "Examenregelement/Keuken/Medewerker foodservice (Crebonr. 27061)-27061-2026 v1.0.pdf",
    ]
    items = _per_bestand(ib.classificeer("curio", bestanden))

    kok = items["Examenregelement/Keuken/Kok-27060-2026 v1.0.pdf"]
    assert (kok.status, kok.soort, kok.bereik) == (ib.INGENOMEN, "examenplan", "opleiding")
    assert (kok.crebo, kok.cohort, kok.leerweg, kok.versie_label) == ("27060", "2026", "", "v1.0")
    # ' (1)'-kopie van dezelfde versie blijft een duplicaat en gaat eruit
    assert items["Examenregelement/Keuken/Kok-27060-2026 v1.0 (1).pdf"].status == ib.OVERGESLAGEN

    # Twee verschillende versies: béide ingenomen (geen recency-reductie meer)
    oud = items[
        "Examenregelement/Keuken/Leidinggevende facilitaire dienstverlening-27140-2026 v1.0.pdf"
    ]
    nieuw = items[
        "Examenregelement/Keuken/Leidinggevende facilitaire dienstverlening-27140-2026 v2.0.pdf"
    ]
    assert oud.status == ib.INGENOMEN and oud.versie_label == "v1.0"
    assert nieuw.status == ib.INGENOMEN and nieuw.versie_label == "v2.0"
    assert oud.md_pad != nieuw.md_pad  # versie in de slug → aparte bestemming
    # bij >1 versie draagt de titel de versie, zodat ze onderscheidbaar zijn
    assert oud.titel.endswith("cohort 2026 v1.0") and nieuw.titel.endswith("cohort 2026 v2.0")

    # crebo-toevoeging in de naam komt niet in de titel; één versie → geen versie in de titel
    foodservice = items[
        "Examenregelement/Keuken/Medewerker foodservice (Crebonr. 27061)-27061-2026 v1.0.pdf"
    ]
    assert foodservice.titel == "Examenplan Medewerker foodservice (27061) cohort 2026"
    assert foodservice.md_pad.startswith("oeren/curio_oeren/_documenten/examenplan/27061-2026-")


def test_curio_onderwijsovereenkomst_2021_wordt_ingenomen():
    (item,) = ib.classificeer(
        "curio", ["onderwijsovereenkomst-ook-beroepsonderwijs-derde-leerweg-2021-2022.pdf"]
    )
    assert (item.status, item.soort, item.bereik) == (
        ib.INGENOMEN,
        "praktijkovereenkomst",
        "instelling",
    )
    assert item.versie_label == "2021-2022"


@pytest.mark.parametrize(
    ("bestand", "crebo", "cohort", "leerweg"),
    [
        ("NML/Keuken/27060_nml_00_2026_vg_bol-bbl_kok.pdf", "27060", "2026", ""),
        (
            "NML/Brood en banket/27138_nml_00_2026_vg_bol_leidinggevende-bakkerij.pdf",
            "27138",
            "2026",
            "BOL",
        ),
        ("NML/Brood en banket/25614_nml_00_2023_vg_bbl_boulanger.pdf", "25614", "2023", "BBL"),
    ],
)
def test_curio_nml_velden_uit_bestandsnaam(bestand, crebo, cohort, leerweg):
    (item,) = ib.classificeer("curio", [bestand])
    assert (item.status, item.soort, item.bereik) == (ib.INGENOMEN, "nominale_lijn", "opleiding")
    assert (item.crebo, item.cohort, item.leerweg) == (crebo, cohort, leerweg)


def test_curio_nml_met_oer_in_naam_wordt_overgeslagen():
    (item,) = ib.classificeer(
        "curio", ["NML/Keuken/27054_oer_00_2026_vg_bol_zelfstandig-medewerker-leisure.pdf"]
    )
    assert item.status == ib.OVERGESLAGEN
    assert "_oer_" in item.reden


def test_curio_wortelbestanden_en_overslaan():
    items = _per_bestand(
        ib.classificeer(
            "curio",
            [
                "251811-Protocol kluiscontrole mbo incl template draaiboek.pdf",
                "bsa-info_voor_student_schooljaar_25-26_def.pdf",
                "Kwalificatiedossiers/Keuken/Kok.pdf",
                "curio examenreglement mbo 2026-2027.pdf",
            ],
        )
    )
    protocol = items["251811-Protocol kluiscontrole mbo incl template draaiboek.pdf"]
    assert (protocol.soort, protocol.titel, protocol.bereik) == (
        "protocol",
        "Protocol kluiscontrole",
        "instelling",
    )
    bsa = items["bsa-info_voor_student_schooljaar_25-26_def.pdf"]
    assert bsa.soort == "bindend_studieadvies"
    assert bsa.titel == "BSA-informatie voor studenten 2025-2026"
    assert items["Kwalificatiedossiers/Keuken/Kok.pdf"].status == ib.OVERGESLAGEN
    assert items["curio examenreglement mbo 2026-2027.pdf"].status == ib.OVERGESLAGEN


def test_graafschap_examenplan_leerweg_en_overslaan():
    items = _per_bestand(
        ib.classificeer(
            "graafschap",
            [
                "examenplannen/27016_ICT_System_Engineer-(Niv4)BBL_ExamenplanCohort2026.xlsm",
                "examenplannen/25998_Software_Developer(niv4)_ExamenplanCohort2025.xlsm",
                "onderwijsschemas/Onderwijsinrichting  I&C 2026_2027.xlsm",
                "oer_docx/OER ICT & Mediavormgeving 2025-2026.docx",
            ],
        )
    )
    bbl = items["examenplannen/27016_ICT_System_Engineer-(Niv4)BBL_ExamenplanCohort2026.xlsm"]
    assert (bbl.soort, bbl.crebo, bbl.cohort, bbl.leerweg) == ("examenplan", "27016", "2026", "BBL")
    assert bbl.titel == "Examenplan ICT System Engineer (Niv4) BBL cohort 2026"
    sd = items["examenplannen/25998_Software_Developer(niv4)_ExamenplanCohort2025.xlsm"]
    assert (sd.crebo, sd.cohort, sd.leerweg) == ("25998", "2025", "")
    plan = items["onderwijsschemas/Onderwijsinrichting  I&C 2026_2027.xlsm"]
    assert plan.status == ib.OVERGESLAGEN and "docentcodes" in plan.reden
    assert items["oer_docx/OER ICT & Mediavormgeving 2025-2026.docx"].status == ib.OVERGESLAGEN


def test_kwic_classificatie():
    items = _per_bestand(
        ib.classificeer(
            "kwic",
            [
                "Studentenstatuut addendum gepubliceerd.pdf",
                "Module overzicht.xlsx",
                "Grof ontwerp challenges BBL4 (1).pdf",
            ],
        )
    )
    statuut = items["Studentenstatuut addendum gepubliceerd.pdf"]
    assert (statuut.soort, statuut.titel, statuut.versie_label) == (
        "studentenstatuut",
        "Studentenstatuut addendum",
        "addendum",
    )
    # De titel is zelfbeschrijvend: als promptkop/chip wordt het "Studentenstatuut — addendum",
    # niet een los "Addendum" waarvan niemand weet waar het bij hoort.
    from validatie_samenwijzer.bron_catalogus import document_kop

    assert document_kop(statuut.soort, statuut.titel) == "Studentenstatuut — addendum"
    module = items["Module overzicht.xlsx"]
    assert (module.soort, module.leerweg, module.crebo) == ("onderwijsplan", "BBL", "")
    grof = items["Grof ontwerp challenges BBL4 (1).pdf"]
    assert (grof.status, grof.soort, grof.leerweg) == (ib.INGENOMEN, "onderwijsplan", "BBL")


def test_ingenomen_items_hebben_geldige_soort_en_unieke_bestemming():
    bestanden = [
        "NML/Keuken/27052_nml_00_2026_st_bol-bbl_medewerker-hospitality_entree-mbobreed.pdf",
        "NML/Keuken/27052_nml_00_2026_vg_bol-bbl_medewerker-hospitality.pdf",
    ]
    items = ib.classificeer("curio", bestanden)
    assert len({i.md_pad for i in items}) == 2
    assert all(i.soort in ib.SOORTEN for i in items)


def test_onbekende_instelling_geeft_valueerror():
    with pytest.raises(ValueError, match="Onbekende instelling"):
        ib.classificeer("onbekend", [])


def test_redigeer_verwijdert_contactgegevens_maar_laat_crebo_staan():
    tekst = (
        "Mail info@curio.nl of bel 088 123 4567 of 06-12345678. "
        "IBAN NL91 ABNA 0417 1643 00. BSN: 123456782. Crebo 25742, cohort 2026."
    )
    schoon, aantallen = ib.redigeer(tekst)
    assert "info@curio.nl" not in schoon
    assert "088 123 4567" not in schoon
    assert "06-12345678" not in schoon
    assert "NL91" not in schoon
    assert "123456782" not in schoon
    assert "Crebo 25742, cohort 2026." in schoon
    assert set(aantallen) == {"email", "telefoon", "iban", "bsn"}


def test_redigeer_namen_na_rol_maar_niet_rollen_zelf():
    tekst = (
        "Locatie: Oss\nProjectleider: Piet van Fictief - Klaas de Verzonnen\n"
        "Contactpersoon: de mentor"
    )
    schoon, aantallen = ib.redigeer(tekst)
    assert "Fictief" not in schoon and "Verzonnen" not in schoon
    assert "Projectleider: [verwijderd]" in schoon
    assert "Contactpersoon: de mentor" in schoon
    assert aantallen == {"naam_bij_rol": 1}


def test_redigeer_laat_label_zonder_naam_en_regeleinde_intact():
    tekst = (
        "Contactpersonen:\n\nContactpersoon voor- tijdens en na de controle\n(Naam contactpersoon)"
    )
    assert ib.redigeer(tekst) == (tekst, {})


def test_blad_naar_markdown_maakt_tabel_en_tekstregels():
    rijen = [["Titel van het blad"], ["Code", "Naam"], ["K1", "Kerntaak 1"], [], ["", ""]]
    md = ib._blad_naar_markdown(rijen)
    assert md.splitlines()[0] == "Titel van het blad"
    assert "| Code | Naam |" in md
    assert "| K1 | Kerntaak 1 |" in md


def test_redigeer_bekende_namen_uit_review(monkeypatch):
    monkeypatch.setitem(ib._REDACTIES, "naam_review", ib._namen_patroon(["Piet van Fictief"]))
    schoon, aantallen = ib.redigeer("Goedgekeurd door Piet van\nFictief, Raad van Bestuur.")
    assert "Piet" not in schoon and "Raad van Bestuur" in schoon
    assert aantallen == {"naam_review": 1}


def test_pdf_naar_markdown_gebruikt_de_gedeelde_liteparse_converter(tmp_path, monkeypatch):
    """Het bronmateriaal-script heeft geen eigen PDF-converter meer: het hergebruikt ingest."""
    import validatie_samenwijzer.ingest as ing

    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4 nep")
    monkeypatch.setattr(
        ing,
        "pdf_naar_tekst",
        lambda pad, afbeeldingen=False: "<table><tr><th>Periode 1</th></tr></table>" + "x" * 300,
    )

    assert "<th>Periode 1</th>" in ib.pdf_naar_markdown(pdf)


def test_verwerk_instelling_alleen_md_schrijft_md_zonder_database(tmp_path, monkeypatch):
    """--alleen-md: converteer + redigeer + schrijf de .md, maar open/muteer geen database."""
    pdf_map = tmp_path / "oeren" / "deltion_oeren" / "_bronmateriaal"
    pdf_map.mkdir(parents=True)
    (pdf_map / "23285 Examenplan Pedagogisch Werk niveau 4 2026 V1.pdf").write_bytes(b"%PDF nep")
    monkeypatch.setattr(
        ib,
        "converteer",
        lambda pad, timeout=0, afbeeldingen=False: "Mail jan@voorbeeld.nl " + "tekst " * 80,
    )

    def _boom(*a, **k):
        raise AssertionError("DB mag niet gebruikt worden met alleen_md")

    monkeypatch.setattr(ib, "voeg_document_toe", _boom)

    items = ib.verwerk_instelling(
        "deltion", tmp_path / "oeren", None, dry_run=False, workers=1, timeout=5, alleen_md=True
    )

    ingenomen = [i for i in items if i.status == ib.INGENOMEN]
    assert ingenomen, "verwacht minstens één ingenomen item"
    md = (tmp_path / ingenomen[0].md_pad).read_text(encoding="utf-8")
    assert "[verwijderd]" in md and "jan@voorbeeld.nl" not in md


def test_converteer_geeft_afbeeldingen_door_aan_kindproces(tmp_path, monkeypatch):
    gezien: list[bool] = []
    monkeypatch.setattr(
        ib, "_pdf_met_timeout", lambda pad, timeout, afb=False: gezien.append(afb) or "x"
    )
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF")

    ib.converteer(pdf, 5, afbeeldingen=True)
    ib.converteer(pdf, 5)

    assert gezien == [True, False]
