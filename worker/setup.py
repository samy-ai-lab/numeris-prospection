"""Assistant d'installation du PC de nuit (Windows, Mac, Linux).

    python -m worker.setup --url https://numeris-prospection.vercel.app --key LA-CLE

La commande complète est affichée dans l'appli, page Connexions. L'assistant :
1. vérifie la connexion à l'appli et la clé ;
2. décrit la machine (mémoire, carte graphique) et conseille un modèle d'IA ;
3. vérifie qu'Ollama est installé et télécharge le modèle ;
4. fait un essai de l'IA et mesure sa vitesse ;
5. écrit worker/.env et propose de lancer le mode veille.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.connectors import config, ollama  # noqa: E402
from app.connectors.ollama import MODELS, recommend_model  # noqa: E402
from worker import machine  # noqa: E402

ENV = Path(__file__).with_name(".env")
OK, KO, DOT = "  [ok]", "  [!!]", "  ..."


def say(prefix: str, text: str) -> None:
    print(f"{prefix} {text}", flush=True)


def ask(question: str, default: str = "") -> str:
    try:
        ans = input(f"{question}{f' [{default}]' if default else ''} : ").strip()
    except EOFError:
        ans = ""
    return ans or default


def yes(question: str, default: bool = True) -> bool:
    ans = ask(question + (" (O/n)" if default else " (o/N)")).lower()
    return default if not ans else ans.startswith(("o", "y"))


def read_env() -> dict:
    out = {}
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def write_env(values: dict) -> None:
    lines = ["# Écrit par python -m worker.setup. Les clés d'API se règlent dans l'appli (page Connexions).",
             *[f"{k}={v}" for k, v in values.items() if v not in (None, "")]]
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")


def check_app(url: str, key: str, info: dict) -> dict | None:
    try:
        r = httpx.post(url.rstrip("/") + "/api/worker/heartbeat", headers={"X-Worker-Key": key}, timeout=30,
                       json={"state": "installation", "detail": "assistant d'installation", "machine": info,
                             "ollama_ok": False, "models": [], "version": "setup"})
    except httpx.HTTPError as e:
        say(KO, f"Appli injoignable ({e.__class__.__name__}). Vérifie l'adresse et ta connexion internet.")
        return None
    if r.status_code == 401:
        say(KO, "Clé refusée. Recopie la commande affichée dans l'appli, page Connexions.")
        return None
    if r.status_code >= 400:
        say(KO, f"L'appli répond avec une erreur {r.status_code}.")
        return None
    return r.json()


def find_ollama() -> str | None:
    exe = shutil.which("ollama")
    if exe:
        return exe
    for p in (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
              Path("/usr/local/bin/ollama"), Path("/opt/homebrew/bin/ollama"), Path("/Applications/Ollama.app/Contents/Resources/ollama")):
        if p.exists():
            return str(p)
    return None


def pull(exe: str, model: str) -> bool:
    say(DOT, f"Téléchargement de {model} (plusieurs Go, une seule fois). Ça peut prendre 5 à 20 minutes.")
    try:
        return subprocess.run([exe, "pull", model]).returncode == 0
    except OSError as e:
        say(KO, f"Impossible de lancer ollama : {e}")
        return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Installation du PC de nuit Numeris")
    ap.add_argument("--url", help="adresse de l'appli (ex. https://numeris-prospection.vercel.app)")
    ap.add_argument("--key", help="clé du PC (page Connexions)")
    ap.add_argument("--model", help="forcer un modèle (ex. qwen2.5:7b)")
    ap.add_argument("--yes", action="store_true", help="répondre oui à tout (installation sans questions)")
    ap.add_argument("--no-start", action="store_true", help="ne pas lancer le mode veille à la fin")
    args = ap.parse_args(argv)
    env = read_env()
    print("\n=== Numeris : installation du PC de nuit ===\n")

    url = args.url or env.get("NUMERIS_URL") or ask("Adresse de l'appli", "https://numeris-prospection.vercel.app")
    key = args.key or env.get("NUMERIS_WORKER_KEY") or ask("Clé du PC (page Connexions de l'appli)")
    if not key:
        say(KO, "Il faut la clé du PC : elle est affichée dans l'appli, page Connexions.")
        return 2

    # 1. machine
    info = machine.describe()
    gpu = f"{info['gpu']} ({info['vram_gb']} Go)" if info.get("vram_gb") else (info.get("gpu") or "aucune carte graphique détectée")
    say(OK, f"Machine : {info['os']}, {info['ram_gb']} Go de mémoire, {gpu}")

    # 2. appli
    res = check_app(url, key, info)
    if res is None:
        return 1
    say(OK, "Appli jointe et clé acceptée")
    cfg = res.get("config") or {}

    # 3. modèle
    reco = recommend_model(info.get("ram_gb"), info.get("vram_gb"), info.get("apple"))
    chosen = args.model or cfg.get("OLLAMA_MODEL") or reco
    print("\nModèles possibles :")
    for m in MODELS:
        mark = " <- conseillé pour cette machine" if m["name"] == reco else ""
        print(f"   {m['name']:<14} {m['quality']:<28} {m['for']}{mark}")
    if not args.yes:
        chosen = ask("Modèle à utiliser", chosen)
    if chosen != reco and info.get("ram_gb"):
        size = next((m["size_gb"] for m in MODELS if m["name"] == chosen), None)
        if size and size > (info.get("vram_gb") or info["ram_gb"] / 2):
            say(KO, f"{chosen} risque d'être lent sur cette machine. Conseil : {reco}.")

    # 4. Ollama
    ollama_url = env.get("OLLAMA_URL") or "http://localhost:11434"
    config.set_values({"OLLAMA_URL": ollama_url, "OLLAMA_MODEL": chosen})
    exe = find_ollama()
    if not ollama.available():
        if not exe:
            say(KO, "Ollama n'est pas installé. Télécharge-le sur https://ollama.com/download, installe-le, puis relance cette commande.")
            if platform.system() == "Linux":
                print("      Sur Linux : curl -fsSL https://ollama.com/install.sh | sh")
            return 1
        say(DOT, "Démarrage d'Ollama…")
        try:
            subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
        for _ in range(20):
            if ollama.available():
                break
            time.sleep(1)
    if not ollama.available():
        say(KO, "Ollama est installé mais ne répond pas. Ouvre l'application Ollama puis relance.")
        return 1
    say(OK, f"Ollama répond sur {ollama_url}")
    installed = [m["name"] for m in ollama.models()]
    if chosen not in installed and f"{chosen}:latest" not in installed:
        if not exe:
            say(KO, f"Lance « ollama pull {chosen} » puis relance l'assistant.")
            return 1
        if not (args.yes or yes(f"Télécharger {chosen} maintenant ?")) or not pull(exe, chosen):
            say(KO, f"Modèle non téléchargé. Plus tard : « ollama pull {chosen} ».")
            return 1
    say(OK, f"Modèle {chosen} présent")

    # 5. essai
    say(DOT, "Essai de l'IA (la première réponse prend souvent 20 à 60 secondes, le temps de charger le modèle)…")
    try:
        t = ollama.speed_test(chosen)
    except httpx.HTTPError as e:
        say(KO, f"L'IA n'a pas répondu : {e.__class__.__name__}")
        return 1
    speed = f", environ {round(t['tokens_per_s'] * 0.75)} mots par seconde" if t.get("tokens_per_s") else ""
    say(OK if t["ok"] else KO, f"Réponse en {t['seconds']} s{speed}" + ("" if t["ok"] else " (réponse mal formée : essaie un modèle plus gros)"))
    if t.get("tokens_per_s") and t["tokens_per_s"] < 4:
        say(KO, "C'est lent : une nuit ne suffira que pour une vingtaine d'entreprises. Un modèle plus petit irait plus vite.")

    # 6. .env
    env.update({"NUMERIS_URL": url.rstrip("/"), "NUMERIS_WORKER_KEY": key, "OLLAMA_URL": ollama_url, "OLLAMA_MODEL": chosen})
    write_env(env)
    say(OK, f"Réglages écrits dans {ENV}")
    try:
        httpx.post(url.rstrip("/") + "/api/worker/heartbeat", headers={"X-Worker-Key": key}, timeout=30,
                   json={"state": "attente", "detail": f"installé, {chosen} répond en {t['seconds']} s", "machine": info,
                         "ollama_ok": True, "models": [m["name"] for m in ollama.models()], "model": chosen, "version": "setup"})
    except httpx.HTTPError:
        pass

    print("\nTout est prêt. Le PC apparaît maintenant « en ligne » dans l'appli (page Connexions).")
    print("Pour qu'il travaille, laisse tourner :  python -m worker   (mode veille, Ctrl+C pour arrêter)\n")
    if not args.no_start and (args.yes or yes("Lancer le mode veille maintenant ?")):
        from worker.run_nightly import main as run
        return run(["--veille"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
