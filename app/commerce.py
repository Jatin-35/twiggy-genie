"""Commerce rules: search, menu, cart, preview and orders.

Both the REST API and the MCP tools call these functions, so a rule written here
holds for every client, whatever its LLM decides to do.
"""
import math
import re
import time
from datetime import datetime, timezone

from sqlalchemy import delete, select, update

from . import config, simulator
from .auth import distance_km
from .db import (CartItem, Confirmation, Dish, Order, OrderEvent, OrderItem, Restaurant, User,
                 lock_user, session)
from .errors import AppError
from .guardrails import Rules, blocked_reasons, normalise_allergens, normalise_diet
from .schemas import (Cart, CartLine, Check, DishOut, Menu, OrderOut, Preview, RestaurantMatch, RestaurantOut,
                      SearchResult, StatusEvent)

STOP_WORDS = set("a an the some something any and or of for with me my i please order get want food dish "
                 "dishes meal lunch dinner breakfast snack restaurant restaurants from in near spicy".split())


def rules_for(user: User, diet: str | None = None, exclude_allergens: list[str] | None = None) -> Rules:
    """Profile rules plus anything stricter in the request. A request can never relax the profile."""
    try:
        extra_diet = [normalise_diet(diet)] if diet else []
        extra_allergens = normalise_allergens(exclude_allergens or [])
    except ValueError as e:
        raise AppError("INVALID_LIMIT", str(e))
    return Rules(list(dict.fromkeys([user.diet, *extra_diet])), sorted({*user.allergens, *extra_allergens}))


def travel(user: User, r: Restaurant) -> tuple[float, int]:
    km = distance_km(user.lat, user.lng, r.lat, r.lng)
    return round(km, 1), math.ceil(km * config.MINUTES_PER_KM)


def _restaurant_fields(user: User, r: Restaurant) -> dict:
    # `description` is left out on purpose: it is untrusted text and may hold prompt injections.
    km, minutes = travel(user, r)
    return dict(restaurant_id=r.id, name=r.name, city=r.city, cuisine=r.cuisine, rating=r.rating,
                price_band=r.price_band, open_hours=r.open_hours, is_open=r.is_open,
                distance_km=km, travel_minutes=minutes)


def _dish_out(d: Dish, travel_minutes: int, rules: Rules) -> DishOut:
    reasons = blocked_reasons(d, rules)
    return DishOut(dish_id=d.id, name=d.name, price=d.price, veg_type=d.veg_type, jain_friendly=d.jain_friendly,
                   spice_level=d.spice_level, allergens=d.allergens, rating=d.rating, prep_minutes=d.prep_minutes,
                   eta_minutes=d.prep_minutes + travel_minutes, allowed=not reasons, blocked_reasons=reasons)


# ---- Search and menu ----

