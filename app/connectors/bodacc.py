"""Annonces légales BODACC (DILA, plateforme Opendatasoft) : gratuites, sans clé.

Sert de « déclencheur » : création, déménagement, vente récente.
"""
from __future__ import annotations

from datetime import date, timedelta

from .http import client

BASE = "https://bodacc-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/annonces-commerciales/records"


def recent_events(siren: str, months: int = 6) -> list[dict]:
    if not siren:
        return []
    since = (date.today() - timedelta(days=30 * int(months))).isoformat()
    params = {
        "where": f'registre like "{siren}" and dateparution >= date\'{since}\'',
        "order_by": "dateparution desc",
        "limit": 20,
    }
    resp = client().get(BASE, params=params)
    resp.raise_for_status()
    events = []
    for r in resp.json().get("results") or []:
        events.append({
            "date": r.get("dateparution"),
            "type": r.get("familleavis_lib") or r.get("familleavis"),
            "detail": (r.get("modificationsgenerales") or r.get("acte") or "")[:300] if isinstance(r.get("modificationsgenerales") or r.get("acte"), str) else None,
        })
    return events
