"""Configuration des tests : base temporaire et faux internet (aucun appel réseau réel)."""
import json
import os
import sys
import tempfile
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="numeris-tests-")
os.environ["NUMERIS_DB"] = os.path.join(_tmp, "test.db")
# Pour tester sur PostgreSQL : NUMERIS_TEST_PG=postgresql://... et NUMERIS_TEST_PG_UNIT=postgresql://... (2 bases vides)
PG_MAIN, PG_UNIT = os.environ.get("NUMERIS_TEST_PG"), os.environ.get("NUMERIS_TEST_PG_UNIT")
TABLES = "users, companies, contacts, summaries, interactions, opposition, partners, pipelines, runs, settings, prices"


def _reset_pg(url):
    import psycopg
    with psycopg.connect(url, autocommit=True) as c:
        c.execute(f"DROP TABLE IF EXISTS {TABLES} CASCADE")


if PG_MAIN:
    _reset_pg(PG_MAIN)
    os.environ["NUMERIS_DATABASE_URL"] = PG_MAIN
os.environ["NUMERIS_WORKER_KEY"] = "cle-de-test"
os.environ["OLLAMA_URL"] = "http://ollama.test"
for k in ("FT_CLIENT_ID", "FT_CLIENT_SECRET", "GOOGLE_PLACES_KEY"):
    os.environ.pop(k, None)

from app.connectors import http as http_mod  # noqa: E402


def sirene_company(siren, name, naf="69.20Z", tranche="11", cp="75006", city="PARIS 6", dirigeant=True):
    return {
        "siren": siren, "nom_complet": name, "activite_principale": naf, "tranche_effectif_salarie": tranche,
        "etat_administratif": "A", "date_creation": "2015-03-01",
        "siege": {"siret": siren + "00011", "code_postal": cp, "libelle_commune": city, "adresse": "1 rue Test " + cp},
        "dirigeants": [{"type_dirigeant": "personne physique", "prenoms": "Jeanne", "nom": "DUPONT", "qualite": "Gérante"}] if dirigeant else [],
    }


SIRENE = [
    sirene_company("111111111", "CABINET ALPHA", tranche="11"),
    sirene_company("222222222", "BETA CONSEIL", tranche="03", cp="92100", city="BOULOGNE"),
    sirene_company("333333333", "GAMMA AUDIT", tranche="01"),            # trop petite (1 salarié)
    sirene_company("444444444", "DELTA EXPERTISE", tranche="12", cp="94300", city="VINCENNES", dirigeant=False),
]


class FakeWeb:
    """Répond aux URLs des connecteurs comme les vrais services."""

    def __init__(self, ollama=True, sirene=None):
        self.ollama = ollama
        self.sirene = SIRENE if sirene is None else sirene
        self.calls = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(str(request.url))
        host, path = request.url.host, request.url.path
        if host == "recherche-entreprises.api.gouv.fr":
            return httpx.Response(200, json={"results": self.sirene, "total_pages": 1, "page": 1})
        if host == "bodacc-datadila.opendatasoft.com":
            where = request.url.params.get("where", "")
            res = [{"dateparution": "2026-10-02", "familleavis_lib": "Modifications diverses", "modificationsgenerales": "Transfert du siège"}] if "111111111" in where else []
            return httpx.Response(200, json={"total_count": len(res), "results": res})
        if host == "ollama.test":
            if not self.ollama:
                return httpx.Response(503)
            if path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name": "qwen2.5:14b"}]})
            body = json.loads(request.content)
            if "fiche résumé" in body["prompt"]:
                out = {"markdown": "# Fiche mise à jour\n\n## Historique des échanges\n- appel résumé par l'IA\n"}
            else:
                out = {"pertinence": 8, "has_it_staff": False, "activite": "Cabinet comptable.", "besoins": ["parc vieillissant"],
                       "missions": ["postes", "réseau"], "speech": "Bonjour, nous sommes la Numeris.", "objection": "Pas le temps : 15 minutes suffisent."}
            return httpx.Response(200, json={"response": json.dumps(out)})
        if host == "www.alpha.test":
            if path in ("/", ""):
                return httpx.Response(200, headers={"content-type": "text/html"},
                                      text='<html><body><h1>Cabinet Alpha</h1><a href="/contact">Contact</a><script>x</script></body></html>')
            if path == "/contact":
                return httpx.Response(200, headers={"content-type": "text/html"},
                                      text="<p>Écrivez à contact@alpha.test ou appelez le 01 23 45 67 89</p>")
        return httpx.Response(404)


@pytest.fixture
def web():
    fake = FakeWeb()
    http_mod.set_client(httpx.Client(transport=httpx.MockTransport(fake)))
    yield fake
    http_mod.set_client(None)


@pytest.fixture
def conn(tmp_path):
    from app import db
    if PG_UNIT:
        _reset_pg(PG_UNIT)
        c = db.connect(PG_UNIT)
    else:
        c = db.connect(tmp_path / "unit.db")
    db.init(c)
    return c
