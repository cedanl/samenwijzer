"""nette_opleiding_naam: autoritatieve crebo-naam met string-fallback."""

import json
from pathlib import Path

from validatie_samenwijzer import opleiding


def test_nette_naam_gebruikt_crebo_lookup(tmp_path, monkeypatch):
    asset = tmp_path / "opleidingsnamen.json"
    asset.write_text(json.dumps({"25180": "Kok"}), encoding="utf-8")
    monkeypatch.setenv("OPLEIDINGSNAMEN_PAD", str(asset))
    opleiding.laad_crebo_namen.cache_clear()

    assert opleiding.nette_opleiding_naam("25180", "25180BBL2025MJP-Kok-rommel") == "Kok"


def test_nette_naam_valt_terug_op_string_opschoner(tmp_path, monkeypatch):
    asset = tmp_path / "opleidingsnamen.json"
    asset.write_text(json.dumps({"25180": "Kok"}), encoding="utf-8")
    monkeypatch.setenv("OPLEIDINGSNAMEN_PAD", str(asset))
    opleiding.laad_crebo_namen.cache_clear()

    # crebo 99999 niet in de lookup → val terug op schoon_opleiding_naam
    verwacht = opleiding.schoon_opleiding_naam("23030_BOL_2025__Laboratoriumtechniek", "99999")
    assert (
        opleiding.nette_opleiding_naam("99999", "23030_BOL_2025__Laboratoriumtechniek") == verwacht
    )


def test_laad_crebo_namen_zonder_bestand_geeft_leeg(tmp_path, monkeypatch):
    monkeypatch.setenv("OPLEIDINGSNAMEN_PAD", str(tmp_path / "bestaat-niet.json"))
    opleiding.laad_crebo_namen.cache_clear()
    assert opleiding.laad_crebo_namen() == {}


def test_mbo_niveau_voor_crebo_bekend(tmp_path, monkeypatch):
    asset = tmp_path / "mbo_niveaus.json"
    asset.write_text(json.dumps({"27145": 4, "23110": 1}), encoding="utf-8")
    monkeypatch.setenv("MBO_NIVEAUS_PAD", str(asset))
    opleiding.laad_mbo_niveaus.cache_clear()

    assert opleiding.mbo_niveau_voor_crebo("27145") == 4
    assert opleiding.mbo_niveau_voor_crebo(27145) == 4  # int-crebo werkt ook
    assert opleiding.mbo_niveau_voor_crebo("23110") == 1


def test_mbo_niveau_voor_crebo_onbekend_of_leeg(tmp_path, monkeypatch):
    asset = tmp_path / "mbo_niveaus.json"
    asset.write_text(json.dumps({"27145": 4}), encoding="utf-8")
    monkeypatch.setenv("MBO_NIVEAUS_PAD", str(asset))
    opleiding.laad_mbo_niveaus.cache_clear()

    assert opleiding.mbo_niveau_voor_crebo("99999") is None  # crebo niet in de lijst
    assert opleiding.mbo_niveau_voor_crebo(None) is None
    assert opleiding.mbo_niveau_voor_crebo("") is None


def test_laad_mbo_niveaus_zonder_bestand_geeft_leeg(tmp_path, monkeypatch):
    monkeypatch.setenv("MBO_NIVEAUS_PAD", str(tmp_path / "bestaat-niet.json"))
    opleiding.laad_mbo_niveaus.cache_clear()
    assert opleiding.laad_mbo_niveaus() == {}
    assert opleiding.mbo_niveau_voor_crebo("27145") is None


def test_gecommitte_mbo_niveaus_asset_is_bruikbaar(monkeypatch):
    """De echte, gecommitte asset moet gevuld en geldig zijn (niet leeg/kapot gebouwd).

    De overige niveau-tests monkeypatchen de lookup; deze test leest `data/mbo_niveaus.json`
    zélf, zodat een lege of foutief gebouwde asset de suite rood maakt in plaats van groen.
    """
    asset = Path(__file__).resolve().parent.parent / "data" / "mbo_niveaus.json"
    monkeypatch.setenv("MBO_NIVEAUS_PAD", str(asset))
    opleiding.laad_mbo_niveaus.cache_clear()
    niveaus = opleiding.laad_mbo_niveaus()
    assert len(niveaus) >= 400, "asset verdacht dun — bouw mislukt?"
    assert all(k.isdigit() for k in niveaus), "crebo-sleutels moeten numeriek zijn"
    assert set(niveaus.values()) <= {1, 2, 3, 4}, "niveaus moeten 1 t/m 4 zijn"
    # Twee echte crebo's resolven end-to-end door de resolver heen.
    assert opleiding.mbo_niveau_voor_crebo("27145") == 4
    assert opleiding.mbo_niveau_voor_crebo("25742") == 1
    opleiding.laad_mbo_niveaus.cache_clear()
