# Ontwerp — niveau-afgestemd taalregister in de chat

Datum: 2026-12-08 · Status: ter goedkeuring · Scope: `validatie_samenwijzer/` (digitale-gids)

## Intentie & waarom

Chatantwoorden moeten in taalregister meebewegen met het MBO-niveau (1 t/m 4) van de
gekozen opleiding, zodat elke student een antwoord krijgt dat bij zijn leesniveau past.
Niveau 1 = eenvoudigst, niveau 4 ≈ bijna hbo (normaal volwassen taalgebruik). Het register
loopt langzaam op van 1 naar 4.

Het niveau volgt uit de **gekozen opleiding** (crebo). Elke crebo heeft precies één
officieel niveau.

## Wat verandert er in het antwoord

Alleen het **taalregister** schuift mee, op twee plekken:
1. **Het eigen taalgebruik** van de assistent (zinslengte, woordkeus, hoeveel vakwoorden
   worden uitgelegd, voorbeelden).
2. **De "In gewone taal:"-vertaling** ná een OER-/juridisch citaat.

De inhoud, de feiten en het **woordelijke citaat blijven onaangetast** — dat zijn juridische
teksten. Alleen de uitleg eromheen wordt eenvoudiger of normaler.

### Register per niveau (mijn invulling — corrigeer bij review)

| Niveau | Register |
|---|---|
| 1 | erg simpel — kortste zinnen, één gedachte per zin, elk vakwoord uitleggen, veel voorbeelden |
| 2 | erg simpel, net iets rijker dan 1 |
| 3 | iets ingewikkelder — mag compacter, minder uitleg |
| 4 | normaal — gewone volwassen taal (bijna hbo), uitleg alleen bij echt jargon |

Vier losse blokken, één per niveau, zodat het register "langzaam oploopt". 1 en 2 liggen
dicht bij elkaar.

## Goals / non-goals / anti-goals

- **Goal:** deterministisch, testbaar niveau-register in de systeemprompt; onbekend niveau valt
  terug op het huidige generieke blok (geen regressie).
- **Non-goal:** inhoudelijke diepgang per niveau aanpassen; het antwoord blijft feitelijk gelijk.
- **Non-goal:** niveau afleiden uit vrije tekst of per-rol gedrag.
- **Anti-goal:** het woordelijke citaat veranderen of inkorten per niveau. Dat is een bug.

## Besluiten (door Ed)

- **Aanpak B** (deterministische lookup), niet prompt-only of DB-kolom.
- **Meerdere OER's** (kies-modus / multi): neem het **laagste** niveau van de getoonde OER's.
- **Geen rol-vertakking:** niveau-afstemming geldt uniform (publiek/student/mentor). De rol is
  technisch bekend (`laad_context(niveau=...)` = zichtbaarheid), maar wordt bewust niet gebruikt
  voor registerkeuze.
- **Onbekend niveau** (crebo niet in de lijst, 26% van de OER-crebo's) **of intake-modus** →
  huidig generiek blok (`_DOELGROEP_TOON`).

## Aanpak (B) — vergeleken alternatieven

- **A. Prompt-only** (model leest niveau uit KD/OER-tekst): niet-deterministisch, leest
  multi-profiel-KD-tabellen vaak fout, niet te unit-testen. Afgevallen.
- **B. Deterministische lookup** (gekozen): crebo → niveau-asset, niveau in de prompt, register
  gekozen in `bouw_prompt`. Testbaar, raakt ingest niet.
- **C. DB-kolom bij ingest**: triggert parser-sync (`ingest.py` ↔ `oer_parsing.py`) + migratie +
  re-ingest + redeploy voor hetzelfde resultaat als B. Afgevallen.

## Hoe (de delen die vastliggen)

1. **Data-asset** `data/mbo_niveaus.json` (crebo → niveau 1-4), gecommit, zelfde patroon als
   `data/opleidingsnamen.json`. Bron: `crebolijst.xlsx` kolommen `Opleidingscode` + `Niveau`
   (445 crebo's, elk precies één niveau; 0 ambiguïteit gemeten). Build via
   `scripts/build_opleidingsnamen.py` uitbreiden óf een klein eigen script — builderkeuze.
2. **Loader** in `opleiding.py`: `mbo_niveau_voor_crebo(crebo) -> int | None` (pad via env,
   zoals `laad_crebo_namen`; ontbreekt het bestand of de crebo → `None`). Naam bewust
   `mbo_niveau`, niet `niveau` — `niveau` betekent al zichtbaarheid in `db.py`/`documenten.py`;
   een botsing daar is een echte bug.
3. **`chat.py`**: vier register-varianten van `_DOELGROEP_TOON` (`_DOELGROEP_TOON_N1..N4`) plus
   het bestaande generieke blok als fallback. `bouw_prompt` leidt het effectieve niveau af uit
   de crebo's van `catalogus.oers` (laagste bekende niveau; geen enkele bekend → generiek) en
   kiest het register-blok. Niveau blijft in de systeemprompt (deterministisch per catalogus →
   prompt-cache blijft geldig).
4. **Intake** (`_INTAKE_SYSTEEM`): ongemoeid — daar is nog geen opleiding gekozen.

## Vaste randvoorwaarden

- Woordelijk citaat identiek op elk niveau; alleen de uitleg eromheen schuift.
- Citatieplicht, bronvermelding en lengterichtlijn blijven gelden.
- `ingest.py` / DB / deploy worden niet geraakt.

## Wat aan de builder is

- Precieze prompt-tekst van de vier register-blokken (binnen de tabel hierboven).
- Asset bouwen in `build_opleidingsnamen.py` of apart script.
- Exacte plek/vorm van de niveaukeuze in `bouw_prompt`.

## Succescriterium

- Unit-tests op `bouw_prompt`: prompt bij niveau 1 bevat blok N1, bij niveau 4 blok N4, bij
  onbekend/meerdere-verschillende het generieke/laagste blok.
- Unit-test op `mbo_niveau_voor_crebo` (bekend, onbekend, ontbrekend bestand).
- Eén live vergelijking: dezelfde vraag op een niveau-1-OER vs een niveau-4-OER toont zichtbaar
  verschillend register, met identiek citaat.
