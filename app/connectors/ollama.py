"""IA locale via Ollama (http://localhost:11434 par défaut, réglage OLLAMA_URL)."""
from __future__ import annotations

import json
import re
import time

from . import config
from .http import client

DEFAULT_MODEL = "qwen2.5:7b"

# Modèles conseillés selon la machine (téléchargés avec « ollama pull »)
MODELS = [
    {"name": "qwen2.5:14b", "size_gb": 9.0, "for": "Carte graphique 12 Go et plus, ou Mac 32 Go", "quality": "Meilleure qualité"},
    {"name": "qwen2.5:7b", "size_gb": 4.7, "for": "Carte graphique 8 Go, ou Mac 16 Go", "quality": "Bon compromis (conseillé)"},
    {"name": "qwen2.5:3b", "size_gb": 1.9, "for": "Sans carte graphique, 8 à 16 Go de RAM", "quality": "Rapide, plus simple"},
    {"name": "qwen2.5:1.5b", "size_gb": 1.0, "for": "Petit ordinateur portable", "quality": "Dépannage"},
]


def recommend_model(ram_gb: float | None, vram_gb: float | None, apple: bool = False) -> str:
    """Choisit un modèle qui tient dans la mémoire de la machine."""
    ram, vram = ram_gb or 0, vram_gb or 0
    if apple:
        return "qwen2.5:14b" if ram >= 32 else "qwen2.5:7b" if ram >= 16 else "qwen2.5:3b"
    if vram >= 12:
        return "qwen2.5:14b"
    if vram >= 6:
        return "qwen2.5:7b"
    return "qwen2.5:3b" if ram >= 8 else "qwen2.5:1.5b"


def url() -> str:
    return (config.get("OLLAMA_URL") or "http://localhost:11434").rstrip("/")


def model(explicit: str | None = None) -> str:
    """Modèle à utiliser : celui du nœud s'il est précisé, sinon celui choisi dans Connexions."""
    return (explicit or "").strip() or config.get("OLLAMA_MODEL") or DEFAULT_MODEL


def available() -> bool:
    try:
        return client().get(f"{url()}/api/tags", timeout=3).status_code == 200
    except Exception:
        return False


def models() -> list[dict]:
    """Modèles déjà téléchargés sur la machine : [{name, size_gb}]."""
    try:
        data = client().get(f"{url()}/api/tags", timeout=5).json()
    except Exception:
        return []
    return [{"name": m.get("name"), "size_gb": round((m.get("size") or 0) / 1e9, 1)} for m in data.get("models") or []]


def _parse(raw: str) -> dict:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # certains modèles entourent le JSON de texte ou de ```json : on récupère le premier objet
        m = re.search(r"\{.*\}", raw or "", re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    return {"_erreur": "réponse non JSON", "_brut": (raw or "")[:500]}


def generate_json(model_name: str | None, prompt: str, timeout: int = 300) -> dict:
    resp = client().post(
        f"{url()}/api/generate",
        json={"model": model(model_name), "prompt": prompt, "stream": False, "format": "json",
              "options": {"temperature": 0.2}},
        timeout=timeout,
    )
    resp.raise_for_status()
    return _parse(resp.json().get("response", "{}"))


def speed_test(model_name: str | None = None) -> dict:
    """Petit essai : vérifie que le modèle répond en JSON et mesure sa vitesse."""
    t0 = time.time()
    resp = client().post(
        f"{url()}/api/generate",
        json={"model": model(model_name), "stream": False, "format": "json", "options": {"temperature": 0},
              "prompt": "Réponds en JSON {\"ok\": true, \"phrase\": \"une phrase de bienvenue en français\"}."},
        timeout=600,
    )
    resp.raise_for_status()
    data = resp.json()
    secs = time.time() - t0
    tok = data.get("eval_count") or 0
    dur = (data.get("eval_duration") or 0) / 1e9
    return {"ok": bool(_parse(data.get("response", "")).get("ok")), "seconds": round(secs, 1),
            "tokens_per_s": round(tok / dur, 1) if dur else None, "model": model(model_name)}
