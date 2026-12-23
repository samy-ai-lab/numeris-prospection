"""V1.1 : enchaînement des appels, validation rapide, saisie rapide, prix, équipe, connexions, PC de nuit.
S'appuie sur les comptes créés par test_app.py (même base de test)."""
import httpx
import pytest
from fastapi.testclient import TestClient

from app import connections, db, ui
from app.connectors import config, ollama, website
from app.connectors import http as http_mod
from app.main import app, conn
from worker import run_nightly

KEY = {"X-Worker-Key": "cle-de-test"}


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def login(c, email, pwd):
    c.cookies.clear()
    assert c.post("/login", data={"email": email, "password": pwd}, follow_redirects=False).status_code == 303


def uid(email):
    return conn.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()[0]


def new_company(siren, name, stage="a_appeler", owner=None, score=50):
    cid, _ = db.upsert_company(conn, {"siren": siren, "name": name, "phone": f"01 00 00 {siren[-4:-2]} {siren[-2:]}"}, stage, "test")
    conn.execute("UPDATE companies SET owner_id=?, score=? WHERE id=?", (owner, score, cid))
    conn.commit()
    return cid


def test_call_chain_goes_to_next_in_queue(client):
    login(client, "demarcheur@numeris.test", "motdepasse-123")
    me = uid("demarcheur@numeris.test")
    conn.execute("UPDATE companies SET stage='perdu' WHERE stage IN ('a_appeler','rappel')")
    a = new_company("810000001", "Chaîne A", owner=me, score=90)
    b = new_company("810000002", "Chaîne B", owner=None, score=80)
    r = client.get("/appels", follow_redirects=False)
    assert r.headers["location"] == f"/leads/{a}?suite=1"
    page = client.get(f"/leads/{a}?suite=1").text
    assert "Mode appels" in page and "Encore 1 après" in page
    r = client.post(f"/leads/{a}/call", data={"result": "injoignable", "chain": "1"}, follow_redirects=False)
    assert r.headers["location"] == f"/leads/{b}?suite=1"
    assert "Suivant : Chaîne B" in client.get(r.headers["location"]).text      # message affiché une fois
    # « Passer » met de côté et revient en boucle
    r = client.get(f"/appels?apres={b}", follow_redirects=False)
    assert r.headers["location"] == f"/leads/{a}?suite=1"


def test_interested_call_transmits_inline(client):
    charles = uid("charge@numeris.test")
    b = conn.execute("SELECT id FROM companies WHERE siren='810000002'").fetchone()[0]
    r = client.post(f"/leads/{b}/call", data={"result": "interesse", "charge_id": str(charles), "message": "Devis 10 postes",
                                              "chain": "1"}, follow_redirects=False)
    row = conn.execute("SELECT stage, charge_id FROM companies WHERE id=?", (b,)).fetchone()
    assert (row["stage"], row["charge_id"]) == ("transmis", charles)
    assert r.status_code == 303
    note = conn.execute("SELECT note FROM interactions WHERE company_id=? AND kind='transmission'", (b,)).fetchone()[0]
    assert "Devis 10 postes" in note


def test_reminder_keeps_owner(client):
    me = uid("demarcheur@numeris.test")
    c = new_company("810000003", "Rappel Sans Proprio", owner=None)
    client.post(f"/leads/{c}/call", data={"result": "rappeler", "next_at": "2026-12-28T10:00"})
    row = conn.execute("SELECT stage, owner_id, next_action_at FROM companies WHERE id=?", (c,)).fetchone()
    assert (row["stage"], row["owner_id"], row["next_action_at"][:10]) == ("rappel", me, "2026-12-28")


