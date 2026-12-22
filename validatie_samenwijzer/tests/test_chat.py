import json
import sys
import types
from contextlib import contextmanager
from types import SimpleNamespace

import anthropic

from validatie_samenwijzer.bron_catalogus import (
    BronCatalogus,
    OerInvoer,
    laad_kwalificatiedossier_tekst,
    laad_oer_tekst,
    laad_skills_tekst,
    pad_skills,
)
from validatie_samenwijzer.chat import (
    _INTAKE_SYSTEEM,
    _SCHOOLDOC_DISCLAIMER,
    _WEB_DISCLAIMER,
    LAGE_RELEVANTIE_BERICHT,
    Bron,
    Status,
    bouw_prompt,
    dedup_disclaimer,
    genereer_antwoord,
    genereer_vervolgvragen,
    identificeer_oer_kandidaten,
    splits_bronnen,
    status_uit_tekstbegin,
    strip_bronnenregel,
    web_zoek_domeinen,
)
from validatie_samenwijzer.documenten import GekozenDocument
from validatie_samenwijzer.gesprek import Gesprek


def _invoer(item: dict, web_zoeken: bool) -> OerInvoer:
    """Vertaal een OER-item-dict naar `OerInvoer`; `web_zoeken` kiest een instelling met
    schoolsite-domein, zodat `bouw_prompt` de webzoek-instructie opneemt."""
    documenten = tuple(
        GekozenDocument(n, kop, tekst, "[INFORMATIEF]" not in kop, "instelling")
        for n, (kop, tekst) in enumerate(item.get("instelling_bronnen", ()), 1)
    )
    return OerInvoer(
        opleiding=item["opleiding"],
        instelling=item["display_naam"],
        instelling_sleutel="davinci" if web_zoeken else "",
        leerweg=item.get("leerweg", ""),
        cohort=item.get("cohort", ""),
        crebo=item.get("crebo"),
        oer_tekst=item["tekst"],
        kd_tekst=item.get("dossier_tekst", ""),
        skills_tekst=item.get("skills_tekst", ""),
        documenten=documenten,
    )


def _meervoudig(items: list[dict], web_zoeken: bool = False, vacatures: bool = False) -> str:
    """Systeemprompt voor één of meer OER-items via BronCatalogus + bouw_prompt."""
    catalogus = BronCatalogus.bouw([_invoer(item, web_zoeken) for item in items])
    return bouw_prompt(catalogus, vacatures=vacatures).systeem


def _enkel(
    oer_tekst: str,
    opleiding: str,
    instelling: str,
    *,
    dossier_tekst: str = "",
    crebo: str | None = None,
    skills_tekst: str = "",
    instelling_bronnen=(),
    web_zoeken: bool = False,
    leerweg: str = "",
    vacatures: bool = False,
) -> str:
    """Systeemprompt voor één OER (de vroegere `bouw_systeem`-aanroep)."""
    item = {
        "tekst": oer_tekst,
        "opleiding": opleiding,
        "display_naam": instelling,
        "leerweg": leerweg,
        "crebo": crebo,
        "dossier_tekst": dossier_tekst,
        "skills_tekst": skills_tekst,
        "instelling_bronnen": instelling_bronnen,
    }
    return _meervoudig([item], web_zoeken=web_zoeken, vacatures=vacatures)


def _fake_pdfplumber(tekst: str):
    """Minimale pdfplumber-vervanger die één pagina met vaste tekst teruggeeft."""

    class _Page:
        def extract_text(self):
            return tekst

    class _PDF:
        pages = [_Page()]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    return types.SimpleNamespace(open=lambda _p: _PDF())


def test_laad_oer_tekst_valt_terug_op_pdf_bij_leeg_md(tmp_path, monkeypatch):
    """Een leeg/whitespace-only .md-broertje mag de pdfplumber-fallback niet blokkeren
    (gescande PDF met mislukte markitdown-conversie)."""
    pdf = tmp_path / "25690_BOL_2025__MJP.pdf"
    pdf.write_bytes(b"%PDF-1.4 dummy")
    (tmp_path / "25690_BOL_2025__MJP.md").write_text("   \n", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "pdfplumber", _fake_pdfplumber("Tekst uit de PDF"))

    assert laad_oer_tekst(pdf) == "Tekst uit de PDF"


def test_laad_oer_tekst_geeft_voorrang_aan_gevuld_md(tmp_path, monkeypatch):
    """Een gevuld .md-broertje wint van de PDF-fallback."""
    pdf = tmp_path / "25690_BOL_2025__MJP.pdf"
    pdf.write_bytes(b"%PDF-1.4 dummy")
    (tmp_path / "25690_BOL_2025__MJP.md").write_text("Echte MD-inhoud", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "pdfplumber", _fake_pdfplumber("Mag niet gebruikt worden"))

    assert laad_oer_tekst(pdf) == "Echte MD-inhoud"


def test_bouw_berichten_nieuwe_vraag():
    berichten = Gesprek().berichten_voor_model("Hoeveel uren BPV?")
    assert berichten[0]["role"] == "user"
    assert berichten[0]["content"] == "Hoeveel uren BPV?"


def test_bouw_berichten_behoudt_history():
    history = [
        {"role": "user", "content": "Vraag 1"},
        {"role": "assistant", "content": "Antwoord 1"},
    ]
    berichten = Gesprek.van_lijst(history).berichten_voor_model("Vraag 2")
    rollen = [b["role"] for b in berichten]
    assert rollen == ["user", "assistant", "user"]
    assert berichten[-1]["content"] == "Vraag 2"


def test_bouw_berichten_filtert_lege_assistant_turn():
    # Een mislukte AI-call kan een lege assistant-turn achterlaten; die mag de
    # API niet bereiken (zou een 400 geven en de hele sessie blokkeren).
    history = [
        {"role": "user", "content": "Vraag 1"},
        {"role": "assistant", "content": ""},
    ]
    berichten = Gesprek.van_lijst(history).berichten_voor_model("Vraag 2")
    assert all(str(b["content"]).strip() for b in berichten)
    assert berichten == [{"role": "user", "content": "Vraag 2"}]


def test_bouw_berichten_vervangt_onbeantwoorde_user_turn():
    history = [
        {"role": "user", "content": "Vraag 1"},
        {"role": "assistant", "content": "Antwoord 1"},
        {"role": "user", "content": "Vraag 2"},  # onbeantwoord (stream faalde)
    ]
    berichten = Gesprek.van_lijst(history).berichten_voor_model("Vraag 3")
    rollen = [b["role"] for b in berichten]
    assert rollen == ["user", "assistant", "user"]
    assert berichten[-1]["content"] == "Vraag 3"


def test_bouw_berichten_cascade_blijft_geldig():
    # Twee mislukte beurten op rij: resultaat moet alternerend zijn en met user
    # beginnen, zonder lege content.
    history = [
        {"role": "user", "content": "Vraag 1"},
        {"role": "assistant", "content": ""},
        {"role": "user", "content": "Vraag 2"},
        {"role": "assistant", "content": ""},
    ]
    berichten = Gesprek.van_lijst(history).berichten_voor_model("Vraag 3")
    rollen = [b["role"] for b in berichten]
    assert berichten[0]["role"] == "user"
    assert all(rollen[i] != rollen[i + 1] for i in range(len(rollen) - 1))
    assert all(str(b["content"]).strip() for b in berichten)
    assert berichten[-1]["content"] == "Vraag 3"


def test_messages_met_cache_zet_breakpoint_op_laatste():
    from validatie_samenwijzer.chat import _messages_met_cache

    berichten = [
        {"role": "user", "content": "Vraag 1"},
        {"role": "assistant", "content": "Antwoord 1"},
        {"role": "user", "content": "Vraag 2"},
    ]
    resultaat = _messages_met_cache(berichten)
    # Alleen de laatste beurt krijgt een cache-breakpoint, in blok-vorm.
    assert resultaat[-1]["content"][0]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    # Eerdere beurten blijven ongemoeid (platte string-content).
    assert resultaat[0]["content"] == "Vraag 1"


def test_bouw_systeem_bevat_oer_tekst():
    systeem = _enkel("Dit is de OER-tekst.", "Verzorgende IG", "Rijn IJssel")
    assert "Verzorgende IG" in systeem
    assert "Rijn IJssel" in systeem
    assert "Dit is de OER-tekst." in systeem


def test_bouw_prompt_zonder_enige_bron_is_leeg():
    """Geen leesbare OER, geen KD en geen document → lege prompt (LAGE_RELEVANTIE-pad)."""
    assert _enkel("", "Kok", "Da Vinci") == ""
    assert bouw_prompt(BronCatalogus()).web_domeinen == []


def test_bouw_systeem_schoont_ruwe_opleidingsnaam():
    """Een ruwe bestandsnaam-stem moet als leesbare naam in de prompt komen."""
    systeem = _enkel(
        "OER-tekst",
        "25642_BBL_2025__25642BBL2025Examenplan-hairstylist-dame-cohort-2025",
        "Da Vinci",
        crebo="25642",
    )
    assert "Hairstylist Dame" in systeem
    assert "25642BBL2025Examenplan" not in systeem


