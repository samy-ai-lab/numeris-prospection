"""Catalogue des nœuds de l'éditeur et leur exécution.

Chaque nœud reçoit une liste d'entreprises (dictionnaires) et renvoie un
dictionnaire {nom_de_sortie: liste}. Les nœuds ne touchent jamais la base :
tout ce dont ils ont besoin arrive par `ctx` (données de référence fournies par l'API).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable

from ..connectors import bodacc, france_travail, ollama, places, sirene, website
from .conditions import OPERATORS, evaluate, get_field

# Champs disponibles dans les conditions et le score (affichés dans l'éditeur)
FIELDS = {
    "naf": "Code NAF (secteur)",
    "effectif_min": "Effectif minimal (salariés)",
    "tranche_effectif": "Tranche d'effectif INSEE",
    "departement": "Département",
    "code_postal": "Code postal",
    "has_dirigeant": "Dirigeant connu",
    "has_it_staff": "Informaticien ou prestataire visible sur le site",
    "website": "Site web",
    "website_https": "Site en HTTPS",
    "phone": "Téléphone du standard",
    "bodacc_recent": "Événement BODACC récent",
    "job_offer_it": "Offre d'emploi informatique récente",
    "lookalike": "Ressemble à un ancien client",
    "is_former_client": "Ancien client",
    "known": "Déjà dans le cahier commun",
    "opposed": "Sur la liste d'opposition",
    "ai.pertinence": "Pertinence estimée par l'IA (0 à 10)",
    "ai.has_it_staff": "Informaticien interne (avis de l'IA)",
    "google_rating": "Note Google",
}


@dataclass
class Ctx:
    """Contexte d'exécution : références fournies par l'application et journal."""
    reference: dict = field(default_factory=dict)
    log: list = field(default_factory=list)
    preview: bool = False          # aperçu : limite les appels externes
    ollama_ok: bool | None = None
    models: list | None = None     # modèles Ollama installés sur la machine

    def info(self, node_id: str, msg: str):
        self.log.append({"node": node_id, "level": "info", "msg": msg})

    def warn(self, node_id: str, msg: str):
        self.log.append({"node": node_id, "level": "warn", "msg": msg})


@dataclass
class NodeType:
    type: str
    label: str
    category: str      # source, filtre, enrichir, ia, score, sortie
    help: str
    params: list       # [{name, label, kind, default, options?}]
    inputs: int = 1
    outputs: list = field(default_factory=lambda: ["suite"])
    run: Callable | None = None


REGISTRY: dict[str, NodeType] = {}


def node(**kw):
    def deco(fn):
        nt = NodeType(run=fn, **kw)
        REGISTRY[nt.type] = nt
        return fn
    return deco


def _limit(ctx: Ctx, n: int) -> int:
    return min(int(n), 10) if ctx.preview else int(n)


# ---------------------------------------------------------------- Sources
@node(type="source.sirene", label="Source : annuaire officiel", category="source", inputs=0,
      help="Entreprises actives de l'API Recherche d'entreprises (SIRENE), filtrées par secteur, zone et taille.",
      params=[
          {"name": "naf", "label": "Codes NAF (séparés par des virgules)", "kind": "text", "default": "69.20Z"},
          {"name": "departements", "label": "Départements", "kind": "text", "default": "75,92,93,94"},
          {"name": "tranches", "label": "Tranches d'effectif INSEE", "kind": "text", "default": "03,11,12,21"},
          {"name": "query", "label": "Mots-clés (optionnel)", "kind": "text", "default": ""},
          {"name": "max_results", "label": "Nombre maximum", "kind": "number", "default": 100},
      ])
def _sirene(items, p, ctx, nid):
    res = sirene.search(p.get("naf"), p.get("departements"), p.get("tranches"), p.get("query"), _limit(ctx, p.get("max_results", 100)))
    ctx.info(nid, f"{len(res)} entreprises trouvées dans l'annuaire")
    return {"suite": items + res}


@node(type="source.lookalike", label="Source : sosies des anciens clients", category="source", inputs=0,
      help="Cherche dans l'annuaire des entreprises du même secteur et de la même taille que nos anciens clients et nos clients signés.",
      params=[
          {"name": "departements", "label": "Départements", "kind": "text", "default": "75,92,93,94"},
          {"name": "max_per_profile", "label": "Maximum par profil", "kind": "number", "default": 25},
      ])
def _lookalike_source(items, p, ctx, nid):
    profiles = ctx.reference.get("client_profiles") or []
    if not profiles:
        ctx.warn(nid, "Aucun ancien client enregistré : importez la liste dans Paramètres.")
        return {"suite": items}
    out = list(items)
    for prof in profiles[:10]:
        res = sirene.search(prof.get("naf"), p.get("departements"), prof.get("tranche"), None, _limit(ctx, p.get("max_per_profile", 25)))
        for r in res:
            r["lookalike"] = True
        out += res
        ctx.info(nid, f"Profil {prof.get('naf')} / tranche {prof.get('tranche')} : {len(res)} entreprises")
    return {"suite": out}


# ---------------------------------------------------------------- Filtres
@node(type="filter.condition", label="Condition", category="filtre", outputs=["oui", "non"],
      help="Sépare les entreprises selon une règle : celles qui la respectent sortent par « oui », les autres par « non ».",
      params=[
          {"name": "field", "label": "Champ", "kind": "field", "default": "effectif_min"},
          {"name": "op", "label": "Opérateur", "kind": "op", "default": "gte"},
          {"name": "value", "label": "Valeur", "kind": "text", "default": "6"},
      ])
def _condition(items, p, ctx, nid):
    yes, no = [], []
    for it in items:
        (yes if evaluate(it, p.get("field"), p.get("op"), p.get("value")) else no).append(it)
    ctx.info(nid, f"{len(yes)} oui, {len(no)} non")
    return {"oui": yes, "non": no}


@node(type="filter.exclude", label="Exclure les connus et les refus", category="filtre",
      help="Retire la liste d'opposition (obligatoire, RGPD), et au choix les entreprises déjà dans le cahier et les anciens clients. Retire aussi les doublons.",
      params=[
          {"name": "exclude_known", "label": "Retirer celles déjà dans le cahier", "kind": "bool", "default": True},
          {"name": "exclude_clients", "label": "Retirer les anciens clients", "kind": "bool", "default": True},
      ])
def _exclude(items, p, ctx, nid):
    ref = ctx.reference
    opposed = set(ref.get("opposed_sirens") or [])
    known = set(ref.get("known_sirens") or [])
    clients = set(ref.get("client_sirens") or [])
    seen, out, dropped = set(), [], 0
    for it in items:
        s = it.get("siren")
        if s in seen or s in opposed or (p.get("exclude_known", True) and s in known) or (p.get("exclude_clients", True) and s in clients):
            dropped += 1
            continue
        seen.add(s)
        out.append(it)
    ctx.info(nid, f"{dropped} retirées, {len(out)} conservées")
    return {"suite": out}


@node(type="filter.limit", label="Limiter le nombre", category="filtre",
      help="Garde seulement les N premières entreprises (utile pour tester ou limiter le travail de nuit).",
      params=[{"name": "n", "label": "Nombre", "kind": "number", "default": 50}])
def _limit_node(items, p, ctx, nid):
    return {"suite": items[: int(p.get("n", 50))]}


# ---------------------------------------------------------------- Enrichissement
@node(type="enrich.website", label="Lire le site web", category="enrichir",
      help="Lit les pages publiques du site (accueil, contact, équipe) en respectant robots.txt : standard, email générique, présence d'un informaticien, outils utilisés.",
      params=[{"name": "max_chars", "label": "Texte gardé (caractères)", "kind": "number", "default": 6000}])
def _website(items, p, ctx, nid):
    ok = 0
    for it in items:
        if not it.get("website"):
            continue
        try:
            info = website.analyze(it["website"], p.get("max_chars", 6000), pause=0 if ctx.preview else None)
            if info.get("robots_blocked"):
                it.setdefault("errors", []).append("site : lecture refusée par robots.txt")
                continue
            for k, v in info.items():
                if v is not None and not (k in ("phone", "generic_email") and it.get(k)):
                    it[k] = v
            ok += 1
        except Exception as e:  # un site injoignable ne bloque pas la nuit
            it.setdefault("errors", []).append(f"site : {e.__class__.__name__}")
    ctx.info(nid, f"{ok} sites lus sur {len(items)} entreprises")
    return {"suite": items}


@node(type="enrich.find_website", label="Trouver le site web", category="enrichir",
      help="Pour les entreprises sans site connu : essaie les adresses les plus probables (nom.fr, nom.com) et garde le site seulement s'il affiche le SIREN ou le nom de l'entreprise. Gratuit.",
      params=[{"name": "max", "label": "Entreprises à essayer au maximum", "kind": "number", "default": 60}])
def _find_website(items, p, ctx, nid):
    tried = found = 0
    for it in items:
        if it.get("website") or tried >= _limit(ctx, p.get("max", 60)):
            continue
        tried += 1
        try:
            url = website.find_site(it.get("name") or "", it.get("siren"))
        except Exception as e:
            it.setdefault("errors", []).append(f"recherche du site : {e.__class__.__name__}")
            continue
        if url:
            it["website"] = url
            it["website_found_by"] = "devinette vérifiée"
            found += 1
    ctx.info(nid, f"{found} sites trouvés sur {tried} essais")
    return {"suite": items}


@node(type="enrich.places", label="Google Places", category="enrichir",
      help="Trouve le standard, le site et la note Google. Nécessite la clé GOOGLE_PLACES_KEY.",
      params=[{"name": "only_missing", "label": "Seulement si standard ou site manquant", "kind": "bool", "default": True}])
def _places(items, p, ctx, nid):
    if not places.configured():
        ctx.warn(nid, "Clé GOOGLE_PLACES_KEY absente : nœud ignoré.")
        return {"suite": items}
    n = 0
    for it in items:
        if p.get("only_missing", True) and it.get("phone") and it.get("website"):
            continue
        try:
            info = places.lookup(it.get("name"), it.get("city"))
        except Exception as e:
            it.setdefault("errors", []).append(f"places : {e.__class__.__name__}")
            continue
        if info:
            it["phone"] = it.get("phone") or info.get("phone")
            it["website"] = it.get("website") or info.get("website")
            it["google_rating"] = info.get("rating")
            n += 1
    ctx.info(nid, f"{n} fiches Google trouvées")
    return {"suite": items}


@node(type="enrich.bodacc", label="Annonces légales (BODACC)", category="enrichir",
      help="Repère une création, un déménagement ou une vente récente : un bon moment pour proposer nos services.",
      params=[{"name": "months", "label": "Depuis combien de mois", "kind": "number", "default": 6}])
def _bodacc(items, p, ctx, nid):
    hits = 0
    for it in items:
        try:
            ev = bodacc.recent_events(it.get("siren"), p.get("months", 6))
        except Exception as e:
            it.setdefault("errors", []).append(f"bodacc : {e.__class__.__name__}")
            continue
        it["bodacc_events"] = ev
        it["bodacc_recent"] = bool(ev)
        hits += bool(ev)
    ctx.info(nid, f"{hits} entreprises avec un événement récent")
    return {"suite": items}


@node(type="enrich.jobs", label="Offres d'emploi (France Travail)", category="enrichir",
      help="Repère les entreprises qui recrutent un technicien informatique. Nécessite FT_CLIENT_ID et FT_CLIENT_SECRET.",
      params=[
          {"name": "keywords", "label": "Mots-clés", "kind": "text", "default": "technicien informatique"},
          {"name": "departements", "label": "Départements", "kind": "text", "default": "75,92,93,94"},
      ])
def _jobs(items, p, ctx, nid):
    if not france_travail.configured():
        ctx.warn(nid, "Identifiants France Travail absents : nœud ignoré.")
        return {"suite": items}
    try:
        deps = [d.strip() for d in str(p.get("departements", "")).split(",") if d.strip()]
        offers = france_travail.it_offers(deps, p.get("keywords", "technicien informatique"))
    except Exception as e:
        ctx.warn(nid, f"France Travail injoignable : {e.__class__.__name__}")
        return {"suite": items}
    hits = 0
    for it in items:
        m = france_travail.match(it, offers)
        it["job_offers"] = m[:3]
        it["job_offer_it"] = bool(m)
        hits += bool(m)
    ctx.info(nid, f"{len(offers)} offres lues, {hits} entreprises concernées")
    return {"suite": items}


@node(type="enrich.lookalike", label="Comparer aux anciens clients", category="enrichir",
      help="Marque les entreprises du même secteur et de la même taille qu'un ancien client ou un client signé.",
      params=[])
def _lookalike(items, p, ctx, nid):
    profiles = {(x.get("naf"), x.get("tranche")) for x in ctx.reference.get("client_profiles") or []}
    nafs = {x.get("naf") for x in ctx.reference.get("client_profiles") or []}
    n = 0
    for it in items:
        it["lookalike"] = bool(it.get("lookalike")) or (it.get("naf"), it.get("tranche_effectif")) in profiles
        it["same_sector_as_client"] = it.get("naf") in nafs
        n += it["lookalike"]
    ctx.info(nid, f"{n} entreprises ressemblent à un client")
    return {"suite": items}


# ---------------------------------------------------------------- IA locale
DEFAULT_QUALIFY = (
    "Tu aides Numeris, association d'étudiants ingénieurs de l'ISEP qui vend des missions informatiques "
    "(installation et maintenance de postes, réseau, data centers, sensibilisation à la sécurité). "
    "À partir des informations publiques ci-dessous, évalue si l'entreprise a probablement besoin de nous."
)


def _examples_block(ctx: Ctx) -> str:
    ex = ctx.reference.get("examples") or []
    if not ex:
        return ""
    lines = [f"- {e.get('naf_label') or e.get('naf')}, {e.get('effectif') or '?'} salariés : {e.get('why')}" for e in ex[:5]]
    return "\nExemples de clients qui ont signé avec nous :\n" + "\n".join(lines) + "\n"


def _lessons_block(ctx: Ctx) -> str:
    ls = ctx.reference.get("lessons") or []
    return ("\nCe que nous apprennent nos appels récents :\n" + "\n".join(f"- {x}" for x in ls[:8]) + "\n") if ls else ""


def _pick_model(ctx: Ctx, nid: str, wanted: str | None) -> str:
    """Modèle du nœud s'il est installé sur la machine, sinon celui choisi dans Connexions."""
    if ctx.models is None:
        ctx.models = [m["name"] for m in ollama.models()]
    chosen = ollama.model(wanted)
    if wanted and ctx.models and chosen not in ctx.models and f"{chosen}:latest" not in ctx.models:
        fallback = ollama.model(None)
        ctx.warn(nid, f"Modèle {chosen} absent de cette machine : utilisation de {fallback}.")
        return fallback
    return chosen


