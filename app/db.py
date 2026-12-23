"""Base de données du cahier commun.

SQLite en local (fichier data/numeris.db), PostgreSQL en ligne (Vercel + Neon) dès que
la variable DATABASE_URL est définie. Une seule source de vérité : le PC de nuit n'y
accède jamais directement, il passe par l'API de l'application (app/main.py).
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(os.environ.get("NUMERIS_DB", Path(__file__).resolve().parent.parent / "data" / "numeris.db"))


def database_url() -> str | None:
    """URL PostgreSQL si elle existe (Neon via Vercel fournit DATABASE_URL)."""
    for k in ("NUMERIS_DATABASE_URL", "DATABASE_URL", "POSTGRES_URL"):
        v = (os.environ.get(k) or "").strip()  # un copier-coller ajoute souvent un retour à la ligne
        if v and v.startswith(("postgres://", "postgresql://")):
            return v
    return None

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('demarcheur','charge','bureau')),
    password_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY,
    siren TEXT UNIQUE,
    name TEXT NOT NULL,
    naf TEXT,
    naf_label TEXT,
    tranche_effectif TEXT,
    effectif_min INTEGER,
    address TEXT,
    code_postal TEXT,
    city TEXT,
    website TEXT,
    phone TEXT,
    generic_email TEXT,
    dirigeant TEXT,
    is_former_client INTEGER NOT NULL DEFAULT 0,
    score INTEGER,
    score_details TEXT,          -- JSON : [{label, points}]
    signals TEXT,                -- JSON : données d'enrichissement utiles
    stage TEXT NOT NULL DEFAULT 'a_valider',
    owner_id INTEGER REFERENCES users(id),
    charge_id INTEGER REFERENCES users(id),
    next_action TEXT,
    next_action_at TEXT,
    outcome TEXT,                -- signe / refus / NULL
    lost_reason TEXT,
    source TEXT NOT NULL,        -- d'où vient l'entreprise (RGPD)
    collected_at TEXT NOT NULL,  -- date de collecte (RGPD)
    last_contact_at TEXT,        -- base de la durée de conservation (3 ans)
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_companies_stage ON companies(stage);

CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    role TEXT,
    phone TEXT,
    email TEXT,
    source TEXT NOT NULL,
    collected_at TEXT NOT NULL,
    opposed INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS summaries (
    company_id INTEGER PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE,
    markdown TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    by_ai INTEGER NOT NULL DEFAULT 0,
    confirmed INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS interactions (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id),
    kind TEXT NOT NULL,          -- appel, email, note, transmission
    result TEXT,                 -- injoignable, rappeler, pas_interesse, interesse, oppose
    duration_s INTEGER,
    note TEXT,
    summarized INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS opposition (
    id INTEGER PRIMARY KEY,
    siren TEXT,
    phone TEXT,
    reason TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS partners (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,          -- interim, esn, plateforme
    contact TEXT,
    status TEXT NOT NULL DEFAULT 'a_contacter',
    note TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pipelines (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    graph TEXT NOT NULL,         -- JSON : {nodes:[...], edges:[...]}
    drawflow TEXT,               -- JSON brut de l'éditeur (positions)
    active INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    pipeline_id INTEGER REFERENCES pipelines(id) ON DELETE SET NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,        -- ok, erreur, apercu
    created INTEGER NOT NULL DEFAULT 0,
    updated INTEGER NOT NULL DEFAULT 0,
    log TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prices (
    id INTEGER PRIMARY KEY,
    mission TEXT NOT NULL,       -- ex. Installation d'un poste
    unit TEXT,                   -- ex. par poste, par demi-journée
    price_min REAL,
    price_max REAL,
    note TEXT,                   -- ce qui est compris, marge de négociation
    sort INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1
);
"""

STAGES = [
    ("a_valider", "À valider"),
    ("a_appeler", "À appeler"),
    ("rappel", "Rappel programmé"),
    ("interesse", "Intéressé"),
    ("transmis", "Transmis"),
    ("gagne", "Signé"),
    ("perdu", "Perdu"),
    ("oppose", "Opposé"),
]
STAGE_LABELS = dict(STAGES)

