"""Parcours complet dans l'application, du premier compte à l'apprentissage."""
import io
import json

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app, conn

KEY = {"X-Worker-Key": "cle-de-test"}


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def login(c, email, pwd):
    c.cookies.clear()
    r = c.post("/login", data={"email": email, "password": pwd}, follow_redirects=False)
    assert r.status_code == 303


def test_01_setup_and_users(client):
    assert client.get("/", follow_redirects=False).headers["location"] == "/setup"
    r = client.post("/setup", data={"name": "Samy", "email": "bureau@numeris.test", "password": "court"})
    assert "10 caractères" in r.text
    r = client.post("/setup", data={"name": "Samy", "email": "bureau@numeris.test", "password": "motdepasse-bureau"})
    assert r.status_code == 200 and "Ma journée" in r.text
    for name, email, role in [("Alice", "demarcheur@numeris.test", "demarcheur"), ("Charles", "charge@numeris.test", "charge")]:
        client.post("/settings/users", data={"name": name, "email": email, "role": role, "password": "motdepasse-123"})
    assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 3
    assert client.get("/setup", follow_redirects=False).status_code == 303


def test_02_bad_login(client):
    r = client.post("/login", data={"email": "bureau@numeris.test", "password": "faux"})
    assert r.status_code == 401
    login(client, "bureau@numeris.test", "motdepasse-bureau")


def test_03_worker_api_requires_key(client):
    assert client.get("/api/worker/jobs").status_code == 401
    jobs = client.get("/api/worker/jobs", headers=KEY).json()
    assert jobs["pipelines"][0]["name"].startswith("Experts-comptables")
    assert "known_sirens" in jobs["reference"]


def test_04_ingest_results(client):
    items = [
        {"siren": "111111111", "name": "CABINET ALPHA", "naf": "69.20Z", "city": "PARIS", "phone": "01 23 45 67 89",
         "score": 75, "score_details": [{"label": "Aucun informaticien visible", "points": 20}], "stage": "a_valider",
         "has_it_staff": False, "source": "API Recherche d'entreprises",
         "ai": {"speech": "Bonjour, nous sommes la Numeris.", "pertinence": 8, "missions": ["postes"]}},
        {"siren": "222222222", "name": "BETA CONSEIL", "naf": "69.20Z", "score": 40, "stage": "a_valider", "source": "API"},
    ]
    r = client.post("/api/worker/results", headers=KEY, json={"pipeline_id": 1, "items": items, "log": [{"node": "1", "level": "info", "msg": "ok"}]})
    res = r.json()
    assert (res["created"], res["updated"], res["skipped_opposed"]) == (2, 0, 0) and res["run_id"]
    row = conn.execute("SELECT * FROM companies WHERE siren='111111111'").fetchone()
    assert row["source"] and row["collected_at"] and row["stage"] == "a_valider"
    page = client.get(f"/leads/{row['id']}").text
    assert "Bonjour, nous sommes la Numeris." in page and "tel:0123456789" in page


def test_05_validate_and_assign(client):
    ids = [r[0] for r in conn.execute("SELECT id FROM companies")]
    alice = conn.execute("SELECT id FROM users WHERE role='demarcheur'").fetchone()[0]
    client.post("/leads/bulk", data={"ids": ids, "action": "valider"})
    client.post("/leads/bulk", data={"ids": ids, "action": "assigner", "owner_id": alice})
    assert {r[0] for r in conn.execute("SELECT stage FROM companies")} == {"a_appeler"}
    assert "CABINET ALPHA" in client.get("/leads?stage=a_appeler").text


