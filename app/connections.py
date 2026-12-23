"""Page Connexions : les « briques » externes, leurs clés et leurs tests.

Les clés sont stockées chiffrées dans la table settings (clé dérivée de NUMERIS_SECRET).
Elles sont transmises au PC de nuit avec le travail à faire : rien à recopier à la main.
"""
from __future__ import annotations

import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken

from . import db
from .connectors import bodacc, config, france_travail, places, sirene, website

# ------------------------------------------------------------------ catalogue
SERVICES = [
    {
        "id": "sirene", "name": "Annuaire des entreprises", "by": "État (data.gouv.fr)", "icon": "building",
        "price": "Gratuit, sans clé", "what": "Trouve les entreprises par secteur, département et taille, avec le dirigeant officiel.",
        "used_by": ["Source : annuaire officiel", "Source : sosies des anciens clients"],
        "link": "https://recherche-entreprises.api.gouv.fr/docs/", "fields": [], "steps": [],
    },
    {
        "id": "bodacc", "name": "Annonces légales (BODACC)", "by": "DILA", "icon": "file",
        "price": "Gratuit, sans clé", "what": "Repère les créations, déménagements et ventes récentes : de bons moments pour appeler.",
        "used_by": ["Annonces légales (BODACC)"],
        "link": "https://bodacc-datadila.opendatasoft.com/explore/dataset/annonces-commerciales/", "fields": [], "steps": [],
    },
    {
        "id": "website", "name": "Lecture des sites web", "by": "Sur le PC de nuit", "icon": "globe",
        "price": "Gratuit", "what": "Lit l'accueil, la page contact et les mentions légales : standard, email générique, informaticien visible, outils utilisés.",
        "used_by": ["Lire le site web", "Trouver le site web"], "link": None,
        "fields": [
            {"key": "WEBSITE_RESPECT_ROBOTS", "label": "Respecter robots.txt", "kind": "bool", "default": "1",
             "help": "Recommandé : on ne lit pas les pages qu'un site demande de ne pas lire."},
            {"key": "WEBSITE_MAX_PAGES", "label": "Pages lues par site", "kind": "number", "default": "4"},
            {"key": "WEBSITE_PAUSE", "label": "Pause entre deux pages (secondes)", "kind": "number", "default": "1"},
        ],
        "steps": [],
    },
    {
        "id": "france_travail", "name": "Offres d'emploi France Travail", "by": "France Travail", "icon": "users",
        "price": "Gratuit, sur demande d'accès", "what": "Repère les entreprises qui recrutent un technicien informatique : notre meilleur signal.",
        "used_by": ["Offres d'emploi (France Travail)"], "link": "https://francetravail.io/data/api/offres-emploi",
        "fields": [
            {"key": "FT_CLIENT_ID", "label": "Identifiant client", "kind": "text"},
            {"key": "FT_CLIENT_SECRET", "label": "Clé secrète", "kind": "secret"},
        ],
        "steps": [
            "Crée un compte sur francetravail.io (bouton « Se connecter », espace partenaire).",
            "Dans « Mes applications », clique sur « Créer une application » et donne-lui un nom (ex. Numeris Prospection).",
            "L'API « Offres d'emploi v2 » est en accès restreint : sur sa page (bouton « Ouvrir le site »), remplis la demande d'accès pour ton application. France Travail l'étudie avant de l'activer (compte quelques jours).",
            "Une fois l'accès accordé, vérifie que l'API apparaît bien dans ton application.",
            "Copie l'identifiant client et la clé secrète, colle-les ici puis clique sur Tester.",
        ],
    },
    {
        "id": "google_places", "name": "Google Places", "by": "Google Maps Platform", "icon": "pin",
        "price": "1 000 recherches gratuites par mois, puis payant",
        "what": "Trouve le standard téléphonique, le site web et la note Google d'une entreprise.",
        "used_by": ["Google Places"], "link": "https://console.cloud.google.com/google/maps-apis/start",
        "fields": [{"key": "GOOGLE_PLACES_KEY", "label": "Clé d'API", "kind": "secret"}],
        "steps": [
            "Ouvre la console Google Cloud et crée un projet « Numeris Prospection ».",
            "Active « Places API (New) » dans la bibliothèque d'API (une carte bancaire est demandée, rien n'est prélevé sous le quota gratuit).",
            "Dans « Identifiants », crée une clé d'API et restreins-la à « Places API (New) ».",
            "Dans « Quotas », limite la recherche à 30 requêtes par jour pour rester gratuit. Colle la clé ici puis clique sur Tester.",
        ],
    },
    {
        "id": "ollama", "name": "IA locale (Ollama)", "by": "Sur le PC de nuit", "icon": "sparkles",
        "price": "Gratuit, tourne sur ton ordinateur",
        "what": "Qualifie les entreprises, écrit le speech et la fiche résumé. Rien ne sort de l'ordinateur.",
        "used_by": ["IA : qualifier et préparer le speech", "IA : écrire la fiche résumé", "Fiches résumé de la nuit"],
        "link": "https://ollama.com/download",
        "fields": [
            {"key": "OLLAMA_MODEL", "label": "Modèle", "kind": "model", "default": "qwen2.5:7b"},
            {"key": "OLLAMA_URL", "label": "Adresse d'Ollama sur le PC", "kind": "text", "default": "http://localhost:11434"},
        ],
        "steps": [],
    },
]
BY_ID = {s["id"]: s for s in SERVICES}
SECRET_KINDS = {"secret"}

from .connectors.ollama import MODELS, recommend_model  # noqa: E402,F401  (catalogue partagé avec le PC)