@node(type="ai.qualify", label="IA : qualifier et préparer le speech", category="ia",
      help="L'IA locale (Ollama) lit les informations, estime la pertinence, devine s'il y a un informaticien et écrit un speech court. Elle s'appuie sur nos clients signés et les retours d'appels.",
      params=[
          {"name": "model", "label": "Modèle (vide : celui choisi dans Connexions)", "kind": "text", "default": ""},
          {"name": "instructions", "label": "Consignes pour l'IA", "kind": "textarea", "default": DEFAULT_QUALIFY},
          {"name": "use_learning", "label": "Utiliser nos clients signés et retours d'appels", "kind": "bool", "default": True},
      ])
def _ai_qualify(items, p, ctx, nid):
    if ctx.ollama_ok is None:
        ctx.ollama_ok = ollama.available()
    if not ctx.ollama_ok:
        ctx.warn(nid, "Ollama injoignable : étape IA ignorée (les fiches restent à valider).")
        return {"suite": items}
    model_name = _pick_model(ctx, nid, p.get("model"))
    learn = (_examples_block(ctx) + _lessons_block(ctx)) if p.get("use_learning", True) else ""
    done = 0
    for it in items:
        facts = {k: it.get(k) for k in ("name", "naf", "naf_label", "effectif_min", "city", "has_it_staff",
                                        "bodacc_events", "job_offers")}
        prompt = (
            f"{p.get('instructions') or DEFAULT_QUALIFY}\n{learn}\n"
            f"Entreprise : {json.dumps(facts, ensure_ascii=False)}\n"
            f"Extrait du site : {(it.get('website_text') or '')[:3000]}\n\n"
            "Réponds uniquement en JSON avec les clés : pertinence (entier 0 à 10), has_it_staff (booléen), "
            "activite (1 phrase), besoins (liste courte), missions (liste parmi : postes, réseau, data center, "
            "sensibilisation sécurité), speech (3 phrases, vouvoiement), objection (1 phrase et la réponse)."
        )
        try:
            it["ai"] = ollama.generate_json(model_name, prompt)
            done += 1
        except Exception as e:
            it.setdefault("errors", []).append(f"ia : {e.__class__.__name__}")
    ctx.info(nid, f"{done} entreprises qualifiées par l'IA")
    return {"suite": items}


