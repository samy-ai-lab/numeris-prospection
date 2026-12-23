"""Application web Numeris Prospection (FastAPI). Point d'entrée : app/main.py."""
from __future__ import annotations

import csv
import io
import json
import os
import secrets
from datetime import date, datetime, timedelta

from fastapi import Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from . import connections, db, learning, services, ui
from .connectors import config as conn_config
from .auth import ROLES, check_password, hash_password
from .markdown import render as md_render
from .pipeline import engine
from .pipeline.conditions import OPERATORS
from .pipeline.nodes import FIELDS, Ctx, catalog
from .seed import ensure_default_pipeline

BASE_DIR = os.path.dirname(__file__)
conn = db.connect()
db.init(conn)
ensure_default_pipeline(conn)

secret = os.environ.get("NUMERIS_SECRET") or db.get_setting(conn, "session_secret")
if not secret:
    secret = secrets.token_hex(32)
    db.set_setting(conn, "session_secret", secret)
if not db.get_setting(conn, "worker_key") and not os.environ.get("NUMERIS_WORKER_KEY"):
    db.set_setting(conn, "worker_key", secrets.token_urlsafe(32))

app = FastAPI(title="Numeris Prospection")
app.add_middleware(SessionMiddleware, secret_key=secret, max_age=60 * 60 * 24 * 14, same_site="lax",
                   https_only=bool(os.environ.get("VERCEL")))
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))
templates.env.globals.update(STAGES=db.STAGES, STAGE_LABELS=db.STAGE_LABELS, RESULTS=db.RESULTS,
                             RESULT_LABELS=db.RESULT_LABELS, ROLES=ROLES)
templates.env.filters["md"] = md_render
templates.env.filters["fromjson"] = lambda s: json.loads(s) if s else []
ui.register(templates.env)


def worker_key() -> str:
    return os.environ.get("NUMERIS_WORKER_KEY") or db.get_setting(conn, "worker_key")


def apply_connections() -> dict:
    """Charge les clés de la page Connexions dans les connecteurs (aperçus et tests côté serveur)."""
    vals = connections.values(conn)
    conn_config.set_values(vals)
    return vals


apply_connections()

ONLINE_AFTER = 180  # secondes sans nouvelles avant de considérer le PC hors ligne


def worker_state() -> dict:
    st = db.get_setting(conn, "worker_status") or {}
    seen = st.get("seen_at")
    age = (datetime.now() - datetime.fromisoformat(seen)).total_seconds() if seen else None
    st["online"] = age is not None and age < ONLINE_AFTER and st.get("state") != "arrete"
    st["age_s"] = age
    st["run_request"] = db.get_setting(conn, "run_request")
    return st


def night_settings() -> dict:
    return {"enabled": True, "start": "22:00", "end": "06:00", **(db.get_setting(conn, "night") or {})}


def weekly_goal() -> int:
    return int(db.get_setting(conn, "weekly_goal") or 30)


def monday() -> str:
    d = date.today()
    return (d - timedelta(days=d.weekday())).isoformat()


def call_queue(user, exclude: int | None = None, limit: int = 30):
    """Ma file d'appels : rappels arrivés à échéance d'abord, puis les meilleures notes."""
    today = date.today().isoformat()
    return conn.execute(
        "SELECT * FROM companies WHERE ((stage='a_appeler' AND (owner_id=? OR owner_id IS NULL))"
        " OR (stage='rappel' AND owner_id=? AND substr(next_action_at,1,10)<=?)) AND id<>?"
        " ORDER BY CASE WHEN stage='rappel' THEN 0 ELSE 1 END, next_action_at IS NULL, next_action_at, score DESC NULLS LAST, id LIMIT ?",
        (user["id"], user["id"], today, exclude or 0, limit),
    ).fetchall()


# ------------------------------------------------------------------ utilisateurs
class Redirect(Exception):
    def __init__(self, url):
        self.url = url


@app.exception_handler(Redirect)
async def _redir(request, exc):
    return RedirectResponse(exc.url, status_code=303)


def current_user(request: Request):
    uid = request.session.get("uid")
    user = conn.execute("SELECT * FROM users WHERE id=? AND active=1", (uid,)).fetchone() if uid else None
    if not user:
        if not conn.execute("SELECT 1 FROM users").fetchone():
            raise Redirect("/setup")
        raise Redirect("/login")
    return user


def bureau(user=Depends(current_user)):
    if user["role"] != "bureau":
        raise HTTPException(403, "Réservé au bureau")
    return user


def nav_counts(user) -> dict:
    """Petits compteurs affichés dans le menu (fiches à valider, appels qui attendent)."""
    today = date.today().isoformat()
    row = conn.execute(
        "SELECT SUM(CASE WHEN stage='a_valider' THEN 1 ELSE 0 END) a_valider,"
        " SUM(CASE WHEN (stage='a_appeler' AND (owner_id=? OR owner_id IS NULL))"
        " OR (stage='rappel' AND owner_id=? AND substr(next_action_at,1,10)<=?) THEN 1 ELSE 0 END) calls"
        " FROM companies", (user["id"], user["id"], today)).fetchone()
    return {"a_valider": row["a_valider"] or 0, "calls": row["calls"] or 0}


def render(request, name, user, **ctx):
    flash = request.session.pop("flash", None)
    return templates.TemplateResponse(request, name, {"user": user, "path": request.url.path, "flash": flash,
                                                      "nav": nav_counts(user), **ctx})


def flash(request, text: str, kind: str = "ok", celebrate: bool = False):
    request.session["flash"] = {"text": text, "kind": kind, "celebrate": celebrate}


@app.get("/setup", response_class=HTMLResponse)
def setup_form(request: Request):
    if conn.execute("SELECT 1 FROM users").fetchone():
        return RedirectResponse("/login", 303)
    return templates.TemplateResponse(request, "setup.html", {"user": None, "need_code": bool(SETUP_CODE)})


# En ligne, le premier compte (bureau) n'est créé qu'avec ce code (variable NUMERIS_SETUP_CODE).
SETUP_CODE = os.environ.get("NUMERIS_SETUP_CODE", "")


@app.post("/setup")
def setup(request: Request, name: str = Form(...), email: str = Form(...), password: str = Form(...),
          code: str = Form("")):
    if conn.execute("SELECT 1 FROM users").fetchone():
        return RedirectResponse("/login", 303)
    if SETUP_CODE and not secrets.compare_digest(code.strip(), SETUP_CODE):
        return templates.TemplateResponse(request, "setup.html", {"user": None, "need_code": True,
                                                                  "error": "Code d'installation incorrect."}, status_code=403)
    if len(password) < 10:
        return templates.TemplateResponse(request, "setup.html", {"user": None, "need_code": bool(SETUP_CODE),
                                                                  "error": "Mot de passe : 10 caractères minimum."})
    with db.tx(conn):
        cur = conn.execute("INSERT INTO users(email,name,role,password_hash,created_at) VALUES(?,?,?,?,?)",
                           (email.strip().lower(), name.strip(), "bureau", hash_password(password), db.now()))
    request.session["uid"] = cur.lastrowid
    return RedirectResponse("/", 303)


