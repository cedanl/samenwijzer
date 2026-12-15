# Leverings-reconciliatie (sluitend, hash-gebaseerd)

Datum: 2026-12-15 · Status: plan vastgelegd (fase 1 = rapport)

## Context

Instellingen leveren per opleiding documenten aan (verplicht: OER + KD; vrij: statuten,
examenplannen, protocollen, begeleidingsinfo…). We willen per levering zwart-op-wit zien
wat daadwerkelijk als **doorzoekbare bron in de Gids** is beland — niet alleen "op schijf".
Dit is tevens de basis voor de latere Box-webhook-werkwijze (instelling muteert → seintje →
wij verwerken).

Aanleiding: ad-hoc checks lieten zien dat alle OER's leesbaar zijn, maar 16 in-scope
Curio-opleidingen (herziene 27xxx-structuur) géén KD hebben.

## Vastgelegde ontwerpbeslissingen

1. **Vergelijkingsbasis = raw-byte SHA256.** Empirisch bewezen robuust, óók voor hernoemde
   bestanden (hernoemen behoudt bytes; één levering → meerdere crebo-rijen matcht ook).
   Deterministisch, geen markitdown op untrusted leveringsbestanden nodig.
2. **"Streng verwerkt" = wat de chat echt leest.** Voor documenten: een rij in de
   `documenten`-tabel (níet `instelling_documenten` — die is legacy, chat leest 'm niet) wiens
   bronbestand via de echte loader **niet-lege tekst** oplevert. `geindexeerd=1` is in deze repo
   een gedocumenteerd vals signaal en telt dus niet als bewijs.
3. **Read-only.** We schrijven GEEN byte-hash in `content_hash`: die kolom bevat de
   whitespace-genormaliseerde *tekst*-hash voor upstream-wijzigingsdetectie (`gewijzigde_oers`).
   Byte-hashes daarin zouden elke OER "gewijzigd" laten lijken. Het rapport muteert niets.
4. **KD's kunnen niet byte-gekoppeld worden** (geen DB-rij; komen uit
   `kwalificatiedossiers/pdfs/<crebo>.md` via `kies_kd_pad`, alleen `.md`, géén PDF-fallback).
   Daarom een aparte **per-crebo-sectie**: voor elke crebo met een geleverde OER → OER laadbaar
   ja/nee én KD laadbaar ja/nee. Dat is precies de OER+KD-verplichting.

## Rapportvorm (`python -m validatie_samenwijzer.reconciliatie <leveringsmap>`)

Per instelling (map → DB-instelling via bestaande key-mapping):

- **Documentreconciliatie** (op byte-hash, gededupliceerd op hash). Vier toestanden per
  geleverd bestand:
  - `gekoppeld` — bytes matchen een bestand dat (via stem/sibling) aan een chat-leesbare
    `documenten`/OER-rij hangt;
  - `alleen gearchiveerd` — bytes in de boom (bv. `_bronmateriaal/`) maar niet live gelezen;
  - `ontbreekt` — bytes nergens in de boom;
  - `bewust uitgesloten` — allowlist (project-admin-xlsx, PII-namenlijsten).
- **Onderwijsdekking per crebo**: OER laadbaar? KD laadbaar? (de harde OER+KD-check)

Robuustheid: `load_dotenv()` (zoals `watcher.py`), en hard falen als `OEREN_PAD` of `kd_map()`
niet bestaat (voorkomt het eerdere stille 0/31). "Verweesde" DB-rijen: alleen in-scope tonen,
anders verdrinkt het signaal in het scraped corpus.

## Stappen (TDD)

1. Pure kern-functie `byte_hash(pad)` + `reconcilieer(levering, oeren, conn)` → dataklasse met
   de vier toestanden + crebo-dekking. **Verify:** unit-tests op `tmp_path`-bomen + conftest-DB.
2. Allowlist "bewust uitgesloten" + hash-dedup. **Verify:** test met dubbel-geleverd bestand.
3. `__main__` + nette tekst/markdown-uitvoer. **Verify:** handmatige run op de echte
   leveringsmap; ruff + pytest lokaal groen.

## Niet in fase 1 (expliciet uitgesteld)

- Box-webhook-pijplijn (fase 2).
- `content_hash` vullen/backfill.
- De ontbrekende KD's daadwerkelijk toevoegen (apart traject; zie hieronder).

## Apart: ontbrekende KD's toevoegen (los van dit rapport)

16 Curio-27xxx + ~11 overige crebo's missen `<crebo>.md`. Voorkeur volgens invariant
("landelijk KD is canoniek, nooit overschrijven met instellingsvariant"): de
SBB-download/convert-pijplijn (`download_kwalificatiedossiers.py` / `kd_bundel`) uitbreiden met
de nieuwe crebo's, i.p.v. de instellings-PDF promoveren. Het KD-deel van dit rapport dient dan
als verificatie.