def test_bouw_systeem_onleesbare_oer_gebruikt_kd_modus():
    systeem = _enkel("", "Kok", "Da Vinci", dossier_tekst="KD-INHOUD-HIER", crebo="25180")
    assert "KD-INHOUD-HIER" in systeem  # KD-blok aanwezig
    assert "niet machine-leesbaar" in systeem  # onleesbaar-modus framing
    assert "Dit is het leidende, schoolspecifieke document" not in systeem  # normale framing weg


def test_bouw_systeem_leesbare_oer_blijft_normale_modus():
    systeem = _enkel("ECHTE OER-TEKST", "Kok", "Da Vinci", dossier_tekst="KD", crebo="25180")
    assert "ECHTE OER-TEKST" in systeem
    assert "Dit is het leidende, schoolspecifieke document" in systeem  # normale framing
    assert "niet machine-leesbaar" not in systeem


def test_bouw_systeem_bevat_doelgroep_instructie_naast_citatieplicht():
    """De MBO niveau 1-4-uitleg staat in de prompt, NAAST de woordelijke citatieplicht."""
    systeem = _enkel("OER-tekst", "Kok", "Da Vinci")
    assert "DOELGROEP & TOON" in systeem
    assert "niveau 1 t/m 4" in systeem
    # De uitleg-in-gewone-taal-plicht blijft, maar zonder vaste inleidende formule.
    assert "in gewone taal uit wat er staat" in systeem
    assert 'nooit "In gewone taal:"' in systeem
    # De citatieplicht blijft onverkort gelden (uitleg vervangt het citaat niet).
    assert "WOORDELIJK citeren" in systeem
    assert "verander een citaat NOOIT" in systeem


def test_bouw_systeem_bevat_tabelcitaat_instructie():
    """Een platgeslagen tabel wordt als échte tabel geciteerd: enige toegestane vormaanpassing,
    alleen de relevante rij, letterlijke celwaarden, geen aanhalingstekens, terugval bij twijfel."""
    # Witruimte normaliseren: de prompt breekt zinnen over regels af (regelafbreking + inspringing).
    systeem = " ".join(_enkel("OER-tekst", "Kok", "Da Vinci").split())
    assert "Dit is de ENIGE toegestane vormaanpassing van een citaat" in systeem
    assert "Citeer ALLEEN de rij(en) die de vraag raakt" in systeem
    assert "celwaarden LETTERLIJK over" in systeem
    assert "Zet GEEN dubbele aanhalingstekens om een tabelcitaat" in systeem
    # Terugvalregel: bij onduidelijke kolomtoewijzing als gewone tekst citeren.
    assert "citeer dan als gewone tekst tussen aanhalingstekens in plaats van als tabel" in systeem


def test_bouw_systeem_bevat_lengte_instructie_zonder_citatie_te_verzwakken():
    """Perf: kortere antwoorden mogen de citatieplicht niet verzwakken."""
    systeem = _enkel("OER-tekst", "Kok", "Da Vinci")
    assert "LENGTE." in systeem
    assert "120" in systeem and "200" in systeem
    # De citaat- en uitleg-in-gewone-taal-plicht blijft verplicht, ook in de lengte-instructie.
    assert "verplicht" in systeem.lower()


def test_bouw_gecombineerd_meervoudig_bevat_doelgroep_instructie():
    oers = [
        _oer_item(tekst="Tekst A", opleiding="Kok", display_naam="Da Vinci"),
        _oer_item(tekst="Tekst B", opleiding="Verzorgende IG", display_naam="Rijn IJssel"),
    ]
    systeem = _meervoudig(oers)
    assert "DOELGROEP & TOON" in systeem
    assert "niveau 1 t/m 4" in systeem


def test_lage_relevantie_bericht_is_string():
    assert isinstance(LAGE_RELEVANTIE_BERICHT, str)
    assert len(LAGE_RELEVANTIE_BERICHT) > 10


# ── Webzoek-fallback (graceful degradation) ───────────────────────────────────


def test_web_zoek_domeinen_mapt_dedupt_en_sorteert():
    assert web_zoek_domeinen(["utrecht", "davinci", "davinci"]) == ["davinci.nl", "mboutrecht.nl"]


def test_web_zoek_domeinen_negeert_onbekende_instelling():
    assert web_zoek_domeinen(["onbekend", ""]) == []


def test_elke_instelling_heeft_web_domein():
    """Guard: elke onboardde instelling moet een web-search-domein hebben.

    Anders krijgen studenten van die instelling stil geen webzoek-fallback naar de
    eigen schoolsite (graceful degradation) als het antwoord niet in de documenten staat.
    """
    from validatie_samenwijzer.chat import _INSTELLING_DOMEINEN
    from validatie_samenwijzer.ingest import _INSTELLINGEN

    ontbreekt = set(_INSTELLINGEN) - set(_INSTELLING_DOMEINEN)
    assert not ontbreekt, f"Instellingen zonder web-search-domein: {sorted(ontbreekt)}"


def test_bouw_systeem_web_zoeken_voegt_instructie_en_disclaimer_toe():
    met = _enkel("OER", "Kok", "Da Vinci", web_zoeken=True)
    assert "WEBZOEKEN" in met
    assert "officiële website van de instelling" in met
    assert "dit staat niet in de officiële studiegids" in met


def test_bouw_systeem_zonder_web_zoeken_heeft_geen_webblok():
    zonder = _enkel("OER", "Kok", "Da Vinci")
    assert "WEBZOEKEN" not in zonder


def test_bouw_systeem_vacatures_voegt_blok_toe():
    met = _enkel("OER-tekst", "Kok", "Da Vinci", leerweg="BOL", vacatures=True)
    zonder = _enkel("OER-tekst", "Kok", "Da Vinci", leerweg="BOL")
    assert "VACATURES & STAGES" in met
    assert "VACATURES & STAGES" not in zonder


def test_bouw_systeem_vacatures_blok_bevat_niveau_en_locatie():
    met = _enkel("OER-tekst", "Kok", "Da Vinci", leerweg="BOL", vacatures=True)
    assert "MBO-NIVEAU" in met  # zoekt op opleidingsniveau (uit de OER/KD-tekst)
    assert "±10 km" in met and "LOCATIE" in met  # vraagt om plaats + straal


def test_bouw_systeem_vacatures_blok_eist_klikbare_links():
    met = _enkel("OER-tekst", "Kok", "Da Vinci", leerweg="BOL", vacatures=True)
    assert "klikbare Markdown-link" in met  # elk resultaat klikbaar
    assert "verzin NOOIT een URL" in met  # geen gefabriceerde links


_DISC = "⚠️ Let op: externe bron."


def test_dedup_disclaimer_laat_enkel_voorkomen_ongemoeid():
    chunks = ["Hallo ", _DISC, " en de rest"]
    assert "".join(dedup_disclaimer(chunks, _DISC)) == f"Hallo {_DISC} en de rest"


def test_dedup_disclaimer_verwijdert_herhaling():
    chunks = [_DISC, " tussentekst ", _DISC, " slot"]
    # Eerste blijft, tweede weg.
    assert "".join(dedup_disclaimer(chunks, _DISC)) == f"{_DISC} tussentekst  slot"


def test_dedup_disclaimer_herhaling_gesplitst_over_chunks():
    # De tweede disclaimer arriveert in stukjes verdeeld over meerdere chunks.
    mid = len(_DISC) // 2
    chunks = [_DISC, " x ", _DISC[:mid], _DISC[mid:], " y"]
    assert "".join(dedup_disclaimer(chunks, _DISC)) == f"{_DISC} x  y"


def test_dedup_disclaimer_zonder_voorkomen_is_passthrough():
    chunks = ["geen ", "disclaimer ", "hier"]
    assert "".join(dedup_disclaimer(chunks, _DISC)) == "geen disclaimer hier"


def test_dedup_disclaimer_houdt_gewone_tekst_niet_vast():
    # Streaming-latency: tekst die géén begin van de disclaimer kan zijn moet direct
    # doorstromen, niet pas nadat n-1 tekens zijn opgespaard.
    gen = dedup_disclaimer(iter(["Hallo ", "wereld", " nooit-gelezen"]), _DISC)
    assert next(gen) == "Hallo "
    assert next(gen) == "wereld"


def test_dedup_disclaimer_houdt_alleen_mogelijke_prefix_vast():
    # "⚠️ Let" kan het begin van de disclaimer zijn → vasthouden tot duidelijk is wat volgt.
    gen = dedup_disclaimer(iter(["Zie ⚠️ Let", " maar toch niet"]), _DISC)
    assert next(gen) == "Zie "
    assert next(gen) == "⚠️ Let maar toch niet"


def test_bouw_systeem_leerweg_in_prompt():
    systeem = _enkel("OER-tekst", "Kok", "Da Vinci", leerweg="BOL")
    assert "Leerweg van deze opleiding: BOL" in systeem


def test_bouw_systeem_zonder_leerweg_geen_leerweg_regel():
    systeem = _enkel("OER-tekst", "Kok", "Da Vinci")
    assert "Leerweg van deze opleiding" not in systeem


