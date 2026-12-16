# Curio — ontbrekende OER's (actie richting Curio)

_Opgesteld 2026-12-15. Bevinding uit de inhoudsreconciliatie van De Digitale Gids._

## Samenvatting

Afspraak met de instellingen: **per opleiding is een OER verplicht** (en een
kwalificatiedossier). De Digitale Gids is OER-gedreven — zonder OER kan een opleiding
niet in de kiezer verschijnen en kunnen de wél geleverde documenten (examenplan,
nominale lijn) nergens aan hangen.

Voor **twee geleverde Curio-opleidingen ontbreekt de OER.** Curio leverde hiervoor wél
een examenplan en een nominale lijn (cohort 2026), maar geen OER. Daardoor zijn deze
twee opleidingen nu niet zichtbaar in de Gids.

## Welke opleidingen

| Crebo | Opleiding | Geleverd | Ontbreekt |
|-------|-----------|----------|-----------|
| 27139 | Allround medewerker facilitaire dienstverlening | Examenplan + nominale lijn (cohort 2026) | **OER** |
| 27140 | Leidinggevende facilitaire dienstverlening | Examenplan + nominale lijn (cohort 2026) | **OER** |

Ter vergelijking: voor de overige Curio-opleidingen (o.a. de Keuken-crebo's
27052–27066 en de Brood-en-banket-crebo's 27136–27138) is de OER wél geleverd en
verwerkt.

## Gevraagde actie

Curio vragen om de **OER('s) voor crebo 27139 en 27140** aan te leveren (nieuwste
geldende cohort, plus eventueel oudere cohorten die nog lopen). Zodra de OER binnen is,
verschijnen de opleidingen automatisch in de Gids bij de volgende ingest + deploy, en
koppelen de reeds aanwezige examenplannen en nominale lijnen zich eraan.

## Context (technisch)

- De reeds geleverde stukken staan al in de `documenten`-tabel maar zijn "wees-documenten"
  (geen OER-rij met dit crebo om aan te hangen).
- Zichtbaarheid wordt gedreven door `oer_documenten` + de scope-allowlist
  (`scope.py: ZICHTBARE_OPLEIDINGEN`). 27139/27140 toevoegen aan de allowlist heeft pas
  zin zodra er een OER-rij bestaat.
