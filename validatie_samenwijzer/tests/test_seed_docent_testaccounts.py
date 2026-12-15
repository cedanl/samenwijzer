"""Tests voor het provisioning-script van docent-testaccounts (mentor-type).

Het script koppelt handles (geen echte namen) aan de in-scope OER's van hun opleidingen.
De mapping komt in productie uit een extern, niet-getrackt bestand; hier geven we hem direct mee.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import seed_docent_testaccounts as prov  # noqa: E402

from validatie_samenwijzer import db, opleiding  # noqa: E402

# kwic-allowlist (scope.ZICHTBARE_OPLEIDINGEN): {25122, 25779}
KWIC = "kwic"
KWIC_DISPLAY = "KW1C"
# deltion-allowlist: {23285, 25696, 25655, 27145}
DELTION = "deltion"
DELTION_DISPLAY = "Deltion College"
# graafschap en rijn_ijssel hebben beide 27015/27016 in hun allowlist
GRAAFSCHAP = "graafschap"
GRAAFSCHAP_DISPLAY = "Graafschap College"
RIJN_IJSSEL = "rijn_ijssel"
RIJN_IJSSEL_DISPLAY = "Rijn IJssel"


def _aantal_mentoren(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM mentoren").fetchone()[0]


def _aantal_koppelingen(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM mentor_oer").fetchone()[0]


def _gekoppelde_oers(conn, handle: str) -> set[int]:
    mentor = db.get_mentor_by_naam(conn, handle)
    assert mentor is not None
    return set(db.get_oer_ids_by_mentor_id(conn, mentor["id"]))


def test_alleen_in_scope_crebos_worden_gekoppeld(conn, seed):
    in_scope = seed.oer("Verpleegkunde", crebo="25122", instelling=KWIC, display=KWIC_DISPLAY)
    buiten_scope = seed.oer("Kok", crebo="99999", instelling=KWIC, display=KWIC_DISPLAY)

    prov.provision(conn, [{"handle": "docent-a", "instelling": KWIC, "crebos": ["25122", "99999"]}])

    assert _gekoppelde_oers(conn, "docent-a") == {in_scope}
    assert buiten_scope not in _gekoppelde_oers(conn, "docent-a")


def test_account_krijgt_de_instelling_van_de_oers(conn, seed):
    oer_id = seed.oer("Verpleegkunde", crebo="25122", instelling=KWIC, display=KWIC_DISPLAY)

    prov.provision(conn, [{"handle": "docent-a", "instelling": KWIC, "crebos": ["25122"]}])

    mentor = db.get_mentor_by_naam(conn, "docent-a")
    assert mentor["instelling_id"] == db.get_oer_document_by_id(conn, oer_id)["instelling_id"]


def test_tweede_run_voegt_niets_dubbels_toe(conn, seed):
    seed.oer("Verpleegkunde", crebo="25122", leerweg="BOL", instelling=KWIC, display=KWIC_DISPLAY)
    seed.oer("Verpleegkunde", crebo="25122", leerweg="BBL", instelling=KWIC, display=KWIC_DISPLAY)
    mapping = [{"handle": "docent-a", "instelling": KWIC, "crebos": ["25122"]}]

    prov.provision(conn, mapping)
    mentoren, koppelingen = _aantal_mentoren(conn), _aantal_koppelingen(conn)
    assert (mentoren, koppelingen) == (1, 2)

    prov.provision(conn, mapping)

    assert _aantal_mentoren(conn) == mentoren
    assert _aantal_koppelingen(conn) == koppelingen


def test_bestaande_handle_wordt_niet_gedupliceerd(conn, seed):
    oer_id = seed.oer("Verpleegkunde", crebo="25122", instelling=KWIC, display=KWIC_DISPLAY)
    bestaand_id = seed.mentor("docent-a", instelling=KWIC)

    prov.provision(conn, [{"handle": "docent-a", "instelling": KWIC, "crebos": ["25122"]}])

    rijen = conn.execute("SELECT id FROM mentoren WHERE naam = ?", ("docent-a",)).fetchall()
    assert [r["id"] for r in rijen] == [bestaand_id]
    assert _gekoppelde_oers(conn, "docent-a") == {oer_id}


def test_zelfde_opleidingsnaam_onder_meerdere_crebos_koppelt_ze_allemaal(conn, seed):
    # Deltion-situatie: twee crebo's met dezelfde (schoongemaakte) opleidingsnaam. De mapping is
    # leidend; er wordt niet op opleidingsnaam samengevoegd.
    raw_a = "23285_BOL_2025__Pedagogisch_Werk"
    raw_b = "25696_BOL_2025__Pedagogisch_Werk"
    assert opleiding.schoon_opleiding_naam(raw_a, "23285") == opleiding.schoon_opleiding_naam(
        raw_b, "25696"
    )
    eerste = seed.oer(
        raw_a, crebo="23285", cohort="2025", instelling=DELTION, display=DELTION_DISPLAY
    )
    tweede = seed.oer(
        raw_b, crebo="25696", cohort="2025", instelling=DELTION, display=DELTION_DISPLAY
    )

    prov.provision(
        conn, [{"handle": "docent-a", "instelling": DELTION, "crebos": ["23285", "25696"]}]
    )

    assert _gekoppelde_oers(conn, "docent-a") == {eerste, tweede}


def test_alle_leerwegen_van_elke_genoemde_crebo_worden_gekoppeld(conn, seed):
    bol = seed.oer(
        "Verpleegkunde", crebo="25122", leerweg="BOL", instelling=KWIC, display=KWIC_DISPLAY
    )
    bbl = seed.oer(
        "Verpleegkunde", crebo="25122", leerweg="BBL", instelling=KWIC, display=KWIC_DISPLAY
    )
    ander = seed.oer("Helpende Zorg", crebo="25779", instelling=KWIC, display=KWIC_DISPLAY)

    prov.provision(conn, [{"handle": "docent-a", "instelling": KWIC, "crebos": ["25122", "25779"]}])

    assert _gekoppelde_oers(conn, "docent-a") == {bol, bbl, ander}


def test_alle_cohorten_van_crebo_gekoppeld(conn, seed):
    # Correctie 2026-12-15: álle cohorten tellen mee (niet alleen het nieuwste); een docent ziet
    # dus elk geleverd cohort van zijn crebo. Sluit aan op scope.filter_zichtbare_rijen.
    oud = seed.oer(
        "Mbo Verpleegkundige",
        crebo="25655",
        cohort="2024",
        instelling=DELTION,
        display=DELTION_DISPLAY,
    )
    nieuw = seed.oer(
        "Mbo Verpleegkundige",
        crebo="25655",
        cohort="2025",
        instelling=DELTION,
        display=DELTION_DISPLAY,
    )

    prov.provision(conn, [{"handle": "docent-a", "instelling": DELTION, "crebos": ["25655"]}])

    assert _gekoppelde_oers(conn, "docent-a") == {oud, nieuw}


def test_zonder_in_scope_oers_geen_account(conn, seed, caplog):
    seed.oer("Kok", crebo="99999", instelling=KWIC, display=KWIC_DISPLAY)

    with caplog.at_level("WARNING"):
        prov.provision(conn, [{"handle": "docent-a", "instelling": KWIC, "crebos": ["99999"]}])

    assert db.get_mentor_by_naam(conn, "docent-a") is None
    assert _aantal_mentoren(conn) == 0
    assert "docent-a" in caplog.text


def test_zelfde_crebo_bij_andere_instelling_wordt_genegeerd(conn, seed):
    # crebo 27015 is in-scope voor zowel graafschap als rijn_ijssel: alleen het instelling-filter
    # onderscheidt de twee OER's (de scope-allowlist laat beide door).
    graafschap = seed.oer(
        "ICT support technician Graafschap",
        crebo="27015",
        cohort="2026",
        instelling=GRAAFSCHAP,
        display=GRAAFSCHAP_DISPLAY,
    )
    rijn_ijssel = seed.oer(
        "ICT support technician Rijn IJssel",
        crebo="27015",
        cohort="2026",
        instelling=RIJN_IJSSEL,
        display=RIJN_IJSSEL_DISPLAY,
    )

    prov.provision(conn, [{"handle": "docent-a", "instelling": GRAAFSCHAP, "crebos": ["27015"]}])

    gekoppeld = _gekoppelde_oers(conn, "docent-a")
    assert gekoppeld == {graafschap}
    assert rijn_ijssel not in gekoppeld


def test_laad_mapping_leest_extern_bestand(tmp_path):
    pad = tmp_path / "mapping.json"
    mapping = [{"handle": "docent-a", "instelling": KWIC, "crebos": ["25122"]}]
    pad.write_text(json.dumps(mapping), encoding="utf-8")

    assert prov.laad_mapping(pad) == mapping


@pytest.mark.parametrize(
    "inhoud",
    [
        {"handle": "docent-a"},  # geen lijst
        [{"handle": "docent-a", "instelling": KWIC}],  # crebos ontbreekt
        [{"handle": "", "instelling": KWIC, "crebos": ["25122"]}],  # lege handle
        [{"handle": "docent-a", "instelling": KWIC, "crebos": "25122"}],  # crebos geen lijst
    ],
)
def test_laad_mapping_weigert_ongeldige_invoer(tmp_path, inhoud):
    pad = tmp_path / "mapping.json"
    pad.write_text(json.dumps(inhoud), encoding="utf-8")

    with pytest.raises(ValueError):
        prov.laad_mapping(pad)
