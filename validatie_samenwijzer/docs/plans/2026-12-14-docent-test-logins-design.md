# Ontwerp — test-logins voor LLB/docenten met directe OER-landing

Status: **concept, ter goedkeuring** · 2026-12-14 · subproject `validatie_samenwijzer`

## Intentie & waarom
Later deze week een gerichte test met uitgenodigde **LLB-ers/docenten** van de vijf scope-instellingen
(Deltion, Curio, Koning Willem I College, Graafschap, Rijn IJssel). Zij moeten met een persoonlijke
login **direct in de OER-chat van hun eigen opleiding(en)** komen — zonder de kiezer-cascade, met
dezelfde look als de publieke route. Doel: drempelloze evaluatie van de gids per opleiding.

## Goals
- Persoonlijke login per uitgenodigde docent, gekoppeld aan diens opleiding(en).
- Na inlog: **1 opleiding → direct de OER-chat**; **≥2 opleidingen → eerst een opleiding-kiezer
  (knoppen), dan de chat**.
- Zelfde chat-ervaring als de publieke flow (de overlay op `/`).
- Een **"Inloggen"-knop op de publieke landingspagina**.

## Non-goals
- Geen studenten in deze ronde (lijst is uitsluitend LLB/docenten + observers).
- Geen mentor-/studentoverzicht-dashboard voor deze testers — puur OER-chat.
- Geen wijziging aan de scope-allowlist of aan het rollen-/rechtenmodel.
- Observers (geen opleiding) krijgen **geen** eigen login; zij gebruiken de standaard toegang +
  publieke kiezer.

## Anti-goals (dit mag niet gebeuren)
- Echte namen/mailadressen in de repo of git.
- Een tester die na inlog een **lege of niet-in-scope** OER-context krijgt.
- De bestaande publieke kiezer-flow of de algemene toegangspoort breken.

## Constraints
- Twee wachtwoord-lagen blijven: algemene toegangspoort (`ALGEMEEN_WACHTWOORD`) + persoonlijke login.
  Testers krijgen dus beide.
- `mentor_oer` is al veel-op-veel → gebruikt voor multi-opleiding-koppeling. Mentor-login laadt nu
  géén OER-context; dat wordt toegevoegd (zonder het studentpad te breken).
- Scope-allowlist (`SCOPE_ACTIEF`) filtert OER's → alle gekoppelde OER's moeten in-scope zijn
  (nieuwste cohort per `(instelling, crebo)`).
- **Koppel-regels:** verschillende opleidingen → alle, met kiezer; **dezelfde opleiding onder twee
  crebo's → alleen het nieuwste crebo**.
- `seed_bulk` wist alle accounts → provisioning draait **additief ná de seed**.
- DB zit in het Fly-image → nieuwe accounts vergen **één redeploy**.
- Geen business logic in `app_fastapi/`; DB alleen via `db.py`.

## Approaches
- **A — hergebruik de publieke pagina `/` (gekozen).** Login zet de gekoppelde OER-set in de sessie
  en redirect naar `/`. `/` herkent een ingelogde docent: 1 OER → open de chat-overlay meteen; ≥2 →
  vervang de kiezer-cascade door een "jouw opleidingen"-knoppenrij → keuze laadt die OER → overlay.
  Anoniem/observer → de gewone cascade. *Exact dezelfde chat-look, maximaal hergebruik, één pagina.*
- **B — aparte docenten-pagina (afgewezen).** Extra scherm, en voor de publieke look toch dezelfde
  overlay nodig.
- **C — student-accounts met één vaste OER via `/student` (afgewezen).** Geen multi-opleiding-kiezer,
  en de soberdere `/student`-look i.p.v. de publieke overlay.

## Besloten onderdelen (het "hoe")
- Accounts = **mentor-type** (LLB), gekoppeld via `mentor_oer` aan 1+ in-scope OER's.
- Inlog-knop op `/` → link naar het bestaande `/login`.
- Login-redirect: docent → `/` (niet `/mentor`), met de OER-set in de sessie.
- `/`-gedrag: ingelogde docent, 1 OER → overlay open; ≥2 → opleiding-knoppen (hergebruik bestaande
  kiezer-styling) → laden zoals `/api/kies` → overlay.
- Provisioning-script in `scripts/`: maakt docent-accounts + `mentor_oer`-koppelingen uit een
  **externe, niet-getrackte** mapping; neutrale handles (`curio-keuken-1`, …); gedeeld wachtwoord
  `Welkom123`.
