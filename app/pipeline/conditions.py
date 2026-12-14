"""Conditions utilisées par les nœuds « Condition » et « Score »."""
from __future__ import annotations

OPERATORS = {
    "eq": "est égal à",
    "ne": "est différent de",
    "gt": "est supérieur à",
    "gte": "est supérieur ou égal à",
    "lt": "est inférieur à",
    "lte": "est inférieur ou égal à",
    "in": "fait partie de (liste)",
    "not_in": "ne fait pas partie de (liste)",
    "startswith": "commence par (liste)",
    "not_startswith": "ne commence pas par (liste)",
    "contains": "contient",
    "not_contains": "ne contient pas",
    "true": "est vrai",
    "false": "est faux",
    "exists": "est renseigné",
    "not_exists": "n'est pas renseigné",
}


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _list(v) -> list[str]:
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v]
    return [x.strip() for x in str(v or "").split(",") if x.strip()]


def get_field(item: dict, field: str):
    cur = item
    for part in (field or "").split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def evaluate(item: dict, field: str, op: str, value=None) -> bool:
    v = get_field(item, field)
    if op == "exists":
        return v not in (None, "", [], {})
    if op == "not_exists":
        return v in (None, "", [], {})
    if op == "true":
        return bool(v) is True
    if op == "false":
        return not v
    if op in ("gt", "gte", "lt", "lte"):
        a, b = _num(v), _num(value)
        if a is None or b is None:
            return False
        return {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]
    if op == "eq":
        return str(v).strip().lower() == str(value).strip().lower() if v is not None else False
    if op == "ne":
        return v is None or str(v).strip().lower() != str(value).strip().lower()
    if op in ("in", "not_in"):
        res = v is not None and str(v) in _list(value)
        return res if op == "in" else not res
    if op in ("startswith", "not_startswith"):
        res = v is not None and any(str(v).startswith(p) for p in _list(value))
        return res if op == "startswith" else not res
    if op in ("contains", "not_contains"):
        if isinstance(v, (list, tuple)):
            res = any(str(value).lower() in str(x).lower() for x in v)
        else:
            res = v is not None and str(value).lower() in str(v).lower()
        return res if op == "contains" else not res
    raise ValueError(f"Opérateur inconnu : {op}")
