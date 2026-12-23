"""Tekst uit afbeeldingen in PDF's: kandidaatselectie, transcriptie-orkestratie, converter-haak."""

from pathlib import Path

from validatie_samenwijzer import afbeelding_tekst as at

PAGINA = (595.0, 842.0)  # A4 in punten


def _im(breedte: float, hoogte: float) -> dict:
    return {"x0": 50, "top": 100, "x1": 50 + breedte, "bottom": 100 + hoogte}


def test_inhoudsafbeelding_tabelgrootte_telt_mee():
    assert at.is_inhoudsafbeelding(_im(480, 300), *PAGINA)


def test_inhoudsafbeelding_volle_pagina_achtergrond_telt_niet():
    assert not at.is_inhoudsafbeelding({"x0": 0, "top": 0, "x1": 595, "bottom": 842}, *PAGINA)


def test_inhoudsafbeelding_breed_maar_vol_paginabreed_telt_niet():
    assert not at.is_inhoudsafbeelding(_im(590, 400), *PAGINA)


def test_inhoudsafbeelding_klein_logo_telt_niet():
    assert not at.is_inhoudsafbeelding(_im(60, 40), *PAGINA)


def test_tekst_uit_afbeeldingen_neemt_transcript_op_en_slaat_decoratie_over(monkeypatch):
    monkeypatch.setattr(at, "afbeelding_kandidaten", lambda pdf: [(1, b"png1"), (4, b"png2")])
    antwoorden = {b"png1": "| Klas | Uren |\n| --- | --- |\n| Leerjaar 1 | 320 |", b"png2": "GEEN"}

    tekst = at.tekst_uit_afbeeldingen(Path("x.pdf"), lambda png: antwoorden[png])

    assert "pagina 1" in tekst and "Leerjaar 1 | 320" in tekst
    assert "pagina 4" not in tekst


def test_tekst_uit_afbeeldingen_fout_bij_een_pagina_stopt_de_rest_niet(monkeypatch):
    monkeypatch.setattr(at, "afbeelding_kandidaten", lambda pdf: [(1, b"a"), (2, b"b")])

    def _transcribeer(png: bytes) -> str:
        if png == b"a":
            raise RuntimeError("API-fout")
        return "tekst op pagina twee"

    tekst = at.tekst_uit_afbeeldingen(Path("x.pdf"), _transcribeer)

    assert "tekst op pagina twee" in tekst and "pagina 1" not in tekst


def test_tekst_uit_afbeeldingen_leeg_zonder_kandidaten(monkeypatch):
    monkeypatch.setattr(at, "afbeelding_kandidaten", lambda pdf: [])
    assert at.tekst_uit_afbeeldingen(Path("x.pdf"), lambda png: "x") == ""


def test_pdf_naar_tekst_voegt_afbeeldingstekst_toe_alleen_op_verzoek(tmp_path, monkeypatch):
    from validatie_samenwijzer import ingest

    pdf = tmp_path / "gids.pdf"
    pdf.write_bytes(b"%PDF-1.4 nep")
    monkeypatch.setattr(ingest, "_liteparse_markdown", lambda pad, ocr: "Gewone tekst " * 30)
    monkeypatch.setattr(
        ingest, "_afbeeldingstekst", lambda pad: "\n\n## Tekst uit afbeeldingen (pagina 1)\n\nTABEL"
    )

    assert "TABEL" not in ingest.pdf_naar_tekst(pdf)
    assert ingest.pdf_naar_tekst(pdf, afbeeldingen=True).endswith("TABEL")
