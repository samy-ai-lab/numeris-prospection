"""API Recherche d'entreprises (data.gouv.fr) : gratuite, sans clé, 7 requêtes/s.

Doc : https://recherche-entreprises.api.gouv.fr/docs/
"""
from __future__ import annotations

import time

from .http import client

BASE = "https://recherche-entreprises.api.gouv.fr/search"

# Tranches d'effectif INSEE -> effectif minimal
TRANCHES = {
    "NN": None, "00": 0, "01": 1, "02": 3, "03": 6, "11": 10, "12": 20, "21": 50, "22": 100,
    "31": 200, "32": 250, "41": 500, "42": 1000, "51": 2000, "52": 5000, "53": 10000,
}


def _csv(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [v.strip() for v in str(value).split(",") if v.strip()]


def normalize(r: dict) -> dict:
    siege = r.get("siege") or {}
    tranche = r.get("tranche_effectif_salarie") or siege.get("tranche_effectif_salarie")
    dirigeants = r.get("dirigeants") or []
    first = next((d for d in dirigeants if d.get("type_dirigeant") == "personne physique"), None)
    dirigeant = None
    if first:
        dirigeant = " ".join(x for x in [first.get("prenoms"), first.get("nom")] if x)
        if first.get("qualite"):
            dirigeant += f" ({first['qualite']})"
    naf = r.get("activite_principale") or siege.get("activite_principale")
    cp = siege.get("code_postal")
    return {
        "siren": r.get("siren"),
        "siret": siege.get("siret"),
        "name": r.get("nom_complet") or r.get("nom_raison_sociale") or "Sans nom",
        "naf": naf,
        "tranche_effectif": tranche,
        "effectif_min": TRANCHES.get(tranche or "NN"),
        "address": siege.get("adresse"),
        "code_postal": cp,
        "departement": (cp or "")[:2] or None,
        "city": siege.get("libelle_commune"),
        "dirigeant": dirigeant,
        "has_dirigeant": bool(dirigeant),
        "etat": r.get("etat_administratif"),
        "date_creation": r.get("date_creation"),
        "source": "API Recherche d'entreprises",
    }


def search(naf=None, departements=None, tranches=None, query=None, max_results=100, pause=0.16) -> list[dict]:
    params = {"per_page": 25, "etat_administratif": "A"}
    if query:
        params["q"] = query
    if _csv(naf):
        params["activite_principale"] = ",".join(_csv(naf))
    if _csv(departements):
        params["departement"] = ",".join(_csv(departements))
    if _csv(tranches):
        params["tranche_effectif_salarie"] = ",".join(_csv(tranches))
    out: list[dict] = []
    page = 1
    while len(out) < int(max_results):
        params["page"] = page
        resp = client().get(BASE, params=params)
        resp.raise_for_status()
        data = resp.json()
        results = data.get("results") or []
        out.extend(normalize(r) for r in results)
        if page >= int(data.get("total_pages") or 1) or not results:
            break
        page += 1
        time.sleep(pause)  # respecte la limite de 7 requêtes par seconde
    return out[: int(max_results)]