def _vac_items():
    return [
        {
            "tekst": "OER A",
            "opleiding": "Kok",
            "display_naam": "Da Vinci",
            "leerweg": "BOL",
            "cohort": "2025",
            "crebo": "25180",
        },
        {
            "tekst": "OER B",
            "opleiding": "Kapper",
            "display_naam": "Rijn IJssel",
            "leerweg": "BBL",
            "cohort": "2025",
            "crebo": "25201",
        },
    ]


def test_bouw_gecombineerd_systeem_vacatures_multi():
    items = _vac_items()
    assert "VACATURES & STAGES" in _meervoudig(items, vacatures=True)
    assert "VACATURES & STAGES" not in _meervoudig(items)


def test_bouw_gecombineerd_systeem_vacatures_single_delegeert_met_leerweg():
    items = [
        {
            "tekst": "OER A",
            "opleiding": "Kok",
            "display_naam": "Da Vinci",
            "leerweg": "BBL",
            "cohort": "2025",
            "crebo": "25180",
        }
    ]
    systeem = _meervoudig(items, vacatures=True)
    assert "VACATURES & STAGES" in systeem
    assert "Leerweg van deze opleiding: BBL" in systeem


def test_bouw_gecombineerd_systeem_meervoudig_web_zoeken():
    items = [
        {
            "tekst": "A",
            "opleiding": "Kok",
            "display_naam": "Da Vinci",
            "leerweg": "BOL",
            "cohort": "2025",
        },
        {
            "tekst": "B",
            "opleiding": "Kapper",
            "display_naam": "Rijn IJssel",
            "leerweg": "BBL",
            "cohort": "2025",
        },
    ]
    assert "WEBZOEKEN" in _meervoudig(items, web_zoeken=True)
    assert "WEBZOEKEN" not in _meervoudig(items)


# ── meerdere OER's ────────────────────────────────────────────────────────────


def _oer_item(**overrides):
    base = {
        "tekst": "OER-inhoud",
        "opleiding": "Verzorgende IG",
        "display_naam": "Rijn IJssel",
        "leerweg": "BOL",
        "cohort": "2025",
    }
    return {**base, **overrides}


def test_bouw_prompt_een_oer_kiest_single_modus():
    item = _oer_item(tekst="Tekst A", opleiding="Kok", display_naam="Da Vinci")
    systeem = _meervoudig([item])
    assert systeem.startswith("Je bent een onderwijs-assistent voor de opleiding Kok bij Da Vinci.")
    assert "Leerweg van deze opleiding: BOL" in systeem
    assert "Hieronder staan" not in systeem


def test_bouw_gecombineerd_systeem_meervoudig_bevat_alle_oers():
    items = [
        _oer_item(tekst="Tekst A", opleiding="Kok", display_naam="Da Vinci"),
        _oer_item(tekst="Tekst B", opleiding="Verzorgende IG", display_naam="Rijn IJssel"),
    ]
    systeem = _meervoudig(items)
    assert "OER 1" in systeem and "OER 2" in systeem
    assert "Tekst A" in systeem and "Tekst B" in systeem
    assert "Da Vinci" in systeem and "Rijn IJssel" in systeem
    assert "Kok" in systeem and "Verzorgende IG" in systeem


def test_bouw_gecombineerd_meervoudig_neemt_oer_loos_item_op_via_kd():
    items = [
        _oer_item(tekst="ECHTE OER 1", opleiding="Kok", display_naam="Da Vinci"),
        _oer_item(
            tekst="",  # onleesbare OER
            opleiding="Gastheer",
            display_naam="Da Vinci",
            leerweg="BBL",
            crebo="25168",
            dossier_tekst="KD-GASTHEER-INHOUD",
        ),
    ]
    systeem = _meervoudig(items)
    assert "ECHTE OER 1" in systeem
    assert "KD-GASTHEER-INHOUD" in systeem  # OER-loos item tóch opgenomen via KD
    assert "niet machine-leesbaar" in systeem  # notitie bij het OER-loze blok


# ── identificeer_oer_kandidaten ───────────────────────────────────────────────


def _oer_row(**overrides):
    base = {
        "id": 1,
        "opleiding": "Verzorgende IG",
        "display_naam": "Rijn IJssel",
        "leerweg": "BOL",
        "cohort": "2025",
        "crebo": "25655",
        "bestandspad": "oeren/x.pdf",
    }
    return {**base, **overrides}


def test_identificeer_crebo_geeft_hoogste_score():
    oers = [
        _oer_row(id=1, crebo="25655"),
        _oer_row(id=2, crebo="25170"),
    ]
    resultaat = identificeer_oer_kandidaten(oers, "Ik zoek info over crebo 25655")
    assert resultaat[0]["id"] == 1
    assert resultaat[0]["_score"] >= 3


def test_identificeer_leerweg_en_cohort_tellen_mee():
    oers = [_oer_row(leerweg="BOL", cohort="2025")]
    resultaat = identificeer_oer_kandidaten(oers, "BOL 2025 informatie graag")
    # leerweg (+2) + cohort (+2) = 4
    assert resultaat[0]["_score"] >= 4


def test_identificeer_leerweg_case_insensitive():
    oers = [_oer_row(leerweg="BBL")]
    resultaat = identificeer_oer_kandidaten(oers, "ik volg de bbl-route")
    assert resultaat[0]["_score"] >= 2


def test_identificeer_expliciete_instelling_wint_bij_gelijk_crebo():
    """Een genoemde instelling overstemt de OER van een ándere instelling met
    hetzelfde crebo maar een 'schonere' (los geschreven) opleidingsnaam (kwic-bug)."""
    oers = [
        # kwic: opleidingsnaam aaneengeplakt in de bestandsnaam → matcht geen losse woorden
        _oer_row(
            id=1,
            naam="kwic",
            display_naam="Koning Willem I College",
            crebo="25122",
            opleiding="25122_BBL_2025__Examenplan_25122Werkvoorbereiderfabricage",
        ),
        # talland: nette losse opleidingsnaam → scoort op opleidingswoorden
        _oer_row(
            id=2,
            naam="talland",
            display_naam="Talland",
            crebo="25122",
            opleiding="2021 - 25122 VG OER Werkvoorbereider fabricage",
        ),
    ]
    for vraag in (
        "Werkvoorbereider fabricage bij kwic",
        "Werkvoorbereider fabricage Koning Willem",
    ):
        resultaat = identificeer_oer_kandidaten(oers, vraag, min_score=1)
        assert resultaat[0]["id"] == 1, vraag


def test_identificeer_instelling_alias_kw1c():
    """De merknaam-afkorting 'KW1C' (niet af te leiden uit sleutel 'kwic') matcht via alias."""
    oers = [
        _oer_row(
            id=1,
            naam="kwic",
            display_naam="Koning Willem I College",
            crebo="25122",
            opleiding="25122_BBL_2025__Examenplan_25122Werkvoorbereiderfabricage",
        ),
        _oer_row(
            id=2,
            naam="talland",
            display_naam="Talland",
            crebo="25122",
            opleiding="2021 - 25122 VG OER Werkvoorbereider fabricage",
        ),
    ]
    resultaat = identificeer_oer_kandidaten(oers, "KW1C werkvoorbereider fabricage", min_score=1)
    assert resultaat[0]["id"] == 1


def test_identificeer_opleiding_filtert_instelling_only_matches_weg():
    """Vraag noemt instelling + opleiding → alleen de opleiding-OER's van die instelling.

    Regressie: 'software developer bij Graafschap' leverde voorheen álle Graafschap-OER's
    op (instellingsmatch +3 op elke OER). Nu vallen de OER's zónder identiteitssignaal
    (geen crebo/opleidingswoord-match) binnen die instelling weg.
    """
    oers = [
        _oer_row(
            id=1,
            naam="graafschap",
            display_naam="Graafschap College",
            crebo="25998",
            opleiding="25998 Software developer BOL 2025",
        ),
        _oer_row(
            id=2,
            naam="graafschap",
            display_naam="Graafschap College",
            crebo="25999",
            opleiding="25999 Medewerker ICT BOL 2025",
        ),
        _oer_row(
            id=3,
            naam="graafschap",
            display_naam="Graafschap College",
            crebo="27016",
            opleiding="27016 ICT system engineer BBL 2025",
        ),
    ]
    resultaat = identificeer_oer_kandidaten(oers, "software developer bij Graafschap", min_score=1)
    assert [r["id"] for r in resultaat] == [1]


def test_identificeer_genoemde_instelling_filtert_andere_scholen_weg():
    """Vraag noemt een instelling → OER's van ándere scholen vallen weg.

    Regressie: 'software developer bij Graafschap' leverde ook de software-developer-OER's
    van Curio/Deltion/ROC Utrecht op (opleidingswoord-match +2). Een publieke 'welke
    studiegids is van jou'-vraag hoort alleen de genoemde school te tonen.
    """
    oers = [
        _oer_row(
            id=1,
            naam="graafschap",
            display_naam="Graafschap College",
            crebo="25998",
            opleiding="25998 Software developer BOL 2025",
        ),
        _oer_row(
            id=2,
            naam="curio",
            display_naam="Curio",
            crebo="25998",
            opleiding="25998 Software developer BOL 2025",
        ),
        _oer_row(
            id=3,
            naam="utrecht",
            display_naam="ROC Utrecht",
            crebo="25998",
            opleiding="Software developer",
        ),
    ]
    resultaat = identificeer_oer_kandidaten(oers, "software developer bij Graafschap", min_score=1)
    assert [r["id"] for r in resultaat] == [1]


