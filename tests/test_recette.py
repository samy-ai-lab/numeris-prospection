"""Recettes prêtes à lancer, import/export et répartition des fiches entre démarcheurs.
Les tests de pages s'appuient sur les comptes créés par test_app.py (même base de test)."""
import io
import json

import pytest
from fastapi.testclient import TestClient

from app import db, services
from app.auth import hash_password
from app.main import app, conn as app_conn
from app.pipeline import engine, templates as tpl
from app.pipeline.nodes import REGISTRY, Ctx


def add_users(c):
    ids = {}
    for name, role in [("Léa", "demarcheur"), ("Tom", "demarcheur"), ("Alyssa", "charge")]:
        ids[name] = c.execute("INSERT INTO users(email, name, role, password_hash, active, created_at) VALUES(?,?,?,?,1,?)",
                              (f"{name.lower()}@recette.test", name, role, hash_password("motdepasse-123"), db.now())).lastrowid
    c.commit()
    return ids


def output_params(tid):
    graph = engine.from_drawflow(tpl.drawflow(tid))
    return next(n["params"] for n in graph["nodes"] if n["type"] == "output.leads")


# ---------------------------------------------------------------- Recettes
def test_templates_are_valid_graphs():
    for t in tpl.TEMPLATES:
        graph = engine.from_drawflow(tpl.drawflow(t["id"]))
        assert engine.validate(graph) == [], t["id"]
        types = [n["type"] for n in graph["nodes"]]
        assert types.count("output.leads") == 1 and "score.rules" in types
        assert len(graph["edges"]) == len(t["edges"])


def test_score_max_is_100():
    """Les deux tranches d'effectif s'excluent : le maximum atteignable vaut 100."""
    best = sum(r["points"] for r in tpl.SCORE_RULES if r["label"] != "20 à 99 salariés")
    assert best == 100


def test_score_on_typical_companies():
    rules = tpl.SCORE_RULES
    fn = REGISTRY["score.rules"].run
    good = {"has_it_staff": False, "ai": {"pertinence": 8}, "phone": "01", "effectif_min": 10, "departement": "75",
            "has_dirigeant": True}
    weak = {"has_it_staff": True, "ai": {"pertinence": 3}, "effectif_min": 50, "departement": "77"}
    unread = {"effectif_min": 10, "departement": "92", "phone": "01"}     # site non lu : pas de points « sans informaticien »
    out = fn([good, weak, unread], {"rules": rules}, Ctx(), "s")["suite"]
    assert [o["score"] for o in out] == [70, 10, 25]
    assert {"label": "Standard trouvé (appel possible tout de suite)", "points": 10} in out[0]["score_details"]


# ---------------------------------------------------------------- Répartition
def test_ingest_assigns_above_threshold_only(conn):
    ids = add_users(conn)
    items = [{"siren": f"90000000{i}", "name": f"Cabinet {i}", "score": 80 if i < 4 else 30} for i in range(5)]
    kept = REGISTRY["output.leads"].run(items, output_params("test-soir"), Ctx(), "o")["__out__"]
    res = services.ingest(conn, None, kept, [])
    assert res["assigned"] == {"Léa": 2, "Tom": 2}
    rows = conn.execute("SELECT stage, owner_id FROM companies ORDER BY siren").fetchall()
    assert [r["stage"] for r in rows] == ["a_appeler"] * 4 + ["a_valider"]
    assert rows[4]["owner_id"] is None
    assert ids["Alyssa"] not in {r["owner_id"] for r in rows}
    log = conn.execute("SELECT log FROM runs WHERE id=?", (res["run_id"],)).fetchone()["log"]
    assert "Fiches réparties : 2 pour Léa, 2 pour Tom" in log
    # Une nouvelle nuit ne change pas le propriétaire déjà choisi
    again = services.ingest(conn, None, REGISTRY["output.leads"].run(items[:2], output_params("test-soir"), Ctx(), "o")["__out__"], [])
    assert again["assigned"] == {}


def test_balanced_takes_current_load_into_account(conn):
    ids = add_users(conn)
    for i in range(3):
        cid, _ = db.upsert_company(conn, {"siren": f"80000000{i}", "name": f"A{i}"}, "a_appeler", "manuel")
        conn.execute("UPDATE companies SET owner_id=? WHERE id=?", (ids["Léa"], cid))
    new = [db.upsert_company(conn, {"siren": f"81000000{i}", "name": f"B{i}"}, "a_appeler", "manuel")[0] for i in range(5)]
    assert services.assign_balanced(conn, new) == {"Tom": 4, "Léa": 1}


