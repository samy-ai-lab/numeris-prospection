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

from . import db, learning, services, ui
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
    return templates.TemplateResponse(request, name, {"user": user, "path": request.url.path,
                                                      "nav": nav_counts(user), **ctx})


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
    mine = conn.execute(
        "SELECT * FROM companies WHERE ((stage='a_appeler' AND (owner_id=? OR owner_id IS NULL))"
        " OR (stage='rappel' AND owner_id=? AND substr(next_action_at,1,10)<=?)) ORDER BY next_action_at IS NULL, next_action_at, score DESC LIMIT 30",
        (user["id"], user["id"], today),
    ).fetchall()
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
                  recent=recent, last_run=last_run)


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
    return RedirectResponse(request.headers.get("referer") or "/leads", 303)


def get_company(cid: int):
    c = conn.execute("SELECT * FROM companies WHERE id=?", (cid,)).fetchone()
    if not c:
        raise HTTPException(404, "Entreprise introuvable")
    return c


@app.get("/leads/new", response_class=HTMLResponse)
def lead_new_form(request: Request, user=Depends(current_user)):
    return render(request, "lead_new.html", user)


@app.post("/leads/new")
def lead_new(request: Request, name: str = Form(...), siren: str = Form(""), website: str = Form(""),
             phone: str = Form(""), city: str = Form(""), source: str = Form("Saisie manuelle"),
             is_former_client: str = Form(""), user=Depends(current_user)):
    if siren and db.is_opposed(conn, siren=siren.strip()):
        raise HTTPException(400, "Cette entreprise est sur la liste d'opposition.")
    with db.tx(conn):
        cid, _ = db.upsert_company(conn, {"name": name.strip(), "siren": siren.strip() or None, "website": website.strip() or None,
                                           "phone": phone.strip() or None, "city": city.strip() or None},
                                    "a_valider", source.strip() or "Saisie manuelle")
        if is_former_client:
            conn.execute("UPDATE companies SET is_former_client=1, stage='gagne' WHERE id=?", (cid,))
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
    return render(request, "lead.html", user, c=c, summary=summary, contacts=contacts, history=history,
                  users=users, signals=signals, details=json.loads(c["score_details"] or "[]"))


@app.post("/leads/{cid}/call")
def lead_call(cid: int, result: str = Form(...), note: str = Form(""), duration_s: str = Form(""),
              next_at: str = Form(""), user=Depends(current_user)):
    get_company(cid)
    if result not in db.RESULT_LABELS:
        raise HTTPException(400, "Résultat inconnu")
    services.log_call(conn, cid, user["id"], result, note.strip(), int(duration_s) if duration_s.isdigit() else None,
                      next_at or None)
    if result == "interesse":
        return RedirectResponse(f"/leads/{cid}#transmettre", 303)
    return RedirectResponse(f"/leads/{cid}", 303)


@app.post("/leads/{cid}/transmit")
def lead_transmit(cid: int, charge_id: int = Form(...), message: str = Form(""), user=Depends(current_user)):
    get_company(cid)
    ch = conn.execute("SELECT * FROM users WHERE id=? AND role IN ('charge','bureau')", (charge_id,)).fetchone()
    if not ch:
        raise HTTPException(400, "Chargé de contrat inconnu")
    with db.tx(conn):
        conn.execute("UPDATE companies SET stage='transmis', charge_id=?, updated_at=? WHERE id=?", (charge_id, db.now(), cid))
        conn.execute("INSERT INTO interactions(company_id,user_id,kind,note,summarized,created_at) VALUES(?,?,?,?,1,?)",
                     (cid, user["id"], "transmission", f"Transmis à {ch['name']}. {message}".strip(), db.now()))
    return RedirectResponse(f"/leads/{cid}", 303)


@app.post("/leads/{cid}/outcome")
def lead_outcome(cid: int, outcome: str = Form(...), reason: str = Form(""), user=Depends(current_user)):
    get_company(cid)
    if outcome not in ("gagne", "perdu"):
        raise HTTPException(400)
    with db.tx(conn):
        conn.execute("UPDATE companies SET stage=?, outcome=?, lost_reason=?, updated_at=? WHERE id=?",
                     (outcome, "signe" if outcome == "gagne" else "refus", reason.strip() or None, db.now(), cid))
        conn.execute("INSERT INTO interactions(company_id,user_id,kind,note,created_at) VALUES(?,?,?,?,?)",
                     (cid, user["id"], "note", ("Mission signée. " if outcome == "gagne" else "Refus. ") + reason.strip(), db.now()))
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
    return render(request, "pipelines.html", user, rows=rows, runs=runs)


@app.post("/pipelines/new")
def pipeline_new(name: str = Form(...), user=Depends(bureau)):
    from .seed import default_drawflow
    df = default_drawflow()
    with db.tx(conn):
        cur = conn.execute("INSERT INTO pipelines(name, graph, drawflow, active, updated_at) VALUES(?,?,?,0,?)",
                           (name.strip(), json.dumps(engine.from_drawflow(df)), json.dumps(df), db.now()))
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
    return render(request, "settings.html", user, users=users, opp=opp, partners=partners, worker_key=worker_key())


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
async def settings_import(file: UploadFile, kind: str = Form("prospects"), user=Depends(bureau)):
    """Import CSV (séparateur , ou ;). Colonnes reconnues : nom, siren, site, telephone, ville, contact,
    fonction, email, source. kind=clients marque les lignes comme anciens clients."""
    raw = (await file.read()).decode("utf-8-sig", errors="replace")
    dialect = csv.Sniffer().sniff(raw[:2000], delimiters=",;") if raw.strip() else csv.excel
    reader = csv.DictReader(io.StringIO(raw), dialect=dialect)
    norm = lambda d: {(k or "").strip().lower(): (v or "").strip() for k, v in d.items()}
    n = 0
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
                                        "gagne" if kind == "clients" else "a_valider", source)
            if kind == "clients":
                conn.execute("UPDATE companies SET is_former_client=1, stage='gagne' WHERE id=?", (cid,))
            if row.get("contact"):
                conn.execute("INSERT INTO contacts(company_id,name,role,phone,email,source,collected_at) VALUES(?,?,?,?,?,?,?)",
                             (cid, row["contact"], row.get("fonction") or None, row.get("telephone_contact") or None,
                              row.get("email") or None, source, db.now()))
            n += 1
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


# ------------------------------------------------------------------ API du PC de nuit
def check_worker(request: Request):
    if not secrets.compare_digest(request.headers.get("X-Worker-Key", ""), worker_key() or "-"):
        raise HTTPException(401, "Clé du PC invalide")


@app.get("/api/worker/jobs")
def api_jobs(request: Request):
    check_worker(request)
    pipes = conn.execute("SELECT id, name, graph FROM pipelines WHERE active=1").fetchall()
    return {"pipelines": [{"id": p["id"], "name": p["name"], "graph": json.loads(p["graph"])} for p in pipes],
            "reference": learning.reference(conn)}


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