@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    return templates.TemplateResponse(request, "login.html", {"user": None})


@app.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...)):
    u = conn.execute("SELECT * FROM users WHERE email=? AND active=1", (email.strip().lower(),)).fetchone()
    if not u or not check_password(password, u["password_hash"]):
        return templates.TemplateResponse(request, "login.html", {"user": None, "error": "Email ou mot de passe incorrect."}, status_code=401)
    request.session["uid"] = u["id"]
    return RedirectResponse("/", 303)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", 303)


# ------------------------------------------------------------------ tableau de bord
@app.get("/", response_class=HTMLResponse)
def home(request: Request, user=Depends(current_user)):
    counts = {r["stage"]: r["n"] for r in conn.execute("SELECT stage, COUNT(*) n FROM companies GROUP BY stage")}
    today = date.today().isoformat()
    mine = call_queue(user)
    upcoming = conn.execute(
        "SELECT * FROM companies WHERE stage='rappel' AND owner_id=? AND substr(next_action_at,1,10)>? ORDER BY next_action_at LIMIT 6",
        (user["id"], today)).fetchall()
    my_week = conn.execute(
        "SELECT COUNT(*) n, SUM(CASE WHEN result='interesse' THEN 1 ELSE 0 END) hot FROM interactions"
        " WHERE kind='appel' AND user_id=? AND created_at>=?", (user["id"], monday())).fetchone()
    transmitted = conn.execute(
        "SELECT * FROM companies WHERE stage='transmis' AND charge_id=? ORDER BY updated_at DESC", (user["id"],)
    ).fetchall()
    week = conn.execute(
        "SELECT COUNT(*) n, AVG(duration_s) d FROM interactions WHERE kind='appel' AND created_at>=?",
        ((date.today() - timedelta(days=7)).isoformat(),),
    ).fetchone()
    recent = conn.execute(
        "SELECT i.*, c.name company, u.name author FROM interactions i JOIN companies c ON c.id=i.company_id"
        " LEFT JOIN users u ON u.id=i.user_id ORDER BY i.created_at DESC LIMIT 12"
    ).fetchall()
    last_run = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    return render(request, "home.html", user, counts=counts, mine=mine, transmitted=transmitted, week=week,
                  recent=recent, last_run=last_run, upcoming=upcoming, my_week=my_week, goal=weekly_goal(),
                  worker=worker_state() if user["role"] == "bureau" else None)


# ------------------------------------------------------------------ entreprises
@app.get("/leads", response_class=HTMLResponse)
def leads(request: Request, stage: str = "", q: str = "", owner: str = "", user=Depends(current_user)):
    sql, args = "SELECT c.*, u.name owner_name FROM companies c LEFT JOIN users u ON u.id=c.owner_id WHERE 1=1", []
    if stage:
        sql += " AND c.stage=?"
        args.append(stage)
    if q:
        sql += " AND (c.name LIKE ? OR c.city LIKE ? OR c.naf LIKE ? OR c.siren LIKE ?)"
        args += [f"%{q}%"] * 4
    if owner == "moi":
        sql += " AND c.owner_id=?"
        args.append(user["id"])
    sql += " ORDER BY c.score DESC NULLS LAST, c.updated_at DESC LIMIT 500"
    rows = conn.execute(sql, args).fetchall()
    users = conn.execute("SELECT id, name, role FROM users WHERE active=1 ORDER BY name").fetchall()
    counts = {r["stage"]: r["n"] for r in conn.execute("SELECT stage, COUNT(*) n FROM companies GROUP BY stage")}
    return render(request, "leads.html", user, rows=rows, stage=stage, q=q, owner=owner, users=users,
                  counts=counts, total=sum(counts.values()))


@app.post("/leads/bulk")
async def leads_bulk(request: Request, user=Depends(current_user)):
    form = await request.form()
    ids = [int(x) for x in form.getlist("ids")]
    action = form.get("action")
    if ids:
        marks = ",".join("?" * len(ids))
        with db.tx(conn):
            if action == "valider":
                conn.execute(f"UPDATE companies SET stage='a_appeler', updated_at=? WHERE stage='a_valider' AND id IN ({marks})", (db.now(), *ids))
            elif action == "assigner" and form.get("owner_id"):
                conn.execute(f"UPDATE companies SET owner_id=?, updated_at=? WHERE id IN ({marks})", (int(form["owner_id"]), db.now(), *ids))
            elif action == "ecarter":
                conn.execute(f"UPDATE companies SET stage='perdu', lost_reason='Écartée à la validation', updated_at=? WHERE id IN ({marks})", (db.now(), *ids))
            elif action == "repartir":
                given = services.assign_balanced(conn, ids)
                flash(request, ("Réparti : " + ", ".join(f"{n} pour {who}" for who, n in given.items()) + ".") if given
                      else "Aucun démarcheur actif : ajoute des membres avec le rôle Démarcheur dans Paramètres.", "ok" if given else "err")
    return RedirectResponse(request.headers.get("referer") or "/leads", 303)


def get_company(cid: int):
    c = conn.execute("SELECT * FROM companies WHERE id=?", (cid,)).fetchone()
    if not c:
        raise HTTPException(404, "Entreprise introuvable")
    return c


@app.get("/leads/new", response_class=HTMLResponse)
def lead_new_form(request: Request, user=Depends(current_user)):
    callers = conn.execute("SELECT id, name FROM users WHERE active=1 AND role='demarcheur' AND id<>? ORDER BY name",
                           (user["id"],)).fetchall()
    return render(request, "lead_new.html", user, chips=ui.reminder_chips(), callers=callers)


