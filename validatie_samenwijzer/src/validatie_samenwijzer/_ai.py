"""Gedeelde Anthropic API-client helper."""

from os import environ

import anthropic
import httpx

APITimeoutError = anthropic.APITimeoutError

# Timeout = 30s read (bij streaming per inter-event → vangt een vastgelopen
# stream zonder een legitiem lang antwoord af te breken), 10s connect.
# max_retries=2 is de SDK-default; expliciet vastgelegd zodat het 30s-contract
# uit CLAUDE.md daadwerkelijk wordt afgedwongen (de SDK-default read is 600s).
_CLIENT_OPTS = {"timeout": httpx.Timeout(30.0, connect=10.0), "max_retries": 2}

_default_client: anthropic.Anthropic | None = None


def _workspace_headers() -> dict[str, str]:
    """Een organisatie-brede API-key (niet aan een workspace gebonden) eist per request
    een `anthropic-workspace-id`-header; een workspace-key werkt zonder. Alleen zetten
    als `ANTHROPIC_WORKSPACE_ID` is geconfigureerd."""
    workspace_id = environ.get("ANTHROPIC_WORKSPACE_ID")
    return {"anthropic-workspace-id": workspace_id} if workspace_id else {}


def _client(api_key: str | None = None) -> anthropic.Anthropic:
    """Maak een Anthropic-client aan; hergebruik de default instantie als geen sleutel opgegeven."""
    global _default_client
    opts = {**_CLIENT_OPTS, "default_headers": _workspace_headers()}
    if api_key:
        return anthropic.Anthropic(api_key=api_key, **opts)
    if _default_client is None:
        _default_client = anthropic.Anthropic(api_key=environ.get("ANTHROPIC_API_KEY"), **opts)
    return _default_client


def _reset_default_client() -> None:
    """Reset de gecachete default-client. Bedoeld voor test-isolatie."""
    global _default_client
    _default_client = None


_TRANSCRIPTIE_PROMPT = (
    "Dit plaatje komt uit een OER of studiegids van een mbo-school. Transcribeer alle tekst en "
    "tabellen in het plaatje woordelijk en volledig, zonder iets te interpreteren, samen te "
    "vatten of aan te vullen. Geef een tabel als markdown-pipetabel (met koprij), andere tekst "
    "als gewone regels. Gebruik geen HTML (dus geen <br>): staan er meerdere regels in een "
    "tabelcel, scheid ze dan met ' / '. Bevat het plaatje geen tekst of tabel (foto, logo, "
    "decoratie), antwoord dan alleen met het woord GEEN. Geef uitsluitend de transcriptie: geen "
    "inleiding, uitleg, opmerking of verbeterde tweede versie, en elke tabel precies één keer, "
    "in één keer goed."
)


def transcribeer_afbeelding(png: bytes, client: anthropic.Anthropic | None = None) -> str:
    """Transcribeer tekst/tabellen uit een plaatje met een vision-model (``GEEN`` bij decoratie)."""
    import base64

    antwoord = (client or _client()).messages.create(
        model="claude-sonnet-5-5",
        max_tokens=4000,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/png",
                            "data": base64.b64encode(png).decode(),
                        },
                    },
                    {"type": "text", "text": _TRANSCRIPTIE_PROMPT},
                ],
            }
        ],
    )
    return "".join(b.text for b in antwoord.content if b.type == "text")
