"""Data-fetchers voor de ingelogde pagina's (voortgang, studentenlijst, mentor-profiel).

Levert plain dicts (UI-vrij) op basis van de db.py-queries; kleurklassen worden hier
bepaald zodat de templates ze alleen hoeven te stylen. Elke functie krijgt de DB-verbinding
als eerste parameter (de routes halen hem uit ``AppDeps.verbinding()``).
"""

from __future__ import annotations

import sqlite3

from validatie_samenwijzer import db, scope
from validatie_samenwijzer.opleiding import nette_opleiding_naam, schoon_opleiding_naam


def _kleur_score(score: float) -> str:
    """Kerntaak-score 0–100 → kleurklasse."""
    if score >= 70:
        return "groen"
    if score >= 50:
        return "oranje"
    return "rood"


def _kleur_voortgang(vg: float) -> str:
    """Voortgang 0–1 → kleurklasse."""
    if vg >= 0.7:
        return "groen"
    if vg >= 0.5:
        return "oranje"
    return "rood"


def _kleur_bsa(pct: float) -> str:
    if pct >= 0.8:
        return "groen"
    if pct >= 0.6:
        return "oranje"
    return "rood"


_BUITEN_SCOPE_LABEL = "Opleiding buiten de huidige weergave"


def _opleiding_label(
    conn: sqlite3.Connection, oer_id: int, scope_actief: bool = True
) -> tuple[str, int | None]:
    row = db.get_oer_met_instelling(conn, oer_id)
    if row is None:
        return "Onbekende opleiding", None
    # Lek-guard: toon geen out-of-scope instelling-/opleidingsnaam op ingelogde routes.
    if scope_actief and not scope.zichtbare_oer_ids(conn, [oer_id], actief=True):
        return _BUITEN_SCOPE_LABEL, oer_id
    naam = schoon_opleiding_naam(row["opleiding"], row["crebo"])
    return f"{naam} · {row['leerweg']} {row['cohort']} · {row['display_naam']}", oer_id


def opleidingen_van_docent(
    conn: sqlite3.Connection, mentor_id: int, scope_actief: bool = True
) -> list[dict]:
    """In-scope opleidingen (``{"oer_id", "label"}``) van een docent, gesorteerd op label."""
    ids = db.get_oer_ids_by_mentor_id(conn, mentor_id)
    in_scope = scope.zichtbare_oer_ids(conn, ids, actief=scope_actief)
    opleidingen: list[dict] = []
    for oer_id in in_scope:
        row = db.get_oer_met_instelling(conn, oer_id)
        if row is None:
            continue
        # Zelfde naamgeving als de publieke kiezer (opleidingen_boom): nette_opleiding_naam.
        naam = nette_opleiding_naam(row["crebo"], row["opleiding"])
        label = f"{naam} · {row['leerweg']} {row['cohort']} · {row['display_naam']}"
        opleidingen.append({"oer_id": oer_id, "label": label})
    return sorted(opleidingen, key=lambda o: o["label"])


def _kerntaken(conn: sqlite3.Connection, student_id: int) -> list[dict]:
    """Kerntaken met per kerntaak de geneste werkprocessen (score + kleur).

    Werkprocessen worden aan hun kerntaak gekoppeld via de code-prefix
    (``B1-K1-W1`` → kerntaak ``B1-K1``).
    """
    rows = db.get_kerntaak_scores_by_student_id(conn, student_id)

    def _item(r) -> dict:
        return {"naam": r["naam"], "score": round(r["score"]), "kleur": _kleur_score(r["score"])}

    kts: dict[str, dict] = {}
    volgorde: list[str] = []
    for r in rows:
        if r["type"] == "kerntaak" and r["code"] not in kts:
            kts[r["code"]] = {**_item(r), "code": r["code"], "werkprocessen": []}
            volgorde.append(r["code"])
    for r in rows:
        if r["type"] == "werkproces":
            kt_code = r["code"].split("-W")[0]
            if kt_code in kts:
                kts[kt_code]["werkprocessen"].append(_item(r))
    return [kts[c] for c in volgorde]


def _basis(conn: sqlite3.Connection, student: sqlite3.Row, scope_actief: bool = True) -> dict:
    vg = student["voortgang"] or 0.0
    bsa_b = student["bsa_behaald"] or 0.0
    bsa_v = student["bsa_vereist"] or 60.0
    bsa_pct = min(bsa_b / bsa_v, 1.0) if bsa_v else 0.0
    afw = student["absence_unauthorized"] or 0.0
    label, _ = _opleiding_label(conn, student["oer_id"], scope_actief)
    return {
        "id": student["id"],
        "naam": student["naam"],
        "opleiding_label": label,
        "voortgang": vg,
        "voortgang_pct": round(vg * 100),
        "voortgang_kleur": _kleur_voortgang(vg),
        "bsa_behaald": round(bsa_b),
        "bsa_vereist": round(bsa_v),
        "bsa_pct": round(bsa_pct * 100),
        "bsa_kleur": _kleur_bsa(bsa_pct),
        "afwezigheid": round(afw),
        "afwezigheid_kleur": "rood" if afw > 10 else ("oranje" if afw > 5 else "groen"),
    }


def voortgang_voor_studentnummer(
    conn: sqlite3.Connection, studentnummer: str, scope_actief: bool = True
) -> dict | None:
    student = db.get_student_by_studentnummer(conn, studentnummer)
    if student is None:
        return None
    data = _basis(conn, student, scope_actief)
    zichtbaar = (not scope_actief) or bool(
        scope.zichtbare_oer_ids(conn, [student["oer_id"]], actief=True)
    )
    # Kerntaak-namen verraden de opleiding → onderdruk ze bij een out-of-scope OER.
    data["kerntaken"] = _kerntaken(conn, student["id"]) if zichtbaar else []
    return data