# ------------------------------------------------------------------ validation rapide (une fiche à la fois)
@app.get("/valider", response_class=HTMLResponse)
def review(request: Request, user=Depends(current_user)):
    skip = [int(x) for x in request.session.get("review_skip", [])][-200:]
    marks = ",".join("?" * len(skip)) or "0"
    rows = conn.execute(f"SELECT * FROM companies WHERE stage='a_valider' AND id NOT IN ({marks})"
                        " ORDER BY score DESC NULLS LAST, id LIMIT 1", skip).fetchall()
    if not rows and skip:       # on a tout vu : on repropose celles mises de côté
        request.session["review_skip"] = []
        rows = conn.execute("SELECT * FROM companies WHERE stage='a_valider' ORDER BY score DESC NULLS LAST, id LIMIT 1").fetchall()
    total = conn.execute("SELECT COUNT(*) n FROM companies WHERE stage='a_valider'").fetchone()["n"]
    done = request.session.get("review_done", 0)
    c = rows[0] if rows else None
    summary = conn.execute("SELECT * FROM summaries WHERE company_id=?", (c["id"],)).fetchone() if c else None
    users = conn.execute("SELECT id, name, role FROM users WHERE active=1 ORDER BY name").fetchall()
    return render(request, "review.html", user, c=c, summary=summary, total=total, done=done, users=users,
                  signals=json.loads(c["signals"] or "{}") if c else {},
                  details=json.loads(c["score_details"] or "[]") if c else [])


@app.post("/valider/{cid}")
def review_decide(request: Request, cid: int, action: str = Form(...), owner_id: str = Form(""),
                  reason: str = Form(""), user=Depends(current_user)):
    get_company(cid)
    with db.tx(conn):
        if action == "garder":
            conn.execute("UPDATE companies SET stage='a_appeler', owner_id=COALESCE(?, owner_id), updated_at=? WHERE id=? AND stage='a_valider'",
                         (int(owner_id) if owner_id.isdigit() else None, db.now(), cid))
        elif action == "ecarter":
            conn.execute("UPDATE companies SET stage='perdu', lost_reason=?, updated_at=? WHERE id=? AND stage='a_valider'",
                         ("Écartée à la validation" + (f" : {reason.strip()}" if reason.strip() else ""), db.now(), cid))
    if action == "plus_tard":       # repasse en fin de liste (pour cette session)
        request.session["review_skip"] = [*request.session.get("review_skip", []), cid][-200:]
    elif action in ("garder", "ecarter"):
        request.session["review_done"] = request.session.get("review_done", 0) + 1
    return RedirectResponse("/valider", 303)


@app.post("/leads/new")
def lead_new(request: Request, name: str = Form(...), siren: str = Form(""), website: str = Form(""),
             phone: str = Form(""), city: str = Form(""), source: str = Form("Saisie manuelle"),
             is_former_client: str = Form(""), contact_name: str = Form(""), contact_role: str = Form(""),
             note: str = Form(""), result: str = Form(""), next_at: str = Form(""), for_whom: str = Form("moi"),
             user=Depends(current_user)):
    """Saisie rapide (souvent depuis le téléphone) : l'entreprise, le contact, et l'appel déjà passé."""
    siren = siren.replace(" ", "").strip()
    if (siren and db.is_opposed(conn, siren=siren)) or (phone.strip() and db.is_opposed(conn, phone=phone.strip())):
        flash(request, f"{name.strip()} a demandé à ne plus être contactée (liste d'opposition) : elle n'a pas été ajoutée.", "err")
        return RedirectResponse("/leads/new", 303)
    dup = None
    if siren:
        dup = conn.execute("SELECT id, name FROM companies WHERE siren=?", (siren,)).fetchone()
    if not dup and phone.strip():
        dup = conn.execute("SELECT id, name FROM companies WHERE replace(phone,' ','')=?", (phone.replace(" ", "").strip(),)).fetchone()
    if dup:
        flash(request, f"{dup['name']} est déjà dans le cahier : voici sa fiche.", "info")
        return RedirectResponse(f"/leads/{dup['id']}", 303)
    stage = "a_appeler"   # repérée par un membre : pas besoin de validation, elle va dans sa file
    with db.tx(conn):
        cid, _ = db.upsert_company(conn, {"name": name.strip(), "siren": siren or None, "website": website.strip() or None,
                                           "phone": phone.strip() or None, "city": city.strip() or None},
                                    stage, source.strip() or "Saisie manuelle")
        owner_label = None
        if is_former_client:
            conn.execute("UPDATE companies SET is_former_client=1, stage='gagne' WHERE id=?", (cid,))
        elif result or for_whom in ("", "moi"):
            conn.execute("UPDATE companies SET owner_id=COALESCE(owner_id, ?) WHERE id=?", (user["id"], cid))
        elif for_whom == "auto":
            given = services.assign_balanced(conn, [cid])
            owner_label = next(iter(given), None)
        elif for_whom.isdigit():
            who = conn.execute("SELECT id, name FROM users WHERE id=? AND active=1 AND role='demarcheur'", (int(for_whom),)).fetchone()
            if who:
                conn.execute("UPDATE companies SET owner_id=? WHERE id=?", (who["id"], cid))
                owner_label = who["name"]
        if contact_name.strip():
            conn.execute("INSERT INTO contacts(company_id,name,role,phone,email,source,collected_at) VALUES(?,?,?,?,?,?,?)",
                         (cid, contact_name.strip(), contact_role.strip() or None, None, None, "Échange direct", db.now()))
    if result in db.RESULT_LABELS and not is_former_client:
        services.log_call(conn, cid, user["id"], result, note.strip(), None, next_at or None)
        flash(request, f"{name.strip()} ajoutée avec ton appel. " + RESULT_FLASH[result], celebrate=result == "interesse")
        return RedirectResponse(f"/leads/{cid}" + ("#transmettre" if result == "interesse" else ""), 303)
    if note.strip():
        with db.tx(conn):
            conn.execute("INSERT INTO interactions(company_id,user_id,kind,note,created_at) VALUES(?,?,?,?,?)",
                         (cid, user["id"], "note", note.strip(), db.now()))
    if owner_label:
        flash(request, f"{name.strip()} ajoutée à la file de {owner_label}.")
    elif not is_former_client and for_whom not in ("", "moi"):
        flash(request, f"{name.strip()} ajoutée au cahier, visible par toute l'équipe.")
    else:
        flash(request, f"{name.strip()} ajoutée à ta file d'appels." if not is_former_client else f"{name.strip()} ajoutée aux anciens clients.")
    return RedirectResponse(f"/leads/{cid}", 303)


@app.get("/leads/{cid}", response_class=HTMLResponse)
def lead(request: Request, cid: int, user=Depends(current_user)):
    c = get_company(cid)
    summary = conn.execute("SELECT * FROM summaries WHERE company_id=?", (cid,)).fetchone()
    contacts = conn.execute("SELECT * FROM contacts WHERE company_id=? ORDER BY id", (cid,)).fetchall()
    history = conn.execute(
        "SELECT i.*, u.name author FROM interactions i LEFT JOIN users u ON u.id=i.user_id WHERE company_id=? ORDER BY created_at DESC",
        (cid,)).fetchall()
    users = conn.execute("SELECT id, name, role FROM users WHERE active=1 ORDER BY name").fetchall()
    signals = json.loads(c["signals"] or "{}")
    suite = request.query_params.get("suite") == "1"
    left = len(call_queue(user, exclude=cid, limit=200)) if suite else 0
    return render(request, "lead.html", user, c=c, summary=summary, contacts=contacts, history=history,
                  users=users, signals=signals, details=json.loads(c["score_details"] or "[]"),
                  suite=suite, left=left, prices=active_prices(), chips=ui.reminder_chips(),
                  charges=[u for u in users if u["role"] in ("charge", "bureau")])


