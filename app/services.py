"""Opérations métier partagées entre l'application web et l'API du PC de nuit."""
from __future__ import annotations

import json

from . import db
from .pipeline.nodes import render_summary

SIGNAL_KEYS = [
    "has_it_staff", "it_staff_words", "website_https", "bodacc_recent", "bodacc_events", "job_offer_it",
    "job_offers", "lookalike", "same_sector_as_client", "departement", "google_rating", "ai", "errors",
    "above_threshold", "siret", "date_creation",
]


def assign_balanced(conn, company_ids: list[int]) -> dict:
    """Répartit des fiches entre les démarcheurs actifs : chacune va à celui qui a le moins d'appels en attente.
    Sans démarcheur, les fiches restent sans propriétaire (visibles par toute l'équipe)."""
    people = conn.execute("SELECT id, name FROM users WHERE active=1 AND role='demarcheur' ORDER BY id").fetchall()
    if not people or not company_ids:
        return {}
    load = {p["id"]: 0 for p in people}
    for r in conn.execute("SELECT owner_id, COUNT(*) n FROM companies WHERE stage IN ('a_appeler','rappel')"
                          " AND owner_id IS NOT NULL GROUP BY owner_id").fetchall():
        if r["owner_id"] in load:
            load[r["owner_id"]] = r["n"]
    given: dict[int, int] = {}
    for cid in company_ids:
        uid = min(load, key=lambda u: (load[u], u))
        conn.execute("UPDATE companies SET owner_id=? WHERE id=?", (uid, cid))
        load[uid] += 1
        given[uid] = given.get(uid, 0) + 1
    names = {p["id"]: p["name"] for p in people}
    return {names[u]: n for u, n in given.items()}


def ingest(conn, pipeline_id: int | None, items: list[dict], log: list, status: str = "ok",
           run_id: int | None = None) -> dict:
    """Enregistre le résultat d'une exécution de pipeline dans le cahier commun.

    Le PC envoie les résultats par paquets (limite de taille des requêtes sur Vercel) :
    le premier paquet crée l'exécution, les suivants passent son run_id et s'y ajoutent."""
    created = updated = skipped = 0
    to_assign: list[int] = []
    with db.tx(conn):
        for it in items:
            if db.is_opposed(conn, it.get("siren"), it.get("phone")):
                skipped += 1
                continue
            it["signals"] = {k: it.get(k) for k in SIGNAL_KEYS if it.get(k) is not None}
            if isinstance(it.get("ai"), dict) and not it.get("naf_label"):
                it["naf_label"] = None
            cid, is_new = db.upsert_company(conn, it, it.get("stage") or "a_valider", it.get("source") or "pipeline")
            created += is_new
            updated += not is_new
            if it.get("assign"):
                row = conn.execute("SELECT stage, owner_id FROM companies WHERE id=?", (cid,)).fetchone()
                if row["stage"] == "a_appeler" and not row["owner_id"]:
                    to_assign.append(cid)
            md = it.get("summary_md") or render_summary(it)
            row = conn.execute("SELECT confirmed, version FROM summaries WHERE company_id=?", (cid,)).fetchone()
            if not row:
                conn.execute("INSERT INTO summaries(company_id, markdown, by_ai, confirmed, updated_at) VALUES(?,?,1,0,?)",
                             (cid, md, db.now()))
            elif not row["confirmed"]:
                conn.execute("UPDATE summaries SET markdown=?, version=version+1, by_ai=1, updated_at=? WHERE company_id=?",
                             (md, db.now(), cid))
        given = assign_balanced(conn, to_assign)
        if given:
            log = list(log or []) + [{"node": "répartition", "level": "info",
                                      "msg": "Fiches réparties : " + ", ".join(f"{n} pour {who}" for who, n in given.items())}]
        run = conn.execute("SELECT id, log FROM runs WHERE id=?", (run_id,)).fetchone() if run_id else None
        if run:
            full_log = json.loads(run["log"] or "[]") + list(log or [])
            conn.execute("UPDATE runs SET finished_at=?, status=?, created=created+?, updated=updated+?, log=? WHERE id=?",
                         (db.now(), status, created, updated, json.dumps(full_log, ensure_ascii=False), run["id"]))
            run_id = run["id"]
        else:
            run_id = conn.execute(
                "INSERT INTO runs(pipeline_id, started_at, finished_at, status, created, updated, log) VALUES(?,?,?,?,?,?,?)",
                (pipeline_id, db.now(), db.now(), status, created, updated, json.dumps(log, ensure_ascii=False)),
            ).lastrowid
    return {"created": created, "updated": updated, "skipped_opposed": skipped, "run_id": run_id, "assigned": given}


