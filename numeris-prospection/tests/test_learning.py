import json

from app import db, learning


def add(conn, siren, stage, naf="69.20Z", tranche="11", effectif=10, signals=None, reason=None, client=0):
    cid, _ = db.upsert_company(conn, {"siren": siren, "name": f"E{siren}", "naf": naf, "tranche_effectif": tranche,
                                      "effectif_min": effectif}, "a_valider", "test")
    conn.execute("UPDATE companies SET stage=?, signals=?, lost_reason=?, is_former_client=? WHERE id=?",
                 (stage, json.dumps(signals or {}), reason, client, cid))
    conn.commit()
    return cid


RULES = [{"label": "Pas d'informaticien", "field": "has_it_staff", "op": "false", "value": "", "points": 20},
         {"label": "Grande", "field": "effectif_min", "op": "gte", "value": "50", "points": 10}]


def test_not_enough_data(conn):
    add(conn, "100000001", "gagne")
    s = learning.rule_stats(conn, RULES)
    assert not s["enough"] and all(r["suggested"] == r["points"] for r in s["rules"])


def test_suggestions_follow_outcomes(conn):
    for i in range(5):   # succès : petites, sans informaticien
        add(conn, f"20000000{i}", "gagne", signals={"has_it_staff": False}, effectif=10)
    for i in range(5):   # échecs : grandes, avec informaticien
        add(conn, f"30000000{i}", "perdu", signals={"has_it_staff": True}, effectif=60, reason="Déjà un prestataire")
    s = learning.rule_stats(conn, RULES)
    assert s["enough"] and s["positives"] == 5 and s["negatives"] == 5
    by = {r["label"]: r for r in s["rules"]}
    assert by["Pas d'informaticien"]["suggested"] > 20
    assert by["Grande"]["suggested"] < 10
    lessons = learning.lessons(conn)
    assert any("prestataire" in l for l in lessons)


def test_reference_has_no_personal_data(conn):
    add(conn, "400000001", "gagne", client=1)
    conn.execute("INSERT INTO contacts(company_id,name,phone,email,source,collected_at) VALUES(1,'Jean Secret','0600000000','jean@x.fr','test',?)", (db.now(),))
    conn.commit()
    ref = learning.reference(conn)
    dump = json.dumps(ref)
    assert "Jean Secret" not in dump and "0600000000" not in dump and "jean@x.fr" not in dump
    assert ref["client_profiles"][0]["naf"] == "69.20Z"
    assert "400000001" in ref["client_sirens"]
