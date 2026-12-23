"""Recettes prêtes à l'emploi, créées en un clic depuis la page Recherche de nuit."""
from __future__ import annotations

from .nodes import REGISTRY

SCORE_RULES = [
    {"label": "Site lu : aucun informaticien visible", "field": "has_it_staff", "op": "eq", "value": "false", "points": 20},
    {"label": "L'IA juge l'entreprise très pertinente (7/10 et plus)", "field": "ai.pertinence", "op": "gte", "value": "7", "points": 20},
    {"label": "Ressemble à un ancien client", "field": "lookalike", "op": "true", "value": "", "points": 15},
    {"label": "Standard trouvé (appel possible tout de suite)", "field": "phone", "op": "exists", "value": "", "points": 10},
    {"label": "6 à 19 salariés", "field": "effectif_min", "op": "lt", "value": "20", "points": 10},
    {"label": "20 à 99 salariés", "field": "effectif_min", "op": "gte", "value": "20", "points": 10},
    {"label": "Événement légal récent (BODACC)", "field": "bodacc_recent", "op": "true", "value": "", "points": 5},
    {"label": "Recrute en informatique (France Travail)", "field": "job_offer_it", "op": "true", "value": "", "points": 10},
    {"label": "Paris et petite couronne", "field": "departement", "op": "in", "value": "75,92,93,94", "points": 5},
    {"label": "Dirigeant connu", "field": "has_dirigeant", "op": "true", "value": "", "points": 5},
]

TEMPLATES = [
    {
        "id": "test-soir",
        "name": "Premier test : cabinets parisiens (sans clé)",
        "description": "30 cabinets (comptables, avocats, architectes, conseil) de 10 à 99 salariés à Paris et dans les Hauts-de-Seine. "
                       "Sources gratuites uniquement, IA locale, points sur 100, fiches réparties entre les démarcheurs. Environ 30 à 60 minutes.",
        "needs": [],
        "nodes": [
            ("source.sirene", 40, 40, {"naf": "69.20Z,69.10Z,71.11Z,70.22Z", "departements": "75,92",
                                       "tranches": "11,12,21", "max_results": 60}),
            ("source.lookalike", 40, 250, {"departements": "75,92", "max_per_profile": 10}),
            ("filter.exclude", 330, 145, {}),
            ("filter.condition", 620, 145, {"field": "effectif_min", "op": "gte", "value": "6"}),
            ("filter.limit", 910, 145, {"n": 30}),
            ("enrich.lookalike", 40, 470, {}),
            ("enrich.find_website", 330, 470, {"max": 30}),
            ("enrich.website", 620, 470, {}),
            ("enrich.bodacc", 910, 470, {}),
            ("ai.qualify", 40, 740, {}),
            ("score.rules", 330, 740, {"rules": SCORE_RULES}),
            ("ai.summary", 620, 740, {}),
            ("output.leads", 910, 740, {"threshold": 50, "min_score": 25, "auto_call": True, "assign": True}),
        ],
        "edges": [(1, "suite", 3), (2, "suite", 3), (3, "suite", 4), (4, "oui", 5), (5, "suite", 6), (6, "suite", 7),
                  (7, "suite", 8), (8, "suite", 9), (9, "suite", 10), (10, "suite", 11), (11, "suite", 12), (12, "suite", 13)],
    },
    {
        "id": "complete",
        "name": "Nuit complète : 400 entreprises (4 à 5 h)",
        "description": "Comme le premier test, sur toute l'Île-de-France : 400 entreprises, soit 4 à 5 heures sur un PC avec carte graphique. "
                       "Google Places (standard) et France Travail (recrute un technicien) sont ignorés tant que leur clé n'est pas dans Connexions. "
                       "Les résultats arrivent à la fin : le PC ne doit pas se mettre en veille.",
        "needs": ["google_places", "france_travail"],
        "nodes": [
            ("source.sirene", 40, 40, {"naf": "69.20Z,69.10Z,71.11Z,70.22Z,73.11Z,68.31Z", "departements": "75,77,78,91,92,93,94,95",
                                       "tranches": "03,11,12,21", "max_results": 600}),
            ("source.lookalike", 40, 250, {"departements": "75,92,93,94", "max_per_profile": 25}),
            ("filter.exclude", 330, 145, {}),
            ("filter.condition", 620, 145, {"field": "effectif_min", "op": "gte", "value": "6"}),
            ("filter.limit", 910, 145, {"n": 400}),
            ("enrich.lookalike", 40, 470, {}),
            ("enrich.places", 330, 470, {}),
            ("enrich.find_website", 620, 470, {"max": 400}),
            ("enrich.website", 910, 470, {}),
            ("enrich.bodacc", 40, 740, {}),
            ("enrich.jobs", 330, 740, {}),
            ("ai.qualify", 620, 740, {}),
            ("score.rules", 910, 740, {"rules": SCORE_RULES}),
            ("ai.summary", 40, 1010, {}),
            ("output.leads", 330, 1010, {"threshold": 55, "min_score": 30, "auto_call": True, "assign": True}),
        ],
        "edges": [(1, "suite", 3), (2, "suite", 3), (3, "suite", 4), (4, "oui", 5), (5, "suite", 6), (6, "suite", 7),
                  (7, "suite", 8), (8, "suite", 9), (9, "suite", 10), (10, "suite", 11), (11, "suite", 12), (12, "suite", 13),
                  (13, "suite", 14), (14, "suite", 15)],
    },
]
BY_ID = {t["id"]: t for t in TEMPLATES}


def build_drawflow(nodes, edges) -> dict:
    """Construit le schéma Drawflow (positions, paramètres complets, liens) d'une liste de blocs."""
    data = {}
    for i, (t, x, y, params) in enumerate(nodes, start=1):
        nt = REGISTRY[t]
        full = {p["name"]: p.get("default") for p in nt.params}
        full.update(params)
        data[str(i)] = {
            "id": i, "name": t, "data": {"params": full}, "class": nt.category, "html": t, "typenode": False,
            "inputs": {f"input_{k+1}": {"connections": []} for k in range(nt.inputs)},
            "outputs": {f"output_{k+1}": {"connections": []} for k in range(len(nt.outputs))},
            "pos_x": x, "pos_y": y,
        }
    for a, out, b in edges:
        idx = REGISTRY[nodes[a - 1][0]].outputs.index(out) + 1
        data[str(a)]["outputs"][f"output_{idx}"]["connections"].append({"node": str(b), "output": "input_1"})
        data[str(b)]["inputs"]["input_1"]["connections"].append({"node": str(a), "input": f"output_{idx}"})
    return {"drawflow": {"Home": {"data": data}}}


def drawflow(tid: str) -> dict:
    t = BY_ID[tid]
    return build_drawflow(t["nodes"], t["edges"])