def summaries_todo(conn, limit: int = 50) -> list[dict]:
    """Entreprises ayant de nouvelles notes non résumées (sans coordonnées de personnes)."""
    rows = conn.execute(
        "SELECT DISTINCT c.id, c.name FROM companies c JOIN interactions i ON i.company_id=c.id"
        " WHERE i.summarized=0 AND i.note IS NOT NULL AND i.note<>'' LIMIT ?", (limit,)
    ).fetchall()
    out = []
    for r in rows:
        s = conn.execute("SELECT markdown FROM summaries WHERE company_id=?", (r["id"],)).fetchone()
        notes = conn.execute(
            "SELECT id, created_at, result, note FROM interactions WHERE company_id=? AND summarized=0 AND note<>'' ORDER BY created_at",
            (r["id"],),
        ).fetchall()
        out.append({"company_id": r["id"], "name": r["name"], "summary": s["markdown"] if s else "",
                    "notes": [dict(n) for n in notes]})
    return out


def save_summary(conn, company_id: int, markdown: str, interaction_ids: list[int], by_ai: bool = True) -> None:
    with db.tx(conn):
        row = conn.execute("SELECT 1 FROM summaries WHERE company_id=?", (company_id,)).fetchone()
        if row:
            conn.execute("UPDATE summaries SET markdown=?, version=version+1, by_ai=?, confirmed=?, updated_at=? WHERE company_id=?",
                         (markdown, int(by_ai), int(not by_ai), db.now(), company_id))
        else:
            conn.execute("INSERT INTO summaries(company_id, markdown, by_ai, confirmed, updated_at) VALUES(?,?,?,?,?)",
                         (company_id, markdown, int(by_ai), int(not by_ai), db.now()))
        if interaction_ids:
            conn.execute(f"UPDATE interactions SET summarized=1 WHERE id IN ({','.join('?' * len(interaction_ids))}) AND company_id=?",
                         (*interaction_ids, company_id))


def log_call(conn, company_id: int, user_id: int, result: str, note: str, duration_s: int | None,
             next_at: str | None) -> None:
    stage_for = {"injoignable": None, "rappeler": "rappel", "pas_interesse": "perdu", "interesse": "interesse", "oppose": "oppose"}
    with db.tx(conn):
        conn.execute(
            "INSERT INTO interactions(company_id, user_id, kind, result, duration_s, note, created_at) VALUES(?,?,?,?,?,?,?)",
            (company_id, user_id, "appel", result, duration_s, note, db.now()),
        )
        sets = {"last_contact_at": db.now(), "updated_at": db.now()}
        if stage_for.get(result):
            sets["stage"] = stage_for[result]
        if result == "pas_interesse" and note:
            sets["lost_reason"] = note[:200]
        if next_at:
            sets["next_action_at"] = next_at
            sets["next_action"] = "Rappeler"
            if result in ("injoignable", "rappeler"):
                sets["stage"] = "rappel"
        if result == "oppose":
            c = conn.execute("SELECT siren, phone FROM companies WHERE id=?", (company_id,)).fetchone()
            conn.execute("INSERT INTO opposition(siren, phone, reason, created_at) VALUES(?,?,?,?)",
                         (c["siren"], c["phone"], "Refus lors d'un appel", db.now()))
            sets["next_action_at"] = None
        conn.execute(f"UPDATE companies SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?", (*sets.values(), company_id))
