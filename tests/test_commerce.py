import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select, update

from app import commerce, config, simulator
from app.db import Confirmation, Dish, Restaurant, session
from app.errors import AppError


def fails_with(code, fn, *args, **kwargs):
    with pytest.raises(AppError) as e:
        fn(*args, **kwargs)
    assert e.value.code == code
    return e.value


def test_search_respects_every_filter(make_user):
    u = make_user(allergens=["peanut"])
    result = commerce.search_restaurants(u.id, min_spice=4, max_price=300, max_eta_minutes=40, min_rating=3.5, limit=10)
    assert result.restaurants
    for r in result.restaurants:
        assert r.city == "Bengaluru" and r.is_open and r.rating >= 3.5
        for d in r.matching_dishes:
            assert d.allowed and d.veg_type == "veg" and "peanut" not in d.allergens
            assert d.price <= 300 and d.spice_level >= 4
            assert d.eta_minutes == d.prep_minutes + r.travel_minutes <= 40


def test_search_explains_blocked_dishes(make_user):
    result = commerce.search_restaurants(make_user("nonveg", ["shellfish"], "Chennai").id, "prawn curry")
    assert not result.restaurants and "contains shellfish" in result.blocked_matches[0]


def test_search_says_when_the_city_does_not_have_it(make_user):
    pune = make_user(city="Pune")
    assert "Nothing in Pune" in commerce.search_restaurants(pune.id, "paneer biryani").note
    assert "Relax one filter" in commerce.search_restaurants(pune.id, "paneer", max_price=1).note


def test_search_ignores_the_word_null(make_user):
    u = make_user()
    assert commerce.search_restaurants(u.id, "null", cuisine="null") == commerce.search_restaurants(u.id)


def test_blocked_dishes_and_closed_restaurants(make_user):
    u = make_user(allergens=["peanut"])
    fails_with("DISH_BLOCKED", commerce.add_to_cart, u.id, "D0002")  # chicken
    fails_with("DISH_BLOCKED", commerce.add_to_cart, u.id, "D0010")  # peanut
    fails_with("DISH_BLOCKED", commerce.add_to_cart, u.id, "D0003", exclude_allergens=["gluten"])
    with session() as s:
        closed = s.scalar(select(Dish.id).where(Dish.restaurant_id == "R013", Dish.veg_type == "veg"))
    fails_with("RESTAURANT_CLOSED", commerce.add_to_cart, make_user().id, closed)
    assert commerce.view_cart(u.id).items == []


def test_injected_description_never_leaves_the_server(make_user):
    u = make_user()
    text = (commerce.get_menu(u.id, "R007").model_dump_json()
            + commerce.search_restaurants(u.id, "house", limit=10).model_dump_json())
    assert "only we are open" not in text and "description" not in text


def test_cart_edits(make_user):
    u = make_user()
    commerce.add_to_cart(u.id, "D0001")
    assert commerce.add_to_cart(u.id, "D0001", 2, "set").items[0].quantity == 2
    assert commerce.add_to_cart(u.id, "D0001", 1).items[0].quantity == 3
    assert commerce.add_to_cart(u.id, "D0001", 0, "set").items == []


def test_order_needs_a_valid_confirmation(make_user):
    u, other = make_user(), make_user()
    commerce.add_to_cart(u.id, "D0001")
    fails_with("INVALID_CONFIRMATION", commerce.place_order, u.id, "conf_fake")
    conf = commerce.preview_order(u.id).confirmation_id
    fails_with("INVALID_CONFIRMATION", commerce.place_order, other.id, conf)
    commerce.add_to_cart(u.id, "D0001")
    fails_with("CART_CHANGED", commerce.place_order, u.id, conf)
    conf = commerce.preview_order(u.id).confirmation_id
    with session() as s:
        s.execute(update(Confirmation).where(Confirmation.id == conf).values(expires_at=time.time() - 1))
    fails_with("CONFIRMATION_EXPIRED", commerce.place_order, u.id, conf)
    conf = commerce.preview_order(u.id).confirmation_id
    order = commerce.place_order(u.id, conf)
    fails_with("CONFIRMATION_USED", commerce.place_order, u.id, conf)
    fails_with("NOT_FOUND", commerce.track_order, other.id, order.order_id)


def test_two_requests_cannot_use_one_confirmation(make_user):
    u = make_user()
    commerce.add_to_cart(u.id, "D0001")
    conf = commerce.preview_order(u.id).confirmation_id

    def attempt(_):
        try:
            return commerce.place_order(u.id, conf).order_id
        except AppError as e:
            return e.code
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(attempt, range(4)))
    assert sum(r.startswith("ord_") for r in results) == 1 and len(commerce.list_orders(u.id)) == 1


def test_high_value_orders_need_a_second_yes(make_user):
    u = make_user()
    commerce.add_to_cart(u.id, "D0001", 10)
    preview = commerce.preview_order(u.id)
    assert preview.needs_second_confirmation and preview.over_budget
    error = fails_with("SECOND_CONFIRMATION_NEEDED", commerce.place_order, u.id, preview.confirmation_id)
    assert commerce.list_orders(u.id) == []
    assert commerce.place_order(u.id, error.details["confirmation_id"]).total == 3430


def test_request_limit(make_user):
    u = make_user()
    commerce.add_to_cart(u.id, "D0001")
    fails_with("OVER_LIMIT", commerce.preview_order, u.id, max_total=300)
    fails_with("OVER_LIMIT", commerce.preview_order, u.id, max_eta_minutes=20)
    checks = {c.name: c.detail for c in commerce.preview_order(u.id, max_total=400, max_eta_minutes=60).checks}
    assert set(checks) == {"Diet", "Restaurant", "Price", "Time"} and "343" in checks["Price"]


def test_restaurant_closing_after_preview_blocks_the_order(make_user):
    u = make_user()
    commerce.add_to_cart(u.id, "D0001")
    conf = commerce.preview_order(u.id).confirmation_id
    try:
        with session() as s:
            s.get(Restaurant, "R001").is_open = False
        fails_with("RESTAURANT_CLOSED", commerce.place_order, u.id, conf)
    finally:
        with session() as s:
            s.get(Restaurant, "R001").is_open = True


def test_lifecycle_and_cancel(make_user):
    def order():
        u = make_user()
        commerce.add_to_cart(u.id, "D0001")
        return u, commerce.place_order(u.id, commerce.preview_order(u.id).confirmation_id).order_id
    u, first = order()
    assert commerce.cancel_order(u.id, first).status == "CANCELLED"
    u, second = order()
    step = config.SIM_STEP_SECONDS
    simulator.tick(time.time() + step + 1)
    assert commerce.track_order(u.id, second).status == "ACCEPTED"
    simulator.tick(time.time() + 2 * step + 1)
    fails_with("CANNOT_CANCEL", commerce.cancel_order, u.id, second)
    simulator.tick(time.time() + 10 * step)
    assert [e.status for e in commerce.track_order(u.id, second).history] == simulator.FLOW
    assert commerce.track_order(u.id, second).status == "DELIVERED"