@node(type="ai.summary", label="IA : écrire la fiche résumé", category="ia",
      help="Rédige la fiche résumé Markdown (environ 300 mots) que l'équipe et l'IA liront ensuite.",
      params=[{"name": "model", "label": "Modèle (vide : celui choisi dans Connexions)", "kind": "text", "default": ""}])
def _ai_summary(items, p, ctx, nid):
    for it in items:
        it["summary_md"] = render_summary(it)
    ctx.info(nid, f"{len(items)} fiches résumé préparées")
    return {"suite": items}


def render_summary(it: dict) -> str:
    """Fiche résumé déterministe ; enrichie par les champs de l'IA quand ils existent."""
    ai = it.get("ai") or {}
    lines = [f"# {it.get('name')}", ""]
    meta = [x for x in [it.get("naf_label") or it.get("naf"),
                        f"{it.get('effectif_min')}+ salariés" if it.get("effectif_min") is not None else None,
                        it.get("city")] if x]
    lines += ["## Qui sont-ils", (ai.get("activite") or "") + (" " if ai.get("activite") else "") + " · ".join(meta), ""]
    it_staff = ai.get("has_it_staff", it.get("has_it_staff"))
    lines += ["## Informatique", "Informaticien ou prestataire visible." if it_staff else "Aucun informaticien visible.", ""]
    if it.get("dirigeant"):
        lines += ["## Qui appeler", f"Dirigeant (registre officiel) : {it['dirigeant']}.", ""]
    signals = []
    if it.get("bodacc_recent"):
        signals.append("événement légal récent (BODACC)")
    if it.get("job_offer_it"):
        signals.append("recrute en informatique")
    if it.get("lookalike"):
        signals.append("ressemble à un ancien client")
    if signals:
        lines += ["## Signaux", ", ".join(signals).capitalize() + ".", ""]
    if ai.get("besoins"):
        lines += ["## Besoins repérés", ", ".join(map(str, ai["besoins"])) + ".", ""]
    if ai.get("missions"):
        lines += ["## Missions à proposer", ", ".join(map(str, ai["missions"])) + ".", ""]
    if ai.get("speech"):
        lines += ["## Speech", str(ai["speech"]), ""]
    if ai.get("objection"):
        lines += ["## Objection probable", str(ai["objection"]), ""]
    return "\n".join(lines).strip() + "\n"


