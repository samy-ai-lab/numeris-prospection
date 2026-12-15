"""IA locale via Ollama (http://localhost:11434 par défaut, variable OLLAMA_URL)."""
from __future__ import annotations

import json
import os

from .http import client


def url() -> str:
    return os.environ.get("OLLAMA_URL", "http://localhost:11434")


def available() -> bool:
    try:
        return client().get(f"{url()}/api/tags", timeout=3).status_code == 200
    except Exception:
        return False


def generate_json(model: str, prompt: str, timeout: int = 180) -> dict:
    resp = client().post(
        f"{url()}/api/generate",
        json={"model": model, "prompt": prompt, "stream": False, "format": "json", "options": {"temperature": 0.2}},
        timeout=timeout,
    )
    resp.raise_for_status()
    raw = resp.json().get("response", "{}")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"_erreur": "réponse non JSON", "_brut": raw[:500]}