# ------------------------------------------------------------------ chiffrement
def _fernet(conn) -> Fernet:
    secret = os.environ.get("NUMERIS_SECRET") or db.get_setting(conn, "session_secret") or "numeris"
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(("connexions:" + secret).encode()).digest()))


def _all_fields() -> dict:
    return {f["key"]: f for s in SERVICES for f in s["fields"]}


def values(conn, with_env: bool = True) -> dict:
    """Toutes les valeurs (déchiffrées). Les variables d'environnement servent de secours."""
    stored = db.get_setting(conn, "connections", {}) or {}
    out = {}
    f = _fernet(conn)
    for key, field in _all_fields().items():
        v = stored.get(key)
        if v and field["kind"] in SECRET_KINDS:
            try:
                v = f.decrypt(v.encode()).decode()
            except InvalidToken:
                v = None
        if not v and with_env:
            v = os.environ.get(key)
        if not v and field.get("default") is not None:
            v = field["default"]
        if v not in (None, ""):
            out[key] = v
    return out


def save(conn, service_id: str, form: dict) -> None:
    stored = dict(db.get_setting(conn, "connections", {}) or {})
    f = _fernet(conn)
    for field in BY_ID[service_id]["fields"]:
        key = field["key"]
        if field["kind"] == "bool":
            stored[key] = "1" if form.get(key) else "0"
            continue
        v = (form.get(key) or "").strip()
        if field["kind"] in SECRET_KINDS:
            if v == "" and form.get(f"{key}__clear"):
                stored.pop(key, None)
            elif v:                       # champ vide = on garde l'ancienne clé
                stored[key] = f.encrypt(v.encode()).decode()
        elif v:
            stored[key] = v
        else:
            stored.pop(key, None)
    db.set_setting(conn, "connections", stored)
    if service_id == "france_travail":
        france_travail.reset()


def masked(value: str | None) -> str:
    if not value:
        return ""
    return "•" * 8 + value[-4:] if len(value) > 6 else "•" * len(value)


def status(conn, service_id: str, vals: dict | None = None) -> str:
    """ready (prêt), missing (clé à ajouter) ou local (dépend du PC)."""
    vals = values(conn) if vals is None else vals
    s = BY_ID[service_id]
    if service_id == "ollama":
        return "local"
    needed = [f["key"] for f in s["fields"] if f["kind"] in ("text", "secret")]
    return "ready" if all(vals.get(k) for k in needed) else "missing"


# ------------------------------------------------------------------ tests (depuis le serveur)
def run_test(conn, service_id: str, arg: str = "") -> dict:
    """Teste un connecteur avec les valeurs enregistrées. Retourne {ok, message}."""
    config.set_values(values(conn))
    try:
        if service_id == "sirene":
            res = sirene.search("69.20Z", "75", None, None, 3)
            return {"ok": bool(res), "message": f"Ça marche : {len(res)} cabinets comptables trouvés à Paris, par exemple {res[0]['name'] if res else '-'}."}
        if service_id == "bodacc":
            res = bodacc.recent_events(arg.strip() or "552100554", 24)
            return {"ok": True, "message": f"Ça marche : {len(res)} annonce(s) récente(s) trouvée(s) pour le SIREN testé."}
        if service_id == "france_travail":
            if not france_travail.configured():
                return {"ok": False, "message": "Ajoute d'abord l'identifiant client et la clé secrète."}
            france_travail.reset()
            offers = france_travail.it_offers(["75"], "technicien informatique", 20)
            return {"ok": True, "message": f"Ça marche : {len(offers)} offres de technicien informatique à Paris ce mois-ci."}
        if service_id == "google_places":
            if not places.configured():
                return {"ok": False, "message": "Ajoute d'abord la clé d'API."}
            info = places.lookup("ISEP Notre-Dame-des-Champs", "Paris")
            return {"ok": bool(info), "message": "Ça marche : fiche Google trouvée (" + (info or {}).get("phone", "sans téléphone") + ")." if info else "La clé répond mais aucun lieu n'a été trouvé."}
        if service_id == "website":
            url = arg.strip() or "https://www.isep.fr"
            info = website.analyze(url, 2000, pause=0)
            if info.get("robots_blocked"):
                return {"ok": True, "message": f"Ce site demande de ne pas être lu (robots.txt) : il sera ignoré."}
            bits = [f"{info['pages_read']} page(s) lue(s)"]
            if info.get("phone"):
                bits.append(f"standard {info['phone']}")
            if info.get("generic_email"):
                bits.append(f"email {info['generic_email']}")
            bits.append("informaticien visible" if info.get("has_it_staff") else "aucun informaticien visible")
            return {"ok": info["pages_read"] > 0, "message": "Ça marche : " + ", ".join(bits) + "."}
        if service_id == "ollama":
            return {"ok": False, "message": "L'IA tourne sur le PC de nuit : son état s'affiche dans le bloc « PC de nuit »."}
    except france_travail.TokenError as e:
        return {"ok": False, "message": f"Échec : {e}." + (f" (Détail : {e.detail[:120]})" if e.detail else "")}
    except Exception as e:  # message lisible pour la page
        code = getattr(getattr(e, "response", None), "status_code", None)
        hint = {401: "clé refusée", 403: "accès refusé (API non activée ou clé restreinte)", 429: "trop de requêtes, réessaie plus tard"}.get(code, "")
        return {"ok": False, "message": f"Échec : {hint or e.__class__.__name__}. " + (str(e)[:160] if not hint else "")}
    return {"ok": False, "message": "Connecteur inconnu."}