def test_identificeer_zonder_instelling_blijven_alle_scholen():
    """Geen instelling genoemd → opleiding-match over alle scholen blijft staan."""
    oers = [
        _oer_row(
            id=1,
            naam="graafschap",
            display_naam="Graafschap College",
            crebo="25998",
            opleiding="25998 Software developer BOL 2025",
        ),
        _oer_row(
            id=2,
            naam="curio",
            display_naam="Curio",
            crebo="25998",
            opleiding="25998 Software developer BOL 2025",
        ),
    ]
    resultaat = identificeer_oer_kandidaten(oers, "software developer", min_score=1)
    assert {r["id"] for r in resultaat} == {1, 2}


def test_identificeer_kale_instelling_houdt_hele_groep():
    """Kale instellingsvraag (geen opleiding) → toon alle OER's van die instelling."""
    oers = [
        _oer_row(
            id=1,
            naam="graafschap",
            display_naam="Graafschap College",
            crebo="25998",
            opleiding="25998 Software developer BOL 2025",
        ),
        _oer_row(
            id=2,
            naam="graafschap",
            display_naam="Graafschap College",
            crebo="25999",
            opleiding="25999 Medewerker ICT BOL 2025",
        ),
    ]
    resultaat = identificeer_oer_kandidaten(oers, "iets over Graafschap", min_score=1)
    assert {r["id"] for r in resultaat} == {1, 2}


def test_identificeer_instellingsslug_in_opleiding_telt_niet_als_identiteit():
    """De instellingsnaam in de bestandsnaam mag geen opleiding-identiteit geven.

    Regressie (Talland-naamgeving): de opleiding-strings embedden de instellingsslug
    ('..._talland-Business-Services'), waardoor het query-woord 'Talland' als
    opleidingswoord matchte op élke OER → identiteit +1 op alle 206, zodat de
    opleidingsfilter niets meer wegfilterde. De instellingsnaam is het instelling-signaal,
    niet het opleiding-signaal; 'assistent bij Talland' hoort alleen de assistent-OER over
    te houden, niet ook Business-Services.
    """
    oers = [
        _oer_row(
            id=1,
            naam="talland",
            display_naam="Talland College",
            crebo="25742",
            opleiding="25742_BOL_2025__talland-Assistent-horeca-voeding",
        ),
        _oer_row(
            id=2,
            naam="talland",
            display_naam="Talland College",
            crebo="23296",
            opleiding="23296_BOL_2025__talland-Business-Services",
        ),
    ]
    resultaat = identificeer_oer_kandidaten(oers, "assistent bij Talland College", min_score=1)
    assert [r["id"] for r in resultaat] == [1]


def test_identificeer_houdt_alleen_sterkste_opleiding_tier_per_instelling():
    """Binnen een school overstemt de sterkste opleiding-match de zwakkere.

    'assistent horeca bij Talland' matcht 'Assistent-horeca' (twee woorden, identiteit 2)
    sterker dan een OER met losse 'assistent' of losse 'horeca' (identiteit 1). Alleen de
    top-tier blijft staan; gelijke top-tiers blijven samen in beeld (gelijkspel-dropdown).
    """
    oers = [
        _oer_row(
            id=1,
            naam="talland",
            display_naam="Talland College",
            crebo="25742",
            opleiding="25742_BOL_2025__talland-Assistent-horeca-voeding",
        ),
        _oer_row(
            id=2,
            naam="talland",
            display_naam="Talland College",
            crebo="25184",
            opleiding="25184_BOL_2025__talland-Managerondernemer-horeca",
        ),
        _oer_row(
            id=3,
            naam="talland",
            display_naam="Talland College",
            crebo="25741",
            opleiding="25741_BOL_2025__talland-Assistent-dienstverlening-Entree",
        ),
    ]
    resultaat = identificeer_oer_kandidaten(
        oers, "assistent horeca bij Talland College", min_score=1
    )
    assert [r["id"] for r in resultaat] == [1]


def test_identificeer_gelijke_top_tier_blijven_samen():
    """Twee opleidingen met dezelfde (hoogste) identiteit blijven beide staan."""
    oers = [
        _oer_row(
            id=1,
            naam="talland",
            display_naam="Talland College",
            crebo="25742",
            opleiding="25742_BOL_2025__talland-Assistent-horeca-voeding",
        ),
        _oer_row(
            id=2,
            naam="talland",
            display_naam="Talland College",
            crebo="25742",
            opleiding="25742_BBL_2025__talland-Assistent-horeca-voeding",
        ),
    ]
    resultaat = identificeer_oer_kandidaten(
        oers, "assistent horeca bij Talland College", min_score=1
    )
    assert {r["id"] for r in resultaat} == {1, 2}


# ── kwalificatiedossier ───────────────────────────────────────────────────────


def test_bouw_systeem_met_dossier_bevat_beide_bronnen():
    systeem = _enkel(
        "OER-tekst hier.",
        "Kok",
        "Da Vinci",
        dossier_tekst="Kerntaak 1: bereid maaltijden.",
        crebo="25180",
    )
    assert "OER-tekst hier." in systeem
    assert "Kerntaak 1: bereid maaltijden." in systeem
    assert "KWALIFICATIEDOSSIER" in systeem
    assert "25180" in systeem


def test_bouw_systeem_zonder_dossier_heeft_geen_kd_blok():
    systeem = _enkel("OER-tekst", "Kok", "Da Vinci")
    assert "KWALIFICATIEDOSSIER" not in systeem


def test_bouw_systeem_met_instelling_bron_bevat_blok():
    systeem = _enkel(
        "OER-tekst",
        "ICT",
        "Rijn IJssel",
        instelling_bronnen=[("Examenreglement", "Artikel 6.3: één herkansing.")],
    )
    assert "=== EXAMENREGLEMENT 1 (Rijn IJssel) ===" in systeem
    assert "Artikel 6.3: één herkansing." in systeem


def test_bouw_systeem_instelling_citatie_onderscheidt_van_oer():
    """De citatie-instructie moet de regeling als aparte bron behandelen, niet als de OER."""
    systeem = _enkel("OER-tekst", "ICT", "Rijn IJssel")
    assert "Volgens het Examenreglement" in systeem
    assert 'citeer een regeling NOOIT als "de OER"' in systeem


def test_citatieplicht_eist_markdown_blockquote():
    """Het woordelijk citaat moet als markdown-blockquote (eigen regel met '> ')
    worden opgemaakt, zodat de .chat-antwoord blockquote-CSS het als pull-quote
    rendert. Geldt voor zowel de single- als de multi-OER-systeemprompt."""
    single = _enkel("OER-tekst", "ICT", "Rijn IJssel")
    multi = _meervoudig(
        [_oer_item(tekst="A", display_naam="X"), _oer_item(tekst="B", display_naam="Y")]
    )
    for systeem in (single, multi):
        assert "markdown-blockquote" in systeem
        assert '> "' in systeem


def test_citaatlengte_vraagt_meerdere_zinnen():
    """Het woordelijk citaat moet een volledige passage van meerdere zinnen zijn,
    geen losgetrokken halve zin."""
    single = _enkel("OER-tekst", "ICT", "Rijn IJssel")
    multi = _meervoudig(
        [_oer_item(tekst="A", display_naam="X"), _oer_item(tekst="B", display_naam="Y")]
    )
    for systeem in (single, multi):
        assert "aaneengesloten zinnen" in systeem


def test_oer_citaat_krijgt_bron_tag_niet_oer_citaat_niet():
    """Alleen een citaat uit de OER zelf wordt met [[OER]] gemarkeerd zodat de UI er de
    OER-opmaak op legt; citaten uit KD/regeling blijven ongetagd (neutrale opmaak)."""
    single = _enkel("OER-tekst", "ICT", "Rijn IJssel")
    multi = _meervoudig(
        [_oer_item(tekst="A", display_naam="X"), _oer_item(tekst="B", display_naam="Y")]
    )
    for systeem in (single, multi):
        # De instructie benoemt de tag en het weglaten ervan bij andere bronnen.
        assert "[[OER]]" in systeem
        # Het OER-voorbeeld toont de tag direct na de blockquote-marker.
        assert '> [[OER]] "' in systeem


def test_bouw_systeem_zonder_instelling_bron_geen_blok():
    systeem = _enkel("OER-tekst", "Kok", "Da Vinci")
    assert "=== EXAMENREGLEMENT" not in systeem
    assert "=== BEGELEIDINGS" not in systeem


def test_bouw_systeem_lege_instelling_bron_tekst_geen_blok():
    systeem = _enkel("OER-tekst", "Kok", "Da Vinci", instelling_bronnen=[("Examenreglement", "")])
    assert "=== EXAMENREGLEMENT" not in systeem