RESULT_FLASH = {"injoignable": "Pas joignable, c'est noté.", "rappeler": "Rappel programmé.",
                "pas_interesse": "Noté : pas intéressé.", "interesse": "Bravo, une entreprise intéressée !",
                "oppose": "Entreprise retirée : elle ne sera plus appelée."}


def _transmit(cid: int, charge_id: int, message: str, user) -> str:
    ch = conn.execute("SELECT * FROM users WHERE id=? AND role IN ('charge','bureau')", (charge_id,)).fetchone()
    if not ch:
        raise HTTPException(400, "Chargé de contrat inconnu")
    with db.tx(conn):
        conn.execute("UPDATE companies SET stage='transmis', charge_id=?, updated_at=? WHERE id=?", (charge_id, db.now(), cid))
        conn.execute("INSERT INTO interactions(company_id,user_id,kind,note,summarized,created_at) VALUES(?,?,?,?,1,?)",
                     (cid, user["id"], "transmission", f"Transmis à {ch['name']}. {message}".strip(), db.now()))
    return ch["name"]


@app.post("/leads/{cid}/call")
def lead_call(request: Request, cid: int, result: str = Form(...), note: str = Form(""), duration_s: str = Form(""),
              next_at: str = Form(""), charge_id: str = Form(""), message: str = Form(""), chain: str = Form(""),
              user=Depends(current_user)):
    c = get_company(cid)
    if result not in db.RESULT_LABELS:
        raise HTTPException(400, "Résultat inconnu")
    if result in ("injoignable", "rappeler") and not c["owner_id"]:
        with db.tx(conn):   # celui qui appelle garde la fiche pour le rappel
            conn.execute("UPDATE companies SET owner_id=? WHERE id=?", (user["id"], cid))
    services.log_call(conn, cid, user["id"], result, note.strip(), int(duration_s) if duration_s.isdigit() else None,
                      next_at or None)
    text = RESULT_FLASH[result]
    if result == "interesse" and charge_id.isdigit():
        text = f"Bravo ! {c['name']} est transmise à {_transmit(cid, int(charge_id), message.strip(), user)}."
    elif result == "interesse":
        flash(request, text + " Choisis à qui la transmettre.", celebrate=True)
        return RedirectResponse(f"/leads/{cid}#transmettre", 303)
    if chain:
        nxt = call_queue(user, exclude=cid, limit=1)
        flash(request, text + (f" Suivant : {nxt[0]['name']}." if nxt else " Ta file est vide, bravo !"),
              celebrate=result == "interesse")
        return RedirectResponse(f"/leads/{nxt[0]['id']}?suite=1" if nxt else "/", 303)
    flash(request, text, celebrate=result == "interesse")
    return RedirectResponse(f"/leads/{cid}", 303)


@app.get("/appels")
def next_call(request: Request, apres: int = 0, user=Depends(current_user)):
    """Bouton « Appeler » : ouvre la prochaine entreprise de ma file, en mode enchaînement.
    « Passer » (apres=id) met la fiche de côté jusqu'à la fin de la session."""
    skipped = request.session.get("call_skip", [])
    if apres:
        skipped = [*skipped, apres][-100:]
        request.session["call_skip"] = skipped
    queue = call_queue(user, limit=len(skipped) + 1 if skipped else 1)
    nxt = [r for r in queue if r["id"] not in skipped][:1]
    if not nxt and skipped:          # tout a été passé : on recommence la boucle
        request.session["call_skip"] = []
        nxt = call_queue(user, exclude=apres, limit=1)
    if not nxt:
        flash(request, "Aucun appel en attente. Valide de nouvelles entreprises pour remplir ta file.", "info")
        return RedirectResponse("/", 303)
    return RedirectResponse(f"/leads/{nxt[0]['id']}?suite=1", 303)


@app.post("/leads/{cid}/transmit")
def lead_transmit(request: Request, cid: int, charge_id: int = Form(...), message: str = Form(""), user=Depends(current_user)):
    get_company(cid)
    flash(request, f"Transmis à {_transmit(cid, charge_id, message.strip(), user)}.")
    return RedirectResponse(f"/leads/{cid}", 303)


def _amount(v: str) -> float | None:
    v = (v or "").replace("€", "").replace(" ", "").replace(",", ".").strip()
    try:
        return round(float(v), 2) if v else None
    except ValueError:
        return None


@app.post("/leads/{cid}/outcome")
def lead_outcome(request: Request, cid: int, outcome: str = Form(...), reason: str = Form(""), amount: str = Form(""),
                 mission: str = Form(""), user=Depends(current_user)):
    get_company(cid)
    if outcome not in ("gagne", "perdu"):
        raise HTTPException(400)
    amt = _amount(amount) if outcome == "gagne" else None
    note = ("Mission signée" + (f" : {mission.strip()}" if mission.strip() else "")
            + (f", {amt:g} €" if amt else "") + ". " if outcome == "gagne" else "Refus. ") + reason.strip()
    with db.tx(conn):
        conn.execute("UPDATE companies SET stage=?, outcome=?, lost_reason=?, deal_amount=?, deal_mission=?, updated_at=? WHERE id=?",
                     (outcome, "signe" if outcome == "gagne" else "refus", reason.strip() or None, amt,
                      mission.strip() or None, db.now(), cid))
        conn.execute("INSERT INTO interactions(company_id,user_id,kind,note,created_at) VALUES(?,?,?,?,?)",
                     (cid, user["id"], "note", note.strip(), db.now()))
    flash(request, "Mission signée, bravo à toute l'équipe !" if outcome == "gagne" else "C'est noté.", celebrate=outcome == "gagne")
    return RedirectResponse(f"/leads/{cid}", 303)


@app.post("/leads/{cid}/update")
def lead_update(cid: int, stage: str = Form(...), owner_id: str = Form(""), phone: str = Form(""),
                website: str = Form(""), next_at: str = Form(""), user=Depends(current_user)):
    get_company(cid)
    if stage not in db.STAGE_LABELS:
        raise HTTPException(400)
    with db.tx(conn):
        conn.execute("UPDATE companies SET stage=?, owner_id=?, phone=?, website=?, next_action_at=?, updated_at=? WHERE id=?",
                     (stage, int(owner_id) if owner_id else None, phone or None, website or None, next_at or None, db.now(), cid))
    return RedirectResponse(f"/leads/{cid}", 303)


