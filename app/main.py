"""Point d'entrée de l'application (Vercel et uvicorn : app.main:app).

Si le démarrage échoue (base de données absente ou injoignable, mot de passe refusé...),
on affiche une page de diagnostic en français au lieu d'une erreur 500 muette.
"""
from __future__ import annotations

import html
import os
import re
import sys
import traceback

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

# Vercel cherche une variable « app = FastAPI(...) » au premier niveau de ce fichier.
app = FastAPI(title="Numeris Prospection (diagnostic)")
conn = None

try:
    from .web import app as _web_app, conn  # noqa: F811
    app = _web_app
except Exception as exc:  # démarrage impossible : page de diagnostic
    traceback.print_exc(file=sys.stderr)  # visible dans les logs Vercel

    def _hide_password(text: str) -> str:
        return re.sub(r"(://[^:/@\s]+:)[^@\s]+@", r"\1***@", text)

    def _hints(msg: str) -> list[str]:
        low = msg.lower()
        url = next((os.environ.get(k) for k in ("NUMERIS_DATABASE_URL", "DATABASE_URL", "POSTGRES_URL") if os.environ.get(k)), "")
        hints = []
        if not url:
            hints.append("Aucune variable DATABASE_URL n'est visible par ce déploiement. Vérifiez qu'elle est cochée pour "
                         "cet environnement (Production et Preview), puis relancez un Redeploy.")
        else:
            if not url.startswith(("postgres://", "postgresql://")):
                hints.append("DATABASE_URL doit commencer par postgresql:// (copiez l'URI complète).")
            if url != url.strip():
                hints.append("DATABASE_URL se termine par un espace ou un retour à la ligne : modifiez la variable sur Vercel, "
                             "supprimez tout ce qui suit /postgres, enregistrez puis Redeploy.")
            if "[" in url or "]" in url:
                hints.append("L'adresse contient encore des crochets : remplacez [YOUR-PASSWORD] par le mot de passe, sans crochets.")
            if "supabase.co:5432" in url:
                hints.append("C'est l'adresse « Direct » de Supabase, injoignable depuis Vercel. Prenez « Transaction pooler » (port 6543).")
        if "password authentication failed" in low or "authentication" in low:
            hints.append("Mot de passe refusé. Réinitialisez-le dans Supabase (Project Settings > Database) avec seulement "
                         "des lettres et des chiffres, mettez à jour DATABASE_URL puis Redeploy.")
        if "could not translate host name" in low or "name or service not known" in low or "nodename" in low:
            hints.append("Adresse du serveur introuvable : vérifiez la partie après le @ (souvent un caractère spécial "
                         "dans le mot de passe coupe l'adresse).")
        if "connection refused" in low:
            hints.append("Le serveur refuse la connexion : vérifiez le port (6543 pour le pooler Supabase) et l'adresse.")
        if "network is unreachable" in low or "timeout" in low or "timed out" in low:
            hints.append("Serveur injoignable : utilisez l'adresse « Transaction pooler » (pooler.supabase.com:6543).")
        if "tenant or user not found" in low:
            hints.append("Le pooler ne reconnaît pas l'utilisateur : l'identifiant doit être de la forme postgres.<code-du-projet>.")
        if not hints:
            hints.append("Envoyez cette page (sans mot de passe) à la DSI ou à Claude pour analyse.")
        return hints

    _msg = _hide_password(f"{exc.__class__.__name__} : {exc}")
    _items = "".join(f"<li>{html.escape(h)}</li>" for h in _hints(_msg))
    _page = f"""<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>Numeris Prospection : démarrage impossible</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:760px;margin:60px auto;padding:0 20px;color:#1b2033}}
h1{{color:#0025AA}}pre{{background:#f4f6fb;padding:12px;border-radius:8px;white-space:pre-wrap}}li{{margin:8px 0}}</style></head>
<body><h1>L'application ne peut pas démarrer</h1><p>Erreur reçue :</p><pre>{html.escape(_msg)}</pre>
<h2>Que faire</h2><ul>{_items}</ul></body></html>"""

    @app.get("/{path:path}", response_class=HTMLResponse)
    def _diagnostic(path: str = ""):
        return HTMLResponse(_page, status_code=503)