# ---------------------------------------------------------------- Score
@node(type="score.rules", label="Score", category="score",
      help="Additionne des points selon des règles. Chaque fiche garde le détail des points pour que le démarcheur sache pourquoi l'appeler.",
      params=[{"name": "rules", "label": "Règles", "kind": "rules", "default": [
          {"label": "Aucun informaticien visible", "field": "has_it_staff", "op": "false", "value": "", "points": 20},
          {"label": "Ressemble à un ancien client", "field": "lookalike", "op": "true", "value": "", "points": 20},
          {"label": "6 à 19 salariés", "field": "effectif_min", "op": "lt", "value": "20", "points": 20},
          {"label": "20 à 99 salariés", "field": "effectif_min", "op": "gte", "value": "20", "points": 15},
          {"label": "Recrute en informatique", "field": "job_offer_it", "op": "true", "value": "", "points": 15},
          {"label": "Événement BODACC récent", "field": "bodacc_recent", "op": "true", "value": "", "points": 10},
          {"label": "Paris et petite couronne", "field": "departement", "op": "in", "value": "75,92,93,94", "points": 10},
          {"label": "Dirigeant connu", "field": "has_dirigeant", "op": "true", "value": "", "points": 5},
      ]}])
def _score(items, p, ctx, nid):
    rules = p.get("rules") or []
    for it in items:
        total, details = 0, []
        for r in rules:
            try:
                ok = evaluate(it, r.get("field"), r.get("op"), r.get("value"))
            except ValueError:
                ok = False
            if ok:
                pts = int(float(r.get("points") or 0))
                total += pts
                details.append({"label": r.get("label") or r.get("field"), "points": pts})
        it["score"] = max(0, min(100, total))
        it["score_details"] = details
    ctx.info(nid, f"Score calculé pour {len(items)} entreprises")
    return {"suite": items}