def studenten_van_mentor(
    conn: sqlite3.Connection, mentor_id: int, scope_actief: bool = True
) -> list[dict]:
    rows = db.get_studenten_by_mentor_id(conn, mentor_id)
    if scope_actief:
        # Drop out-of-scope studenten in één pass (geen lek via label/kerntaken/bespreekpunten).
        zicht = set(scope.zichtbare_oer_ids(conn, [r["oer_id"] for r in rows], actief=True))
        rows = [r for r in rows if r["oer_id"] in zicht]
    return [_basis(conn, r, scope_actief) for r in rows]


def profiel_van_student(
    conn: sqlite3.Connection, student_id: int, scope_actief: bool = True
) -> dict | None:
    student = db.get_student_by_id(conn, student_id)
    if student is None:
        return None
    if scope_actief and not scope.zichtbare_oer_ids(conn, [student["oer_id"]], actief=True):
        return None  # out-of-scope → mentor kan deze student niet openen
    data = _basis(conn, student, scope_actief)
    data["oer_id"] = student["oer_id"]
    data["kerntaken"] = _kerntaken(conn, student_id)
    punten: list[str] = []
    if data["voortgang"] < 0.5:
        punten.append("⚠️ Lage voortgang — doorvragen naar oorzaak")
    if data["bsa_pct"] < 70:
        punten.append("⚠️ BSA-risico — aanwezigheid bespreken")
    if data["afwezigheid"] > 8:
        punten.append("⚠️ Hoge ongeoorloofde afwezigheid")
    for kt in data["kerntaken"]:
        if kt["score"] < 50:
            punten.append(f"📉 Lage score: {kt['naam']}")
    data["bespreekpunten"] = punten
    return data


def kiesbare_oers(conn: sqlite3.Connection, scope_actief: bool = True) -> list[dict]:
    """Alle geïndexeerde, in-scope OER's (met instelling) — de set waaruit de chat kan kiezen."""
    geindexeerd = [r for r in db.get_alle_oers_met_instelling(conn) if r["geindexeerd"]]
    return [dict(r) for r in scope.filter_zichtbare_rijen(geindexeerd, actief=scope_actief)]


_MAX_KIES_IDS = 3  # zelfde grens als MAX_GIDSEN in static/app.js en oer_ids[:3] in context


def geldige_oer_ids(
    conn: sqlite3.Connection, oer_ids: list, scope_actief: bool = True
) -> list[int]:
    """Filter ruwe (client-)id's op bestaande, geïndexeerde, in-scope OER's; max. 3, volgorde.

    Niet-numerieke waarden vallen weg. Dit is de enige poort waarlangs een client OER's in
    zijn sessie kan zetten (de sessie-guard van het bronbestand leunt hierop).
    """
    ints = [i for i in oer_ids if isinstance(i, int) and not isinstance(i, bool)]
    # Ontdubbel (volgorde behouden) en kap vóór de DB-call af: een lange lijst mag geen
    # "too many SQL variables" geven, en [5, 5, 5] mag niet drie keer dezelfde OER laden.
    uniek = list(dict.fromkeys(ints))[:_MAX_KIES_IDS]
    geindexeerd = db.filter_geindexeerde_oer_ids(conn, uniek)
    return scope.zichtbare_oer_ids(conn, geindexeerd, actief=scope_actief)


def opleidingen_boom(conn: sqlite3.Connection, scope_actief: bool = True) -> list[dict]:
    """Geneste keuzeboom instelling → leerweg → opleiding → cohort voor de publieke kiezer.

    Alleen geïndexeerde, in-scope OER's (nieuwste cohort). Opleidingsnamen via de autoritatieve
    crebo-lookup; een naam die binnen één cohort meerdere crebo's dekt levert meerdere oer_ids op.
    """
    geindexeerd = [r for r in db.get_alle_oers_met_instelling(conn) if r["geindexeerd"]]
    rows = scope.filter_zichtbare_rijen(geindexeerd, actief=scope_actief)
    boom: dict[str, dict[str, dict[str, dict[str, list[int]]]]] = {}
    for r in rows:
        naam = nette_opleiding_naam(r["crebo"], r["opleiding"])
        inst = boom.setdefault(r["display_naam"], {})
        lw = inst.setdefault(r["leerweg"], {})
        opl = lw.setdefault(naam, {})
        opl.setdefault(r["cohort"], []).append(r["id"])

    result: list[dict] = []
    for inst_naam in sorted(boom):
        leerwegen = []
        for lw_naam in sorted(boom[inst_naam]):
            opleidingen = []
            for opl_naam in sorted(boom[inst_naam][lw_naam], key=str.casefold):
                cohorten = [
                    # cap op 3: een naam die >3 crebo's dekt (brede dossier-fallback) zou
                    # anders door /api/kies stil afgekapt worden. De geladen chips tonen welke.
                    {"cohort": coh, "oer_ids": boom[inst_naam][lw_naam][opl_naam][coh][:3]}
                    for coh in sorted(boom[inst_naam][lw_naam][opl_naam], reverse=True)
                ]
                opleidingen.append({"naam": opl_naam, "cohorten": cohorten})
            leerwegen.append({"leerweg": lw_naam, "opleidingen": opleidingen})
        result.append({"instelling": inst_naam, "leerwegen": leerwegen})
    return result
