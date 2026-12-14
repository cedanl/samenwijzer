# Docent-sessie hardening — ontwerp

**Datum:** 2026-12-14
**Status:** ter goedkeuring
**Waarom:** test week van 2026-12-14 met docent-testers. Foute metingen zijn fataal
voor de test, dus sessie-grenzen moeten schoon zijn: geen kruisbesmetting tussen
testers op gedeelde/wisselende werkplekken, en wisselen van opleiding mag geen
gedoe zijn.

## Doelen

1. Zichtbare **Uitloggen**-knop voor de ingelogde docent.
2. **Wisselen van opleiding zonder opnieuw inloggen** (docenten met ≥2 opleidingen).
3. **Auto-logout na 15 min inactiviteit** (geen muis/toets/scroll/klik).
4. **Browser sluiten = uitgelogd** (sessie-cookie i.p.v. de huidige 14-daagse cookie).
5. **Student/mentor-login verbergen** — alleen docent kan inloggen (voorlopig, reversibel).

## Niet-doelen / anti-doelen

- **Geen** harde logout bij tab-sluiten of verversen (`beforeunload`-truc): die vuurt
  óók bij refresh/navigatie en zou testers midden in een sessie uitgooien → juist
  foute metingen. Bewust afgewezen.
- Geen wijziging aan de publieke kiezer-functionaliteit zelf.
- Geen nieuwe rollen, rechten of accounts.
- Student/mentor-login wordt **verborgen, niet verwijderd** — backend blijft intact,
  reversibel na de test.

## Keuzes (met Ed, 14-12)

- Idle-timeout: **15 minuten**.
- "Verlaten = uitloggen": **sessie-cookie + idle-timeout + knop** (betrouwbaar; geen
  onbedoeld uitloggen).

## Afwegingen (sessie-consistentie client ↔ server)

De client-timer reset op activiteit (ook stil lezen + scrollen), maar de server ziet
alleen echte requests. Puur client-side timen laat de server-sessie herbruikbaar; puur
server-TTL gooit een actieve lezer eruit. Daarom:

- **Gekozen:** client idle-timer (15 min, autoritair voor de UX-logout) **+** server-TTL
  15 min **+** lichte keepalive op activiteit, zodat client en server gelijk lopen.
- Browser dicht = sessie-cookie weg (harde backstop, onafhankelijk van JS).

## Wijzigingen

1. **`login.html`** — alleen docent: radios weg, verborgen `rol=docent`, titel/copy en
   placeholder → "Inlognaam". De link "Verder zonder inloggen" blijft (publiek is nog
   door de toegangspoort beschermd). Reversibel.
2. **Cookie** (`app_fastapi/main.py`, `SessionMiddleware`): `max_age=None` → sessie-cookie.
   Globaal effect (ook de toegangspoort-sessie): publiek voert na browser-herstart het
   algemene wachtwoord opnieuw in. Acceptabel voor de test.
3. **Server-TTL** (`app_fastapi/sessie.py`, `_TTL_SECONDEN`): 6 uur → 15 min.
4. **Keepalive-route** (`/api/ping`, POST): ververst `laatst_gebruikt`; client stuurt 'm
   throttled (max 1×/min) bij activiteit. Lichte route, geen body.
5. **Idle-timer** (client, ingelogde docent): 15 min geen activiteit → redirect naar
   `/uitloggen?reden=inactief`; landing toont melding "Je bent uitgelogd wegens
   inactiviteit". Timer reset op mousemove/keydown/scroll/klik en op elke chat-request.
6. **Uitloggen + Wissel opleiding** op de docent-landing (`index.html`) én in de
   chat-overlay. "Wissel opleiding" → `Sessie.reset()` (houdt rol/gebruiker, wist OER +
   gesprek) → terug naar de opleidingsknoppen (`#docentOpties`). Geen her-login.

## Edge / testvaliditeit

- **Tab dicht, browser open, collega opent nieuwe tab binnen 15 min** → nog ingelogd.
  Mitigatie: de oude tab is weg dus de idle-timer reset niet → na 15 min verloopt de
  server-sessie; plus instructie aan testers om op **Uitloggen** te klikken bij
  weglopen. Restrisico expliciet benoemd (niet 100% dicht te timmeren zonder refresh
  te breken).
- Alle wijzigingen aan sessie/cookie/paden → **UI-smoke verplicht** (CLAUDE.md).

## Reversibel na de test

Punt 5 (student/mentor verbergen) en eventueel punten 2–4 (cookie/TTL terug naar ruim)
zijn één-voor-één terug te draaien; backend-routes voor student/mentor blijven bestaan.