def test_review_one_by_one(client):
    for i in range(3):
        new_company(f"82000000{i}", f"À trier {i}", stage="a_valider", score=70 - i)
    page = client.get("/valider").text
    assert "À trier 0" in page and "restantes" in page
    first = conn.execute("SELECT id FROM companies WHERE siren='820000000'").fetchone()[0]
    client.post(f"/valider/{first}", data={"action": "garder"})
    assert conn.execute("SELECT stage FROM companies WHERE id=?", (first,)).fetchone()[0] == "a_appeler"
    second = conn.execute("SELECT id FROM companies WHERE siren='820000001'").fetchone()[0]
    client.post(f"/valider/{second}", data={"action": "plus_tard"})
    assert "À trier 2" in client.get("/valider").text                  # la suivante, l'autre est de côté
    third = conn.execute("SELECT id FROM companies WHERE siren='820000002'").fetchone()[0]
    client.post(f"/valider/{third}", data={"action": "ecarter", "reason": "trop grande"})
    assert "trop grande" in conn.execute("SELECT lost_reason FROM companies WHERE id=?", (third,)).fetchone()[0]
    assert "À trier 1" in client.get("/valider").text                  # on repropose celle mise de côté


def test_quick_add_with_call_and_duplicates(client):
    me = uid("demarcheur@numeris.test")
    r = client.post("/leads/new", data={"name": "Saisie Rapide", "phone": "01 11 22 33 44", "contact_name": "Mme Durand",
                                        "contact_role": "Gérante", "result": "rappeler", "next_at": "2026-12-29T14:00",
                                        "note": "Rappeler après les fêtes", "source": "Salon ou événement"}, follow_redirects=False)
    cid = int(r.headers["location"].split("/")[2])
    row = conn.execute("SELECT * FROM companies WHERE id=?", (cid,)).fetchone()
    assert (row["stage"], row["owner_id"], row["source"]) == ("rappel", me, "Salon ou événement")
    assert conn.execute("SELECT name FROM contacts WHERE company_id=?", (cid,)).fetchone()[0] == "Mme Durand"
    r = client.post("/leads/new", data={"name": "Doublon", "phone": "0111223344"}, follow_redirects=False)
    assert r.headers["location"] == f"/leads/{cid}"
    assert conn.execute("SELECT COUNT(*) FROM companies WHERE name='Doublon'").fetchone()[0] == 0


def test_prices_and_signed_amount(client):
    login(client, "bureau@numeris.test", "motdepasse-bureau")
    client.post("/settings/prices", data={"mission": "Audit réseau", "unit": "forfait", "price_min": "350", "price_max": "600,50"})
    p = conn.execute("SELECT * FROM prices WHERE mission='Audit réseau'").fetchone()
    assert (p["price_min"], p["price_max"]) == (350, 600.5)
    b = conn.execute("SELECT id FROM companies WHERE siren='810000002'").fetchone()[0]
    page = client.get(f"/leads/{b}").text
    assert "Grille de prix" in page and "Audit réseau" in page
    client.post(f"/leads/{b}/outcome", data={"outcome": "gagne", "mission": "Audit réseau", "amount": "1 200 €"})
    row = conn.execute("SELECT stage, deal_amount, deal_mission FROM companies WHERE id=?", (b,)).fetchone()
    assert (row["stage"], row["deal_amount"], row["deal_mission"]) == ("gagne", 1200, "Audit réseau")
    team = client.get("/equipe").text
    assert "Charles" in team and "1\u202f200 €" in team
    client.post(f"/settings/prices/{p['id']}/delete")
    assert not conn.execute("SELECT 1 FROM prices WHERE id=?", (p["id"],)).fetchone()
    client.post("/settings/goal", data={"goal": "45"})
    assert "/ 45" in client.get("/").text


