"""Connexion PostgreSQL (Neon sur Vercel) avec la même interface que sqlite3.

Le reste du code écrit du SQL simple avec des « ? » : on le traduit ici
(« ? » devient « %s », LIKE devient ILIKE, INSERT renvoie l'id).
Une connexion par fil d'exécution, reconnectée si le serveur l'a fermée
(Neon coupe les connexions inactives).
"""
from __future__ import annotations

import re
import threading
from contextlib import contextmanager

import psycopg

# Tables dont la clé primaire s'appelle id (pour simuler cursor.lastrowid).
ID_TABLES = {"users", "companies", "contacts", "interactions", "opposition", "partners", "pipelines", "runs", "prices"}
_INSERT_RE = re.compile(r"^\s*INSERT\s+INTO\s+(\w+)", re.IGNORECASE)
_cache: dict[str, str] = {}


def translate(sql: str) -> str:
    """Traduit le SQL écrit pour SQLite. Les textes entre apostrophes ne sont pas modifiés,
    sauf « % » qui doit être doublé pour psycopg."""
    if sql in _cache:
        return _cache[sql]
    out, in_str = [], False
    for ch in sql:
        if ch == "'":
            in_str = not in_str
            out.append(ch)
        elif ch == "?" and not in_str:
            out.append("%s")
        elif ch == "%":
            out.append("%%")
        else:
            out.append(ch)
    res = "".join(out)
    if not in_str:
        res = re.sub(r"\bLIKE\b", "ILIKE", res)
    m = _INSERT_RE.match(res)
    if m and m.group(1).lower() in ID_TABLES and "RETURNING" not in res.upper():
        res = res.rstrip().rstrip(";") + " RETURNING id"
    _cache[sql] = res
    return res


class Row(dict):
    """Ligne accessible par nom (row["id"]) et par position (row[0]), comme sqlite3.Row."""

    def __init__(self, cols, values):
        super().__init__(zip(cols, values))
        self._values = values

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


def _row_factory(cursor):
    cols = [c.name for c in cursor.description] if cursor.description else []
    return lambda values: Row(cols, values)


class Cursor:
    def __init__(self, cur, returning_id: bool):
        self._cur = cur
        self.lastrowid = None
        if returning_id:
            row = cur.fetchone()
            self.lastrowid = row[0] if row else None

    def fetchone(self):
        return self._cur.fetchone() if self._cur.description else None

    def fetchall(self):
        return self._cur.fetchall() if self._cur.description else []

    def __iter__(self):
        return iter(self.fetchall())


class PgConnection:
    """Remplace sqlite3.Connection. Mode autocommit, transactions explicites via transaction()."""

    def __init__(self, url: str):
        self.url = url
        self._local = threading.local()

    def _conn(self) -> psycopg.Connection:
        c = getattr(self._local, "conn", None)
        if c is None or c.closed or c.broken:
            # prepare_threshold=None : obligatoire derrière PgBouncer (URL « pooled » de Neon)
            c = psycopg.connect(self.url, autocommit=True, row_factory=_row_factory, prepare_threshold=None)
            self._local.conn = c
            self._local.depth = 0
        return c

    def execute(self, sql: str, params=()):
        q = translate(sql)
        returning = q.rstrip().endswith("RETURNING id")
        in_tx = getattr(self._local, "depth", 0) > 0
        try:
            cur = self._conn().execute(q, tuple(params))
        except psycopg.OperationalError:
            if in_tx:
                raise
            self._local.conn = None          # connexion coupée : une seule nouvelle tentative
            cur = self._conn().execute(q, tuple(params))
        return Cursor(cur, returning)

    def executescript(self, script: str):
        c = self._conn()
        for stmt in script.split(";"):
            if stmt.strip() and not stmt.strip().upper().startswith("PRAGMA"):
                c.execute(stmt)

    @contextmanager
    def transaction(self):
        c = self._conn()
        self._local.depth = getattr(self._local, "depth", 0) + 1
        try:
            with c.transaction():
                yield self
        finally:
            self._local.depth -= 1

    def commit(self):  # autocommit : rien à faire hors transaction
        pass

    def rollback(self):
        pass

    def close(self):
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None
