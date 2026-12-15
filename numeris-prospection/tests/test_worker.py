"""Le script de nuit parle à l'application uniquement par l'API."""
import pytest
from fastapi.testclient import TestClient

from app.main import app, conn
from worker import run_nightly


@pytest.fixture
def api():
    return run_nightly.Api("http://testserver", "cle-de-test", client=TestClient(app))


def test_nightly_pipeline_run(api, web):
    before = conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
    report = run_nightly.run_pipelines(api)
    assert report and "created" in report[0]
    assert conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0] >= before
    run = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    assert run["status"] == "ok" and "website_text" not in (run["log"] or "")


def test_nightly_summaries_with_ai(api, web):
    cid = conn.execute("SELECT id FROM companies LIMIT 1").fetchone()[0]
    conn.execute("INSERT INTO interactions(company_id,kind,result,note,created_at) VALUES(?,?,?,?,?)",
                 (cid, "appel", "rappeler", "Rappeler après les fêtes", "2026-12-14T10:00:00"))
    conn.commit()
    assert run_nightly.update_summaries(api, "qwen2.5:14b") >= 1
    md = conn.execute("SELECT markdown FROM summaries WHERE company_id=?", (cid,)).fetchone()[0]
    assert "résumé par l'IA" in md


def test_nightly_summaries_without_ai(api, web):
    web.ollama = False
    cid = conn.execute("SELECT id FROM companies LIMIT 1").fetchone()[0]
    conn.execute("INSERT INTO interactions(company_id,kind,result,note,created_at) VALUES(?,?,?,?,?)",
                 (cid, "appel", "injoignable", "Standard fermé", "2026-12-14T11:00:00"))
    conn.commit()
    run_nightly.update_summaries(api, "qwen2.5:14b")
    md = conn.execute("SELECT markdown FROM summaries WHERE company_id=?", (cid,)).fetchone()[0]
    assert "Standard fermé" in md


def test_bad_key_is_reported(web):
    bad = run_nightly.Api("http://testserver", "mauvaise", client=TestClient(app))
    with pytest.raises(Exception):
        run_nightly.run_pipelines(bad)


def test_until_window():
    from datetime import time
    assert run_nightly.past(None) is False


def test_results_sent_in_batches_into_one_run(api, web, monkeypatch):
    monkeypatch.setattr(run_nightly, "BATCH", 2)
    items = [{"siren": f"88888888{i}", "name": f"Lot {i}", "source": "test", "score": 50} for i in range(5)]
    res = run_nightly.send_results(api, 1, items, [{"node": "1", "level": "info", "msg": "début"}], "ok")
    assert res["created"] == 5
    run = conn.execute("SELECT * FROM runs WHERE id=?", (res["run_id"],)).fetchone()
    assert run["created"] == 5 and "début" in run["log"]
