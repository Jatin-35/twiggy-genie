"""Typed results shared by the REST API and the MCP tools (they become the MCP output schemas)."""
from pydantic import BaseModel


class DishOut(BaseModel):
    dish_id: str
    name: str
    price: int
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    rating: float
    prep_minutes: int
    eta_minutes: int
    allowed: bool
    blocked_reasons: list[str]


class RestaurantOut(BaseModel):
    restaurant_id: str
    name: str
    city: str
    cuisine: str
    rating: float
    price_band: int
    open_hours: str
    is_open: bool
    distance_km: float
    travel_minutes: int


class RestaurantMatch(RestaurantOut):
    matching_dishes: list[DishOut]


class SearchResult(BaseModel):
    restaurants: list[RestaurantMatch]
    total_restaurants: int
    blocked_matches: list[str]  # dishes that fit the search but not the user's diet or allergens
    closed_matches: list[str]
    note: str


class Menu(BaseModel):
    restaurant: RestaurantOut
    dishes: list[DishOut]


class CartLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int
    spice_level: int
    veg_type: str
    allergens: list[str]


class Cart(BaseModel):
    restaurant_id: str | None
    restaurant_name: str | None
    items: list[CartLine]
    total: int
    eta_minutes: int | None


class Check(BaseModel):
    name: str
    detail: str


class Preview(BaseModel):
    confirmation_id: str
    expires_in_seconds: int
    cart: Cart
    delivery_address: str
    total: int
    over_budget: bool
    needs_second_confirmation: bool
    checks: list[Check]  # what the server verified, shown to the user as "Genie Guard"
    message: str


class StatusEvent(BaseModel):
    status: str
    at: str


class OrderOut(BaseModel):
    order_id: str
    status: str
    restaurant_name: str
    items: list[CartLine]
    total: int
    eta_minutes: int
    delivery_address: str
    can_cancel: bool
    history: list[StatusEvent]