- Koppel-logica: in-scope + nieuwste cohort per crebo; de externe mapping is leidend en het script
  koppelt **alle** opgegeven in-scope crebo's — geen naam-gebaseerde samenvoeging. Alleen wanneer
  één opleiding écht hernummerd is (twee crebo's, zelfde opleiding) houdt scope het nieuwste cohort aan.

## Roster (handles volgen een schema — echte namen alleen in de externe mapping)
Handle-schema: `VoornaamAchternaam.Instellingsnaam` (tussenvoegsels klein, geen spaties,
hoofdlettergevoelig), met instelling-suffixen `DeltionCollege`, `Curio`, `KWIC`, `GraafschapCollege`.
De concrete naam→handle-koppeling staat uitsluitend in de externe, niet-getrackte mapping (zie
anti-goals). Per instelling:

| Instelling | Aantal | Koppeling |
|---|---|---|
| Deltion | 1 | 25655 Verpleegkunde |
| Deltion | 2 | Pedagogisch Werk — beide crebo's {23285, 25696} (twee knoppen) |
| Curio | 1 | bakker-cluster (crebo nog kiezen) |
| Curio | 2 | kok-cluster (crebo nog kiezen) |
| KWIC | 3 | {25122, 25779} (twee knoppen) |
| Graafschap | 1 | ICT óf mediavormgeving (nog kiezen) |

Observers (geen login): zes personen zonder opleiding (projectteam SamenWijzer + SURF). Hun namen
staan uitsluitend in de externe, niet-getrackte mapping — bewust niet in de repo (zie anti-goals).

## Bepaalde crebo-keuzes + smoke-uitkomst

**Crebo-keuzes** (bepaald uit de lokale `data/validatie.db`; nog te verifiëren tegen de prod-DB vóór uitrol):
- **Deltion Pedagogisch Werk** = twee opleidingen, beide koppelen: crebo 25696 (Pedagogisch medewerker kinderopvang, niveau 3) én crebo 23285 (niveau-4-tak: Gespecialiseerd pedagogisch medewerker 25697 + Onderwijsassistent 25698, samen in één OER-document). Verschillende opleidingen onder één kwalificatiedossier, geen dubbeling (SBB-bevestigd).
- **Deltion Verpleegkunde** = crebo 25655 (Mbo-Verpleegkundige), in-scope, BOL + BBL 2025.
- **KWIC**: twee in-scope opleidingen, 25122 (Werkvoorbereider fabricage, BBL) en 25779 (Persoonlijk begeleider maatschappelijke zorg, BOL). Docenten die mogen kiezen krijgen beide gekoppeld (twee knoppen).
- **Graafschap Mediavormgever**: twee crebo's voor dezelfde opleiding (25633 cohort 2025, 27110 cohort 2026). Alleen de nieuwste (27110) wordt gekoppeld; dit is het geval waarvoor de "nieuwste per crebo"-cohortregel bedoeld is.
- **Curio (Brood en Banket / Keuken)** en **Graafschap (ICT)** blijven cluster-keuzes die per docent in de externe mapping worden vastgelegd:
  - Bakker-cluster in-scope: 25614, 25797, 27136, 27137, 27138.
  - Kok-cluster in-scope: 27060 (kok), 27062 (zelfstandig werkend kok), 27065 (leidinggevende keuken).
  - Graafschap ICT in-scope: 25998, 25999, 27015, 27016.

**Belangrijke regel (vastgelegd):** de externe mapping is leidend. Het provisioning-script koppelt **alle** opgegeven in-scope crebo's per handle; er is **geen** naam-gebaseerde samenvoeging. Die zou verschillende opleidingen met dezelfde naam ten onrechte samenvoegen (bv. Rijn IJssel 27015 vs 27016). Scope houdt alleen per crebo het nieuwste cohort aan.

**UI-smoke (verplicht): uitgevoerd, 13/13 groen.** Headless Chromium tegen een kopie van de lokale DB (dev-DB onaangeraakt), `SCOPE_ACTIEF=1`. Geverifieerd:
- (a) Publiek: kiezer-cascade + inlog-knop zichtbaar, vraagveld op slot.
- (b) Docent met 1 opleiding: precies 1 knop (gekozen), vraagveld meteen open.
- (c) 1 opleiding: vraag stellen → `/api/kies` 200 (scope-poort) → chat-overlay opent.
- (d) Docent met 2 opleidingen: 2 knoppen, vraagveld op slot; klik → open + precies 1 gekozen.

De AI-call `/api/chat` was in de smoke geblokkeerd. Echte chat-antwoorden moeten nog end-to-end bevestigd worden na deploy, met een echt geïndexeerd in-scope OER.

**Nog te doen vóór uitrol (buiten dit plan):**
- Externe naam→handle-mapping invullen (PII, buiten de repo).
- Verificatie tegen de prod-DB.
- Één Fly-redeploy (de DB zit in het image).