@app.post("/leads/{cid}/summary")
def lead_summary(cid: int, markdown: str = Form(...), user=Depends(current_user)):
    get_company(cid)
    services.save_summary(conn, cid, markdown, [], by_ai=False)
    return RedirectResponse(f"/leads/{cid}", 303)


@app.post("/leads/{cid}/contact")
def lead_contact(cid: int, name: str = Form(...), role: str = Form(""), phone: str = Form(""), email: str = Form(""),
                 source: str = Form(...), user=Depends(current_user)):
    get_company(cid)
    with db.tx(conn):
        conn.execute("INSERT INTO contacts(company_id,name,role,phone,email,source,collected_at) VALUES(?,?,?,?,?,?,?)",
                     (cid, name.strip(), role or None, phone or None, email or None, source, db.now()))
    return RedirectResponse(f"/leads/{cid}", 303)


@app.post("/leads/{cid}/oppose")
def lead_oppose(cid: int, user=Depends(current_user)):
    c = get_company(cid)
    with db.tx(conn):
        conn.execute("INSERT INTO opposition(siren, phone, reason, created_at) VALUES(?,?,?,?)",
                     (c["siren"], c["phone"], "Ajout manuel", db.now()))
        conn.execute("UPDATE companies SET stage='oppose', updated_at=? WHERE id=?", (db.now(), cid))
        conn.execute("UPDATE contacts SET opposed=1 WHERE company_id=?", (cid,))
    return RedirectResponse(f"/leads/{cid}", 303)


# ------------------------------------------------------------------ pipelines
@app.get("/pipelines", response_class=HTMLResponse)
def pipelines(request: Request, user=Depends(current_user)):
    rows = conn.execute("SELECT * FROM pipelines ORDER BY id").fetchall()
    runs = conn.execute("SELECT r.*, p.name pname FROM runs r LEFT JOIN pipelines p ON p.id=r.pipeline_id ORDER BY r.id DESC LIMIT 20").fetchall()
    from .pipeline.templates import TEMPLATES
    return render(request, "pipelines.html", user, rows=rows, runs=runs, templates=TEMPLATES)


@app.post("/pipelines/new")
def pipeline_new(name: str = Form(...), user=Depends(bureau)):
    from .seed import default_drawflow
    df = default_drawflow()
    with db.tx(conn):
        cur = conn.execute("INSERT INTO pipelines(name, graph, drawflow, active, updated_at) VALUES(?,?,?,0,?)",
                           (name.strip(), json.dumps(engine.from_drawflow(df)), json.dumps(df), db.now()))
    return RedirectResponse(f"/pipelines/{cur.lastrowid}", 303)


@app.post("/pipelines/template/{tid}")
def pipeline_from_template(request: Request, tid: str, user=Depends(bureau)):
    from .pipeline import templates as tpl
    if tid not in tpl.BY_ID:
        raise HTTPException(404)
    t = tpl.BY_ID[tid]
    same = conn.execute("SELECT id FROM pipelines WHERE name=?", (t["name"],)).fetchone()
    if same:
        flash(request, "Cette recette existe déjà : la voici.", "info")
        return RedirectResponse(f"/pipelines/{same['id']}", 303)
    df = tpl.drawflow(tid)
    with db.tx(conn):
        cur = conn.execute("INSERT INTO pipelines(name, description, graph, drawflow, active, updated_at) VALUES(?,?,?,?,1,?)",
                           (t["name"], t["description"], json.dumps(engine.from_drawflow(df)), json.dumps(df), db.now()))
    flash(request, "Recette créée et active. Teste-la avec « Tester sur 10 entreprises », puis lance-la depuis Connexions.")
    return RedirectResponse(f"/pipelines/{cur.lastrowid}", 303)


@app.get("/pipelines/{pid}/export")
def pipeline_export(pid: int, user=Depends(bureau)):
    p = conn.execute("SELECT * FROM pipelines WHERE id=?", (pid,)).fetchone()
    if not p:
        raise HTTPException(404)
    body = {"format": "numeris-recette-1", "name": p["name"], "description": p["description"], "drawflow": json.loads(p["drawflow"] or "{}")}
    import unicodedata
    ascii_name = unicodedata.normalize("NFKD", p["name"]).encode("ascii", "ignore").decode().lower()
    safe = "-".join("".join(ch if ch.isalnum() else " " for ch in ascii_name).split())[:40] or "recette"
    return JSONResponse(body, headers={"Content-Disposition": f'attachment; filename="{safe}.json"'})


@app.post("/pipelines/import")
async def pipeline_import(request: Request, file: UploadFile, user=Depends(bureau)):
    try:
        body = json.loads((await file.read()).decode("utf-8-sig"))
        df = body["drawflow"]
        graph = engine.from_drawflow(df)
    except Exception:
        flash(request, "Fichier non reconnu : il faut une recette exportée depuis cette page (.json).", "err")
        return RedirectResponse("/pipelines", 303)
    errors = engine.validate(graph)
    with db.tx(conn):
        cur = conn.execute("INSERT INTO pipelines(name, description, graph, drawflow, active, updated_at) VALUES(?,?,?,?,0,?)",
                           ((body.get("name") or "Recette importée")[:120], body.get("description") or "", json.dumps(graph),
                            json.dumps(df), db.now()))
    flash(request, "Recette importée (en pause). " + (f"À corriger : {errors[0]}" if errors else "Active-la dans l'éditeur quand elle te convient."),
          "info" if errors else "ok")
    return RedirectResponse(f"/pipelines/{cur.lastrowid}", 303)


@app.get("/pipelines/{pid}", response_class=HTMLResponse)
def pipeline_edit(request: Request, pid: int, user=Depends(current_user)):
    p = conn.execute("SELECT * FROM pipelines WHERE id=?", (pid,)).fetchone()
    if not p:
        raise HTTPException(404)
    return render(request, "editor.html", user, p=p, catalog=json.dumps(catalog(), ensure_ascii=False),
                  fields=json.dumps(FIELDS, ensure_ascii=False), operators=json.dumps(OPERATORS, ensure_ascii=False))


@app.post("/pipelines/{pid}/save")
async def pipeline_save(request: Request, pid: int, user=Depends(bureau)):
    body = await request.json()
    df = body.get("drawflow") or {}
    graph = engine.from_drawflow(df)
    errors = engine.validate(graph)
    with db.tx(conn):
        conn.execute("UPDATE pipelines SET name=?, description=?, graph=?, drawflow=?, active=?, updated_at=? WHERE id=?",
                     (body.get("name") or "Pipeline", body.get("description") or "", json.dumps(graph), json.dumps(df),
                      1 if body.get("active") and not errors else 0, db.now(), pid))
    return JSONResponse({"ok": not errors, "errors": errors})


