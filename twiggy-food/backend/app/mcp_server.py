"""Authenticated Streamable HTTP MCP tools that delegate to the commerce REST API."""
from contextvars import ContextVar
import jwt
import httpx
from mcp.server.fastmcp import Context, FastMCP
from sqlalchemy import select
from app.config import API_BASE_URL, JWT_SECRET
from app.database import SessionLocal
from app.models import User
from app.mcp_schemas import CartOutput, MenuOutput, OrderOutput, PreviewOutput, SearchOutput

_auth: ContextVar[str | None] = ContextVar("twiggy_auth", default=None)
mcp = FastMCP("Twiggy Food Ordering", stateless_http=True, json_response=True, streamable_http_path="/")

async def api(ctx: Context, method: str, path: str, params=None, body=None):
    token = _auth.get()
    if not token:
        raise ValueError("Bearer token required")
    async with httpx.AsyncClient(base_url=API_BASE_URL.rstrip("/"), timeout=20) as client:
        response = await client.request(method, path, params=params, json=body, headers={"Authorization": token})
    if response.is_error:
        raise ValueError(f"Commerce API error: {response.status_code} {response.text[:300]}")
    return response.json()

@mcp.tool()
async def search_restaurants(ctx: Context, city: str, cuisine: str | None = None, diet: str | None = None,
                             max_price: float | None = None, max_eta: int | None = None, keywords: str | None = None,
                             exclude_allergens: str | None = None, min_rating: float | None = None) -> SearchOutput:
    """Search restaurants and safe matching menu summaries for a city."""
    params = {"city": city, "cuisine": cuisine, "diet": diet, "max_price": max_price, "max_eta": max_eta, "keywords": keywords, "exclude_allergens": exclude_allergens, "min_rating": min_rating}
    params = {k: v for k, v in params.items() if v is not None}
    return SearchOutput.model_validate(await api(ctx, "GET", "/api/restaurants", params=params))

@mcp.tool()
async def get_menu(ctx: Context, restaurant_id: str) -> MenuOutput:
    """Get the available menu with diet and allergen metadata."""
    return MenuOutput.model_validate(await api(ctx, "GET", f"/api/restaurants/{restaurant_id}/menu"))

@mcp.tool()
async def add_to_cart(ctx: Context, dish_id: str, quantity: int = 1) -> CartOutput:
    """Add a safety-validated dish to the authenticated user's cart."""
    return CartOutput.model_validate(await api(ctx, "POST", "/api/cart/items", body={"dish_id": dish_id, "quantity": quantity}))

@mcp.tool()
async def view_cart(ctx: Context) -> CartOutput:
    """View the authenticated user's cart and total."""
    return CartOutput.model_validate(await api(ctx, "GET", "/api/cart"))

@mcp.tool()
async def preview_order(ctx: Context, delivery_address: str, acknowledge_over_2000: bool = False) -> PreviewOutput:
    """Validate and preview checkout. It does not place an order."""
    return PreviewOutput.model_validate(await api(ctx, "POST", "/api/orders/preview", body={"delivery_address": delivery_address, "acknowledge_over_2000": acknowledge_over_2000}))

@mcp.tool()
async def place_order(ctx: Context, confirmation_id: str, acknowledge_over_2000: bool = False) -> OrderOutput:
    """Place only a fresh order preview belonging to this user."""
    return OrderOutput.model_validate(await api(ctx, "POST", "/api/orders/place", body={"confirmation_id": confirmation_id, "acknowledge_over_2000": acknowledge_over_2000}))

@mcp.tool()
async def track_order(ctx: Context, order_id: str) -> OrderOutput:
    """Track an order owned by this user."""
    return OrderOutput.model_validate(await api(ctx, "GET", f"/api/orders/{order_id}"))

@mcp.tool()
async def cancel_order(ctx: Context, order_id: str, reason: str = "User requested") -> OrderOutput:
    """Cancel an owned order while it is still PLACED or ACCEPTED."""
    return OrderOutput.model_validate(await api(ctx, "POST", f"/api/orders/{order_id}/cancel", body={"reason": reason}))

class AuthenticatedMCP:
    def __init__(self, app): self.app = app
    async def __call__(self, scope, receive, send):
        headers = {k.lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        auth = headers.get(b"authorization", "")
        try:
            if scope["type"] != "http" or not auth.lower().startswith("bearer "): raise ValueError
            claims = jwt.decode(auth[7:], JWT_SECRET, algorithms=["HS256"])
            with SessionLocal() as db:
                if not claims.get("sub") or not db.scalar(select(User.id).where(User.id == claims["sub"])): raise ValueError
        except (ValueError, jwt.PyJWTError):
            body = b'{"detail":"Valid bearer token required"}'
            await send({"type":"http.response.start","status":401,"headers":[(b"content-type",b"application/json"),(b"content-length",str(len(body)).encode())]})
            await send({"type":"http.response.body","body":body})
            return
        marker = _auth.set(auth)
        try: await self.app(scope, receive, send)
        finally: _auth.reset(marker)

mcp_app = AuthenticatedMCP(mcp.streamable_http_app())
