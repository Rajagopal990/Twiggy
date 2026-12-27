"""Typed MCP output contracts shared with the commerce REST responses."""
from pydantic import BaseModel, ConfigDict

class Output(BaseModel):
    model_config = ConfigDict(extra="allow")

class DishSummary(Output):
    id: str
    name: str
    price: float
    diet: str
    allergens: list[str] | None = None
    spice_level: str | None = None
    prep_minutes: int | None = None
    jain_friendly: bool | None = None

class RestaurantSummary(Output):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float | None = None
    is_open: bool
    available_dishes: list[DishSummary] = []

class SearchOutput(Output):
    items: list[RestaurantSummary]
    count: int

class MenuOutput(Output):
    restaurant: RestaurantSummary
    dishes: list[DishSummary]

class CartLine(Output):
    item_id: str
    dish_id: str
    dish_name: str
    restaurant_id: str
    restaurant_name: str
    quantity: int
    unit_price: float
    subtotal: float

class CartOutput(Output):
    items: list[CartLine]
    subtotal: float
    tax: float
    delivery_fee: float
    total: float
    restaurant: dict | None = None

class PreviewOutput(Output):
    confirmation_id: str
    amount: float
    cart: CartOutput
    confirmation_expires_at: str
    requires_high_value_acknowledgment: bool

class OrderOutput(Output):
    id: str
    status: str
    total: float
    address: str
    items: list[CartLine]
    created_at: str