def test_bouw_systeem_meerdere_instelling_bronnen():
    systeem = _enkel(
        "OER-tekst",
        "ICT",
        "Rijn IJssel",
        instelling_bronnen=[
            ("Examenreglement", "reglement-tekst"),
            ("Begeleidings- en welzijnsbeleid", "beleid-tekst"),
        ],
    )
    assert "=== EXAMENREGLEMENT 1 (Rijn IJssel) ===" in systeem
    assert "=== BEGELEIDINGS- EN WELZIJNSBELEID 1 (Rijn IJssel) ===" in systeem
    assert "reglement-tekst" in systeem
    assert "beleid-tekst" in systeem


def test_bouw_gecombineerd_systeem_includeert_instelling_bron_per_oer():
    items = [
        {
            "tekst": "OER A",
            "opleiding": "ICT",
            "display_naam": "Rijn IJssel",
            "leerweg": "BOL",
            "cohort": "2025",
            "instelling_bronnen": [("Examenreglement", "reglement A")],
        },
        {
            "tekst": "OER B",
            "opleiding": "Kok",
            "display_naam": "Da Vinci",
            "leerweg": "BBL",
            "cohort": "2025",
        },
    ]
    systeem = _meervoudig(items)
    # Zelfde kop als in single-modus (de catalogus rendert beide modi gelijk); i = OER-volgnummer.
    assert "=== EXAMENREGLEMENT 1 (Rijn IJssel) ===" in systeem
    assert "reglement A" in systeem


def test_laad_oer_tekst_leeg_bij_ontbrekend_bestand(tmp_path):
    assert laad_oer_tekst(tmp_path / "bestaat_niet.pdf") == ""
    assert laad_oer_tekst(tmp_path / "bestaat_niet.md") == ""


def test_laad_oer_tekst_leest_instellingsdocument_md(tmp_path):
    md = tmp_path / "examenreglement.md"
    md.write_text("Artikel 6.3 Herkansingen: ten hoogste één herkansing.", encoding="utf-8")
    assert "Herkansingen" in laad_oer_tekst(md)


def test_laad_oer_tekst_respecteert_cap(tmp_path):
    md = tmp_path / "begeleidingsbeleid.md"
    md.write_text("x" * 100, encoding="utf-8")
    assert len(laad_oer_tekst(md, cap=10)) == 10


def test_laad_kwalificatiedossier_leeg_zonder_crebo():
    assert laad_kwalificatiedossier_tekst(None) == ""
    assert laad_kwalificatiedossier_tekst("") == ""


def test_laad_kwalificatiedossier_leest_bestaande_md(tmp_path, monkeypatch):
    monkeypatch.setenv("KWALDOSSIERS_PAD", str(tmp_path))
    (tmp_path / "12345.md").write_text("Dossier-inhoud voor crebo 12345.")
    assert "Dossier-inhoud" in laad_kwalificatiedossier_tekst("12345")


def test_kd_map_respecteert_env(tmp_path, monkeypatch):
    from validatie_samenwijzer.kd_versies import kd_map

    monkeypatch.setenv("KWALDOSSIERS_PAD", str(tmp_path))
    assert kd_map() / "99999.md" == tmp_path / "99999.md"


def test_bouw_gecombineerd_systeem_includeert_dossier_per_oer():
    items = [
        {
            "tekst": "OER A",
            "opleiding": "Kok",
            "display_naam": "Da Vinci",
            "leerweg": "BOL",
            "cohort": "2025",
            "crebo": "25180",
            "dossier_tekst": "KD-tekst voor Kok.",
        },
        {
            "tekst": "OER B",
            "opleiding": "Verzorgende IG",
            "display_naam": "Rijn IJssel",
            "leerweg": "BOL",
            "cohort": "2025",
        },
    ]
    systeem = _meervoudig(items)
    assert "KD-tekst voor Kok." in systeem
    assert "KWALIFICATIEDOSSIER 1" in systeem
    assert "25180" in systeem
    # tweede OER heeft geen dossier — geen KD 2 blok
    assert "KWALIFICATIEDOSSIER 2" not in systeem


# ── skills-taxonomie ──────────────────────────────────────────────────────────


def _schrijf_skills(tmp_path, crebo, beroep="kok", skills=None):
    data = {
        "crebo": crebo,
        "opleiding": "OER Kok",
        "bron": "ESCO",
        "beroep": None if beroep is None else {"label": beroep, "uri": "u", "definitie": "Koks..."},
        "match_methode": "llm-keuze",
        "kandidaten": [],
        "skills": skills
        if skills is not None
        else [{"label": "kooktechnieken gebruiken", "uri": "u1", "categorie": "essentieel"}],
    }
    (tmp_path / f"{crebo}.json").write_text(json.dumps(data), encoding="utf-8")


def test_pad_skills_respecteert_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILLS_PAD", str(tmp_path))
    assert pad_skills("25180") == tmp_path / "25180.json"


def test_laad_skills_leeg_zonder_crebo():
    assert laad_skills_tekst(None) == ""
    assert laad_skills_tekst("") == ""