def test_06_calls_and_transmission(client):
    login(client, "demarcheur@numeris.test", "motdepasse-123")
    assert "CABINET ALPHA" in client.get("/").text
    alpha = conn.execute("SELECT id FROM companies WHERE siren='111111111'").fetchone()[0]
    beta = conn.execute("SELECT id FROM companies WHERE siren='222222222'").fetchone()[0]
    client.post(f"/leads/{beta}/call", data={"result": "rappeler", "note": "Rappeler mardi", "next_at": "2026-12-15T10:00"})
    assert conn.execute("SELECT stage FROM companies WHERE id=?", (beta,)).fetchone()[0] == "rappel"
    r = client.post(f"/leads/{alpha}/call", data={"result": "interesse", "note": "Parc de 15 postes sous Windows 10", "duration_s": "240"},
                    follow_redirects=False)
    assert r.headers["location"].endswith("#transmettre")
    charles = conn.execute("SELECT id FROM users WHERE role='charge'").fetchone()[0]
    client.post(f"/leads/{alpha}/transmit", data={"charge_id": charles, "message": "Budget autour de 2 000 €"})
    assert conn.execute("SELECT stage FROM companies WHERE id=?", (alpha,)).fetchone()[0] == "transmis"
    login(client, "charge@numeris.test", "motdepasse-123")
    assert "Transmises à moi" in client.get("/").text
    client.post(f"/leads/{alpha}/outcome", data={"outcome": "gagne"})
    assert conn.execute("SELECT stage FROM companies WHERE id=?", (alpha,)).fetchone()[0] == "gagne"
    assert client.get("/settings").status_code == 403     # réservé au bureau


def test_07_opposition_blocks_future_ingest(client):
    login(client, "demarcheur@numeris.test", "motdepasse-123")
    beta = conn.execute("SELECT id FROM companies WHERE siren='222222222'").fetchone()[0]
    client.post(f"/leads/{beta}/call", data={"result": "oppose", "note": "Ne veut plus être appelé"})
    assert db.is_opposed(conn, siren="222222222")
    r = client.post("/api/worker/results", headers=KEY, json={"pipeline_id": 1, "items": [{"siren": "222222222", "name": "BETA", "source": "x"}]})
    assert r.json()["skipped_opposed"] == 1
    assert "222222222" in client.get("/api/worker/jobs", headers=KEY).json()["reference"]["opposed_sirens"]


def test_08_summaries_round_trip(client):
    todo = client.get("/api/worker/summaries", headers=KEY).json()["todo"]
    assert todo and all("phone" not in json.dumps(t) for t in todo)
    t = todo[0]
    client.post("/api/worker/summaries", headers=KEY, json={"summaries": [
        {"company_id": t["company_id"], "markdown": "# Fiche\n\n## Historique des échanges\n- ok\n", "interaction_ids": [n["id"] for n in t["notes"]]}]})
    left = client.get("/api/worker/summaries", headers=KEY).json()["todo"]
    assert t["company_id"] not in [x["company_id"] for x in left]


def test_09_import_clients_csv(client):
    login(client, "bureau@numeris.test", "motdepasse-bureau")
    csv = "nom;siren;naf;tranche;ville\nAncien Client 1;555555551;69.20Z;11;Paris\nAncien Client 2;555555552;69.10Z;03;Paris\n"
    r = client.post("/settings/import", data={"kind": "clients"}, files={"file": ("clients.csv", io.BytesIO(csv.encode()), "text/csv")},
                    follow_redirects=False)
    assert "imported=2" in r.headers["location"]
    assert conn.execute("SELECT COUNT(*) FROM companies WHERE is_former_client=1").fetchone()[0] == 2
    page = client.get("/learning").text
    assert "69.10Z" in page


def test_10_pipeline_editor_save_and_preview(client, web):
    page = client.get("/pipelines/1").text
    assert "drawflow.min.js" in page and "data-catalog" in page
    df = json.loads(conn.execute("SELECT drawflow FROM pipelines WHERE id=1").fetchone()[0])
    r = client.post("/pipelines/1/save", json={"drawflow": df, "name": "Test", "description": "d", "active": True}).json()
    assert r == {"ok": True, "errors": []}
    r = client.post("/pipelines/1/preview", json={"drawflow": df}).json()
    assert r["ok"] and r["log"]
    assert all(i["siren"] != "222222222" for i in r["items"])   # opposée : jamais proposée
    # graphe invalide : enregistré en brouillon
    del df["drawflow"]["Home"]["data"]["13"]
    r = client.post("/pipelines/1/save", json={"drawflow": df, "name": "Test", "active": True}).json()
    assert not r["ok"] and r["errors"]
    assert conn.execute("SELECT active FROM pipelines WHERE id=1").fetchone()[0] == 0