def test_connections_are_encrypted_and_masked(client):
    r = client.post("/connexions/google_places", data={"GOOGLE_PLACES_KEY": "AIzaTESTKEY1234"}, follow_redirects=False)
    assert r.status_code == 303
    raw = db.get_setting(conn, "connections")["GOOGLE_PLACES_KEY"]
    assert "AIzaTESTKEY1234" not in raw                                 # chiffrée en base
    assert connections.values(conn)["GOOGLE_PLACES_KEY"] == "AIzaTESTKEY1234"
    page = client.get("/connexions").text
    assert "AIzaTESTKEY1234" not in page and "1234" in page             # masquée à l'écran
    client.post("/connexions/google_places", data={"GOOGLE_PLACES_KEY": ""})   # vide : on garde
    assert connections.values(conn)["GOOGLE_PLACES_KEY"] == "AIzaTESTKEY1234"
    client.post("/connexions/website", data={"WEBSITE_MAX_PAGES": "2", "WEBSITE_PAUSE": "0"})  # case décochée
    v = connections.values(conn)
    assert (v["WEBSITE_RESPECT_ROBOTS"], v["WEBSITE_MAX_PAGES"]) == ("0", "2")
    client.post("/connexions/website", data={"WEBSITE_RESPECT_ROBOTS": "1", "WEBSITE_MAX_PAGES": "4", "WEBSITE_PAUSE": "1"})
    login(client, "demarcheur@numeris.test", "motdepasse-123")
    assert client.get("/connexions").status_code == 403
    login(client, "bureau@numeris.test", "motdepasse-bureau")


def test_connection_tests(client, web):
    r = client.post("/connexions/sirene/test").json()
    assert r["ok"] and "CABINET ALPHA" in r["message"]
    r = client.post("/connexions/france_travail/test").json()
    assert not r["ok"] and "identifiant" in r["message"]
    r = client.post("/connexions/website/test", data={"arg": "www.alpha.test"}).json()
    assert r["ok"] and "contact@alpha.test" in r["message"]


def test_worker_heartbeat_run_request_and_config(client):
    assert client.post("/api/worker/heartbeat", json={}).status_code == 401
    client.post("/connexions/run", data={"pipeline_id": "1"})
    busy = client.post("/api/worker/heartbeat", headers=KEY, json={"state": "recherche"}).json()
    assert busy["run_now"] is None                                       # PC occupé : la demande attend
    res = client.post("/api/worker/heartbeat", headers=KEY, json={
        "state": "attente", "accept_run": True, "machine": {"host": "PC-TEST", "os": "Windows 11", "ram_gb": 16, "gpu": "RTX 4060", "vram_gb": 8},
        "ollama_ok": True, "models": ["qwen2.5:7b"], "model": "qwen2.5:7b"}).json()
    assert res["run_now"]["pipelines"] == [1] and res["run_now"]["by"] == "Samy"
    assert res["config"]["GOOGLE_PLACES_KEY"] == "AIzaTESTKEY1234" and "OLLAMA_URL" not in res["config"]
    assert res["night"]["start"] == "22:00"
    again = client.post("/api/worker/heartbeat", headers=KEY, json={"state": "attente", "accept_run": True}).json()
    assert again["run_now"] is None                                      # demande consommée une seule fois
    page = client.get("/connexions").text
    assert "En ligne" in page and "qwen2.5:7b" in page
    jobs = client.get("/api/worker/jobs", headers=KEY).json()
    assert jobs["config"]["GOOGLE_PLACES_KEY"] == "AIzaTESTKEY1234"
    client.post("/connexions/night", data={"enabled": "1", "start": "21:30", "end": "05:00"})
    assert client.post("/api/worker/heartbeat", headers=KEY, json={}).json()["night"]["start"] == "21:30"


def test_worker_veille_runs_on_request(web, monkeypatch):
    api = run_nightly.Api("http://testserver", "cle-de-test", client=TestClient(app))
    db.set_setting(conn, "run_request", {"by": "Samy", "at": db.now(), "pipelines": []})
    db.set_setting(conn, "night", {"enabled": False})
    calls = []
    monkeypatch.setattr(run_nightly, "full_run", lambda a, until, only, why: calls.append(why))

    class Stop(Exception):
        pass

    def sleep(_):
        raise Stop
    with pytest.raises(Stop):
        run_nightly.veille(api, sleep=sleep)
    assert calls and "Samy" in calls[0]
    st = db.get_setting(conn, "worker_status")
    assert st["state"] == "attente" and st["machine"]["os"]


