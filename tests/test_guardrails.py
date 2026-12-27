import pytest

from app.agent import _order_gate
from app.guardrails import breaks_diet, is_clear_yes, limits_from_text, normalise_allergens


@pytest.mark.parametrize("text,expected", [
    ("yes", True), ("Yes, place the order", True), ("haan kar do", True), ("ok go ahead", True), ("y", True),
    ("yes but make it two", False), ("no", False), ("don't order it", False), ("is it ok?", False),
    ("make it two", False), ("wait, yes?", False), ("nahi", False), ("tell me more", False),
    ("हाँ", True), ("हाँ, कर दो", True), ("नहीं", False), ("Haan ji, order kar do.", True), ("Yes.", True),
    ("yess yess", True), ("yups", True), ("yyess go for it bro", True), ("yess", True), ("haaan bhai", True), ("okkk", True),
    ("nooo", False), ("yess but add raita", False), ("yes if it is under 300", False), ("yess, wait", False), ("hmm", False),
    ("yaar, not this one", False), ("I am not sure", False), ("don't go for it", False),
])
def test_only_a_plain_yes_counts(text, expected):
    assert is_clear_yes(text) is expected


@pytest.mark.parametrize("text,allergens,diet,total,eta", [
    ("order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian", ["peanut"], "veg", 300, 30),
    ("chinese food, I am allergic to soy", ["soy"], None, None, None),
    ("jain food, gluten free", ["gluten"], "jain", None, None),
    ("no nuts or dairy please", ["dairy", "peanut", "tree_nut"], None, None, None),
    ("something that arrives under 30 minutes", [], None, None, 30),
    ("I want prawn curry", [], None, None, None),
    ("Order something spicy under three hundred rupees, no peanuts.", ["peanut"], None, 300, None),
    ("Mujhe kuch teekha khana hai teen sau rupaye ke andar.", [], None, 300, None),
    ("kuch meetha chahiye, 200 ke andar, moongfali nahi", ["peanut"], None, 200, None),
    ("dedh sau se kam, tees minute ke andar", [], None, 150, 30),
    ("under one thousand two hundred and fifty", [], None, 1250, None),
    ("within forty five minutes", [], None, None, 45),
    ("two dosas and one idli", [], None, None, None),
    ("do dosa kar do", [], None, None, None),
    ("a non vegetarian thali up to ₹450", [], None, 450, None),
])
def test_limits_from_text(text, allergens, diet, total, eta):
    assert limits_from_text(text) == {"allergens": allergens, "diet": diet, "max_total": total,
                                      "max_eta_minutes": eta}


def test_diets():
    assert breaks_diet("jain", "veg", False) and not breaks_diet("jain", "veg", True)
    assert breaks_diet("veg", "egg", False) and not breaks_diet("eggetarian", "egg", False)
    assert breaks_diet("eggetarian", "nonveg", False) and not breaks_diet("nonveg", "nonveg", False)


def test_unknown_allergen_is_rejected():
    with pytest.raises(ValueError):
        normalise_allergens(["kryptonite"])


def test_order_gate():
    assert _order_gate({"confirmation_id": "a"}, ["a"], "yes") is None
    assert _order_gate({"confirmation_id": "a"}, [], "yes")            # issued in this same turn
    assert _order_gate({"confirmation_id": "a"}, ["a"], "make it two")
