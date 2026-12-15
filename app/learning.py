"""Apprentissage à partir de nos résultats.

Trois sources d'apprentissage, sans envoyer de données personnelles à l'extérieur :
1. les anciens clients et les clients signés -> profils (secteur + taille) à chercher ;
2. les issues (signé / perdu / refus) -> poids du score ajustés selon ce qui convertit vraiment ;
3. les comptes rendus d'appels -> leçons et exemples donnés à l'IA locale dans ses consignes.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict

from .db import RESULT_LABELS
from .pipeline.conditions import evaluate

POSITIVE = ("gagne",)
NEGATIVE = ("perdu", "oppose")
MIN_OUTCOMES = 8


def company_item(row) -> dict:
    """Reconstitue l'entreprise telle que le moteur la voyait (champs + signaux)."""
    d = dict(row)
    try:
        d.update(json.loads(d.get("signals") or "{}"))
    except json.JSONDecodeError:
        pass
    d["departement"] = d.get("departement") or (d.get("code_postal") or "")[:2]
    d["has_dirigeant"] = bool(d.get("dirigeant"))
    return d


def labelled(conn) -> tuple[list[dict], list[dict]]:
    rows = conn.execute("SELECT * FROM companies").fetchall()
    pos, neg = [], []
    for r in rows:
        if r["is_former_client"] or r["stage"] in POSITIVE:
            pos.append(company_item(r))
        elif r["stage"] in NEGATIVE:
            neg.append(company_item(r))
    return pos, neg


def rule_stats(conn, rules: list[dict]) -> dict:
    pos, neg = labelled(conn)
    enough = len(pos) + len(neg) >= MIN_OUTCOMES and pos and neg
    out = []
    for r in rules:
        def rate(group):
            if not group:
                return None
            return sum(1 for it in group if _safe_eval(it, r)) / len(group)
        rp, rn = rate(pos), rate(neg)
        lift = None
        if rp is not None and rn is not None:
            lift = (rp + 0.05) / (rn + 0.05)
        base = int(float(r.get("points") or 0))
        suggested = base
        if enough and lift is not None:
            suggested = int(round(base * max(0.5, min(2.0, lift))))
        out.append({**r, "rate_pos": rp, "rate_neg": rn, "lift": lift, "suggested": suggested})
    return {"positives": len(pos), "negatives": len(neg), "enough": bool(enough), "rules": out}


def _safe_eval(item, rule) -> bool:
    try:
        return evaluate(item, rule.get("field"), rule.get("op"), rule.get("value"))
    except ValueError:
        return False


def sector_stats(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT COALESCE(naf,'?') naf, MAX(naf_label) label, COUNT(*) n,"
        " SUM(CASE WHEN stage IN ('interesse','transmis','gagne') THEN 1 ELSE 0 END) interesses,"
        " SUM(CASE WHEN stage='gagne' THEN 1 ELSE 0 END) signes,"
        " SUM(CASE WHEN stage IN ('perdu','oppose') THEN 1 ELSE 0 END) perdus"
        " FROM companies WHERE stage NOT IN ('a_valider') GROUP BY naf ORDER BY signes DESC, interesses DESC LIMIT 15"
    ).fetchall()
    return [dict(r) for r in rows]


def call_stats(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT result, COUNT(*) n, AVG(duration_s) d FROM interactions WHERE kind='appel' GROUP BY result"
    ).fetchall()
    return [{"result": RESULT_LABELS.get(r["result"], r["result"]), "n": r["n"], "avg_s": r["d"]} for r in rows]


def client_profiles(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT naf, MAX(naf_label) label, tranche_effectif tranche, COUNT(*) n FROM companies"
        " WHERE (is_former_client=1 OR stage='gagne') AND naf IS NOT NULL GROUP BY naf, tranche_effectif ORDER BY n DESC"
    ).fetchall()
    return [dict(r) for r in rows]


def examples(conn, limit: int = 5) -> list[dict]:
    """Exemples anonymes de clients signés pour l'IA (secteur, taille, raison)."""
    rows = conn.execute(
        "SELECT c.naf, c.naf_label, c.effectif_min, c.score_details FROM companies c"
        " WHERE c.stage='gagne' OR c.is_former_client=1 ORDER BY c.updated_at DESC LIMIT ?", (limit,)
    ).fetchall()
    out = []
    for r in rows:
        try:
            why = ", ".join(d["label"] for d in json.loads(r["score_details"] or "[]")) or "profil proche de nos missions"
        except (json.JSONDecodeError, KeyError, TypeError):
            why = "profil proche de nos missions"
        out.append({"naf": r["naf"], "naf_label": r["naf_label"], "effectif": r["effectif_min"], "why": why})
    return out


def lessons(conn) -> list[str]:
    """Leçons anonymes tirées des appels : motifs de refus et secteurs qui répondent."""
    out = []
    reasons = Counter(
        (r["lost_reason"] or "").strip().lower()
        for r in conn.execute("SELECT lost_reason FROM companies WHERE lost_reason IS NOT NULL AND lost_reason<>''")
    )
    for reason, n in reasons.most_common(4):
        out.append(f"Motif de refus fréquent ({n} fois) : {reason}")
    for s in sector_stats(conn)[:4]:
        if s["n"] >= 3:
            out.append(f"Secteur {s['label'] or s['naf']} : {s['interesses'] or 0} intéressés sur {s['n']} contactés, {s['signes'] or 0} signés")
    return out


def reference(conn) -> dict:
    """Tout ce dont le PC de nuit a besoin, sans coordonnées de personnes."""
    q = lambda sql: [r[0] for r in conn.execute(sql) if r[0]]
    return {
        "known_sirens": q("SELECT siren FROM companies"),
        "opposed_sirens": q("SELECT siren FROM opposition"),
        "client_sirens": q("SELECT siren FROM companies WHERE is_former_client=1 OR stage='gagne'"),
        "client_profiles": client_profiles(conn),
        "examples": examples(conn),
        "lessons": lessons(conn),
    }


def suggestions_for_pipeline(conn, graph: dict) -> list[dict]:
    res = []
    for n in graph.get("nodes", []):
        if n.get("type") == "score.rules":
            from .pipeline.nodes import REGISTRY
            rules = (n.get("params") or {}).get("rules") or REGISTRY["score.rules"].params[0]["default"]
            res.append({"node": n["id"], **rule_stats(conn, rules)})
    return res


def conversion_by(conn, column: str) -> dict:
    d = defaultdict(lambda: [0, 0])
    for r in conn.execute(f"SELECT {column} k, stage FROM companies"):
        d[r["k"]][0] += 1
        d[r["k"]][1] += r["stage"] == "gagne"
    return dict(d)