@app.post("/pipelines/{pid}/preview")
async def pipeline_preview(request: Request, pid: int, user=Depends(bureau)):
    """Aperçu sur 10 entreprises maximum par source, sans rien enregistrer."""
    body = await request.json()
    graph = engine.from_drawflow(body.get("drawflow") or {})
    errors = engine.validate(graph)
    if errors:
        return JSONResponse({"ok": False, "errors": errors})
    apply_connections()
    try:
        items, ctx = engine.run(graph, Ctx(reference=learning.reference(conn), preview=True))
    except Exception as e:
        return JSONResponse({"ok": False, "errors": [f"{e.__class__.__name__} : {e}"]})
    slim = [{k: it.get(k) for k in ("name", "siren", "city", "naf", "effectif_min", "score", "score_details", "stage")} for it in items]
    return JSONResponse({"ok": True, "items": slim, "log": ctx.log})


@app.post("/pipelines/{pid}/delete")
def pipeline_delete(pid: int, user=Depends(bureau)):
    with db.tx(conn):
        conn.execute("DELETE FROM pipelines WHERE id=?", (pid,))
    return RedirectResponse("/pipelines", 303)


@app.get("/runs/{rid}", response_class=HTMLResponse)
def run_detail(request: Request, rid: int, user=Depends(current_user)):
    r = conn.execute("SELECT r.*, p.name pname FROM runs r LEFT JOIN pipelines p ON p.id=r.pipeline_id WHERE r.id=?", (rid,)).fetchone()
    if not r:
        raise HTTPException(404)
    return render(request, "run.html", user, r=r, log=json.loads(r["log"] or "[]"))


# ------------------------------------------------------------------ apprentissage
@app.get("/learning", response_class=HTMLResponse)
def learning_page(request: Request, user=Depends(current_user)):
    pipes = conn.execute("SELECT * FROM pipelines ORDER BY id").fetchall()
    sugg = []
    for p in pipes:
        for s in learning.suggestions_for_pipeline(conn, json.loads(p["graph"])):
            sugg.append({"pipeline": p, **s})
    return render(request, "learning.html", user, sugg=sugg, sectors=learning.sector_stats(conn),
                  calls=learning.call_stats(conn), profiles=learning.client_profiles(conn),
                  lessons=learning.lessons(conn), min_outcomes=learning.MIN_OUTCOMES)


@app.post("/learning/apply")
def learning_apply(pipeline_id: int = Form(...), node_id: str = Form(...), user=Depends(bureau)):
    p = conn.execute("SELECT * FROM pipelines WHERE id=?", (pipeline_id,)).fetchone()
    if not p:
        raise HTTPException(404)
    graph = json.loads(p["graph"])
    df = json.loads(p["drawflow"] or "{}")
    stats = {s["node"]: s for s in learning.suggestions_for_pipeline(conn, graph)}
    s = stats.get(node_id)
    if not s or not s["enough"]:
        raise HTTPException(400, "Pas assez de résultats pour ajuster le score.")
    new_rules = [{k: r[k] for k in ("label", "field", "op", "value")} | {"points": r["suggested"]} for r in s["rules"]]
    node = df["drawflow"]["Home"]["data"][node_id]
    node["data"]["params"]["rules"] = new_rules
    graph = engine.from_drawflow(df)
    with db.tx(conn):
        conn.execute("UPDATE pipelines SET graph=?, drawflow=?, updated_at=? WHERE id=?",
                     (json.dumps(graph), json.dumps(df), db.now(), pipeline_id))
    return RedirectResponse("/learning", 303)


# ------------------------------------------------------------------ paramètres
@app.get("/settings", response_class=HTMLResponse)
def settings(request: Request, user=Depends(bureau)):
    users = conn.execute("SELECT * FROM users ORDER BY name").fetchall()
    opp = conn.execute("SELECT * FROM opposition ORDER BY id DESC LIMIT 200").fetchall()
    partners = conn.execute("SELECT * FROM partners ORDER BY id DESC").fetchall()
    return render(request, "settings.html", user, users=users, opp=opp, partners=partners, worker_key=worker_key(),
                  prices=conn.execute("SELECT * FROM prices ORDER BY sort, id").fetchall(), goal=weekly_goal())


@app.post("/settings/users")
def settings_user(name: str = Form(...), email: str = Form(...), role: str = Form(...), password: str = Form(...),
                  user=Depends(bureau)):
    if role not in ROLES or len(password) < 10:
        raise HTTPException(400, "Rôle inconnu ou mot de passe trop court (10 caractères).")
    with db.tx(conn):
        conn.execute("INSERT INTO users(email,name,role,password_hash,created_at) VALUES(?,?,?,?,?)",
                     (email.strip().lower(), name.strip(), role, hash_password(password), db.now()))
    return RedirectResponse("/settings", 303)


@app.post("/settings/users/{uid}/toggle")
def settings_user_toggle(uid: int, user=Depends(bureau)):
    if uid != user["id"]:
        with db.tx(conn):
            conn.execute("UPDATE users SET active=1-active WHERE id=?", (uid,))
    return RedirectResponse("/settings", 303)


@app.post("/settings/import")
async def settings_import(request: Request, file: UploadFile, kind: str = Form("prospects"), user=Depends(bureau)):
    """Import CSV (séparateur , ou ;). Colonnes reconnues : nom, siren, site, telephone, ville, contact,
    fonction, email, source. kind=clients marque les lignes comme anciens clients."""
    raw = (await file.read()).decode("utf-8-sig", errors="replace")
    dialect = csv.Sniffer().sniff(raw[:2000], delimiters=",;") if raw.strip() else csv.excel
    reader = csv.DictReader(io.StringIO(raw), dialect=dialect)
    norm = lambda d: {(k or "").strip().lower(): (v or "").strip() for k, v in d.items()}
    n = 0
    to_assign: list[int] = []
    with db.tx(conn):
        for row in map(norm, reader):
            name = row.get("nom") or row.get("entreprise") or row.get("name")
            if not name:
                continue
            siren = (row.get("siren") or "").replace(" ", "")[:9] or None
            if siren and db.is_opposed(conn, siren=siren):
                continue
            source = row.get("source") or ("Anciens clients" if kind == "clients" else f"Import {file.filename}")
            cid, _ = db.upsert_company(conn, {"name": name, "siren": siren, "website": row.get("site") or None,
                                               "phone": row.get("telephone") or row.get("téléphone") or None,
                                               "city": row.get("ville") or None, "naf": row.get("naf") or None,
                                               "tranche_effectif": row.get("tranche") or None},
                                        {"clients": "gagne", "repartir": "a_appeler"}.get(kind, "a_valider"), source)
            if kind == "repartir":
                to_assign.append(cid)
            if kind == "clients":
                conn.execute("UPDATE companies SET is_former_client=1, stage='gagne' WHERE id=?", (cid,))
            if row.get("contact"):
                conn.execute("INSERT INTO contacts(company_id,name,role,phone,email,source,collected_at) VALUES(?,?,?,?,?,?,?)",
                             (cid, row["contact"], row.get("fonction") or None, row.get("telephone_contact") or None,
                              row.get("email") or None, source, db.now()))
            n += 1
        given = services.assign_balanced(conn, [c for c in to_assign
                                                if conn.execute("SELECT owner_id FROM companies WHERE id=?", (c,)).fetchone()[0] is None])
    if given:
        flash(request, "Réparti : " + ", ".join(f"{k} pour {w}" for w, k in given.items()) + ".")
    return RedirectResponse(f"/settings?imported={n}", 303)


