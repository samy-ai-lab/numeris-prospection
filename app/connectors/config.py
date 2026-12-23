"""Clés et réglages des connecteurs.

Les valeurs viennent de l'application (page Connexions, stockées chiffrées en base),
transmises au PC de nuit avec le travail à faire. À défaut, les variables
d'environnement (fichier worker/.env) sont utilisées.
"""
from __future__ import annotations

import os

_values: dict[str, str] = {}


def set_values(values: dict | None) -> None:
    """Remplace les valeurs connues (appelé par l'appli ou par le PC de nuit)."""
    _values.clear()
    for k, v in (values or {}).items():
        if v not in (None, ""):
            _values[k] = str(v)


def get(key: str, default: str | None = None) -> str | None:
    return _values.get(key) or os.environ.get(key) or default


def flag(key: str, default: bool = True) -> bool:
    v = get(key)
    if v is None:
        return default
    return str(v).strip().lower() in ("1", "true", "oui", "yes", "on")
