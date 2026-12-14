"""Travail de nuit du PC Numeris.

1. Récupère auprès de l'application les pipelines actifs et les données de référence
   (anciens clients, liste d'opposition, leçons des appels).
2. Exécute chaque pipeline en local (annuaire, sites web, BODACC, offres d'emploi, IA Ollama).
3. Renvoie les entreprises trouvées à l'application.
4. Met à jour les fiches résumé avec les nouvelles notes d'appel (IA locale).

Le PC ne touche jamais la base : il passe uniquement par l'API, avec la clé NUMERIS_WORKER_KEY.

Utilisation :
    python -m worker.run_nightly              # tout
    python -m worker.run_nightly --only fiches
    python -m worker.run_nightly --until 06:00
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.connectors import ollama  # noqa: E402
from app.pipeline import engine  # noqa: E402
from app.pipeline.nodes import Ctx  # noqa: E402

log = logging.getLogger("numeris.nuit")

# Champs lourds ou inutiles côté application : non envoyés.
DROP_KEYS = {"website_text", "places_raw"}

SUMMARY_PROMPT = """Tu mets à jour la fiche résumé d'une entreprise prospectée par la Numeris
(association étudiante de l'ISEP : installation de postes, réseau, data center, sensibilisation sécurité).
Garde le format Markdown et les titres existants. Intègre les nouvelles notes d'appel dans une section
« ## Historique des échanges » (une ligne datée par appel, très courte) et mets à jour « ## Prochaine étape ».
N'invente rien. N'écris aucun numéro de téléphone ni email personnel. 350 mots maximum.
Réponds uniquement en JSON : {"markdown": "..."}"""


def load_env(path: Path) -> None:
    """Lit un fichier .env simple (CLE=valeur) sans dépendance externe."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


class Api:
    def __init__(self, base: str, key: str, client: httpx.Client | None = None):
        self.base = base.rstrip("/")
        self.c = client or httpx.Client(timeout=120)
        self.h = {"X-Worker-Key": key}

    def get(self, path: str) -> dict:
        r = self.c.get(self.base + path, headers=self.h)
        r.raise_for_status()
        return r.json()

    def post(self, path: str, payload: dict) -> dict:
        r = self.c.post(self.base + path, headers={**self.h, "Content-Type": "application/json"},
                        content=json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"))
        r.raise_for_status()
        return r.json()


def clean(item: dict) -> dict:
    return {k: v for k, v in item.items() if k not in DROP_KEYS}


def past(until: time | None) -> bool:
    if not until:
        return False
    now = datetime.now().time()
    # fenêtre de nuit : on s'arrête si l'heure limite (ex. 06:00) est atteinte, sans bloquer avant minuit
    return until <= now < time(12, 0) if until < time(12, 0) else now >= until


def run_pipelines(api: Api, until: time | None = None) -> list[dict]:
    jobs = api.get("/api/worker/jobs")
    reference = jobs.get("reference") or {}
    report = []
    for p in jobs.get("pipelines", []):
        if past(until):
            log.warning("Heure limite atteinte : pipeline %s reporté", p["name"])
            break
        log.info("Pipeline « %s »", p["name"])
        errors = engine.validate(p["graph"])
        if errors:
            api.post("/api/worker/results", {"pipeline_id": p["id"], "items": [], "status": "erreur",
                                             "log": [{"node": "-", "level": "error", "msg": e} for e in errors]})
            report.append({"pipeline": p["name"], "error": errors})
            continue
        ctx = Ctx(reference=reference)
        try:
            items, ctx = engine.run(p["graph"], ctx)
            status = "ok"
        except Exception as e:  # le journal remonte quand même à l'application
            log.exception("Échec du pipeline %s", p["name"])
            items, status = [], "erreur"
            ctx.log.append({"node": "-", "level": "error", "msg": f"{e.__class__.__name__} : {e}"})
        res = send_results(api, p["id"], [clean(i) for i in items], ctx.log, status)
        log.info("  %s", res)
        report.append({"pipeline": p["name"], **res})
    return report


BATCH = 40  # Vercel refuse les requêtes de plus de 4,5 Mo : on envoie par paquets


def send_results(api: Api, pipeline_id: int, items: list[dict], run_log: list, status: str) -> dict:
    total = {"created": 0, "updated": 0, "skipped_opposed": 0, "run_id": None}
    batches = [items[i:i + BATCH] for i in range(0, len(items), BATCH)] or [[]]
    for n, batch in enumerate(batches):
        res = api.post("/api/worker/results", {"pipeline_id": pipeline_id, "items": batch, "status": status,
                                                "log": run_log if n == 0 else [], "run_id": total["run_id"]})
        for k in ("created", "updated", "skipped_opposed"):
            total[k] += res.get(k, 0)
        total["run_id"] = res.get("run_id")
    return total


def fallback_summary(todo: dict) -> str:
    """Sans IA : ajoute simplement les notes à la fiche existante."""
    md = (todo.get("summary") or f"# {todo['name']}\n").rstrip()
    if "## Historique des échanges" not in md:
        md += "\n\n## Historique des échanges"
    for n in todo["notes"]:
        md += f"\n- {n['created_at'][:10]} ({n.get('result') or 'note'}) : {n['note'].strip()}"
    return md + "\n"


def update_summaries(api: Api, model: str) -> int:
    todo = api.get("/api/worker/summaries").get("todo", [])
    if not todo:
        return 0
    use_ai = ollama.available()
    if not use_ai:
        log.warning("Ollama injoignable : les notes sont ajoutées telles quelles aux fiches.")
    out = []
    for t in todo:
        md = None
        if use_ai:
            prompt = (f"{SUMMARY_PROMPT}\n\nFiche actuelle :\n{t.get('summary') or '(vide)'}\n\nNouvelles notes :\n"
                      + "\n".join(f"- {n['created_at'][:10]} ({n.get('result') or 'note'}) : {n['note']}" for n in t["notes"]))
            try:
                md = (ollama.generate_json(model, prompt) or {}).get("markdown")
            except Exception as e:
                log.warning("IA en échec pour %s : %s", t["name"], e)
        out.append({"company_id": t["company_id"], "markdown": md or fallback_summary(t),
                    "interaction_ids": [n["id"] for n in t["notes"]]})
    api.post("/api/worker/summaries", {"summaries": out})
    return len(out)


def main(argv: list[str] | None = None) -> int:
    load_env(Path(__file__).with_name(".env"))
    ap = argparse.ArgumentParser(description="Travail de nuit Numeris")
    ap.add_argument("--only", choices=["recherche", "fiches"], help="ne lancer qu'une partie")
    ap.add_argument("--until", help="heure limite HH:MM (ex. 06:00)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(ROOT / "worker" / "nuit.log", encoding="utf-8")])
    base, key = os.environ.get("NUMERIS_URL"), os.environ.get("NUMERIS_WORKER_KEY")
    if not base or not key:
        log.error("NUMERIS_URL et NUMERIS_WORKER_KEY doivent être définis (fichier worker/.env)")
        return 2
    until = time.fromisoformat(args.until) if args.until else None
    api = Api(base, key)
    try:
        if args.only in (None, "recherche"):
            run_pipelines(api, until)
        if args.only in (None, "fiches"):
            n = update_summaries(api, os.environ.get("OLLAMA_MODEL", "qwen2.5:14b"))
            log.info("%s fiches résumé mises à jour", n)
    except httpx.HTTPError as e:
        log.error("Application injoignable ou clé refusée : %s", e)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
