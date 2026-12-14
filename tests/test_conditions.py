import pytest

from app.pipeline.conditions import OPERATORS, evaluate, get_field

ITEM = {"naf": "69.20Z", "effectif_min": 10, "departement": "75", "has_it_staff": False, "ai": {"pertinence": 7}, "website": ""}


@pytest.mark.parametrize("field,op,value,expected", [
    ("effectif_min", "gte", "6", True),
    ("effectif_min", "lt", "6", False),
    ("effectif_min", "eq", "10", True),
    ("naf", "in", "69.20Z, 69.10Z", True),
    ("naf", "not_in", "62.01Z", True),
    ("naf", "startswith", "69,70", True),
    ("naf", "not_startswith", "62,63", True),
    ("departement", "in", "75,92,93,94", True),
    ("has_it_staff", "false", "", True),
    ("has_it_staff", "true", "", False),
    ("ai.pertinence", "gte", "6", True),
    ("website", "exists", "", False),
    ("dirigeant", "not_exists", "", True),
    ("naf", "contains", "69", True),
])
def test_operators(field, op, value, expected):
    assert evaluate(ITEM, field, op, value) is expected


def test_dotted_field():
    assert get_field(ITEM, "ai.pertinence") == 7
    assert get_field(ITEM, "ai.inconnu") is None


def test_all_operators_have_labels():
    assert all(isinstance(v, str) and v for v in OPERATORS.values())


def test_unknown_operator():
    with pytest.raises(ValueError):
        evaluate(ITEM, "naf", "regex", ".*")