RESULTS = [
    ("injoignable", "Pas joignable"),
    ("rappeler", "À rappeler"),
    ("pas_interesse", "Pas intéressé"),
    ("interesse", "Intéressé"),
    ("oppose", "Ne plus appeler"),
]
RESULT_LABELS = dict(RESULTS)


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def is_postgres(conn) -> bool:
    return conn.__class__.__name__ == "PgConnection"


def connect(path: Path | str | None = None):
    """Ouvre la base : PostgreSQL si path (ou DATABASE_URL) est une URL postgres, sinon SQLite."""
    url = str(path) if path and str(path).startswith(("postgres://", "postgresql://")) else (None if path else database_url())
    if url:
        from .pg import PgConnection
        return PgConnection(url)
    if os.environ.get("VERCEL") and not path:
        raise RuntimeError("Sur Vercel, ajoutez une base Postgres (Neon) : la variable DATABASE_URL est absente.")
    p = Path(path or DB_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


# Colonnes ajoutées après la V1 : ajoutées automatiquement aux bases existantes.
MIGRATIONS = [
    ("companies", "deal_amount", "REAL"),        # montant signé (chargé de contrat)
    ("companies", "deal_mission", "TEXT"),       # mission signée
]


def _columns(conn, table: str) -> set[str]:
    if is_postgres(conn):
        rows = conn.execute("SELECT column_name FROM information_schema.columns WHERE table_name=?", (table,)).fetchall()
        return {r[0] for r in rows}
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def init(conn) -> None:
    if is_postgres(conn):
        conn.executescript(SCHEMA.replace("id INTEGER PRIMARY KEY", "id SERIAL PRIMARY KEY"))
    else:
        conn.executescript(SCHEMA)
    for table, col, kind in MIGRATIONS:
        if col not in _columns(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
    if not is_postgres(conn):
        conn.commit()


@contextmanager
def tx(conn):
    if is_postgres(conn):
        with conn.transaction():
            yield conn
        return
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def get_setting(conn, key: str, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_setting(conn, key: str, value) -> None:
    conn.execute(
        "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value, ensure_ascii=False)),
    )
    conn.commit()


def is_opposed(conn, siren: str | None = None, phone: str | None = None) -> bool:
    if siren and conn.execute("SELECT 1 FROM opposition WHERE siren=?", (siren,)).fetchone():
        return True
    if phone and conn.execute("SELECT 1 FROM opposition WHERE phone=?", (phone,)).fetchone():
        return True
    return False


COMPANY_FIELDS = [
    "siren", "name", "naf", "naf_label", "tranche_effectif", "effectif_min", "address",
    "code_postal", "city", "website", "phone", "generic_email", "dirigeant",
]


def upsert_company(conn, item: dict, stage: str, source: str) -> tuple[int, bool]:
    """Crée ou met à jour une entreprise issue d'un pipeline. Retourne (id, créée ?).

    Une mise à jour ne relance pas la durée de conservation (leçon de la sanction KASPR) :
    seul un vrai contact met à jour last_contact_at.
    """
    t = now()
    data = {k: item.get(k) for k in COMPANY_FIELDS}
    score = item.get("score")
    details = json.dumps(item.get("score_details", []), ensure_ascii=False)
    signals = json.dumps(item.get("signals", {}), ensure_ascii=False)
    existing = None
    if data.get("siren"):
        existing = conn.execute("SELECT id, stage FROM companies WHERE siren=?", (data["siren"],)).fetchone()
    if existing:
        sets = ", ".join(f"{k}=COALESCE(?, {k})" for k in data)
        conn.execute(
            f"UPDATE companies SET {sets}, score=?, score_details=?, signals=?, updated_at=? WHERE id=?",
            (*data.values(), score, details, signals, t, existing["id"]),
        )
        # On ne fait pas reculer une entreprise déjà en cours de démarchage.
        if existing["stage"] == "a_valider" and stage == "a_appeler":
            conn.execute("UPDATE companies SET stage=? WHERE id=?", (stage, existing["id"]))
        return existing["id"], False
    cols = list(data) + ["score", "score_details", "signals", "stage", "source", "collected_at", "created_at", "updated_at"]
    vals = list(data.values()) + [score, details, signals, stage, source, t, t, t]
    cur = conn.execute(
        f"INSERT INTO companies({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})", vals
    )
    return cur.lastrowid, True