def test_laad_skills_formatteert_blok(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILLS_PAD", str(tmp_path))
    _schrijf_skills(tmp_path, "25180")
    blok = laad_skills_tekst("25180")
    assert "SKILLS-TAXONOMIE (ESCO)" in blok
    assert "kok" in blok
    assert "kooktechnieken gebruiken" in blok
    assert "Essentiële skills" in blok


def test_laad_skills_toont_belangrijk_categorie(tmp_path, monkeypatch):
    """CompetentNL-bron levert een 'belangrijk'-categorie naast essentieel."""
    monkeypatch.setenv("SKILLS_PAD", str(tmp_path))
    skills = [
        {"label": "Samenwerken", "uri": "u1", "categorie": "essentieel"},
        {"label": "Engels spreken", "uri": "u2", "categorie": "belangrijk"},
    ]
    _schrijf_skills(tmp_path, "25180", beroep="Kok", skills=skills)
    blok = laad_skills_tekst("25180")
    assert "Essentiële skills" in blok and "Samenwerken" in blok
    assert "Belangrijke skills" in blok and "Engels spreken" in blok


def test_laad_skills_leeg_bij_geen_beroep(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILLS_PAD", str(tmp_path))
    _schrijf_skills(tmp_path, "25250", beroep=None)
    assert laad_skills_tekst("25250") == ""


def test_laad_skills_leeg_bij_ontbrekend_bestand(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILLS_PAD", str(tmp_path))
    assert laad_skills_tekst("00000") == ""


def test_bouw_systeem_includeert_skills_blok():
    systeem = _enkel(
        "OER-tekst",
        "Kok",
        "Da Vinci",
        skills_tekst="\n\n=== SKILLS-TAXONOMIE (ESCO) — beroep: kok ===\nskills hier",
    )
    assert "SKILLS-TAXONOMIE (ESCO)" in systeem
    assert "skills hier" in systeem


def test_bouw_systeem_zonder_skills_geen_blok():
    systeem = _enkel("OER-tekst", "Kok", "Da Vinci")
    assert "SKILLS-TAXONOMIE (ESCO) — beroep" not in systeem


def test_bouw_gecombineerd_systeem_includeert_skills_per_oer():
    items = [
        {
            "tekst": "OER A",
            "opleiding": "Kok",
            "display_naam": "Da Vinci",
            "leerweg": "BOL",
            "cohort": "2025",
            "crebo": "25180",
            "skills_tekst": "\n\n=== SKILLS-TAXONOMIE (ESCO) — beroep: kok ===\nkooktechnieken",
        },
    ]
    systeem = _meervoudig(items)
    assert "SKILLS-TAXONOMIE (ESCO)" in systeem
    assert "kooktechnieken" in systeem


def test_identificeer_opleiding_woorden_max_2():
    oers = [_oer_row(opleiding="Verzorgende IG zorg medewerker")]
    # Drie matchende woorden (>3 chars: verzorgende, zorg, medewerker)
    # maar score is gecapt op 2
    resultaat = identificeer_oer_kandidaten(oers, "verzorgende zorg medewerker info", min_score=0)
    # Score ≤ 2 + 0 (geen leerweg/cohort match) + 0 (display_naam 'Rijn'/'IJssel' niet in tekst)
    assert resultaat[0]["_score"] == 2


def test_identificeer_camelcase_split_in_opleiding():
    oers = [_oer_row(opleiding="VerzorgendeIG")]
    resultaat = identificeer_oer_kandidaten(oers, "verzorgende info")
    # CamelCase moet "Verzorgende" matchen ondanks aanlopen aan "IG"
    assert resultaat[0]["_score"] >= 1


def test_identificeer_jaartal_telt_alleen_als_cohort():
    """2025 in de tekst telt alleen via cohort (+2), niet ook via opleidingswoorden."""
    oers = [_oer_row(opleiding="Cohort 2025 traject", cohort="2025", leerweg="BOL")]
    resultaat = identificeer_oer_kandidaten(oers, "2025")
    # cohort: +2, opleidingswoorden: 'cohort'/'traject' niet in tekst, '2025' uitgesloten als digit
    assert resultaat[0]["_score"] == 2


def test_identificeer_generieke_woorden_negeren_in_display_naam():
    oers = [_oer_row(display_naam="Da Vinci College")]
    resultaat = identificeer_oer_kandidaten(oers, "college informatie graag")
    # 'college' is generiek → telt niet
    assert resultaat[0]["_score"] == 0


def test_identificeer_filtert_op_min_score():
    oers = [
        _oer_row(id=1, crebo="11111", leerweg="BOL", cohort="2024", opleiding="Onbekend"),
        _oer_row(id=2, crebo="22222", leerweg="BBL", cohort="2025", opleiding="Onbekend"),
    ]
    # Tekst matcht alleen oer 2 op leerweg+cohort = 4 punten
    resultaat = identificeer_oer_kandidaten(oers, "BBL 2025", min_score=3)
    assert len(resultaat) == 1
    assert resultaat[0]["id"] == 2


def test_identificeer_woord_match_geen_substring():
    """'zorg' in opleidingsnaam mag niet als substring matchen op 'verzorgende'.

    Regressie: typen van 'Verzorgende' op de publieke OER-pagina leverde
    voorheen ook OERs als 'Helpende-zorg-en-welzijn' op (false-positive
    via substring 'zorg' in 'verzorgende').
    """
    oers = [
        _oer_row(id=1, opleiding="Verzorgende IG"),
        _oer_row(id=2, opleiding="Helpende-zorg-en-welzijn"),
        _oer_row(id=3, opleiding="Begeleider maatschappelijke zorg"),
    ]
    resultaat = identificeer_oer_kandidaten(oers, "Verzorgende", min_score=1)
    assert len(resultaat) == 1
    assert resultaat[0]["id"] == 1


def test_identificeer_sorteert_op_score_aflopend():
    oers = [
        _oer_row(id=1, crebo="11111", leerweg="BBL"),  # match: niets
        _oer_row(id=2, crebo="22222", leerweg="BBL"),  # match: leerweg (+2)
        _oer_row(id=3, crebo="33333", leerweg="BBL"),  # match: crebo (+3) + leerweg (+2)
    ]
    resultaat = identificeer_oer_kandidaten(oers, "33333 BBL", min_score=0)
    scores = [r["_score"] for r in resultaat]
    assert scores == sorted(scores, reverse=True)
    assert resultaat[0]["id"] == 3


# ── genereer_vervolgvragen ───────────────────────────────────────────────────


class _FakeVervolgClient:
    """Minimale Anthropic-client-vervanger: legt de laatste call vast."""

    def __init__(self, tekst: str | None = None, exc: Exception | None = None):
        self._tekst = tekst
        self._exc = exc
        self.laatste_kwargs: dict | None = None

    def _messages_create(self, **kwargs):
        self.laatste_kwargs = kwargs
        if self._exc is not None:
            raise self._exc
        return types.SimpleNamespace(content=[types.SimpleNamespace(text=self._tekst)])

    @property
    def messages(self):
        return types.SimpleNamespace(create=self._messages_create)


def test_genereer_vervolgvragen_nette_json():
    client = _FakeVervolgClient(json.dumps(["Wat is de urenverdeling?", "Hoe zit herkansen?"]))
    result = genereer_vervolgvragen(client, "Wat zijn de examens?", "Er zijn twee examens.")
    assert result == ["Wat is de urenverdeling?", "Hoe zit herkansen?"]


def test_genereer_vervolgvragen_json_in_fences():
    tekst = '```json\n["Wanneer is het BPV-examen?", "Wat als ik zak?"]\n```'
    client = _FakeVervolgClient(tekst)
    result = genereer_vervolgvragen(client, "Hoe werkt het examen?", "Uitleg over examens.")
    assert result == ["Wanneer is het BPV-examen?", "Wat als ik zak?"]


def test_genereer_vervolgvragen_rommel_geeft_lege_lijst():
    client = _FakeVervolgClient("Dit is geen JSON, gewoon tekst.")
    result = genereer_vervolgvragen(client, "Vraag?", "Antwoord.")
    assert result == []


def test_genereer_vervolgvragen_exception_geeft_lege_lijst():
    client = _FakeVervolgClient(exc=anthropic.APITimeoutError(request=None))
    result = genereer_vervolgvragen(client, "Vraag?", "Antwoord.")
    assert result == []


def test_genereer_vervolgvragen_dedup_cap_en_trunc():
    lang = "x" * 200
    vragen = ["", "  ", lang, "Vraag A", "Vraag A", "Vraag B", "Vraag C", "Vraag D"]
    client = _FakeVervolgClient(json.dumps(vragen))
    result = genereer_vervolgvragen(client, "Vraag?", "Antwoord.")
    assert result == ["x" * 140, "Vraag A", "Vraag B", "Vraag C"]


def test_genereer_vervolgvragen_prompt_bevat_vraag_en_antwoord():
    client = _FakeVervolgClient(json.dumps(["Vervolgvraag?"]))
    lang_antwoord = "a" * 5000
    genereer_vervolgvragen(client, "Wat is de urennorm?", lang_antwoord)
    kwargs = client.laatste_kwargs
    assert kwargs is not None
    assert kwargs["max_tokens"] == 300
    assert kwargs["model"] == "claude-haiku-5-5"
    assert kwargs["thinking"] == {"type": "disabled"}
    user_content = kwargs["messages"][0]["content"]
    assert "Wat is de urennorm?" in user_content
    # antwoord gekapt op 4000 tekens
    antwoord_deel = user_content.split("Antwoord: ", 1)[1]
    assert len(antwoord_deel) == 4000


def test_genereer_vervolgvragen_bevat_opleiding_labels():
    client = _FakeVervolgClient(json.dumps(["Vervolgvraag?"]))
    genereer_vervolgvragen(
        client, "Vraag?", "Antwoord.", opleiding_labels=["Talland College · Kok · BOL 2025"]
    )
    user_content = client.laatste_kwargs["messages"][0]["content"]
    assert "Opleiding(en): Talland College · Kok · BOL 2025" in user_content


def test_identificeer_partiele_match_binnen_genoemde_instelling_wordt_gemarkeerd():
    """Noemt de vraag een instelling die de opleiding niet aanbiedt, dan mag een zwakkere
    naamgenoot bij die instelling niet stil als enige kandidaat "winnen".

    'Bedrijfsleider paardensport bij Aeres': Aeres heeft alleen 'Vakbekwaam medewerker
    paardensport' (identiteit 1 op 'paardensport'), Landstede de echte 'Bedrijfsleider
    paardensport' (identiteit 2). De instellingsfilter houdt terecht alleen Aeres over, maar
    markeert de kandidaat als `_partieel` zodat de route een keuze voorlegt i.p.v. te laden.
    """
    oers = [
        _oer_row(
            id=1,
            naam="aeres",
            display_naam="Aeres MBO",
            crebo="25915",
            opleiding="25915_BOL_2026__vakbekwaam-medewerker-paardensport-en-houderij",
            cohort="2026",
        ),
        _oer_row(
            id=2,
            naam="landstede",
            display_naam="Landstede MBO",
            crebo="25916",
            opleiding="25916_BOL_2025__Bedrijfsleider_paardensport_en_houderij",
        ),
    ]
    resultaat = identificeer_oer_kandidaten(
        oers, "Bedrijfsleider paardensport bij Aeres, BOL 2025", min_score=1
    )
    assert [r["id"] for r in resultaat] == [1]
    assert resultaat[0]["_partieel"] is True


def test_identificeer_volledige_match_is_niet_partieel():
    """Biedt de genoemde instelling de opleiding wél aan (sterkste identiteit van het hele
    corpus), dan is de kandidaat niet partieel — direct laden blijft het gedrag."""
    oers = [
        _oer_row(
            id=1,
            naam="aeres",
            display_naam="Aeres MBO",
            crebo="25915",
            opleiding="25915_BOL_2026__vakbekwaam-medewerker-paardensport-en-houderij",
            cohort="2026",
        ),
        _oer_row(
            id=2,
            naam="landstede",
            display_naam="Landstede MBO",
            crebo="25916",
            opleiding="25916_BOL_2025__Bedrijfsleider_paardensport_en_houderij",
        ),
    ]
    resultaat = identificeer_oer_kandidaten(
        oers, "Bedrijfsleider paardensport bij Landstede, BOL 2025", min_score=1
    )
    assert [r["id"] for r in resultaat] == [2]
    assert resultaat[0]["_partieel"] is False


def _nep_client(events):
    """Client waarvan `messages.stream(**kw)` een context geeft die `events` itereert."""

    @contextmanager
    def _stream(**_kw):
        yield iter(events)

    return SimpleNamespace(messages=SimpleNamespace(stream=_stream))


def _tool_start(naam):
    blok = SimpleNamespace(type="server_tool_use", name=naam)
    return SimpleNamespace(type="content_block_start", content_block=blok)


def test_genereer_antwoord_yieldt_web_status_voor_tekst():
    events = [
        SimpleNamespace(type="message_start"),
        _tool_start("web_search"),
        _tool_start("web_fetch"),
        SimpleNamespace(type="content_block_start", content_block=SimpleNamespace(type="text")),
        SimpleNamespace(type="text", text="Hallo "),
        SimpleNamespace(type="text", text="wereld"),
    ]
    out = list(genereer_antwoord(_nep_client(events), "sys", [{"role": "user", "content": "q"}]))
    assert out[0] == Status("web")
    assert out.count(Status("web")) == 1
    assert "".join(x for x in out if isinstance(x, str)) == "Hallo wereld"


def test_genereer_antwoord_zonder_tool_geen_status():
    events = [SimpleNamespace(type="text", text="A"), SimpleNamespace(type="text", text="B")]
    out = list(genereer_antwoord(_nep_client(events), "sys", [{"role": "user", "content": "q"}]))
    assert out == ["A", "B"]


def test_genereer_antwoord_onbekende_servertool_geen_status():
    events = [
        _tool_start("code_execution"),
        SimpleNamespace(type="text", text="A"),
    ]
    out = list(genereer_antwoord(_nep_client(events), "sys", [{"role": "user", "content": "q"}]))
    assert out == ["A"]


def test_genereer_antwoord_gebruikt_kortere_output_defaults():
    """Perf: kortere antwoorden schelen output-tokens (max_tokens 2500, effort low)."""
    from validatie_samenwijzer import chat

    class _Stream:
        def __iter__(self):
            return iter([SimpleNamespace(type="text", text="Antwoord.")])

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _Messages:
        laatste_kwargs: dict | None = None

        def stream(self, **kwargs):
            self.laatste_kwargs = kwargs
            return _Stream()

    class _Client:
        messages = _Messages()

    client = _Client()
    "".join(chat.genereer_antwoord(client, "systeem", [{"role": "user", "content": "hoi"}]))
    assert client.messages.laatste_kwargs["max_tokens"] == 2500
    assert client.messages.laatste_kwargs["output_config"] == {"effort": "low"}


def test_genereer_antwoord_ontdubbelt_ook_de_web_disclaimer(monkeypatch):
    """Regressie: het model herhaalde de webzoek-disclaimer (twee keer, aaneengeplakt).

    De filter stond alleen op de vacature-disclaimer; een webantwoord glipte erdoor.
    """
    from validatie_samenwijzer import chat
    from validatie_samenwijzer.chat import _WEB_DISCLAIMER

    stukken = [f"{_WEB_DISCLAIMER}{_WEB_DISCLAIMER}", "\n\nHier is het antwoord."]

    class _Stream:
        def __iter__(self):
            return iter([SimpleNamespace(type="text", text=t) for t in stukken])

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _Messages:
        def stream(self, **kwargs):
            return _Stream()

    class _Client:
        messages = _Messages()

    uit = "".join(
        chat.genereer_antwoord(_Client(), "systeem", [{"role": "user", "content": "hoi"}])
    )
    assert uit.count(_WEB_DISCLAIMER) == 1
    assert uit.endswith("Hier is het antwoord.")


def test_schooldoc_banner_in_prompt_en_webbanner_niet_bij_documentantwoord():
    """Antwoord uit een schooldocument krijgt een eigen banner (officieel, niet de OER);
    de webwaarschuwing is voorbehouden aan informatie die écht van de website komt."""
    from validatie_samenwijzer.chat import _SCHOOLDOC_DISCLAIMER, _WEB_ZOEK_BLOK

    prompt = _enkel("OERTEKST", "Kok", "Curio", web_zoeken=True)
    assert _SCHOOLDOC_DISCLAIMER in prompt
    assert "Staat het antwoord (ook) in de OER, dan géén banner." in prompt
    # Webzoek is laatste redmiddel; zonder bruikbaar resultaat geen webbanner/Bron:-URL.
    assert "laatste redmiddel" in _WEB_ZOEK_BLOK
    assert "GEEN webantwoord" in _WEB_ZOEK_BLOK
    item = {
        "tekst": "X",
        "opleiding": "Kok",
        "display_naam": "Curio",
        "leerweg": "BOL",
        "cohort": "2025",
    }
    multi = _meervoudig([item, {**item, "opleiding": "Bakker"}])
    assert _SCHOOLDOC_DISCLAIMER in multi


def test_genereer_antwoord_dedupliceert_schooldoc_banner():
    from validatie_samenwijzer import chat
    from validatie_samenwijzer.chat import _SCHOOLDOC_DISCLAIMER

    stukken = [f"{_SCHOOLDOC_DISCLAIMER}\n\n{_SCHOOLDOC_DISCLAIMER}", "\n\nAntwoord."]

    class _Stream:
        def __iter__(self):
            return iter([SimpleNamespace(type="text", text=t) for t in stukken])

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _Messages:
        def stream(self, **kwargs):
            return _Stream()

    class _Client:
        messages = _Messages()

    uit = "".join(
        chat.genereer_antwoord(_Client(), "systeem", [{"role": "user", "content": "hoi"}])
    )
    assert uit.count(_SCHOOLDOC_DISCLAIMER) == 1
    assert uit.endswith("Antwoord.")


def test_systeemprompts_vereisen_citaat_alleen_voor_juridische_bronnen():
    """Woordelijk citaat voor OER/KD/juridische regelingen; bij [INFORMATIEF] volstaat de bron."""
    enkel = _enkel("tekst", "Kok", "Curio")
    meer = _meervoudig(
        [
            {
                "tekst": "t",
                "opleiding": "Kok",
                "display_naam": "Curio",
                "leerweg": "BOL",
                "cohort": "2025",
            }
        ]
        * 2
    )
    for prompt in (enkel, meer):
        assert "[INFORMATIEF]" in prompt
        assert "bronvermelding" in prompt.lower()
        assert "NIET nodig" in prompt  # geen woordelijk citaat bij informatieve documenten
        # de markering is een interne regel: nooit tegen de student zeggen
        assert "nooit in je antwoord" in prompt


def test_informatief_blok_draagt_de_markering_in_de_prompt():
    prompt = _enkel(
        "tekst",
        "Kok",
        "Curio",
        instelling_bronnen=[("Protocol — Kluis [INFORMATIEF]", "KLUISTEKST")],
    )
    assert "=== PROTOCOL — KLUIS 1 [INFORMATIEF] (Curio) ===" in prompt


def test_splits_bronnen_geldig():
    tekst = (
        "Antwoord.\n\n<!-- bronnen: studiegids|OER Kok BOL 2026; schooldocument|Studentenstatuut; "
        "website|curio.nl|https://curio.nl/x -->"
    )
    schoon, bronnen = splits_bronnen(tekst)
    assert schoon == "Antwoord."
    assert bronnen == [
        Bron("studiegids", "OER Kok BOL 2026"),
        Bron("schooldocument", "Studentenstatuut"),
        Bron("website", "curio.nl", "https://curio.nl/x"),
    ]


def test_splits_bronnen_zonder_marker_is_passthrough():
    assert splits_bronnen("Gewoon antwoord.") == ("Gewoon antwoord.", [])


def test_splits_bronnen_onbekend_type_valt_weg():
    _, bronnen = splits_bronnen("x\n<!-- bronnen: folder|Brochure; skills|ESCO kok -->")
    assert bronnen == [Bron("skills", "ESCO kok")]


def test_splits_bronnen_dedupt_en_kapt_op_zes():
    items = "studiegids|Doc 0; studiegids|Doc 0; " + "; ".join(
        f"studiegids|Doc {i}" for i in range(1, 8)
    )
    _, bronnen = splits_bronnen(f"x\n<!-- bronnen: {items} -->")
    assert [b.titel for b in bronnen] == [f"Doc {i}" for i in range(6)]


def test_splits_bronnen_stript_en_kapt_titel_op_80():
    _, bronnen = splits_bronnen("x\n<!-- bronnen: studiegids|   " + "a" * 100 + "   -->")
    assert bronnen[0].titel == "a" * 80


def test_splits_bronnen_tekst_na_marker_blijft():
    schoon, bronnen = splits_bronnen("Voor.\n<!-- bronnen: studiegids|OER -->\nNa.")
    assert schoon == "Voor.\nNa."
    assert bronnen == [Bron("studiegids", "OER")]


def test_splits_bronnen_zonder_sluiting_geeft_geen_bronnen():
    schoon, bronnen = splits_bronnen("Voor.\n<!-- bronnen: studiegids|OER")
    assert schoon == "Voor."
    assert bronnen == []


def test_splits_bronnen_lege_items_worden_overgeslagen():
    _, bronnen = splits_bronnen("x\n<!-- bronnen: ; studiegids|OER;; website| -->")
    assert bronnen == [Bron("studiegids", "OER")]


def test_strip_bronnenregel_laat_marker_weg():
    out = "".join(strip_bronnenregel(["Antwoord.\n\n<!-- bronnen: studiegids|OER -->"]))
    assert out == "Antwoord.\n\n"


def test_strip_bronnenregel_marker_over_chunkgrens():
    chunks = ["Antwoord.\n<!-- bro", "nnen: studiegids|OER ", "-->"]
    assert "".join(strip_bronnenregel(chunks)) == "Antwoord.\n"


def test_strip_bronnenregel_houdt_gewone_tekst_niet_vast():
    gen = strip_bronnenregel(iter(["Hallo ", "wereld"]))
    assert next(gen) == "Hallo "


def test_strip_bronnenregel_tekst_na_sluiting_gaat_door():
    chunks = ["Voor.\n<!-- bronnen: studiegids|OER -->\nNa."]
    assert "".join(strip_bronnenregel(chunks)) == "Voor.\n\nNa."


def test_strip_bronnenregel_zonder_sluiting_verdwijnt_rest():
    assert "".join(strip_bronnenregel(["Voor.\n<!-- bronnen: studiegids|OE"])) == "Voor.\n"


def test_strip_bronnenregel_laat_status_passeren():
    items = list(strip_bronnenregel([Status("web"), "tekst"]))
    assert items == [Status("web"), "tekst"]


def test_status_uit_tekstbegin_schooldoc():
    assert status_uit_tekstbegin(_SCHOOLDOC_DISCLAIMER + "\n\nAntwoord") == "schooldoc"


def test_status_uit_tekstbegin_webinfo():
    assert status_uit_tekstbegin(_WEB_DISCLAIMER + "\n\nAntwoord") == "webinfo"


def test_status_uit_tekstbegin_onvolledige_prefix_is_none():
    assert status_uit_tekstbegin(_SCHOOLDOC_DISCLAIMER[:20]) is None


def test_status_uit_tekstbegin_ander_blockquote_is_none():
    assert status_uit_tekstbegin('> "De student ontvangt uiterlijk in juli…"') is None


def test_dedup_disclaimer_laat_status_passeren():
    out = list(dedup_disclaimer([Status("web"), "abc"], "DISCLAIMER"))
    assert Status("web") in out and "".join(x for x in out if isinstance(x, str)) == "abc"


def test_bouw_systeem_bevat_bronnenregel_instructie():
    s = _enkel("OER-tekst", "Kok", "Curio")
    assert "BRONNENREGEL" in s and "<!-- bronnen:" in s
    for t in ("studiegids", "kwalificatiedossier", "schooldocument", "skills", "website"):
        assert t in s


def test_bronnenregel_instructie_dekt_webantwoord():
    """Webantwoord: bronnenregel komt ná de "Bron: "-regel, één website-item per URL."""
    s = _enkel("OER-tekst", "Kok", "Curio", web_zoeken=True)
    idx_web = s.index("WEBZOEKEN")
    idx_regel = s.index("BRONNENREGEL")
    assert idx_regel < idx_web  # bronnenregel-instructie staat vóór het webblok
    assert "DAARNA volgt" in s and "één website-item per geraadpleegde URL" in s


def test_bouw_gecombineerd_meervoudig_bevat_bronnenregel():
    basis = {"opleiding": "Kok", "leerweg": "BOL", "cohort": "2026"}
    items = [
        {**basis, "tekst": "A", "display_naam": "Curio"},
        {**basis, "tekst": "B", "display_naam": "Landstede"},
    ]
    assert "BRONNENREGEL" in _meervoudig(items)


def test_intake_systeem_heeft_geen_bronnenregel():
    assert "BRONNENREGEL" not in _INTAKE_SYSTEEM


def test_geschiedenis_voor_ui_stript_en_laat_history_heel():
    hist = [
        {"role": "user", "content": "v"},
        {"role": "assistant", "content": "a\n<!-- bronnen: studiegids|OER -->"},
    ]
    ui = Gesprek.van_lijst(hist).view_voor_ui()
    assert ui[0] == {"role": "user", "content": "v"}
    assert ui[1] == {
        "role": "assistant",
        "content": "a",
        "bronnen": [
            {
                "type": "studiegids",
                "titel": "OER",
                "url": None,
                "doc_id": None,
                "oer_id": None,
                "crebo": None,
            }
        ],
    }
    assert hist[1]["content"].endswith("-->")


# ── bouw_prompt: modus en webzoek-besluit ─────────────────────────────────────


def _cat(*invoer: OerInvoer) -> BronCatalogus:
    return BronCatalogus.bouw(invoer)


def _oi(**kw) -> OerInvoer:
    basis = {"opleiding": "Kok", "instelling": "Curio", "leerweg": "BOL", "cohort": "2025"}
    return OerInvoer(**{**basis, "oer_tekst": "OER-TEKST", **kw})


def test_bouw_prompt_twee_oers_kiest_multi_modus():
    systeem = bouw_prompt(_cat(_oi(), _oi(opleiding="Bakker", instelling="Talland"))).systeem
    assert "Hieronder staan 2 Onderwijs- en Examenregelingen" in systeem
    assert "=== OER 1: Curio · Kok · BOL 2025 ===" in systeem
    assert "=== OER 2: Talland · Bakker · BOL 2025 ===" in systeem
    assert "voor de opleiding Kok bij Curio" not in systeem


def test_bouw_prompt_onleesbare_oer_met_kd_kiest_onleesbaar_modus():
    catalogus = _cat(_oi(oer_tekst="", crebo="25180", kd_tekst="KD-INHOUD"))
    systeem = bouw_prompt(catalogus).systeem
    assert catalogus.oer_onleesbaar
    assert "HOOFDBRON — het landelijke kwalificatiedossier" in systeem
    assert "KD-INHOUD" in systeem
    assert "studiegids|" not in systeem  # een onleesbare OER is geen citeerbare bron


def test_bouw_prompt_bronnenregel_somt_de_catalogustitels_op():
    systeem = bouw_prompt(_cat(_oi(crebo="25180", kd_tekst="KD"))).systeem
    assert "  studiegids|OER Kok BOL 2025\n" in systeem
    assert "  kwalificatiedossier|Kwalificatiedossier 25180\n" in systeem


def test_bouw_prompt_webzoek_met_schooldomein():
    prompt = bouw_prompt(_cat(_oi(instelling_sleutel="curio")))
    assert "WEBZOEKEN" in prompt.systeem
    assert prompt.web_domeinen == ["curio.nl", "indeed.nl", "stagemarkt.nl"]


def test_bouw_prompt_zonder_schooldomein_alleen_vacaturesites():
    prompt = bouw_prompt(_cat(_oi(instelling_sleutel="onbekend")))
    assert "WEBZOEKEN" not in prompt.systeem  # geen webzoek-instructie zonder schoolsite
    assert "VACATURES & STAGES" in prompt.systeem
    assert prompt.web_domeinen == ["indeed.nl", "stagemarkt.nl"]  # vacaturezoek blijft


def test_bouw_prompt_zonder_vacatures_en_schooldomein_geen_tools():
    prompt = bouw_prompt(_cat(_oi()), vacatures=False)
    assert prompt.web_domeinen == []
    assert "VACATURES & STAGES" not in prompt.systeem


# ── Niveau-afgestemd taalregister (crebo → mbo-niveau → doelgroep-kop) ─────────
def _patch_niveaus(monkeypatch, mapping: dict[str, int]):
    """Vervang de crebo→niveau-lookup door een vaste mapping (los van het JSON-asset)."""
    monkeypatch.setattr(
        "validatie_samenwijzer.chat.mbo_niveau_voor_crebo",
        lambda crebo: mapping.get(str(crebo)) if crebo else None,
    )


def test_register_niveau_1_kiest_eenvoudigste_kop(monkeypatch):
    _patch_niveaus(monkeypatch, {"23110": 1})
    systeem = bouw_prompt(_cat(_oi(crebo="23110"))).systeem
    assert "op niveau 1. Houd het zó eenvoudig mogelijk" in systeem
    assert "niveau 4 — bijna hbo" not in systeem
    assert "van niveau 1 t/m 4" not in systeem  # niet de generieke kop


def test_register_niveau_4_kiest_normale_kop(monkeypatch):
    _patch_niveaus(monkeypatch, {"27145": 4})
    systeem = bouw_prompt(_cat(_oi(crebo="27145"))).systeem
    assert "op niveau 4 — bijna hbo" in systeem
    assert "Houd het zó eenvoudig mogelijk" not in systeem


def test_register_citaat_rest_altijd_aanwezig(monkeypatch):
    # De citatie-/lengte-instructie staat op elk niveau in de prompt.
    _patch_niveaus(monkeypatch, {"23110": 1, "27145": 4})
    for crebo in ("23110", "27145"):
        systeem = bouw_prompt(_cat(_oi(crebo=crebo))).systeem
        assert "in gewone taal uit wat er staat" in systeem
        assert "LENGTE." in systeem


def test_register_onbekend_niveau_valt_terug_op_generiek(monkeypatch):
    _patch_niveaus(monkeypatch, {})  # crebo niet in de lijst
    systeem = bouw_prompt(_cat(_oi(crebo="99999"))).systeem
    assert "Je schrijft voor MBO-studenten van niveau 1 t/m 4" in systeem
    assert "op niveau 1. Houd het zó eenvoudig" not in systeem


def test_register_meerdere_oers_neemt_laagste_niveau(monkeypatch):
    _patch_niveaus(monkeypatch, {"27145": 4, "23110": 1})
    systeem = bouw_prompt(_cat(_oi(crebo="27145"), _oi(opleiding="Entree", crebo="23110"))).systeem
    assert "op niveau 1. Houd het zó eenvoudig mogelijk" in systeem  # laagste = voorzichtigst
    assert "op niveau 4" not in systeem