def test_no_demarcheur_leaves_unassigned(conn):
    cid, _ = db.upsert_company(conn, {"siren": "830000001", "name": "Seule"}, "a_appeler", "manuel")
    assert services.assign_balanced(conn, [cid]) == {}


def test_assign_off_by_default(conn):
    add_users(conn)
    params = {p["name"]: p["default"] for p in REGISTRY["output.leads"].params}
    params["auto_call"] = True
    kept = REGISTRY["output.leads"].run([{"siren": "840000001", "name": "X", "score": 90}], params, Ctx(), "o")["__out__"]
    assert services.ingest(conn, None, kept, [])["assigned"] == {}


# ---------------------------------------------------------------- Pages
@pytest.fixture(scope="module")
def client():
    c = TestClient(app)
    c.cookies.clear()
    assert c.post("/login", data={"email": "bureau@numeris.test", "password": "motdepasse-bureau"},
                  follow_redirects=False).status_code == 303
    return c


def test_pipelines_page_shows_recipes(client):
    r = client.get("/pipelines")
    assert "Recettes prêtes à lancer" in r.text and "Importer une recette" in r.text and "Aucune clé à créer" in r.text


def test_create_from_template(client):
    r = client.post("/pipelines/template/test-soir", follow_redirects=False)
    assert r.status_code == 303
    pid = int(r.headers["location"].rsplit("/", 1)[1])
    p = app_conn.execute("SELECT name, active, graph FROM pipelines WHERE id=?", (pid,)).fetchone()
    assert p["active"] == 1 and "sans clé" in p["name"]
    assert engine.validate(json.loads(p["graph"])) == []
    page = client.get(f"/pipelines/{pid}").text
    assert "Exporter" in page and "Recette créée" in page
    assert client.post("/pipelines/template/inconnue").status_code == 404
    again = client.post("/pipelines/template/test-soir", follow_redirects=False)
    assert again.headers["location"] == f"/pipelines/{pid}"


def test_export_import_roundtrip(client):
    r = client.post("/pipelines/template/complete", follow_redirects=False)
    pid = int(r.headers["location"].rsplit("/", 1)[1])
    exp = client.get(f"/pipelines/{pid}/export")
    assert exp.status_code == 200 and "attachment" in exp.headers["content-disposition"]
    body = exp.json()
    assert body["format"] == "numeris-recette-1"
    r = client.post("/pipelines/import", files={"file": ("r.json", io.BytesIO(json.dumps(body).encode()), "application/json")},
                    follow_redirects=True)
    assert "Recette importée" in r.text
    last = app_conn.execute("SELECT name, active FROM pipelines ORDER BY id DESC").fetchone()
    assert last["name"] == body["name"] and last["active"] == 0
    bad = client.post("/pipelines/import", files={"file": ("x.json", io.BytesIO(b"pas du json"), "application/json")},
                      follow_redirects=True)
    assert "Fichier non reconnu" in bad.text


def test_bulk_repartir(client):
    app_conn.execute("UPDATE companies SET stage='perdu' WHERE stage IN ('a_appeler','rappel')")
    new = [db.upsert_company(app_conn, {"siren": f"85000000{i}", "name": f"Rép {i}"}, "a_appeler", "manuel")[0] for i in range(4)]
    app_conn.commit()
    r = client.post("/leads/bulk", data={"ids": [str(i) for i in new], "action": "repartir"},
                    headers={"referer": "/leads"}, follow_redirects=True)
    assert "Réparti" in r.text
    owners = [app_conn.execute("SELECT owner_id FROM companies WHERE id=?", (i,)).fetchone()[0] for i in new]
    assert None not in owners and len(set(owners)) >= 1
    roles = {app_conn.execute("SELECT role FROM users WHERE id=?", (o,)).fetchone()[0] for o in owners}
    assert roles == {"demarcheur"}


def test_demarcheur_cannot_use_recipes(client):
    c = TestClient(app)
    c.post("/login", data={"email": "demarcheur@numeris.test", "password": "motdepasse-123"})
    assert c.post("/pipelines/template/test-soir", follow_redirects=False).status_code in (303, 403)
    assert "Recettes prêtes" not in c.get("/pipelines").text