@app.post("/settings/opposition")
def settings_opposition(siren: str = Form(""), phone: str = Form(""), reason: str = Form(""), user=Depends(bureau)):
    if siren or phone:
        with db.tx(conn):
            conn.execute("INSERT INTO opposition(siren, phone, reason, created_at) VALUES(?,?,?,?)",
                         (siren.strip() or None, phone.strip() or None, reason or "Ajout manuel", db.now()))
            if siren:
                conn.execute("UPDATE companies SET stage='oppose' WHERE siren=?", (siren.strip(),))
    return RedirectResponse("/settings", 303)


@app.post("/settings/partners")
def settings_partner(name: str = Form(...), kind: str = Form(...), contact: str = Form(""), note: str = Form(""),
                     user=Depends(bureau)):
    with db.tx(conn):
        conn.execute("INSERT INTO partners(name,kind,contact,note,created_at) VALUES(?,?,?,?,?)",
                     (name, kind, contact or None, note or None, db.now()))
    return RedirectResponse("/settings#partenaires", 303)


@app.post("/settings/retention")
def settings_retention(user=Depends(bureau)):
    """Purge RGPD : contacts sans échange depuis 3 ans (hors clients)."""
    with db.tx(conn):
        conn.execute("DELETE FROM contacts WHERE company_id IN (SELECT id FROM companies WHERE is_former_client=0 AND stage<>'gagne'"
                     " AND COALESCE(last_contact_at, collected_at) < ?)",
                     ((date.today() - timedelta(days=3 * 365)).isoformat(),))
    return RedirectResponse("/settings", 303)


# ------------------------------------------------------------------ équipe
@app.get("/equipe", response_class=HTMLResponse)
def team(request: Request, periode: str = "semaine", user=Depends(current_user)):
    since = {"semaine": monday(), "mois": date.today().replace(day=1).isoformat(),
             "30j": (date.today() - timedelta(days=30)).isoformat()}.get(periode, monday())
    rows = conn.execute(
        "SELECT u.id, u.name, u.role,"
        " (SELECT COUNT(*) FROM interactions i WHERE i.user_id=u.id AND i.kind='appel' AND i.created_at>=?) calls,"
        " (SELECT COALESCE(SUM(duration_s),0) FROM interactions i WHERE i.user_id=u.id AND i.kind='appel' AND i.created_at>=?) secs,"
        " (SELECT COUNT(*) FROM interactions i WHERE i.user_id=u.id AND i.kind='appel' AND i.result='interesse' AND i.created_at>=?) hot,"
        " (SELECT COUNT(*) FROM interactions i WHERE i.user_id=u.id AND i.kind='transmission' AND i.created_at>=?) sent,"
        " (SELECT COUNT(*) FROM companies c WHERE c.charge_id=u.id AND c.stage='gagne' AND c.updated_at>=?) won,"
        " (SELECT COALESCE(SUM(deal_amount),0) FROM companies c WHERE c.charge_id=u.id AND c.stage='gagne' AND c.updated_at>=?) amount"
        " FROM users u WHERE u.active=1 ORDER BY calls DESC, u.name", (since,) * 6).fetchall()
    totals = {k: sum((r[k] or 0) for r in rows) for k in ("calls", "secs", "hot", "sent", "won", "amount")}
    days = []
    for i in range(13, -1, -1):
        d = (date.today() - timedelta(days=i)).isoformat()
        n = conn.execute("SELECT COUNT(*) n FROM interactions WHERE kind='appel' AND substr(created_at,1,10)=?", (d,)).fetchone()["n"]
        days.append({"d": d, "n": n})
    return render(request, "team.html", user, rows=rows, totals=totals, periode=periode, goal=weekly_goal(), days=days,
                  pipeline={r["stage"]: r["n"] for r in conn.execute("SELECT stage, COUNT(*) n FROM companies GROUP BY stage")})


# ------------------------------------------------------------------ grille de prix du bureau
def active_prices():
    return conn.execute("SELECT * FROM prices WHERE active=1 ORDER BY sort, id").fetchall()


@app.post("/settings/prices")
def settings_price_add(mission: str = Form(...), unit: str = Form(""), price_min: str = Form(""), price_max: str = Form(""),
                       note: str = Form(""), user=Depends(bureau)):
    with db.tx(conn):
        n = conn.execute("SELECT COUNT(*) n FROM prices").fetchone()["n"]
        conn.execute("INSERT INTO prices(mission,unit,price_min,price_max,note,sort,active) VALUES(?,?,?,?,?,?,1)",
                     (mission.strip(), unit.strip() or None, _amount(price_min), _amount(price_max), note.strip() or None, n))
    return RedirectResponse("/settings#prix", 303)


@app.post("/settings/prices/{pid}/delete")
def settings_price_delete(pid: int, user=Depends(bureau)):
    with db.tx(conn):
        conn.execute("DELETE FROM prices WHERE id=?", (pid,))
    return RedirectResponse("/settings#prix", 303)


@app.post("/settings/goal")
def settings_goal(goal: int = Form(...), user=Depends(bureau)):
    db.set_setting(conn, "weekly_goal", max(1, min(goal, 500)))
    return RedirectResponse("/settings#objectif", 303)