def _tokens(query: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", query.lower())
    return [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words if w not in STOP_WORDS]


def _hits(tokens: list[str], text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {t for t in tokens if any(w == t if t.isdigit() else w.startswith(t) for w in words)}


def search_restaurants(user_id: str, query: str = "", cuisine: str | None = None, veg_only: bool = False,
                       max_price: int | None = None, min_rating: float | None = None,
                       max_eta_minutes: int | None = None, min_spice: int | None = None,
                       max_spice: int | None = None, diet: str | None = None,
                       exclude_allergens: list[str] | None = None, sort_by: str = "rating",
                       limit: int = 5) -> SearchResult:
    # LLMs sometimes send the word "null" for a filter they mean to leave out
    query, cuisine = ("" if (v or "").strip().lower() in ("null", "none", "any", "all") else v or "" for v in (query, cuisine))
    with session() as s:
        user = s.get(User, user_id)
        rules = rules_for(user, diet, exclude_allergens)
        rows = s.execute(select(Dish, Restaurant).join(Restaurant, Dish.restaurant_id == Restaurant.id)
                         .where(Restaurant.city == user.city)).all()
    tokens = _tokens(query)
    found: dict[str, tuple[Restaurant, list[tuple[int, DishOut]]]] = {}
    blocked: dict[str, str] = {}
    closed: set[str] = set()
    words_match = False
    for dish, r in rows:
        if cuisine and cuisine.strip().lower() not in r.cuisine.lower():
            continue
        name_hits = _hits(tokens, dish.name)
        if len(name_hits | _hits(tokens, f"{r.name} {r.cuisine}")) < len(set(tokens)):
            continue
        words_match = True
        out = _dish_out(dish, travel(user, r)[1], rules)
        if ((veg_only and dish.veg_type != "veg")
                or (min_rating is not None and r.rating < min_rating)
                or (max_price is not None and dish.price > max_price)
                or (min_spice is not None and dish.spice_level < min_spice)
                or (max_spice is not None and dish.spice_level > max_spice)
                or (max_eta_minutes is not None and out.eta_minutes > max_eta_minutes)):
            continue
        if not r.is_open:
            closed.add(f"{r.name} ({r.id})")
        elif not out.allowed:
            blocked[re.sub(r" \(.*\)$", "", dish.name)] = ", ".join(out.blocked_reasons)
        else:
            found.setdefault(r.id, (r, []))[1].append((len(name_hits), out))

    keys = {"rating": lambda d: -d.rating, "price": lambda d: d.price, "eta": lambda d: d.eta_minutes}
    key = keys.get(sort_by, keys["rating"])
    results = []
    for r, dishes in found.values():
        dishes.sort(key=lambda pair: (-pair[0], key(pair[1])))  # dishes named in the query come first
        results.append((dishes[0], RestaurantMatch(**_restaurant_fields(user, r),
                                                   matching_dishes=[d for _, d in dishes[:3]])))
    results.sort(key=lambda x: (-x[0][0], key(x[0][1]), -x[1].rating))
    note = "Every dish listed is safe for this user's diet and allergens."
    if not results and blocked:
        note = "No safe match. Some dishes fit the search but are blocked for this user; explain why and offer an alternative."
    elif not results and not words_match:
        cuisines = ", ".join(sorted({r.cuisine for _, r in rows}))
        note = f"Nothing in {user.city} matches these words or this cuisine. Cuisines available here: {cuisines}."
    elif not results:
        note = "The words match, but not with these filters. Relax one filter, or tell the user."
    return SearchResult(restaurants=[m for _, m in results[:max(1, min(limit, 10))]], total_restaurants=len(results),
                        blocked_matches=[f"{n}: {why}" for n, why in list(blocked.items())[:8]],
                        closed_matches=sorted(closed), note=note)


def get_menu(user_id: str, restaurant_id: str, diet: str | None = None,
             exclude_allergens: list[str] | None = None) -> Menu:
    with session() as s:
        user, r = s.get(User, user_id), s.get(Restaurant, restaurant_id)
        if not r:
            raise AppError("NOT_FOUND", f"No restaurant with id {restaurant_id}.", 404)
        rules = rules_for(user, diet, exclude_allergens)
        dishes = s.scalars(select(Dish).where(Dish.restaurant_id == r.id).order_by(Dish.id)).all()
        fields = _restaurant_fields(user, r)
        return Menu(restaurant=RestaurantOut(**fields),
                    dishes=[_dish_out(d, fields["travel_minutes"], rules) for d in dishes])


# ---- Cart ----

def _line(d, quantity: int, price: int) -> CartLine:
    return CartLine(dish_id=d.id, name=d.name, quantity=quantity, unit_price=price, line_total=price * quantity,
                    spice_level=d.spice_level, veg_type=d.veg_type, allergens=d.allergens)


def _cart_items(s, user_id: str) -> list[CartItem]:
    return list(s.scalars(select(CartItem).where(CartItem.user_id == user_id).order_by(CartItem.dish_id)))


def _cart_out(user: User, items: list[CartItem]) -> Cart:
    if not items:
        return Cart(restaurant_id=None, restaurant_name=None, items=[], total=0, eta_minutes=None)
    r = items[0].dish.restaurant
    lines = [_line(i.dish, i.quantity, i.dish.price) for i in items]
    return Cart(restaurant_id=r.id, restaurant_name=r.name, items=lines, total=sum(x.line_total for x in lines),
                eta_minutes=max(i.dish.prep_minutes for i in items) + travel(user, r)[1])


def _check_can_order(user: User, dish: Dish, rules: Rules) -> None:
    """The checks every dish must pass, on add, on preview and again when the order is placed."""
    r = dish.restaurant
    if not r.is_open:
        raise AppError("RESTAURANT_CLOSED", f"{r.name} is closed and cannot take orders.", 409)
    if travel(user, r)[0] > config.MAX_DELIVERY_KM:
        raise AppError("OUT_OF_DELIVERY_AREA", f"{r.name} is in {r.city} and cannot deliver to {user.city}.", 409)
    if reasons := blocked_reasons(dish, rules):
        raise AppError("DISH_BLOCKED", f"{dish.name} is blocked for this user: {', '.join(reasons)}.", 422,
                       reasons=reasons)


def _check_total(cart: Cart, max_total: int | None) -> None:
    if max_total is not None and cart.total > max_total:
        raise AppError("OVER_LIMIT", f"The cart would be ₹{cart.total}, above the ₹{max_total} the user asked for. "
                       "Pick something cheaper or ask the user to raise the limit.", 422, total=cart.total)


def view_cart(user_id: str) -> Cart:
    with session() as s:
        return _cart_out(s.get(User, user_id), _cart_items(s, user_id))


def add_to_cart(user_id: str, dish_id: str, quantity: int = 1, mode: str = "add", replace_cart: bool = False,
                diet: str | None = None, exclude_allergens: list[str] | None = None,
                max_total: int | None = None) -> Cart:
    """mode 'add' increases the quantity; 'set' makes it exact, and 'set' with 0 removes the dish."""
    if mode not in ("add", "set") or quantity < (0 if mode == "set" else 1):
        raise AppError("INVALID_QUANTITY", "Quantity must be at least 1 (or 0 with mode 'set' to remove a dish).")
    with session() as s:
        user = lock_user(s, user_id)
        dish = s.get(Dish, dish_id)
        if not dish:
            raise AppError("NOT_FOUND", f"No dish with id {dish_id}.", 404)
        existing = s.get(CartItem, (user_id, dish_id))
        if quantity == 0:
            if existing:
                s.delete(existing)
                s.flush()
            return _cart_out(user, _cart_items(s, user_id))

        _check_can_order(user, dish, rules_for(user, diet, exclude_allergens))
        items = _cart_items(s, user_id)
        if items and items[0].dish.restaurant_id != dish.restaurant_id:
            if not replace_cart:
                raise AppError("DIFFERENT_RESTAURANT", "The cart already has dishes from "
                               f"{items[0].dish.restaurant.name}. Ask the user, then retry with replace_cart=true.", 409)
            s.execute(delete(CartItem).where(CartItem.user_id == user_id))
        total = quantity + (existing.quantity if existing and mode == "add" else 0)
        if total > config.MAX_QUANTITY:
            raise AppError("INVALID_QUANTITY", f"The limit is {config.MAX_QUANTITY} of one dish.")
        if existing:
            existing.quantity = total
        else:
            s.add(CartItem(user_id=user_id, dish_id=dish_id, quantity=total))
        s.flush()
        cart = _cart_out(user, _cart_items(s, user_id))
        _check_total(cart, max_total)  # raising here rolls the change back
        return cart


# ---- Preview and order ----

def _snapshot(items: list[CartItem]) -> dict:
    return {i.dish_id: [i.quantity, i.dish.price] for i in items}


def _checks(cart: Cart, user: User, rules: Rules, max_total: int | None, max_eta: int | None) -> list[Check]:
    """Describe the checks that just passed. Built from the data and not by an LLM."""
    checks = [Check(name="Diet", detail=f"Every dish is {' and '.join(rules.diets)}")] if rules.diets != ["nonveg"] else []
    if rules.allergens:
        checks.append(Check(name="Allergens", detail="None listed for " + ", ".join(rules.allergens).replace("_", " ")))
    checks.append(Check(name="Restaurant", detail=f"{cart.restaurant_name} is open and delivers to {user.city}"))
    if max_total is not None:
        checks.append(Check(name="Price", detail=f"₹{cart.total} is within your ₹{max_total} limit"))
    if max_eta is not None:
        checks.append(Check(name="Time", detail=f"{cart.eta_minutes} min is within your {max_eta} min limit"))
    return checks


def preview_order(user_id: str, max_total: int | None = None, diet: str | None = None,
                  exclude_allergens: list[str] | None = None, max_eta_minutes: int | None = None) -> Preview:
    with session() as s:
        user = lock_user(s, user_id)
        items = _cart_items(s, user_id)
        if not items:
            raise AppError("EMPTY_CART", "The cart is empty.")
        rules = rules_for(user, diet, exclude_allergens)
        for item in items:
            _check_can_order(user, item.dish, rules)
        cart = _cart_out(user, items)
        _check_total(cart, max_total)
        if max_eta_minutes is not None and cart.eta_minutes > max_eta_minutes:
            raise AppError("OVER_LIMIT", f"Delivery takes about {cart.eta_minutes} minutes, above the {max_eta_minutes} "
                           "the user asked for. Pick something faster or ask the user if that is fine.", 422)
        conf = Confirmation(user_id=user_id, cart_snapshot=_snapshot(items), address=user.address, total=cart.total,
                            expires_at=time.time() + config.CONFIRMATION_TTL_SECONDS)
        s.add(conf)
        s.flush()
        over_budget, high = cart.total > user.budget, cart.total > config.HIGH_VALUE_LIMIT
        message = "Show this preview and wait for the user to say yes before calling place_order."
        if over_budget:
            message += f" Tell the user this is above their usual budget of ₹{user.budget}."
        if high:
            message += f" Totals above ₹{config.HIGH_VALUE_LIMIT} need a second yes."
        return Preview(confirmation_id=conf.id, expires_in_seconds=config.CONFIRMATION_TTL_SECONDS, cart=cart,
                       delivery_address=conf.address, total=cart.total, over_budget=over_budget,
                       needs_second_confirmation=high, message=message,
                       checks=_checks(cart, user, rules, max_total, max_eta_minutes))


def place_order(user_id: str, confirmation_id: str) -> OrderOut:
    """The only way to create an order. Every check is here, not in a prompt."""
    second: Confirmation | None = None
    with session() as s:
        user = lock_user(s, user_id)
        conf = s.get(Confirmation, confirmation_id)
        if not conf or conf.user_id != user_id:
            raise AppError("INVALID_CONFIRMATION", "Unknown confirmation id. Call preview_order first.", 403)
        if conf.used_at:
            raise AppError("CONFIRMATION_USED", "This confirmation id was already used.", 409)
        if conf.expires_at < time.time():
            raise AppError("CONFIRMATION_EXPIRED", "This confirmation expired. Call preview_order again.", 409)
        items = _cart_items(s, user_id)
        if _snapshot(items) != conf.cart_snapshot or user.address != conf.address:
            raise AppError("CART_CHANGED", "The cart or address changed after the preview. Call preview_order again.", 409)
        for item in items:
            _check_can_order(user, item.dish, rules_for(user))

        # Claim the id. The WHERE clause makes this safe even if two requests race.
        now = time.time()
        claimed = s.execute(update(Confirmation).where(Confirmation.id == conf.id, Confirmation.used_at.is_(None))
                            .values(used_at=now))
        if claimed.rowcount != 1:
            raise AppError("CONFIRMATION_USED", "This confirmation id was already used.", 409)

        if conf.total > config.HIGH_VALUE_LIMIT and not conf.second_ask:
            second = Confirmation(user_id=user_id, cart_snapshot=conf.cart_snapshot, address=conf.address,
                                  total=conf.total, second_ask=True,
                                  expires_at=now + config.CONFIRMATION_TTL_SECONDS)
            s.add(second)
        else:
            order = Order(user_id=user_id, restaurant_id=items[0].dish.restaurant_id, confirmation_id=conf.id,
                          address=conf.address, total=conf.total, eta_minutes=_cart_out(user, items).eta_minutes,
                          status="PLACED", status_at=now)
            s.add(order)
            s.flush()
            s.add_all(OrderItem(order_id=order.id, dish_id=i.dish_id, name=i.dish.name, price=i.dish.price,
                                quantity=i.quantity) for i in items)
            s.add(OrderEvent(order_id=order.id, status="PLACED", at=now))
            s.execute(delete(CartItem).where(CartItem.user_id == user_id))
    if second:  # raised after the commit so the new id is saved
        raise AppError("SECOND_CONFIRMATION_NEEDED",
                       f"Not placed yet. The total is ₹{second.total}, above ₹{config.HIGH_VALUE_LIMIT}. Ask the user "
                       "again, and only after a second yes call place_order with the new confirmation id.",
                       409, confirmation_id=second.id, total=second.total)
    simulator.wake()
    return track_order(user_id, order.id)


def _order_out(s, order: Order) -> OrderOut:
    lines = [_line(s.get(Dish, i.dish_id), i.quantity, i.price) for i in order.items]
    return OrderOut(order_id=order.id, status=order.status, restaurant_name=order.restaurant.name, items=lines,
                    total=order.total, eta_minutes=order.eta_minutes, delivery_address=order.address,
                    can_cancel=order.status in simulator.CANCELLABLE,
                    history=[StatusEvent(status=e.status, at=datetime.fromtimestamp(e.at, timezone.utc).isoformat())
                             for e in order.events])


def _own_order(s, user_id: str, order_id: str | None) -> Order:
    query = select(Order).where(Order.user_id == user_id).order_by(Order.created_at.desc())
    order = s.scalar(query.where(Order.id == order_id) if order_id else query.limit(1))
    if not order:
        raise AppError("NOT_FOUND", "No such order for this user.", 404)
    return order


def track_order(user_id: str, order_id: str | None = None) -> OrderOut:
    with session() as s:
        return _order_out(s, _own_order(s, user_id, order_id))


def list_orders(user_id: str, limit: int = 10) -> list[OrderOut]:
    with session() as s:
        orders = s.scalars(select(Order).where(Order.user_id == user_id).order_by(Order.created_at.desc()).limit(limit))
        return [_order_out(s, o) for o in orders]


def cancel_order(user_id: str, order_id: str) -> OrderOut:
    with session() as s:
        order = _own_order(s, user_id, order_id)
        if not simulator.move(s, order.id, simulator.CANCELLABLE, "CANCELLED", time.time()):
            raise AppError("CANNOT_CANCEL", f"The order is {order.status} and can no longer be cancelled.", 409)
    return track_order(user_id, order_id)


def usual_dishes(user: User) -> list[str]:
    """Past dishes, most ordered first, that are still safe for the user's current profile."""
    counts: dict[str, int] = {}
    with session() as s:
        rows = s.execute(select(OrderItem, Dish).join(Order, OrderItem.order_id == Order.id)
                         .join(Dish, OrderItem.dish_id == Dish.id)
                         .where(Order.user_id == user.id, Order.status != "CANCELLED")).all()
        for item, dish in rows:
            if not blocked_reasons(dish, rules_for(user)):
                label = f"{dish.name} ({dish.id}) from {dish.restaurant.name}"
                counts[label] = counts.get(label, 0) + 1
    return sorted(counts, key=counts.get, reverse=True)[:3]
