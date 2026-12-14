"""Client HTTP commun aux connecteurs (injectable pour les tests)."""
from __future__ import annotations

import httpx

USER_AGENT = "NumerisProspection/1.0 (outil interne associatif)"
_client: httpx.Client | None = None


def client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(timeout=20, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
    return _client


def set_client(c: httpx.Client | None) -> None:
    """Remplace le client (tests : httpx.Client(transport=httpx.MockTransport(...)))."""
    global _client
    _client = c
