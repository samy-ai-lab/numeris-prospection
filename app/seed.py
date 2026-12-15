"""Pipeline par défaut, créé au premier démarrage."""
from __future__ import annotations

import json

from .db import now
from .pipeline.nodes import REGISTRY

DEFAULT_NODES = [
    # ligne 1 : trouver et filtrer
    ("source.sirene", 40, 40, {}),
    ("source.lookalike", 40, 250, {}),
    ("filter.exclude", 330, 145, {}),
    ("filter.condition", 620, 145, {"field": "effectif_min", "op": "gte", "value": "6"}),
    ("enrich.lookalike", 910, 145, {}),
    # ligne 2 : enrichir
    ("enrich.places", 40, 470, {}),
    ("enrich.website", 330, 470, {}),
    ("enrich.bodacc", 620, 470, {}),
    ("enrich.jobs", 910, 470, {}),
    # ligne 3 : qualifier, noter, envoyer
    ("ai.qualify", 40, 740, {}),
    ("score.rules", 330, 740, {}),
    ("ai.summary", 620, 740, {}),
    ("output.leads", 910, 740, {}),
]
DEFAULT_EDGES = [(1, "suite", 3), (2, "suite", 3), (3, "suite", 4), (4, "oui", 5), (5, "suite", 6), (6, "suite", 7),
                 (7, "suite", 8), (8, "suite", 9), (9, "suite", 10), (10, "suite", 11), (11, "suite", 12), (12, "suite", 13)]


def default_drawflow() -> dict:
    data = {}
    for i, (t, x, y, params) in enumerate(DEFAULT_NODES, start=1):
        nt = REGISTRY[t]
        full = {p["name"]: p.get("default") for p in nt.params}
        full.update(params)
        data[str(i)] = {
            "id": i, "name": t, "data": {"params": full}, "class": nt.category, "html": t, "typenode": False,
            "inputs": {f"input_{k+1}": {"connections": []} for k in range(nt.inputs)},
            "outputs": {f"output_{k+1}": {"connections": []} for k in range(len(nt.outputs))},
            "pos_x": x, "pos_y": y,
        }
    for a, out, b in DEFAULT_EDGES:
        idx = REGISTRY[DEFAULT_NODES[a - 1][0]].outputs.index(out) + 1
        data[str(a)]["outputs"][f"output_{idx}"]["connections"].append({"node": str(b), "output": "input_1"})
        data[str(b)]["inputs"]["input_1"]["connections"].append({"node": str(a), "input": f"output_{idx}"})
    return {"drawflow": {"Home": {"data": data}}}


def ensure_default_pipeline(conn) -> None:
    if conn.execute("SELECT 1 FROM pipelines").fetchone():
        return
    from .pipeline.engine import from_drawflow
    df = default_drawflow()
    conn.execute(
        "INSERT INTO pipelines(name, description, graph, drawflow, active, updated_at) VALUES(?,?,?,?,1,?)",
        ("Experts-comptables Île-de-France (test)",
         "Pipeline de départ : annuaire + sosies des anciens clients, filtres, enrichissement, IA, score.",
         json.dumps(from_drawflow(df)), json.dumps(df), now()),
    )
    conn.commit()
