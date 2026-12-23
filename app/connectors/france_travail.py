"""API Offres d'emploi de France Travail (gratuite, inscription sur francetravail.io).

Variables d'environnement : FT_CLIENT_ID, FT_CLIENT_SECRET.
Sans clé, le nœud est ignoré proprement (signalé dans le journal).
"""
from __future__ import annotations

import time
import re
import unicodedata

from . import config
from .http import client

TOKEN_URL = "https://entreprise.francetravail.fr/connexion/oauth2/access_token?realm=%2Fpartenaire"
SEARCH_URL = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"
_token: dict = {}


def configured() -> bool:
    return bool(config.get("FT_CLIENT_ID") and config.get("FT_CLIENT_SECRET"))


def reset() -> None:
    """Oublie le jeton (après un changement de clés)."""
    _token.clear()


def _get_token() -> str:
    if _token.get("value") and _token.get("exp", 0) > time.time() + 30:
        return _token["value"]
    resp = client().post(TOKEN_URL, data={
        "grant_type": "client_credentials",
        "client_id": config.get("FT_CLIENT_ID"),
        "client_secret": config.get("FT_CLIENT_SECRET"),
        "scope": "api_offresdemploiv2 o2dsoffre",
    })
    resp.raise_for_status()
    data = resp.json()
    _token.update(value=data["access_token"], exp=time.time() + int(data.get("expires_in", 1400)))
    return _token["value"]


LEGAL_FORMS = {"sas", "sarl", "sa", "eurl", "sasu", "sci", "selarl", "selas", "scp", "snc"}


def _norm(s: str | None) -> str:
    """Nom simplifié pour comparer : sans accents, ponctuation ni forme juridique."""
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    words = re.sub(r"[^a-z0-9]+", " ", s).split()
    return " ".join(w for w in words if w not in LEGAL_FORMS)


def it_offers(departements: list[str], keywords: str = "technicien informatique", max_results: int = 150) -> list[dict]:
    """Offres récentes contenant les mots-clés, dans les départements donnés."""
    headers = {"Authorization": f"Bearer {_get_token()}", "Accept": "application/json"}
    offers: list[dict] = []
    for dep in departements or [None]:
        params = {"motsCles": keywords, "range": f"0-{min(int(max_results), 149)}", "publieeDepuis": 31}
        if dep:
            params["departement"] = dep
        resp = client().get(SEARCH_URL, params=params, headers=headers)
        if resp.status_code == 204:
            continue
        resp.raise_for_status()
        for o in resp.json().get("resultats") or []:
            ent = o.get("entreprise") or {}
            offers.append({
                "intitule": o.get("intitule"),
                "date": o.get("dateCreation"),
                "entreprise": ent.get("nom"),
                "entreprise_norm": _norm(ent.get("nom")),
                "siret": ent.get("siret"),
            })
    return offers


def match(item: dict, offers: list[dict]) -> list[dict]:
    siret, siren, name = item.get("siret"), item.get("siren"), _norm(item.get("name"))
    found = []
    for o in offers:
        if (o.get("siret") and siren and str(o["siret"]).startswith(siren)) or (siret and o.get("siret") == siret):
            found.append(o)
        elif name and len(name) >= 4 and len(o.get("entreprise_norm") or "") >= 4 and (
                o["entreprise_norm"] == name or o["entreprise_norm"] in name or name in o["entreprise_norm"]):
            found.append(o)
    return found
