"""Tests voor de scope-allowlist (Gids-afbakening tussenrapportage)."""

from validatie_samenwijzer import scope


def _rij(naam, crebo, cohort, id):
    return {"naam": naam, "crebo": crebo, "cohort": cohort, "id": id}


def test_out_of_scope_instelling_valt_weg():
    rijen = [_rij("talland", "25749", "2026", 1), _rij("curio", "25614", "2025", 2)]
    ids = [r["id"] for r in scope.filter_zichtbare_rijen(rijen)]
    assert ids == [2]


def test_crebo_collisie_per_instelling():
    # 27015 is in-scope voor rijn_ijssel/graafschap, niet voor curio.
    rijen = [_rij("curio", "27015", "2025", 1), _rij("rijn_ijssel", "27015", "2025", 2)]
    ids = [r["id"] for r in scope.filter_zichtbare_rijen(rijen)]
    assert ids == [2]


def test_alleen_nieuwste_cohort():
    rijen = [_rij("curio", "25614", "2024", 1), _rij("curio", "25614", "2025", 2)]
    ids = [r["id"] for r in scope.filter_zichtbare_rijen(rijen)]
    assert ids == [2]


def test_nieuwste_cohort_behoudt_beide_leerwegen():
    rijen = [
        _rij("graafschap", "27016", "2026", 1),
        _rij("graafschap", "27016", "2026", 2),
        _rij("graafschap", "27016", "2025", 3),
    ]
    ids = sorted(r["id"] for r in scope.filter_zichtbare_rijen(rijen))
    assert ids == [1, 2]


def test_actief_false_laat_alles_door():
    rijen = [_rij("talland", "25749", "2026", 1), _rij("curio", "25614", "2024", 2)]
    assert len(scope.filter_zichtbare_rijen(rijen, actief=False)) == 2


def test_ontbrekende_crebo_is_niet_zichtbaar():
    assert scope.filter_zichtbare_rijen([_rij("curio", None, None, 1)]) == []


def test_intake_prompt_noemt_geen_out_of_scope_instelling():
    from validatie_samenwijzer.chat import _INTAKE_SYSTEEM

    for naam in ["Da Vinci", "Talland", "Aeres", "Utrecht", "Landstede", "Nijmegen"]:
        assert naam not in _INTAKE_SYSTEEM


def test_allowlist_dekt_vijf_instellingen():
    assert set(scope.ZICHTBARE_OPLEIDINGEN) == {
        "curio",
        "deltion",
        "graafschap",
        "kwic",
        "rijn_ijssel",
    }
