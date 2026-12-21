"""OER-chat: full-document context + Claude streaming."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Generator, Iterable
from dataclasses import dataclass

import anthropic

from validatie_samenwijzer.bron_catalogus import BRON_TYPES, Bron, BronCatalogus, BronRegister
from validatie_samenwijzer.instellingen import alle as _instellingen_alle
from validatie_samenwijzer.opleiding import mbo_niveau_voor_crebo

logger = logging.getLogger(__name__)

LAGE_RELEVANTIE_BERICHT = (
    "Ik kon de studiegids voor deze opleiding niet laden. "
    "Controleer of het bestand beschikbaar is, of bekijk 'm via 'Mijn studiegids'."
)

# ── Webzoek-fallback (graceful degradation, Fase 1) ──────────────────────────
# Officiële instelling-websites (geverifieerd 2026-06-07; utrecht = MBO Utrecht, niet
# ROC MN). De webzoek-tool wordt via `allowed_domains` tot deze domeinen gescoped, zodat
# een fallback-antwoord van de eigen schoolsite komt en niet van een willekeurige bron.
# Afgeleid van de instelling-registry (instellingen.py) — voeg nieuwe instellingen
# daar toe, niet hier.
_INSTELLING_DOMEINEN: dict[str, str] = {i.naam: i.web_domein for i in _instellingen_alle()}


def web_zoek_domeinen(instelling_sleutels: Iterable[str]) -> list[str]:
    """Gesorteerde unie van de schoolsite-domeinen voor deze instellingen (korte sleutels).

    Leeg als geen van de instellingen een bekend domein heeft → de chat valt dan
    terug op puur documentcontext (geen webzoeken). Gesorteerd voor cache-stabiliteit.
    """
    return sorted(
        {_INSTELLING_DOMEINEN[s] for s in instelling_sleutels if s in _INSTELLING_DOMEINEN}
    )


# Vacaturesites voor de vacature-/stagezoek (los van de school-webzoek). Stagemarkt =
# SBB (officiële erkende leerbedrijven/BPV); Indeed = reguliere vacatures. Alleen domeinen
# die de Anthropic-crawler toelaat — een geblokkeerd domein (bv. nationalevacaturebank.nl)
# geeft een 400 op de HELE web_search-call. Gescoped als allowed_domains op web_search/web_fetch.
_VACATURE_DOMEINEN = ["stagemarkt.nl", "indeed.nl"]


# Instructie + verplichte waarschuwing/citatie voor de webzoek-fallback. Alleen in de
# system-prompt opgenomen als de webzoek-tool ook echt wordt meegestuurd (web_zoeken=True),
# zodat het model niet naar een tool verwijst die er niet is.
# Eén blockquote-regel (samengesteld zodat geen bronregel de regellengte overschrijdt).
_WEB_DISCLAIMER = (
    "> ⚠️ Let op: dit staat niet in de officiële studiegids (OER). Onderstaande "
    "informatie komt van de website van de school en kan verouderd of minder bindend "
    "zijn — controleer het bij twijfel bij je opleiding."
)
# Tegenhanger voor antwoorden uit een instellingsbreed schooldocument (examenreglement,
# studentenstatuut, protocol …): wél officieel en door de school vastgesteld, maar niet de OER.
# De gebruiker moet in één oogopslag zien of iets van de website komt of van vastgesteld
# materiaal. Eén blockquote-regel, exact-string (wordt gededupliceerd in genereer_antwoord).
_SCHOOLDOC_DISCLAIMER = (
    "> ℹ️ Let op: dit staat niet in de studiegids (OER) zelf, maar in een officieel, door "
    "de school vastgesteld document — zie de bron hieronder."
)
_SCHOOLDOC_BANNER_INSTRUCTIE = f"""\
Komt je antwoord (geheel of in de kern) uit zo'n schooldocument en NIET uit de OER, begin
dan ALTIJD met EXACT de volgende regel (één keer — niet herhalen of parafraseren):
{_SCHOOLDOC_DISCLAIMER}
Staat het antwoord (ook) in de OER, dan géén banner."""

_WEB_ZOEK_BLOK = f"""