def test_night_window():
    from datetime import time
    assert run_nightly.in_window(time(23, 0), time(22, 0), time(6, 0))
    assert run_nightly.in_window(time(2, 0), time(22, 0), time(6, 0))
    assert not run_nightly.in_window(time(12, 0), time(22, 0), time(6, 0))
    assert run_nightly.in_window(time(14, 0), time(13, 0), time(15, 0))


def test_recommend_model():
    assert ollama.recommend_model(32, 12) == "qwen2.5:14b"
    assert ollama.recommend_model(16, 8) == "qwen2.5:7b"
    assert ollama.recommend_model(16, None) == "qwen2.5:3b"
    assert ollama.recommend_model(16, None, apple=True) == "qwen2.5:7b"
    assert ollama.recommend_model(4, None) == "qwen2.5:1.5b"


def test_ollama_parses_wrapped_json():
    assert ollama._parse('Voici :\n```json\n{"a": 1}\n```') == {"a": 1}
    assert "_erreur" in ollama._parse("pas de json")


def test_model_fallback_when_not_installed(web):
    from app.pipeline.nodes import Ctx, _pick_model
    config.set_values({"OLLAMA_MODEL": "qwen2.5:14b"})
    ctx = Ctx(reference={})
    assert _pick_model(ctx, "1", "llama-inexistant") == "qwen2.5:14b" and ctx.log[-1]["level"] == "warn"
    assert _pick_model(ctx, "1", "") == "qwen2.5:14b"
    config.set_values({})


def test_website_respects_robots():
    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(200, headers={"content-type": "text/plain"}, text="User-agent: *\nDisallow: /")
        return httpx.Response(200, headers={"content-type": "text/html"}, text="<p>contact@prive.test</p>")
    http_mod.set_client(httpx.Client(transport=httpx.MockTransport(handler)))
    website._robots.clear()
    try:
        assert website.analyze("www.bloque.test")["robots_blocked"]
        config.set_values({"WEBSITE_RESPECT_ROBOTS": "0"})
        assert website.analyze("www.bloque.test", pause=0)["generic_email"] == "contact@prive.test"
    finally:
        config.set_values({})
        website._robots.clear()
        http_mod.set_client(None)


def test_find_site_checks_siren():
    def handler(req):
        if req.url.host == "www.optimalgestion.fr" and req.url.path == "/":
            return httpx.Response(200, headers={"content-type": "text/html"}, text="<title>Accueil</title><p>SIREN 123 456 789</p>")
        if req.url.host == "www.vertigoconseil.fr" and req.url.path == "/":   # même nom, autre entreprise
            return httpx.Response(200, headers={"content-type": "text/html"}, text="<title>Bienvenue</title><p>Boulangerie</p>")
        return httpx.Response(404)
    http_mod.set_client(httpx.Client(transport=httpx.MockTransport(handler)))
    website._robots.clear()
    try:
        assert website.candidates("OPTIMAL GESTION SARL")[:2] == ["https://www.optimalgestion.fr", "https://www.optimalgestion.com"]
        assert website.find_site("OPTIMAL GESTION SARL", "123456789") == "https://www.optimalgestion.fr"
        assert website.find_site("VERTIGO CONSEIL", "999999999") is None
    finally:
        website._robots.clear()
        http_mod.set_client(None)


def test_migrations_add_columns(tmp_path):
    c = db.connect(tmp_path / "old.db")
    db.init(c)                                    # base de la V1 : sans les colonnes du montant signé
    c.execute("ALTER TABLE companies DROP COLUMN deal_amount")
    c.execute("ALTER TABLE companies DROP COLUMN deal_mission")
    db.init(c)
    cols = {r[1] for r in c.execute("PRAGMA table_info(companies)")}
    assert {"deal_amount", "deal_mission"} <= cols


def test_reminder_chips_and_money():
    chips = ui.reminder_chips()
    assert any(ch["label"] == "Demain 10 h" and ch["value"].endswith("T10:00") for ch in chips)
    assert ui.money(1500) == "1\u202f500 €" and ui.money(12.5) == "12,50 €" and ui.money(None) == ""