def test_11_learning_apply(client):
    # 8 résultats : assez pour proposer des points
    for i in range(4):
        db.upsert_company(conn, {"siren": f"66666666{i}", "name": f"Perdue {i}", "naf": "62.01Z", "effectif_min": 200}, "a_valider", "t")
        conn.execute("UPDATE companies SET stage='perdu', lost_reason='Service informatique interne' WHERE siren=?", (f"66666666{i}",))
    for i in range(2):
        db.upsert_company(conn, {"siren": f"77777777{i}", "name": f"Gagnée {i}", "naf": "69.20Z", "effectif_min": 10, "code_postal": "75006"}, "a_valider", "t")
        conn.execute("UPDATE companies SET stage='gagne' WHERE siren=?", (f"77777777{i}",))
    conn.commit()
    # remet un pipeline valide
    from app.seed import default_drawflow
    df = default_drawflow()
    client.post("/pipelines/1/save", json={"drawflow": df, "name": "Test", "active": True})
    page = client.get("/learning").text
    assert "Appliquer ces points" in page
    score_node = next(k for k, v in df["drawflow"]["Home"]["data"].items() if v["name"] == "score.rules")
    r = client.post("/learning/apply", data={"pipeline_id": 1, "node_id": score_node}, follow_redirects=False)
    assert r.status_code == 303
    new = json.loads(conn.execute("SELECT drawflow FROM pipelines WHERE id=1").fetchone()[0])
    rules = new["drawflow"]["Home"]["data"][score_node]["data"]["params"]["rules"]
    old = {r["label"]: r["points"] for r in df["drawflow"]["Home"]["data"][score_node]["data"]["params"]["rules"]}
    assert any(r["points"] != old[r["label"]] for r in rules)


def test_12_all_pages_render(client):
    for url in ["/", "/leads", "/leads/new", "/pipelines", "/pipelines/1", "/learning", "/settings", "/runs/1", "/healthz",
                "/valider", "/equipe", "/equipe?periode=mois", "/connexions", "/static/manifest.webmanifest", "/static/app.js"]:
        assert client.get(url).status_code == 200, url


def test_13_setup_code_required_on_empty_db(tmp_path, monkeypatch):
    import app.web as m
    from app import db as dbm
    empty = dbm.connect(tmp_path / "vide.db")
    dbm.init(empty)
    monkeypatch.setattr(m, "conn", empty)
    monkeypatch.setattr(m, "SETUP_CODE", "secret-install")
    c = TestClient(app)
    assert "Code d'installation" in c.get("/setup").text
    r = c.post("/setup", data={"name": "X", "email": "x@x.fr", "password": "motdepasse-123", "code": "faux"})
    assert r.status_code == 403
    r = c.post("/setup", data={"name": "X", "email": "x@x.fr", "password": "motdepasse-123", "code": "secret-install"})
    assert r.status_code == 200 and "Ma journée" in r.text


def test_14_diagnostic_page_when_database_fails(monkeypatch):
    """Démarrage impossible : page en français, sans mot de passe."""
    import importlib, subprocess, sys, os
    code = (
        "import os; os.environ['VERCEL']='1'; os.environ['DATABASE_URL']='postgresql://postgres.abc:S3cret@127.0.0.1:1/postgres';"
        "from fastapi.testclient import TestClient; from app.main import app;"
        "r=TestClient(app).get('/leads'); print(r.status_code); print(r.text)"
    )
    env = {k: v for k, v in os.environ.items() if k not in ("NUMERIS_DATABASE_URL", "NUMERIS_TEST_PG")}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=os.path.dirname(os.path.dirname(__file__)))
    assert out.stdout.startswith("503"), out.stderr[-500:]
    assert "ne peut pas démarrer" in out.stdout and "S3cret" not in out.stdout
