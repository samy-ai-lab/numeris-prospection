"""API Google Places (Text Search, nouvelle version). Clé : GOOGLE_PLACES_KEY.

Sert à trouver le standard téléphonique et le site d'une entreprise.
"""
from __future__ import annotations

from . import config
from .http import client

URL = "https://places.googleapis.com/v1/places:searchText"
FIELDS = "places.displayName,places.nationalPhoneNumber,places.websiteUri,places.rating,places.userRatingCount"


def configured() -> bool:
    return bool(config.get("GOOGLE_PLACES_KEY"))


def lookup(name: str, city: str | None) -> dict | None:
    resp = client().post(
        URL,
        json={"textQuery": f"{name} {city or ''}".strip(), "languageCode": "fr", "regionCode": "FR"},
        headers={"X-Goog-Api-Key": config.get("GOOGLE_PLACES_KEY") or "", "X-Goog-FieldMask": FIELDS},
    )
    resp.raise_for_status()
    places = resp.json().get("places") or []
    if not places:
        return None
    p = places[0]
    return {
        "phone": p.get("nationalPhoneNumber"),
        "website": p.get("websiteUri"),
        "rating": p.get("rating"),
        "reviews": p.get("userRatingCount"),
    }