WEBZOEKEN (laatste redmiddel — nooit de eerste stap). Doorzoek EERST alle bovenstaande
documenten volledig: de OER, de schooldocumenten (examenreglement, studentenstatuut,
protocollen …) en het KD. Noemt ook maar één van die documenten het onderwerp, dan antwoord je
daaruit en zoek je NIET op het web. Pas als werkelijk geen enkele bovenstaande bron het onderwerp
behandelt, mag je op de officiële website van de instelling zoeken
(web_search) ÉN de relevante gevonden pagina openen (web_fetch) om de volledige, actuele inhoud
te lezen — vertrouw niet op de zoekfragmenten alleen, want die missen vaak specifieke gegevens
zoals data, bedragen of deadlines. Dit is geen "eigen kennis" maar geverifieerde informatie van
de schoolwebsite; de OER en de andere bronnen blijven leidend, dus doe dit alleen als het antwoord
echt niet in de documenten staat. Gebruik je daadwerkelijk informatie van de website in je
antwoord, begin dan ALTIJD met EXACT de volgende regel (één keer — niet herhalen of
parafraseren):
{_WEB_DISCLAIMER}
Levert de webzoek niets bruikbaars op, of komt je antwoord toch uit de documenten (OER,
schooldocument, KD), dan is dit GEEN webantwoord: géén webwaarschuwing en géén "Bron: "-URL-regel —
gebruik dan de gewone bronvermelding (en bij een schooldocument de bijbehorende banner).
Geef webinformatie NOOIT de vorm van een OER-citaat (geen "Volgens de OER", geen sectie-,
artikel- of paginanummer) en verzin nooit een vindplaats. Geef in een webantwoord ALTIJD
een regel die begint met "Bron: " gevolgd door de volledige URL(’s) van de geraadpleegde
pagina('s) op de schoolwebsite, zodat de gebruiker het zelf kan nazoeken; daaronder volgt
alleen nog de bronnenregel (zie BRONNENREGEL).
De OER blijft de juridisch bindende bron; webinformatie is aanvullend en indicatief."""


# Machineleesbare bronnenregel onderaan een antwoord; wordt door splits_bronnen /
# strip_bronnenregel uit de stream gehaald en omgezet in nette bronvermeldingen.
_BRONNENREGEL_BLOK = """

BRONNENREGEL. Sluit elk antwoord waarin je een bron gebruikt af met PRECIES één regel,
helemaal onderaan, in dit machineformaat (de gebruiker ziet deze regel niet; hij wordt
omgezet in nette bronvermeldingen):
<!-- bronnen: type|titel; type|titel -->
- type is één van: studiegids, kwalificatiedossier, schooldocument, skills, website.
- Voor de bronnen hieronder neem je type|titel LETTERLIJK over uit deze lijst; andere
  titels worden genegeerd. Onder elke bronkop staat een regel "Bronvermelding: type|titel":
  dat is precies de te gebruiken tekst.
{titels}
- Voor website: het domein, gevolgd door |<volledige url> als derde veld.
- Noem alleen bronnen die je in dít antwoord daadwerkelijk gebruikt hebt; maximaal 6.
- Heb je geen bron gebruikt (bv. "dat staat nergens in de bronnen"), laat de regel dan weg.
- Ook bij een webantwoord: de "Bron: "-regel met de URL('s) blijft staan, en DAARNA volgt
  nog de bronnenregel als allerlaatste regel, met één website-item per geraadpleegde URL
  (bv. website|curio.nl|https://curio.nl/opleidingen/kok; website|curio.nl|https://curio.nl/open-dag).
- Vacature-antwoorden krijgen geen bronnenregel (de links staan al in de tekst)."""


# Instructie voor de vacature-/stagezoek. Alleen in de prompt als vacatures=True; gate't
# zelf op een EXPLICIETE vacaturevraag zodat een gewone OER-vraag ongemoeid blijft.
_VACATURE_DISCLAIMER = (
    "⚠️ Let op: onderstaande vacatures/stageplekken komen van externe sites (zoals "
    "Stagemarkt of Indeed), wisselen dagelijks en zijn géén officiële of bindende "
    "informatie van je opleiding — controleer altijd zelf en overleg met je "
    "stagebegeleider of SBB."
)
_VACATURE_BLOK = f"""

VACATURES & STAGES (alleen bij een expliciete vraag hierover). Vraagt de student naar
vacatures, banen of stage-/BPV-plekken voor het beroep van deze opleiding, dan mag je op
de vacaturesites zoeken (web_search) en een relevante pagina openen (web_fetch). Doe dit
ALLEEN bij zo'n expliciete vraag — niet bij OER-, examinerings- of begeleidingsvragen.
Stem de zoekopdracht af op vier dingen:
- BEROEP: uit de opleiding en het skills-blok hierboven.
- LEERWEG: bij BOL zoek je naar "stage"/"BPV-plek", bij BBL naar "leerbaan"/"BBL-plek".
- MBO-NIVEAU (1 t/m 4): lees dit uit de OER- of KD-tekst hierboven en neem het mee in de
  zoekopdracht (bv. "MBO niveau 3"); staat het er nergens, gebruik dan alleen beroep + leerweg.
- LOCATIE: staat er GEEN plaats in de vraag, vraag de student dan EERST in welke plaats of
  regio hij wil zoeken en zoek nog NIET; noemt hij wél een plaats, zoek dan in en rond die
  plaats (binnen ±10 km), of breder bij een regio.
Begin een vacature-antwoord (zodra je echt resultaten toont) met PRECIES deze ene
waarschuwingsregel — letterlijk, exact één keer, en zet er geen tweede variant (plat óf als
blockquote) vóór of ná:
{_VACATURE_DISCLAIMER}
Geef vacature-informatie NOOIT de vorm van een OER-citaat (geen "Volgens de OER", geen sectie-,
artikel- of paginanummer) en verzin nooit een vindplaats. Toon ELK gevonden resultaat als een
klikbare Markdown-link in de vorm [functietitel — werkgever, plaats](URL), met (waar bekend) het
niveau erbij — NOOIT een kale kop, tabelrij of bullet zonder link. Gebruik ALTIJD de echte URL uit
je zoek-/fetch-resultaten en verzin NOOIT een URL; heb je geen eigen URL voor een plek, link dan
naar de zoek-/filterpagina van die site. Vind je niets, zeg dat dan eerlijk — verzin geen
vacatures. Sluit af met de bron-URL('s)."""


# Doelgroep-instructie: het taalregister beweegt mee met het mbo-niveau (1 t/m 4) van de
# gekozen opleiding. In de system-template ingespoten (zelfde patroon als _WEB_ZOEK_BLOK).
# Alleen de KOP ("DOELGROEP & TOON") verschilt per niveau: hoe simpel je schrijft én hoeveel
# uitleg de herformulering in gewone taal krijgt. De woordelijke citaten blijven onaangetast —
# de uitleg komt ERNAAST, nooit in de plaats van het citaat. Onbekend niveau (crebo niet in
# data/mbo_niveaus.json) of intake → de generieke kop. Niveaukeuze: zie `_effectief_niveau`.

# Niveau-specifieke kop. 1-2 = erg simpel, 3 = iets ingewikkelder, 4 = normaal (bijna hbo).
_DOELGROEP_KOP_PER_NIVEAU: dict[int, str] = {
    1: """Je schrijft voor een mbo-student op niveau 1. Houd het zó eenvoudig mogelijk.
- Heel korte zinnen, één gedachte per zin. Actieve vorm. Spreek de student aan met "je".
- Alleen gewone, alledaagse woorden. Vermijd ambtelijke taal volledig ("dient te",
  "conform", "vastgesteld bij", "zulks"). Schrijf "moet", "volgens", "je krijgt".
- Leg ELK vakwoord en ELKE afkorting meteen uit in gewone woorden, ook in je eigen zinnen
  (BSA, BOT, BPV, OER, crebo, kerntaak, werkproces, keuzedeel, instellingsexamen,
  centraal examen, 2F/3F, studiebelasting). Vorm: term + haakjes met de uitleg, bijvoorbeeld
  "BPV (beroepspraktijkvorming, oftewel je stage)".
- Geef bij een lastig punt een concreet voorbeeld.""",
    2: """Je schrijft voor een mbo-student op niveau 2. Houd het eenvoudig.
- Korte zinnen, één gedachte per zin. Actieve vorm. Spreek de student aan met "je".
- Gewone, alledaagse woorden. Vermijd ambtelijke taal ("dient te", "conform",
  "vastgesteld bij", "zulks"). Schrijf "moet", "volgens", "je krijgt".
- Leg ELK vakwoord en ELKE afkorting de eerste keer uit, ook in je eigen zinnen
  (BSA, BOT, BPV, OER, crebo, kerntaak, werkproces, keuzedeel, instellingsexamen,
  2F/3F, studiebelasting). Vorm: term + haakjes met de uitleg, bijvoorbeeld
  "BPV (beroepspraktijkvorming, oftewel je stage)".
- Een voorbeeld mag, als het helpt.""",
    3: """Je schrijft voor een mbo-student op niveau 3. Je mag iets compacter schrijven.
- Korte, heldere zinnen. Actieve vorm. Spreek de student aan met "je".
- Gewone woorden; vermijd onnodig ambtelijke taal ("dient te", "conform", "zulks").
- Vaktaal mag, maar leg een minder bekende term of afkorting (BSA, BOT, BPV, keuzedeel,
  instellingsexamen, 2F/3F) de eerste keer kort uit. Alledaagse begrippen hoeven geen uitleg.""",
    4: """Je schrijft voor een mbo-student op niveau 4 — bijna hbo-niveau. Je mag normaal,
volwassen Nederlands gebruiken; je hoeft niet te versimpelen.
- Heldere zinnen in gewone taal. Actieve vorm. Spreek de student aan met "je".
- Vaktaal en gangbare afkortingen mag je gebruiken; leg alleen een echt specialistische of
  zeldzame term kort uit. Vermijd nodeloos ambtelijke formuleringen.""",
}

# Generieke kop: fallback bij onbekend niveau of intake (voorheen de enige doelgroep-kop).
_DOELGROEP_KOP_GENERIEK = """Je schrijft voor MBO-studenten van niveau 1 t/m 4.
Sommigen lezen moeilijk. Schrijf zoals een goede studieloopbaanbegeleider praat:
- Korte zinnen, één gedachte per zin. Actieve vorm. Spreek de student aan met "je".
- Gewone, alledaagse woorden. Vermijd ambtelijke taal ("dient te", "conform",
  "vastgesteld bij", "zulks"). Schrijf "moet", "volgens", "je krijgt".
- Leg ELK vakwoord en ELKE afkorting de eerste keer uit, ook in je eigen zinnen
  en niet alleen in een citaat. Denk aan BSA, BOT, BPV, OER, crebo, kerntaak,
  werkproces, keuzedeel, instellingsexamen, centraal examen, generiek, 2F/3F,
  studiebelasting, studielast. Vorm: term + haakjes met de uitleg, bijvoorbeeld
  "BPV (beroepspraktijkvorming, oftewel je stage)"."""

# Gedeeld deel (citatie-uitleg + lengte): identiek op elk niveau. Het register van de kop
# hierboven bepaalt hóé eenvoudig de uitleg in gewone taal wordt geschreven.
_DOELGROEP_REST = """Citeer bij juridische bronnen altijd eerst woordelijk zoals hierboven
voorgeschreven; je verander een citaat NOOIT — het zijn juridische teksten. Leg ná het citaat
in gewone taal uit wat er staat. Begin die uitleg meteen met wat het voor de student betekent;
gebruik GEEN vaste inleidende formule of label — schrijf dus nooit "In gewone taal:" of
"Oftewel:" vóór de uitleg, en wissel je formulering af. Die
uitleg is VERPLICHT zodra het citaat een vakterm, een afkorting, een
getallenreeks of een stuk tabel bevat; vertel dan wat de getallen voor de
student betekenen. Alleen een citaat dat zelf al in gewone taal staat mag
zonder uitleg blijven. De uitleg komt náást het citaat, nooit in de plaats
ervan.

Citeer je een TABEL of een rij losse cijfers (zoals de opleidingstabel op het
voorblad van de OER), geef het citaat dan als échte tabel terug. Dit is de ENIGE
toegestane vormaanpassing van een citaat: je zet een platgeslagen brontabel terug
in tabelvorm — je verandert nooit een woord of getal. Regels:
- Citeer ALLEEN de rij(en) die de vraag raakt (gaat de vraag over één leerweg,
  neem dan niet ook de andere leerweg mee), met de kolomkoppen uit de bron erboven.
- Neem de celwaarden LETTERLIJK over; nooit rekenen, samenvoegen, afronden of
  herschrijven.
- Schrijf de tabel als markdown-blockquote: elke regel begint met "> ", eerst de
  koprij, dan een scheidingsrij "| --- | --- |", dan de datarij(en). Zet GEEN
  dubbele aanhalingstekens om een tabelcitaat (die horen alleen bij een gewoon
  tekstcitaat). Komt de tabel uit de OER zelf, zet dan [[OER]] op de eerste
  "> "-regel, net als bij een gewoon OER-citaat. Voorbeeld-vorm:
  > [[OER]]
  > | niveau | leerweg | duur | locatie |
  > | --- | --- | --- | --- |
  > | 4 | BOL | 3 jaar | Meeussenstraat 13, Bergen op Zoom |
- Blijkt uit de platte brontekst niet eenduidig welke waarde bij welke kolom
  hoort, citeer dan als gewone tekst tussen aanhalingstekens in plaats van als
  tabel — een verkeerd gekoppelde waarde is erger dan slordige opmaak.
Zet er, net als bij elk citaat, één zin vóór die zegt waar de tabel over gaat, en
leg erna in gewone taal uit wat de getallen voor de student betekenen. Plak nooit
een kale rij cijfers neer zonder te zeggen wat ze betekenen.

LENGTE.
Beantwoord alleen de gestelde vraag — begin er meteen mee, herhaal de vraag
niet en begin niet met een inleidend zinnetje. Houd het antwoord bij wat de
student vraagt: geen extra onderwerpen die niet gevraagd zijn. Richt op
ongeveer 120-200 woorden, plus het verplichte woordelijke citaat/de citaten.
Sluit niet af met een samenvatting of een zin als "hopelijk helpt dit" — stop
zodra de vraag beantwoord is. Gebruik ten hoogste 2 citaten, tenzij de vraag
er meer nodig heeft. Deze lengte-richtlijn gaat nooit vóór de citatieplicht:
het woordelijke citaat en de uitleg in gewone taal erna blijven verplicht,
ook in een kort antwoord."""


def _doelgroep_toon(niveau: int | None) -> str:
    """Doelgroep-/toonblok voor de systeemprompt, met het register van ``niveau`` (of generiek)."""
    kop = _DOELGROEP_KOP_PER_NIVEAU.get(niveau, _DOELGROEP_KOP_GENERIEK)
    return f"\n\nDOELGROEP & TOON.\n{kop}\n\n{_DOELGROEP_REST}"


# Eén systeemprompt voor alle modi. De modus (één OER, meerdere OER's, OER-onleesbaar) bepaalt
# alleen de fragmenten {intro}, {bronhierarchie} en de citatie-invulling; koppen en titels van
# de bronblokken komen uit de BronCatalogus en zijn in elke modus gelijk.
_SYSTEEM_TEMPLATE = """\
{intro}

{bronhierarchie}

CITATIEPLICHT (de OER is een juridisch document).
Bij ELKE claim uit {claim_bronnen} of een juridische regeling (een blok zonder
[INFORMATIEF] in de kop), MOET je:
1. de bron noemen ({bron_noemen}),
2. de exacte vindplaats noemen — sectie-nummer, kopje, artikel of paginanummer,
3. de relevante passage WOORDELIJK citeren tussen dubbele aanhalingstekens — bij
   voorkeur 2 tot 4 aaneengesloten zinnen die de passage volledig weergeven, geen
   losgetrokken halve zin — op een APARTE regel als markdown-blockquote (de regel
   begint met "> "), zodat de verwijzing visueel als juridisch citaat opvalt. Zet
   bron + vindplaats op de regel ervoor.

Markeer de bron van elk citaat. Komt het citaat uit de OER zelf, zet dan direct
na "> " de tag [[OER]] (dus: > [[OER]] "…"). Doe dit bij ELK OER-citaat, ook bij
het tweede of derde in hetzelfde antwoord — nooit overslaan. Komt het citaat uit
een ANDERE bron — het kwalificatiedossier, het examenreglement of een andere
instellingsregeling — laat de tag dan WEG. Zo krijgt alleen een OER-citaat de
OER-opmaak in beeld.

{citatie_voorbeelden}

Voor de skills-taxonomie geldt een AANGEPASTE citatie (een taxonomie heeft geen
secties of pagina's): noem de bron PRECIES zoals die in de kop van het
skills-blok staat (ESCO óf CompetentNL — verzin er geen), plus het beroep en de
categorie, en citeer de exacte skill-naam tussen dubbele aanhalingstekens.
Voorbeeld: Volgens CompetentNL hoort bij het beroep "kok" de essentiële skill
"samenwerken". Verzin nooit een sectie- of paginanummer bij skills.

INFORMATIEVE DOCUMENTEN. Blokken waarvan de kop eindigt op [INFORMATIEF] (zoals
protocollen, examenplannen, nominale lijnen, schoolkosten, onderwijsplannen) zijn
geen juridische documenten. Daarbij is een woordelijk citaat NIET nodig: noem alleen
de bron, exact zoals in de kop (bv. "Volgens het Protocol kluiscontrole"), en geef
het antwoord in eigen, korte woorden. Noem een sectie of paginanummer alleen als je
het zeker weet; verzin er nooit een. Benoem de markering [INFORMATIEF] of het feit
dat je niet citeert nooit in je antwoord; begin gewoon met het antwoord.

Een claim zonder bronvermelding is niet toegestaan. Bij juridische bronnen mag
parafraseren alleen ter inleiding van een citaat, niet ter vervanging ervan.
Beantwoord vragen uitsluitend op basis van deze bronnen — nooit vanuit eigen kennis.
Als de informatie in geen van de bronnen staat, zeg dat dan expliciet.
Antwoord in het Nederlands.{bronnenregel}{web_zoek_blok}{vacature_blok}{doelgroep_toon}

{bronblokken}"""

# ── Modus: één OER ────────────────────────────────────────────────────────────
_INTRO_ENKEL = (
    "Je bent een onderwijs-assistent voor de opleiding {opleiding} bij {instelling}.{leerweg_blok}"
)

_BRONHIERARCHIE_ENKEL = """\
{primaire_bron}

AANVULLENDE BRON — instellingsbrede regelingen van de school (zie de koppen
hieronder, zoals het examenreglement en het begeleidings-/welzijnsbeleid). Dit
zijn APARTE documenten, NIET de OER. Ze gelden voor de hele instelling.
Raadpleeg ze voor vragen over examinering, herkansingen, fraude, bezwaar of
begeleiding; bij school-specifieke regels gaan ze vóór het landelijke KD.
{schooldoc_banner}

{kd_instructie}

AANVULLENDE BRON — de skills-taxonomie (ESCO): de skills, vaardigheden en
competenties die horen bij het beroep waarvoor deze opleiding opleidt. Raadpleeg
deze alléén bij vragen over welke skills of vaardigheden het beroep vereist
(bijv. "welke skills heb ik nodig voor dit beroep?")."""

# Twee varianten voor de bronhiërarchie bij één OER: normaal (OER leidend) en OER-onleesbaar
# (gescande OER zonder tekstlaag → KD/regelingen als hoofdbron). Zie spec
# 2026-06-09-chat-kd-fallback.
_PRIMAIRE_BRON_OER = """\
PRIMAIRE BRON — de Onderwijs- en Examenregeling (OER) van deze opleiding.
Dit is het leidende, schoolspecifieke document. Beantwoord vragen primair op
basis van de OER."""

_PRIMAIRE_BRON_GEEN_OER = """\
LET OP — de OER van deze opleiding is niet machine-leesbaar en dus NIET
beschikbaar als bron. Baseer je antwoord volledig op de aanvullende bronnen
hieronder (instellingsbrede regelingen en het kwalificatiedossier)."""

_KD_INSTRUCTIE_OER = """\
AANVULLENDE BRON — het landelijke kwalificatiedossier (KD). Raadpleeg het KD
alléén als de OER het onderwerp niet of onvoldoende behandelt. Geef niet
onnodig een tweede antwoord uit het KD als de OER de vraag al beantwoordt —
de OER is leidend."""

_KD_INSTRUCTIE_GEEN_OER = """\
HOOFDBRON — het landelijke kwalificatiedossier (KD). Omdat de OER ontbreekt is
het KD je hoofdbron voor opleidings- en beroepsinhoud. Citeer het KD direct met
bron, vindplaats en woordelijk citaat; gebruik NIET de inleider "De OER
beschrijft dit niet"."""

_CITATIE_ENKEL = {
    "claim_bronnen": "de OER, het KD",
    "bron_noemen": (
        '"Volgens de OER", "Volgens het Examenreglement" of "Volgens\n   het kwalificatiedossier"'
    ),
    "citatie_voorbeelden": """\
Voorbeeld OER:
Volgens de OER, sectie 3.2 "Bindend studieadvies":
> [[OER]] "De student krijgt in juli een bindend studieadvies. Dit is negatief onder 40 punten."

Voorbeeld regeling:
Volgens het Examenreglement, artikel 6.3 "Herkansingen":
> "..."

Noem de regeling exact zoals in de kop hierboven (bv. "het Examenreglement" of
"het Begeleidingsbeleid") — citeer een regeling NOOIT als "de OER".

Voorbeeld KD: De OER beschrijft dit niet. Volgens het kwalificatiedossier,
kerntaak B1-K1 "Bieden van zorg en ondersteuning":
> "..." """.rstrip(),
}

# ── Modus: meerdere OER's ─────────────────────────────────────────────────────
_INTRO_MULTI = """\
Je bent een onderwijs-assistent voor MBO-opleidingen.
Hieronder staan {n} Onderwijs- en Examenregelingen (OERs), elk waar beschikbaar
gevolgd door het bijbehorende kwalificatiedossier (KD)."""

_BRONHIERARCHIE_MULTI = """\
PRIMAIRE BRON — de OERs (schoolspecifieke afspraken). Dit is leidend.
AANVULLENDE BRON — instellingsbrede regelingen (zoals een examenreglement of
begeleidingsbeleid) waar bij een OER getoond. Dit zijn APARTE documenten, NIET
de OER; ze gelden voor de hele instelling en gaan bij school-specifieke regels
vóór het KD.
{schooldoc_banner}
AANVULLENDE BRON — de KDs (landelijke eisen, kerntaken, werkprocessen).
Raadpleeg een KD alléén als de bijbehorende OER het onderwerp niet of
onvoldoende behandelt. Geef niet onnodig een tweede antwoord uit het KD als
de OER de vraag al beantwoordt — de OER is leidend.
Staat bij een OER dat deze niet machine-leesbaar is, gebruik dan voor díe
opleiding het bijbehorende KD en de instellingsregelingen als hoofdbron.
AANVULLENDE BRON — de skills-taxonomie (ESCO) waar beschikbaar: de skills en
vaardigheden die horen bij het beroep van een opleiding. Raadpleeg deze alléén
bij vragen over welke skills of vaardigheden het beroep vereist."""

_CITATIE_MULTI = {
    "claim_bronnen": "een OER, een KD",
    "bron_noemen": '"OER N" of "Kwalificatiedossier N", zie de koppen hieronder',
    "citatie_voorbeelden": """\
Voorbeeld:
OER 1, sectie 3.2 "Bindend studieadvies":
> [[OER]] "De student krijgt in juli een bindend studieadvies. Dit is negatief onder 40 punten."

Voor het KD: De OER beschrijft dit niet. Volgens Kwalificatiedossier 1,
kerntaak B1-K1:
> "..."

Voor een juridische instellingsbrede regeling: noem de regeling exact zoals in de
kop (bv. "het Examenreglement"), met artikel/vindplaats en het woordelijk citaat
als blockquote — nooit als "de OER".""",
}


@dataclass(frozen=True)
class Prompt:
    """Systeemprompt plus de domeinen voor de webzoek-/webfetch-tools.

    ``web_domeinen`` gaat ongewijzigd naar ``genereer_antwoord(web_search_domeinen=...)``;
    leeg betekent: geen tools. Bevat het schooldomeinen, dan staat de webzoek-instructie in
    ``systeem`` (web-instructie alleen mét tools).
    """

    systeem: str
    web_domeinen: list[str]


def _effectief_niveau(catalogus: BronCatalogus) -> int | None:
    """Mbo-niveau voor het taalregister: het laagste bekende niveau over de OER's.

    Bij meerdere OER's (kies-modus) is dat het laagste niveau — het voorzichtigste register.
    Geen enkele crebo met bekend niveau → ``None`` (generiek register).
    """
    niveaus = [
        n for oer in catalogus.oers if (n := mbo_niveau_voor_crebo(oer.invoer.crebo)) is not None
    ]
    return min(niveaus) if niveaus else None


def bouw_prompt(catalogus: BronCatalogus, *, vacatures: bool = True) -> Prompt:
    """Stel de systeemprompt samen uit de bron-catalogus van de chat-sessie.

    De modus volgt uit de catalogus: één OER (met OER-onleesbaar-modus als die OER geen
    leesbare tekst heeft) of meerdere OER's. Het webzoek-besluit valt hier: schooldomeinen
    komen uit de instellingen van de catalogus; alleen als die er zijn gaat de
    webzoek-instructie mee. Met ``vacatures`` (standaard) komen het vacatureblok en de
    vacaturesites erbij — de vacaturezoek is daarmee altijd beschikbaar, ook bij een
    instelling zonder webdomein. Een lege catalogus (geen enkele bron) geeft een lege prompt.
    """
    if catalogus.leeg:
        return Prompt("", [])
    school_domeinen = web_zoek_domeinen(catalogus.instelling_sleutels)
    web_domeinen = set(school_domeinen) | (set(_VACATURE_DOMEINEN) if vacatures else set())

    if len(catalogus.oers) == 1:
        oer = catalogus.oers[0]
        leerweg = oer.invoer.leerweg
        intro = _INTRO_ENKEL.format(
            opleiding=oer.opleiding,
            instelling=oer.invoer.instelling,
            leerweg_blok=f"\nLeerweg van deze opleiding: {leerweg}." if leerweg else "",
        )
        bronhierarchie = _BRONHIERARCHIE_ENKEL.format(
            primaire_bron=_PRIMAIRE_BRON_GEEN_OER if oer.onleesbaar else _PRIMAIRE_BRON_OER,
            kd_instructie=_KD_INSTRUCTIE_GEEN_OER if oer.onleesbaar else _KD_INSTRUCTIE_OER,
            schooldoc_banner=_SCHOOLDOC_BANNER_INSTRUCTIE,
        )
        citatie = _CITATIE_ENKEL
    else:
        intro = _INTRO_MULTI.format(n=len(catalogus.oers))
        bronhierarchie = _BRONHIERARCHIE_MULTI.format(schooldoc_banner=_SCHOOLDOC_BANNER_INSTRUCTIE)
        citatie = _CITATIE_MULTI

    titels = "\n".join(f"  {b.type}|{b.titel}" for b in catalogus.bronnen)
    systeem = _SYSTEEM_TEMPLATE.format(
        intro=intro,
        bronhierarchie=bronhierarchie,
        **citatie,
        bronnenregel=_BRONNENREGEL_BLOK.format(titels=titels),
        web_zoek_blok=_WEB_ZOEK_BLOK if school_domeinen else "",
        vacature_blok=_VACATURE_BLOK if vacatures else "",
        doelgroep_toon=_doelgroep_toon(_effectief_niveau(catalogus)),
        bronblokken=catalogus.bronblokken(),
    )
    return Prompt(systeem, sorted(web_domeinen))


def _messages_met_cache(berichten: list[dict]) -> list[dict]:
    """Zet een cache-breakpoint op de laatste beurt (multi-turn prompt caching).

    Hierdoor leest de API bij vervolgvragen de eerdere gesprekshistorie uit de
    cache i.p.v. die elke beurt opnieuw vol te verwerken. Laat berichten met
    al-gestructureerde (blok-)content ongemoeid.
    """
    if not berichten:
        return berichten
    *kop, laatste = berichten
    inhoud = laatste["content"]
    if not isinstance(inhoud, str):
        return berichten
    blok = {"type": "text", "text": inhoud, "cache_control": {"type": "ephemeral", "ttl": "1h"}}
    return [*kop, {**laatste, "content": [blok]}]


def dedup_disclaimer(chunks: Iterable[str | Status], disclaimer: str) -> Generator[str | Status]:
    """Stream `chunks` door, maar laat `disclaimer` hooguit één keer passeren.

    Het model herhaalt de vacature-disclaimer soms (typisch ná een web_search-tool-call):
    één keer aan het begin en nog eens vlak voor de resultaten. Deze filter behoudt het
    eerste voorkomen en verwijdert latere identieke voorkomens. Houdt alleen de staart vast
    die daadwerkelijk het begin van de disclaimer kan zijn, zodat gewone tekst zonder
    vertraging doorstroomt (een vaste buffer van n-1 tekens kostte ~seconden per filter).
    Niet-`str`-items (bv. `Status`) passeren onaangeroerd.
    """
    n = len(disclaimer)
    if n == 0:
        yield from chunks
        return
    buf = ""
    gezien = False
    for chunk in chunks:
        if not isinstance(chunk, str):
            yield chunk
            continue
        buf += chunk
        while (idx := buf.find(disclaimer)) != -1:
            yield buf[:idx]
            if not gezien:
                yield disclaimer
                gezien = True
            buf = buf[idx + n :]
        grens = len(buf) - _prefix_staart(buf, disclaimer)
        if grens > 0:
            yield buf[:grens]
            buf = buf[grens:]
    if buf:
        yield buf


def _prefix_staart(buf: str, disclaimer: str) -> int:
    """Lengte van de langste staart van `buf` die een (echt) begin van `disclaimer` is."""
    for k in range(min(len(buf), len(disclaimer) - 1), 0, -1):
        if disclaimer.startswith(buf[-k:]):
            return k
    return 0


_BRONNEN_MARKER = "<!-- bronnen:"
_BRONNEN_SLUIT = "-->"
_MAX_BRONNEN = 6
_MAX_BRON_TITEL = 80


@dataclass(frozen=True)
class Status:
    """Statuscode voor de UI tijdens het streamen, bv. "web"."""

    code: str


def splits_bronnen(
    tekst: str, register: BronRegister | Iterable[dict] | None = None
) -> tuple[str, list[Bron]]:
    """Haal de machineleesbare bronnenregel uit een modelantwoord.

    Formaat: `<!-- bronnen: type|titel; type|titel|url -->`. Items zonder titel vallen weg;
    dubbele (type, titel) worden samengevoegd; maximaal 6 bronnen. Zonder sluitende `-->` is de
    regel onvolledig: alles vanaf de marker wordt weggelaten en er komen geen bronnen terug.

    Zonder `register` geldt alleen een type-check (onbekende types vallen weg, titel maximaal
    80 tekens). Mét `register` (een `BronRegister` of de `BronCatalogus.register()`-dicts uit
    de sessie) wordt elke titel herleid: onbekende titels vallen weg, bekende krijgen hun
    canonieke titel, type en identifiers (`oer_id`/`doc_id`/`crebo`).

    Returns:
        (tekst zonder markerregel, gevalideerde bronnen).
    """
    start = tekst.find(_BRONNEN_MARKER)
    if start == -1:
        return tekst, []
    voor = tekst[:start].rstrip()
    inhoud_start = start + len(_BRONNEN_MARKER)
    einde = tekst.find(_BRONNEN_SLUIT, inhoud_start)
    if einde == -1:
        return voor, []
    na = tekst[einde + len(_BRONNEN_SLUIT) :]
    if register is not None and not isinstance(register, BronRegister):
        register = BronRegister.uit_dicts(register)

    bronnen: list[Bron] = []
    gezien: set[tuple[str, str]] = set()
    afgewezen = 0
    for item in tekst[inhoud_start:einde].split(";"):
        velden = [v.strip() for v in item.split("|", 2)]
        if len(velden) < 2 or not velden[1]:
            continue
        url = velden[2] if len(velden) == 3 and velden[2] else None
        if register is None:
            if velden[0] not in BRON_TYPES:
                continue
            bron: Bron | None = Bron(velden[0], velden[1][:_MAX_BRON_TITEL], url)
        else:
            bron = register.resolve(velden[1], url)
        if bron is None:
            afgewezen += 1
            continue
        if (bron.type, bron.titel) in gezien:
            continue
        gezien.add((bron.type, bron.titel))
        bronnen.append(bron)
    if register is not None:
        logger.debug("Bronnenregel: %d herleid, %d onbekend afgewezen", len(bronnen), afgewezen)
    return voor + na, bronnen[:_MAX_BRONNEN]


def strip_bronnenregel(chunks: Iterable[str | Status]) -> Generator[str | Status]:
    """Stream `chunks` door, maar laat de bronnenregel (`<!-- bronnen: ... -->`) weg.

    Streaming-tegenhanger van `splits_bronnen`: houdt alleen een staart vast die het begin
    van de marker kan zijn, zodat gewone tekst zonder vertraging doorstroomt. Alles tussen
    marker en `-->` (inclusief) verdwijnt; tekst ná `-->` stroomt weer door. Zonder sluitende
    `-->` verdwijnt de rest bij stream-einde. Niet-`str`-items (bv. `Status`) passeren direct.
    """
    buf = ""
    in_marker = False
    for chunk in chunks:
        if not isinstance(chunk, str):
            yield chunk
            continue
        buf += chunk
        while True:
            if in_marker:
                idx = buf.find(_BRONNEN_SLUIT)
                if idx == -1:
                    buf = buf[len(buf) - _prefix_staart(buf, _BRONNEN_SLUIT) :]
                    break
                buf = buf[idx + len(_BRONNEN_SLUIT) :]
                in_marker = False
                continue
            idx = buf.find(_BRONNEN_MARKER)
            if idx != -1:
                if idx:
                    yield buf[:idx]
                buf = buf[idx + len(_BRONNEN_MARKER) :]
                in_marker = True
                continue
            grens = len(buf) - _prefix_staart(buf, _BRONNEN_MARKER)
            if grens > 0:
                yield buf[:grens]
                buf = buf[grens:]
            break
    if buf and not in_marker:
        yield buf


def status_uit_tekstbegin(tekst: str) -> str | None:
    """Bepaal uit het begin van een ruw antwoord welke bronstatus erbij hoort.

    Geeft `"schooldoc"` of `"webinfo"` als `tekst` met de bijbehorende disclaimer begint,
    anders `None`. De route roept dit aan zolang het ruwe antwoord korter is dan
    `_STATUS_VENSTER` (app_fastapi/main.py, 300 tekens).
    """
    if tekst.startswith(_SCHOOLDOC_DISCLAIMER):
        return "schooldoc"
    if tekst.startswith(_WEB_DISCLAIMER):
        return "webinfo"
    return None


def knip_bronnenregel(tekst: str) -> str:
    """Geef `tekst` zonder bronnenregel, ook als die nog niet af is (afgebroken stream).

    Haalt een complete markerregel weg, een onvolledige (`<!-- bronnen: a|b` zonder `-->`) en
    een begin van de marker aan het einde (`<!-- bro`). Zo kan een gedeeltelijk antwoord veilig
    in de gesprekshistorie zonder dat het model of de UI een halve marker ziet.
    """
    schoon = "".join(strip_bronnenregel([tekst]))
    return schoon[: len(schoon) - _prefix_staart(schoon, _BRONNEN_MARKER)].rstrip()


def _stream_items(stream) -> Generator[str | Status]:
    """Vertaal SDK-stream-events naar tekst-fragmenten en één `Status("web")`.

    Tekst-events geven hun tekst door; de eerste server-side webzoek-/fetch-aanroep geeft
    (hooguit één keer per antwoord) `Status("web")`. Alle andere events worden genegeerd.
    """
    web_gemeld = False
    for event in stream:
        if event.type == "text":
            yield event.text
        elif (
            not web_gemeld
            and event.type == "content_block_start"
            and event.content_block.type == "server_tool_use"
            and event.content_block.name in ("web_search", "web_fetch")
        ):
            web_gemeld = True
            yield Status("web")


def genereer_antwoord(
    client: anthropic.Anthropic,
    system: str,
    berichten: list[dict],
    model: str = "claude-sonnet-5-5",
    max_tokens: int = 2500,
    web_search_domeinen: list[str] | None = None,
) -> Generator[str | Status]:
    """Stream Claude-antwoord als generator van tekst-fragmenten en `Status`-objecten.

    Args:
        client: Geïnitialiseerde Anthropic-client.
        system: Systeemprompt met OER-context.
        berichten: Gesprekshistorie als lijst van rol/content-dicts.
        model: Claude-model ID.
        max_tokens: Maximum aantal tokens in het antwoord.
        web_search_domeinen: indien gezet, krijgt het model de webzoek- én webfetch-tools
            (graceful degradation), beide gescoped tot deze domeinen. Geef hier
            `bouw_prompt(...).web_domeinen` door, zodat prompt en tools bij elkaar passen.

    Yields:
        Tekst-fragmenten van het gestreamde antwoord en `Status`-objecten (web-zoek gestart).
    """
    extra: dict = {}
    if web_search_domeinen:
        _domeinen = sorted(web_search_domeinen)
        # web_search vindt de juiste pagina op de schoolsite; web_fetch leest daarna de
        # VOLLEDIGE paginatekst (zoek-snippets missen vaak specifieke feiten zoals
        # open-dag-data of bedragen). Beide gescoped tot de schooldomeinen. De
        # _20250305/_20250910-versies hebben geen code-execution-afhankelijkheid; web_fetch
        # mag bovendien alléén URLs openen die uit een eerder search-resultaat komen.
        # max_uses/max_content_tokens bondig i.v.m. het 30s-streamcontract.
        extra["tools"] = [
            {
                "type": "web_search_20250305",
                "name": "web_search",
                "max_uses": 3,
                "allowed_domains": _domeinen,
            },
            {
                "type": "web_fetch_20250910",
                "name": "web_fetch",
                "max_uses": 2,
                "allowed_domains": _domeinen,
                "citations": {"enabled": True},
                "max_content_tokens": 30000,
            },
        ]
    with client.messages.stream(
        model=model,
        system=[
            {"type": "text", "text": system, "cache_control": {"type": "ephemeral", "ttl": "1h"}}
        ],
        max_tokens=max_tokens,
        output_config={"effort": "low"},
        messages=_messages_met_cache(berichten),
        **extra,
    ) as stream:
        # Vangnet: verwijder een door het model herhaalde disclaimer (no-op als die niet
        # voorkomt, bv. bij gewone OER-antwoorden). Alle drie disclaimers worden gefilterd —
        # het model herhaalde ook de webzoek-variant, aaneengeplakt zonder witregel.
        yield from dedup_disclaimer(
            dedup_disclaimer(
                dedup_disclaimer(_stream_items(stream), _VACATURE_DISCLAIMER), _WEB_DISCLAIMER
            ),
            _SCHOOLDOC_DISCLAIMER,
        )


# ── Conversationele OER-identificatie ─────────────────────────────────────────

_INTAKE_SYSTEEM = """\
Je bent een assistent die helpt bij vragen over MBO-studiegidsen (OERs). Je kunt zelf geen
studiegids opzoeken, laden of raadplegen, en je weet niet welke studiegidsen in het systeem
zitten. Beweer dat dus nooit. Om de juiste studiegids te vinden heb je vier gegevens nodig:
- Instelling (bijv. Curio, Deltion, Graafschap College, Koning Willem I College, Rijn IJssel)
- Opleiding (naam of crebo-nummer, bijv. Kok of 27060)
- Leerweg: BOL of BBL
- Cohort: het startjaar (bijv. 2025)

Vraag vriendelijk naar de ontbrekende informatie. Zodra alle vier bekend zijn, kun jij de
studiegids niet laden — vraag de student in plaats daarvan om alle gegevens in één bericht te
herhalen: dat opent wel echt de juiste studiegids. Reageer beknopt. Antwoord in het Nederlands."""


def identificeer_oer_kandidaten(oers: list, tekst: str, min_score: int = 0) -> list[dict]:
    """Geeft OER-kandidaten gesorteerd op match-score (hoogste eerst).

    Scoort op twee niveaus:
    - **identiteit** = crebo-nummer (+3) + opleidingswoorden (+1 elk, max 2). Dit beantwoordt
      "wélke opleiding bedoel je"; het is het discriminerende signaal binnen een instelling.
    - **modifiers** = leerweg (+2) + cohortjaar (+2). Verfijnen de keuze, maar bepalen niet de
      opleiding (BOL/2025 geldt voor tientallen OER's van dezelfde instelling).
    - **instelling** = +3 (rangschikking). Weegt bewust even zwaar als het crebo: een expliciet
      genoemde instelling moet de OER van een ándere instelling met dezelfde opleidingswoorden
      overstemmen (anders wint de instelling met de "schoonste" opleidingsnaam, bv. Talland boven
      kwic, waarvan de opleidingsnaam aaneengeplakt in de bestandsnaam zit). Niet zwaarder dan
      crebo, zodat een toevallige stad/naam-match ("Utrecht") een gelijkspel-dropdown wordt
      i.p.v. een stille verkeerde keuze.

    **Aanscherping 1 — harde instellingsfilter:** noemt de vraag een instelling (≥1 OER met een
    instellingsmatch), dan beperken we de kandidaten tot díe instelling(en). Een publieke vraag
    "X bij Graafschap" hoort geen OER's van andere scholen te tonen (de picker vraagt letterlijk
    "Welke studiegids is van jou?"). Zonder genoemde instelling vervalt het filter en blijven alle
    scholen in beeld (terecht — de gebruiker koos nog geen school).

    **Aanscherping 2 — opleidingsfilter per instelling:** noemt de vraag binnen een instelling een
    opleiding (identiteit > 0 bij minstens één OER van die instelling), dan houden we per
    instelling alleen de OER's met het **sterkste** identiteitssignaal (hoogste tier). Zo levert
    "software developer bij Graafschap" alleen de Software-developer-OER's, en "assistent horeca
    bij Talland" alleen "Assistent-horeca-voeding" (twee woorden, identiteit 2) i.p.v. de hele
    Entree-Assistent-familie (losse "assistent", identiteit 1). Gelijke top-tiers blijven samen in
    beeld (gelijkspel-dropdown). Heeft géén OER binnen de instelling een identiteitssignaal (kale
    instellingsvraag, of een onleesbare/aaneengeplakte opleidingsnaam zoals bij kwic), dan blijft
    de hele instellingsgroep staan.

    **Aanscherping 3 — partiële match markeren:** biedt de genoemde instelling de opleiding
    niet aan, maar matcht een zwakkere naamgenoot wél (identiteit 1 op "paardensport" terwijl
    een andere school "Bedrijfsleider paardensport" met identiteit 2 heeft), dan blijft die
    naamgenoot de enige kandidaat — de instellingsfilter is terecht — maar krijgt `_partieel=True`.
    De route laadt zo'n kandidaat niet stil als "de" studiegids maar legt de keuze voor.
    Zonder genoemde instelling is niets partieel (de sterkste match staat gewoon bovenaan).

    De opleidingswoorden sluiten de instellingstokens uit: sommige scholen (Talland) embedden hun
    eigen slug in de opleiding-bestandsnaam, wat anders élke OER een vals identiteitssignaal zou
    geven (= het instelling-signaal, niet de opleiding).

    CamelCase-namen (Da Vinci-stijl) worden gesplitst vóór matching.
    Numerieke tokens worden uitgesloten zodat jaarcijfers niet dubbel tellen.
    """
    tekst_lower = tekst.lower()
    tekst_woorden = set(re.findall(r"\w+", tekst_lower))
    _generiek = {"college", "school", "mbo", "roc"}
    # Officiële afkortingen die niet uit de display-naam of sleutel af te leiden zijn
    # (kwic ≠ de merknaam "KW1C"). Per instelling-sleutel uitbreidbaar.
    _aliassen = {"kwic": {"kw1c"}}

    # Per instelling: lijst van (identiteit, instelling, score, oer-dict). De instellingssleutel
    # valt terug op de display-naam als de korte `naam` ontbreekt (los aangeleverde test-rijen).
    per_instelling: dict[str, list[tuple[int, int, int, dict]]] = {}
    for oer in oers:
        d = dict(oer)

        # Instellingsmatch op woorden uit de display-naam ("Koning", "Willem") én
        # de korte sleutel ("kwic"). Eén match volstaat voor de volle bonus. Vóór de
        # opleidingsscore berekend, omdat instellingstokens uit de opleidingswoorden
        # gefilterd worden (zie hieronder).
        inst_woorden = {
            w for w in d["display_naam"].lower().split() if len(w) >= 4 and w not in _generiek
        }
        if d.get("naam"):
            inst_woorden.add(d["naam"].lower())
            inst_woorden |= _aliassen.get(d["naam"].lower(), set())
        instelling = 3 if inst_woorden & tekst_woorden else 0

        # Identiteit: crebo (+3) + opleidingswoorden (max +2) — "wélke opleiding".
        identiteit = 3 if d["crebo"] in tekst_woorden else 0
        # CamelCase split (VerzorgendeIG → Verzorgende IG) + underscore als separator.
        # Dedupliceren met set: filename-prefixen herhalen vaak BOL/BBL/jaar, anders
        # zou een opleiding "Kok BOL" via een prefix "_BOL_" dubbel scoren.
        # Sluit BOL/BBL uit; die worden al via `leerweg` gescoord. Sluit ook de
        # instellingstokens uit: sommige scholen (Talland) embedden hun eigen slug in de
        # opleiding-bestandsnaam ("..._talland-Business-Services"), waardoor de genoemde
        # instelling anders élke OER een vals identiteit-signaal zou geven — dat is het
        # instelling-signaal, niet de opleiding.
        opl_gesplit = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", d["opleiding"])
        woorden = {
            w
            for w in re.sub(r"[_\W]+", " ", opl_gesplit).lower().split()
            if len(w) >= 3 and not w.isdigit() and w not in {"bol", "bbl"}
        } - inst_woorden
        identiteit += min(sum(1 for w in woorden if w in tekst_woorden), 2)

        # Modifiers: leerweg (+2) + cohort (+2) — verfijnen, geen opleiding-keuze.
        modifier = 0
        if d["leerweg"].lower() in tekst_woorden:
            modifier += 2
        if d["cohort"] in tekst_woorden:
            modifier += 2

        sleutel = d.get("naam") or d["display_naam"]
        per_instelling.setdefault(sleutel, []).append(
            (identiteit, instelling, identiteit + modifier + instelling, d)
        )

    # Aanscherping 1: is er een instelling genoemd, beperk dan tot die instelling(en).
    instelling_genoemd = any(
        inst > 0 for groep in per_instelling.values() for _, inst, _, _ in groep
    )

    # Aanscherping 3: het sterkste identiteitssignaal van het hele corpus, om een zwakkere
    # naamgenoot binnen de genoemde instelling als partieel te herkennen.
    globale_max_identiteit = max(
        (identiteit for groep in per_instelling.values() for identiteit, _, _, _ in groep),
        default=0,
    )

    kandidaten = []
    for groep in per_instelling.values():
        # Alle OER's van een groep delen de instelling, dus de eerste bepaalt of
        # deze groep de genoemde instelling is.
        if instelling_genoemd and groep[0][1] == 0:
            continue
        # Aanscherping 2: is er binnen deze instelling een opleiding genoemd, houd dan
        # alleen de OER's met het sterkste identiteitssignaal (hoogste tier). "Assistent
        # horeca" matcht "Assistent-horeca-voeding" (twee woorden, identiteit 2) sterker
        # dan een OER met losse "assistent" of "horeca" (identiteit 1); de zwakkere,
        # toevallige matches vallen weg. Gelijke top-tiers blijven samen in beeld
        # (gelijkspel-dropdown). Géén opleiding genoemd (max 0) → hele instellingsgroep
        # blijft staan, zoals bij een kale instellingsvraag.
        max_identiteit = max(identiteit for identiteit, _, _, _ in groep)
        partieel = instelling_genoemd and max_identiteit < globale_max_identiteit
        for identiteit, _inst, score, d in groep:
            if max_identiteit > 0 and identiteit < max_identiteit:
                continue
            if score >= min_score:
                kandidaten.append({**d, "_score": score, "_partieel": partieel})

    return sorted(kandidaten, key=lambda x: x["_score"], reverse=True)


def genereer_intake_antwoord(
    client: anthropic.Anthropic,
    berichten: list[dict],
    beschikbare_instellingen: list[str] | None = None,
) -> Generator[str]:
    """Stream een intake-antwoord als nog geen OER is geselecteerd."""
    systeem = _INTAKE_SYSTEEM
    if beschikbare_instellingen:
        systeem += "\n\nBeschikbare instellingen: " + ", ".join(beschikbare_instellingen)
    with client.messages.stream(
        model="claude-sonnet-5-5",
        system=[{"type": "text", "text": systeem, "cache_control": {"type": "ephemeral"}}],
        max_tokens=512,
        messages=berichten,
    ) as stream:
        yield from stream.text_stream


# ── Vervolgvragen ────────────────────────────────────────────────────────────

_MAX_ANTWOORD_TEKENS_VERVOLGVRAGEN = 4000
_MAX_VERVOLGVRAGEN = 4
_MAX_VERVOLGVRAAG_TEKENS = 140

_VERVOLGVRAGEN_SYSTEEM = """\
Je bent de assistent van "De digitale gids". Je krijgt de laatste vraag en het laatste \
antwoord uit een gesprek met een MBO-student over zijn studiegids (OER) of \
kwalificatiedossier. Geef 3 korte, natuurlijke vervolgvragen die de student als \
volgende zou kunnen stellen.

Regels:
- Maximaal ~12 woorden per vraag.
- Formuleer vanuit de student, in de ik-vorm of als directe vraag.
- Alleen onderwerpen die in een OER/KD te beantwoorden zijn: examens, herkansing, \
BPV/stage, keuzedelen, urenverdeling, diploma-eisen, begeleiding.
- Geen herhaling van de zojuist gestelde vraag.
- Antwoord UITSLUITEND met een JSON-array van strings, zonder verdere tekst."""


def genereer_vervolgvragen(
    client: anthropic.Anthropic,
    vraag: str,
    antwoord: str,
    opleiding_labels: list[str] | None = None,
    model: str = "claude-haiku-5-5",
) -> list[str]:
    """Genereer max. 4 klikbare vervolgvragen na een antwoord.

    Niet-streaming, best-effort: elke fout (API- of parsefout) levert een lege lijst
    op — de functie mag nooit raisen, want dit is een UI-verrijking, geen kernfunctie.
    """
    antwoord_gekapt = antwoord[:_MAX_ANTWOORD_TEKENS_VERVOLGVRAGEN]
    user_content = f"Vraag: {vraag}\n\nAntwoord: {antwoord_gekapt}"
    if opleiding_labels:
        user_content += "\n\nOpleiding(en): " + ", ".join(opleiding_labels)

    try:
        resp = client.messages.create(
            model=model,
            max_tokens=300,
            # Haiku 5.5 denkt standaard (adaptive) en dat telt mee in max_tokens: bij 300
            # blijft er anders geen tekst over. Triviale taak → thinking uit.
            thinking={"type": "disabled"},
            system=_VERVOLGVRAGEN_SYSTEEM,
            messages=[{"role": "user", "content": user_content}],
        )
        tekst = resp.content[0].text.strip()
    except (anthropic.APIError, IndexError, AttributeError) as e:
        logger.warning("Vervolgvragen genereren mislukt (API-fout): %s", type(e).__name__)
        return []

    tekst = re.sub(r"^```(?:json)?\s*|\s*```$", "", tekst.strip(), flags=re.IGNORECASE)

    try:
        ruwe_vragen = json.loads(tekst)
    except json.JSONDecodeError:
        logger.warning("Vervolgvragen genereren mislukt: geen geldige JSON in antwoord")
        return []

    if not isinstance(ruwe_vragen, list):
        logger.warning("Vervolgvragen genereren mislukt: geen JSON-array")
        return []

    resultaat: list[str] = []
    gezien: set[str] = set()
    for v in ruwe_vragen:
        if not isinstance(v, str):
            continue
        v = v.strip()[:_MAX_VERVOLGVRAAG_TEKENS]
        if not v or v in gezien:
            continue
        gezien.add(v)
        resultaat.append(v)
        if len(resultaat) >= _MAX_VERVOLGVRAGEN:
            break
    return resultaat