# ---------------------------------------------------------------- Sortie
@node(type="output.leads", label="Ajouter au cahier commun", category="sortie", outputs=[],
      help="Envoie les entreprises dans le cahier commun : au-dessus du seuil en « À appeler » (après relecture si demandé), sinon en « À valider ». Peut répartir les fiches à appeler entre les démarcheurs.",
      params=[
          {"name": "threshold", "label": "Seuil « À appeler »", "kind": "number", "default": 60},
          {"name": "min_score", "label": "Score minimal pour garder l'entreprise", "kind": "number", "default": 30},
          {"name": "auto_call", "label": "Passer directement en « À appeler » au-dessus du seuil", "kind": "bool", "default": False},
          {"name": "assign", "label": "Répartir les fiches « À appeler » entre les démarcheurs (le moins chargé d'abord)", "kind": "bool", "default": False},
      ])
def _output(items, p, ctx, nid):
    kept = []
    for it in items:
        sc = it.get("score") or 0
        if sc < int(p.get("min_score", 30)):
            continue
        it["stage"] = "a_appeler" if (p.get("auto_call") and sc >= int(p.get("threshold", 60))) else "a_valider"
        it["above_threshold"] = sc >= int(p.get("threshold", 60))
        it["assign"] = bool(p.get("assign")) and it["stage"] == "a_appeler"
        kept.append(it)
    ctx.info(nid, f"{len(kept)} entreprises envoyées au cahier commun")
    return {"__out__": kept}


def catalog() -> list[dict]:
    """Description des nœuds pour l'éditeur (JSON)."""
    return [
        {"type": n.type, "label": n.label, "category": n.category, "help": n.help, "params": n.params,
         "inputs": n.inputs, "outputs": n.outputs}
        for n in REGISTRY.values()
    ]


__all__ = ["REGISTRY", "FIELDS", "OPERATORS", "Ctx", "catalog", "render_summary", "get_field"]