def test_recipe_end_to_end(web, conn):
    """La recette du soir tourne de bout en bout (annuaire, BODACC, IA simulés) puis répartit les fiches."""
    add_users(conn)
    ref = {"known_sirens": [], "opposed_sirens": [], "client_sirens": [],
           "client_profiles": [{"naf": "69.20Z", "tranche": "11", "n": 2}], "examples": [], "lessons": []}
    for tid in ("test-soir", "complete"):
        items, ctx = engine.run(engine.from_drawflow(tpl.drawflow(tid)), Ctx(reference=ref))
        by = {i["siren"]: i for i in items}
        assert "333333333" not in by                       # 1 salarié : écartée
        alpha = by["111111111"]
        assert alpha["ai"]["pertinence"] == 8 and alpha["bodacc_recent"] and alpha["lookalike"]
        assert alpha["score"] >= 50 and alpha["stage"] == "a_appeler" and alpha["assign"]
        assert not [l for l in ctx.log if l["level"] == "error"]
    res = services.ingest(conn, None, items, ctx.log)
    assert sum(res["assigned"].values()) == sum(1 for i in items if i["stage"] == "a_appeler")


# ---------------------------------------------------------------- Ajout manuel
def test_quick_add_for_someone_else(client):
    page = client.get("/leads/new").text
    assert "Qui l'appelle ?" in page and "Alice" in page and "Importe un fichier CSV" in page
    alice = app_conn.execute("SELECT id FROM users WHERE email='demarcheur@numeris.test'").fetchone()[0]
    r = client.post("/leads/new", data={"name": "Cabinet Pour Alice", "phone": "01 99 00 00 01", "source": "Réseau ISEP",
                                        "for_whom": str(alice)}, follow_redirects=True)
    assert "ajoutée à la file de Alice" in r.text
    row = app_conn.execute("SELECT owner_id, stage FROM companies WHERE name='Cabinet Pour Alice'").fetchone()
    assert row["owner_id"] == alice and row["stage"] == "a_appeler"
    r = client.post("/leads/new", data={"name": "Cabinet Équipe", "source": "Réseau ISEP", "for_whom": "equipe"}, follow_redirects=True)
    assert "visible par toute" in r.text
    assert app_conn.execute("SELECT owner_id FROM companies WHERE name='Cabinet Équipe'").fetchone()[0] is None
    r = client.post("/leads/new", data={"name": "Cabinet Auto", "source": "Réseau ISEP", "for_whom": "auto"}, follow_redirects=True)
    owner = app_conn.execute("SELECT owner_id FROM companies WHERE name='Cabinet Auto'").fetchone()[0]
    assert owner and app_conn.execute("SELECT role FROM users WHERE id=?", (owner,)).fetchone()[0] == "demarcheur"


def test_quick_add_opposed_is_explained(client):
    app_conn.execute("INSERT INTO opposition(siren, phone, reason, created_at) VALUES(?,?,?,?)",
                     (None, "0188000000", "Demande au téléphone", db.now()))
    app_conn.commit()
    r = client.post("/leads/new", data={"name": "Ne Pas Appeler", "phone": "0188000000", "source": "Réseau ISEP"},
                    follow_redirects=True)
    assert r.status_code == 200 and "pas été ajoutée" in r.text and "Ajouter une entreprise" in r.text
    assert not app_conn.execute("SELECT 1 FROM companies WHERE name='Ne Pas Appeler'").fetchone()


def test_csv_import_with_distribution(client):
    csv_data = "nom;telephone;ville\nCabinet CSV 1;0170000001;Paris\nCabinet CSV 2;0170000002;Paris\n"
    r = client.post("/settings/import", data={"kind": "repartir"},
                    files={"file": ("liste.csv", io.BytesIO(csv_data.encode()), "text/csv")}, follow_redirects=True)
    assert "2 lignes importées" in r.text and "Réparti" in r.text
    rows = app_conn.execute("SELECT stage, owner_id FROM companies WHERE name LIKE 'Cabinet CSV %'").fetchall()
    assert all(r["stage"] == "a_appeler" and r["owner_id"] for r in rows)


# ---------------------------------------------------------------- France Travail : erreurs lisibles
def test_france_travail_token_error_is_explained():
    import httpx
    from app.connectors import france_travail, config
    from app.connectors import http as http_mod

    def handler(req):
        return httpx.Response(400, json={"error": "invalid_scope", "error_description": "Invalid scope"})
    http_mod.set_client(httpx.Client(transport=httpx.MockTransport(handler)))
    try:
        config.set_values({"FT_CLIENT_ID": " PAR_test ", "FT_CLIENT_SECRET": "x"})
        france_travail.reset()
        with pytest.raises(france_travail.TokenError) as e:
            france_travail.it_offers(["75"], "technicien", 5)
        assert "Offres d'emploi v2" in str(e.value)
    finally:
        config.set_values({})
        http_mod.set_client(None)