# ------------------------------------------------------------------ connexions (briques externes)
@app.get("/connexions", response_class=HTMLResponse)
def connexions(request: Request, user=Depends(bureau)):
    vals = connections.values(conn)
    stored = db.get_setting(conn, "connections", {}) or {}
    cards = []
    for sdef in connections.SERVICES:
        fields = []
        for f in sdef["fields"]:
            v = vals.get(f["key"], "")
            from_env = bool(os.environ.get(f["key"])) and f["key"] not in stored
            fields.append({**f, "value": connections.masked(v) if f["kind"] == "secret" else v, "has": bool(v),
                           "from_env": from_env})
        cards.append({**sdef, "fields": fields, "status": connections.status(conn, sdef["id"], vals)})
    w = worker_state()
    m = w.get("machine") or {}
    reco = connections.recommend_model(m.get("ram_gb"), m.get("vram_gb"), m.get("apple")) if m else None
    base = str(request.base_url).rstrip("/")
    return render(request, "connexions.html", user, cards=cards, worker=w, models=connections.MODELS, reco=reco,
                  current_model=vals.get("OLLAMA_MODEL"), night=night_settings(), base_url=base, worker_key=worker_key(),
                  pipes=conn.execute("SELECT id, name, active FROM pipelines ORDER BY id").fetchall(),
                  last_run=conn.execute("SELECT r.*, p.name pname FROM runs r LEFT JOIN pipelines p ON p.id=r.pipeline_id ORDER BY r.id DESC LIMIT 1").fetchone(),
                  ready=sum(1 for c in cards if c["status"] == "ready"))


@app.post("/connexions/night")
def connexions_night(request: Request, start: str = Form("22:00"), end: str = Form("06:00"), enabled: str = Form(""),
                     user=Depends(bureau)):
    db.set_setting(conn, "night", {"enabled": bool(enabled), "start": start[:5], "end": end[:5]})
    flash(request, "Horaires de nuit enregistrés.")
    return RedirectResponse("/connexions#pc", 303)


@app.post("/connexions/run")
def connexions_run(request: Request, pipeline_id: str = Form(""), user=Depends(bureau)):
    """Demande au PC de lancer une recherche tout de suite (il la prend à son prochain signal, moins d'une minute)."""
    db.set_setting(conn, "run_request", {"by": user["name"], "at": db.now(),
                                         "pipelines": [int(pipeline_id)] if pipeline_id.isdigit() else []})
    w = worker_state()
    busy = w["online"] and w.get("state") in ("recherche", "fiches")
    flash(request, "Demande enregistrée : elle partira à la fin de la recherche en cours." if busy
          else "Demande envoyée : le PC la prend dans la minute." if w["online"]
          else "Demande enregistrée : elle partira dès que le PC sera allumé.", "ok" if w["online"] else "info")
    return RedirectResponse("/connexions#pc", 303)


@app.post("/connexions/run/cancel")
def connexions_run_cancel(user=Depends(bureau)):
    db.set_setting(conn, "run_request", None)
    return RedirectResponse("/connexions#pc", 303)


@app.post("/connexions/key")
def connexions_new_key(request: Request, user=Depends(bureau)):
    if os.environ.get("NUMERIS_WORKER_KEY"):
        flash(request, "La clé du PC est fixée par la variable NUMERIS_WORKER_KEY : change-la dans Vercel.", "err")
    else:
        db.set_setting(conn, "worker_key", secrets.token_urlsafe(32))
        flash(request, "Nouvelle clé créée : relance l'installation sur le PC avec la nouvelle commande.")
    return RedirectResponse("/connexions#pc", 303)


@app.post("/connexions/{sid}")
async def connexions_save(request: Request, sid: str, user=Depends(bureau)):
    if sid not in connections.BY_ID:
        raise HTTPException(404)
    form = await request.form()
    connections.save(conn, sid, dict(form))
    apply_connections()
    flash(request, f"{connections.BY_ID[sid]['name']} : enregistré.")
    return RedirectResponse(f"/connexions#{sid}", 303)


@app.post("/connexions/{sid}/test")
async def connexions_test(request: Request, sid: str, user=Depends(bureau)):
    if sid not in connections.BY_ID:
        raise HTTPException(404)
    form = await request.form()
    res = connections.run_test(conn, sid, form.get("arg", ""))
    db.set_setting(conn, f"test_{sid}", {**res, "at": db.now()})
    return JSONResponse(res)


# ------------------------------------------------------------------ API du PC de nuit
def check_worker(request: Request):
    if not secrets.compare_digest(request.headers.get("X-Worker-Key", ""), worker_key() or "-"):
        raise HTTPException(401, "Clé du PC invalide")


@app.get("/api/worker/jobs")
def api_jobs(request: Request):
    check_worker(request)
    pipes = conn.execute("SELECT id, name, graph FROM pipelines WHERE active=1").fetchall()
    return {"pipelines": [{"id": p["id"], "name": p["name"], "graph": json.loads(p["graph"])} for p in pipes],
            "reference": learning.reference(conn), "config": worker_config()}


def worker_config() -> dict:
    """Clés et réglages pour le PC (l'adresse d'Ollama reste celle réglée sur la machine)."""
    return {k: v for k, v in connections.values(conn).items() if k != "OLLAMA_URL"}


@app.post("/api/worker/heartbeat")
async def api_heartbeat(request: Request):
    """Le PC donne de ses nouvelles chaque minute ; on lui répond s'il doit lancer une recherche."""
    check_worker(request)
    body = await request.json()
    keep = {k: body.get(k) for k in ("state", "detail", "version", "machine", "ollama_ok", "models", "model")}
    keep["seen_at"] = datetime.now().isoformat(timespec="seconds")
    db.set_setting(conn, "worker_status", keep)
    req = db.get_setting(conn, "run_request") if body.get("accept_run") else None
    if req:                 # remise une seule fois, et seulement à un PC libre (sinon elle attend)
        db.set_setting(conn, "run_request", None)
    return {"run_now": req, "config": worker_config(), "night": night_settings()}


@app.post("/api/worker/results")
async def api_results(request: Request):
    check_worker(request)
    body = await request.json()
    res = services.ingest(conn, body.get("pipeline_id"), body.get("items") or [], body.get("log") or [],
                          body.get("status", "ok"), body.get("run_id"))
    return res


@app.get("/api/worker/summaries")
def api_summaries(request: Request):
    check_worker(request)
    return {"todo": services.summaries_todo(conn)}


@app.post("/api/worker/summaries")
async def api_summaries_save(request: Request):
    check_worker(request)
    body = await request.json()
    for s in body.get("summaries") or []:
        services.save_summary(conn, int(s["company_id"]), s["markdown"], [int(i) for i in s.get("interaction_ids") or []])
    return {"ok": True}


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return RedirectResponse("/static/favicon.svg", 301)


@app.get("/healthz")
def healthz():
    return {"ok": True, "time": datetime.now().isoformat(timespec="seconds")}
