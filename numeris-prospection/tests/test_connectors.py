from app.connectors import bodacc, ollama, sirene, website, france_travail


def test_sirene_normalize_and_search(web):
    res = sirene.search("69.20Z", "75,92", "03,11", max_results=10, pause=0)
    assert [r["siren"] for r in res] == ["111111111", "222222222", "333333333", "444444444"]
    a = res[0]
    assert a["effectif_min"] == 10 and a["departement"] == "75" and a["has_dirigeant"]
    assert a["dirigeant"] == "Jeanne DUPONT (Gérante)"
    assert res[3]["has_dirigeant"] is False
    url = web.calls[0]
    assert "activite_principale=69.20Z" in url and "etat_administratif=A" in url


def test_sirene_max_results(web):
    assert len(sirene.search("69.20Z", max_results=2, pause=0)) == 2


def test_bodacc(web):
    assert bodacc.recent_events("111111111")[0]["type"] == "Modifications diverses"
    assert bodacc.recent_events("222222222") == []
    assert bodacc.recent_events(None) == []


def test_website_reads_contact_page(web):
    info = website.analyze("www.alpha.test")
    assert info["website"] == "https://www.alpha.test"
    assert info["generic_email"] == "contact@alpha.test"
    assert info["phone"] == "01 23 45 67 89"
    assert info["has_it_staff"] is False
    assert "x" not in info["website_text"].split()  # le contenu des <script> est ignoré
    assert info["pages_read"] == 2


def test_ollama(web):
    assert ollama.available()
    out = ollama.generate_json("qwen2.5:14b", "Entreprise : test")
    assert out["pertinence"] == 8


def test_ollama_down(web):
    web.ollama = False
    assert not ollama.available()


def test_france_travail_norm_and_match():
    assert france_travail._norm("Cabinet Saint-Michel SARL") == "cabinet saint michel"
    offers = [{"entreprise": "Cabinet Alpha SAS", "entreprise_norm": france_travail._norm("Cabinet Alpha SAS"),
               "siret": None, "intitule": "Technicien informatique"},
              {"entreprise": "X", "entreprise_norm": "x", "siret": "22222222200011", "intitule": "Admin systèmes"}]
    assert france_travail.match({"name": "CABINET ALPHA", "siren": "111111111"}, offers)[0]["intitule"] == "Technicien informatique"
    assert france_travail.match({"name": "Beta", "siren": "222222222"}, offers)[0]["intitule"] == "Admin systèmes"
    assert not france_travail.match({"name": "Autre", "siren": "999999999"}, offers)
    assert not france_travail.configured()
