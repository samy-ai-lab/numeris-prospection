"""Moteur d'exécution des pipelines à nœuds.

Format du graphe :
{"nodes": [{"id": "1", "type": "source.sirene", "params": {...}}, ...],
 "edges": [{"from": "1", "out": "suite", "to": "2"}, ...]}
"""
from __future__ import annotations

import copy
from collections import defaultdict, deque

from .nodes import REGISTRY, Ctx


class PipelineError(Exception):
    pass


def validate(graph: dict) -> list[str]:
    errors = []
    nodes = {n["id"]: n for n in graph.get("nodes", [])}
    if not nodes:
        errors.append("Le pipeline est vide.")
    for n in nodes.values():
        if n.get("type") not in REGISTRY:
            errors.append(f"Nœud {n['id']} : type inconnu « {n.get('type')} ».")
    for e in graph.get("edges", []):
        if e["from"] not in nodes or e["to"] not in nodes:
            errors.append("Un lien pointe vers un nœud absent.")
        elif e.get("out") not in REGISTRY[nodes[e["from"]]["type"]].outputs if nodes[e["from"]].get("type") in REGISTRY else False:
            errors.append(f"Nœud {e['from']} : sortie « {e.get('out')} » inconnue.")
    if not any(REGISTRY.get(n.get("type")) and REGISTRY[n["type"]].category == "source" for n in nodes.values()):
        errors.append("Il faut au moins une source.")
    if not any(n.get("type") == "output.leads" for n in nodes.values()):
        errors.append("Il faut un nœud « Ajouter au cahier commun ».")
    try:
        _order(graph)
    except PipelineError as e:
        errors.append(str(e))
    return errors


def _order(graph: dict) -> list[str]:
    ids = [n["id"] for n in graph.get("nodes", [])]
    indeg = {i: 0 for i in ids}
    succ = defaultdict(list)
    for e in graph.get("edges", []):
        if e["from"] in indeg and e["to"] in indeg:
            succ[e["from"]].append(e["to"])
            indeg[e["to"]] += 1
    q = deque(i for i in ids if indeg[i] == 0)
    order = []
    while q:
        i = q.popleft()
        order.append(i)
        for j in succ[i]:
            indeg[j] -= 1
            if indeg[j] == 0:
                q.append(j)
    if len(order) != len(ids):
        raise PipelineError("Le pipeline contient une boucle.")
    return order


def run(graph: dict, ctx: Ctx | None = None) -> tuple[list[dict], Ctx]:
    """Exécute le graphe et renvoie (entreprises en sortie, contexte avec journal)."""
    ctx = ctx or Ctx()
    errs = validate(graph)
    if errs:
        raise PipelineError(" ".join(errs))
    nodes = {n["id"]: n for n in graph["nodes"]}
    inbox: dict[str, list] = defaultdict(list)
    results: list[dict] = []
    for nid in _order(graph):
        n = nodes[nid]
        nt = REGISTRY[n["type"]]
        params = {p["name"]: p.get("default") for p in nt.params}
        params.update(n.get("params") or {})
        items = inbox.pop(nid, [])
        if nt.category != "source" and not items:
            ctx.info(nid, f"{nt.label} : aucune entreprise reçue")
            outputs = {o: [] for o in nt.outputs}
        else:
            try:
                outputs = nt.run(items, params, ctx, nid)
            except Exception as e:  # on journalise et on continue la nuit
                ctx.warn(nid, f"{nt.label} : erreur {e.__class__.__name__} : {e}")
                outputs = {o: items if o == (nt.outputs or [None])[0] else [] for o in nt.outputs}
        results.extend(outputs.pop("__out__", []))
        for e in graph.get("edges", []):
            if e["from"] == nid:
                # copie pour que deux branches ne modifient pas la même entreprise
                inbox[e["to"]].extend(copy.deepcopy(outputs.get(e.get("out"), [])))
    # dédoublonnage final par SIREN (meilleur score gardé)
    best: dict[str, dict] = {}
    for it in results:
        key = it.get("siren") or it.get("name")
        if key not in best or (it.get("score") or 0) > (best[key].get("score") or 0):
            best[key] = it
    return list(best.values()), ctx


def from_drawflow(df: dict) -> dict:
    """Convertit l'export de l'éditeur Drawflow en graphe exécutable."""
    data = (df.get("drawflow") or {}).get("Home", {}).get("data", {})
    nodes, edges = [], []
    for key, n in data.items():
        ntype = n.get("name")
        nodes.append({"id": str(key), "type": ntype, "params": (n.get("data") or {}).get("params", {})})
        outs = REGISTRY[ntype].outputs if ntype in REGISTRY else []
        for out_key, out in (n.get("outputs") or {}).items():
            idx = int(out_key.split("_")[-1]) - 1
            out_name = outs[idx] if idx < len(outs) else out_key
            for c in out.get("connections", []):
                edges.append({"from": str(key), "out": out_name, "to": str(c["node"])})
    return {"nodes": nodes, "edges": edges}
