import copy

from app.pipeline import engine
from app.pipeline.nodes import REGISTRY, Ctx, render_summary
from app.seed import default_drawflow


def graph():
    return engine.from_drawflow(default_drawflow())


def test_default_pipeline_is_valid():
    g = graph()
    assert engine.validate(g) == []
    assert len(g["nodes"]) == 13 and len(g["edges"]) == 12


def test_validation_errors():
    assert engine.validate({"nodes": [], "edges": []})
    loop = {"nodes": [{"id": "1", "type": "source.sirene", "params": {}}, {"id": "2", "type": "filter.limit", "params": {}},
                      {"id": "3", "type": "output.leads", "params": {}}],
            "edges": [{"from": "1", "out": "suite", "to": "2"}, {"from": "2", "out": "suite", "to": "2"}]}
    assert any("boucle" in e.lower() or "cycle" in e.lower() for e in engine.validate(loop))
    bad = copy.deepcopy(loop)
    bad["nodes"][1]["type"] = "inconnu"
    assert engine.validate(bad)


def test_full_run_with_ai(web):
    ref = {"known_sirens": ["444444444"], "opposed_sirens": [], "client_sirens": [],
           "client_profiles": [{"naf": "69.20Z", "tranche": "11", "n": 2}], "examples": [], "lessons": ["Motif de refus fréquent : déjà un prestataire"]}
    items, ctx = engine.run(graph(), Ctx(reference=ref))
    by = {i["siren"]: i for i in items}
    assert "333333333" not in by            # 1 salarié : filtré par la condition (>= 6)
    assert "444444444" not in by            # déjà connue : exclue
    alpha = by["111111111"]
    assert alpha["lookalike"] and alpha["bodacc_recent"] and alpha["ai"]["pertinence"] == 8
    assert alpha["score"] >= 60
    labels = [d["label"] for d in alpha["score_details"]]
    assert any("ancien client" in l.lower() for l in labels)
    assert all(i["stage"] == "a_valider" for i in items)   # relecture humaine par défaut
    assert "Speech" in alpha["summary_md"] or "Speech" in render_summary(alpha)
    assert any(l["level"] == "warn" for l in ctx.log)       # Places et France Travail non configurés


def test_run_without_ollama_keeps_going(web):
    web.ollama = False
    items, ctx = engine.run(graph(), Ctx(reference={}))
    assert items and all("ai" not in i for i in items)
    assert any("Ollama" in l["msg"] for l in ctx.log)


def test_preview_limits_sources(web):
    web.sirene = web.sirene * 5
    g = graph()
    items, _ = engine.run(g, Ctx(reference={}, preview=True))
    assert len(items) <= 10


def test_condition_branches(web):
    g = {"nodes": [{"id": "1", "type": "source.sirene", "params": {"naf": "69.20Z"}},
                   {"id": "2", "type": "filter.condition", "params": {"field": "departement", "op": "eq", "value": "75"}},
                   {"id": "3", "type": "score.rules", "params": {"rules": [{"label": "Paris", "field": "departement", "op": "eq", "value": "75", "points": 50}]}},
                   {"id": "4", "type": "output.leads", "params": {"min_score": 0, "threshold": 40, "auto_call": True}}],
         "edges": [{"from": "1", "out": "suite", "to": "2"}, {"from": "2", "out": "non", "to": "3"}, {"from": "3", "out": "suite", "to": "4"}]}
    assert engine.validate(g) == []
    items, _ = engine.run(g, Ctx())
    assert {i["siren"] for i in items} == {"222222222", "444444444"}
    assert all(i["score"] == 0 and i["stage"] == "a_valider" for i in items)


def test_every_node_type_has_help_and_valid_params():
    kinds = {"text", "number", "bool", "textarea", "field", "op", "rules"}
    for n in REGISTRY.values():
        assert n.help and n.label
        assert all(p["kind"] in kinds for p in n.params)
