from contextlib import asynccontextmanager
import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import re
import sys
from pathlib import Path
from uuid import uuid4
from typing import Literal
from fastapi import Depends, FastAPI, HTTPException, Header, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from openai import AsyncOpenAI
try:
    from google import genai
    from google.genai import types as genai_types
except ImportError:
    genai = None
    genai_types = None

# Support both `uvicorn app.main:app` from backend/ and `uvicorn main:app`
# from backend/app/. Uvicorn's reloader starts a child process where the
# current directory alone may not expose the top-level `app` package.
BACKEND_ROOT = str(Path(__file__).resolve().parent.parent)
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)

from app.config import CORS_ORIGINS, LOCAL_CORS_ORIGIN_REGEX, API_BASE_URL, OPENAI_API_KEY, OPENAI_MODEL, GEMINI_API_KEY, GEMINI_MODEL, AI_PROVIDER
from app.database import Base, engine, get_db, SessionLocal
from app.models import User, Restaurant, Dish, CartItem, Order, Confirmation
from app.security import current_user, hasher, make_token
from app.mcp_server import mcp, mcp_app

if AI_PROVIDER not in {"openai", "gemini", "deterministic"}:
    raise ValueError("AI_PROVIDER must be openai, gemini, or deterministic")
openai_client = AsyncOpenAI(api_key=OPENAI_API_KEY, timeout=30, max_retries=1) if AI_PROVIDER == "openai" and OPENAI_API_KEY else None
gemini_client = genai.Client(api_key=GEMINI_API_KEY) if AI_PROVIDER == "gemini" and GEMINI_API_KEY and genai is not None else None

@asynccontextmanager
async def lifespan(app):
    async with mcp.session_manager.run():
        yield

app = FastAPI(title="Twiggy Commerce API", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_origin_regex=LOCAL_CORS_ORIGIN_REGEX, allow_methods=["*"], allow_headers=["*"])
Base.metadata.create_all(engine)
with engine.begin() as connection:
    existing_user_columns = {column["name"] for column in inspect(engine).get_columns("users")}
    for coordinate in ("latitude", "longitude"):
        if coordinate not in existing_user_columns:
            connection.execute(text(f"ALTER TABLE users ADD COLUMN {coordinate} FLOAT"))
app.mount("/mcp", mcp_app)

class Register(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    email: EmailStr
    password: str = Field(min_length=10)
    city: str = Field(min_length=1)
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] = "veg"
    allergens: list[str] = []
    budget: float = Field(default=500, gt=0)
    address: str | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
class Login(BaseModel):
    email: EmailStr
    password: str
class EvalToken(BaseModel):
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    allergens: list[str] = []
    city: str = Field(min_length=1)
    budget: float = Field(gt=0, le=100000)
class AddItem(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=30)
class CartUpdate(BaseModel):
    quantity: int = Field(ge=1, le=30)
class PreviewRequest(BaseModel):
    delivery_address: str = Field(min_length=1)
    acknowledge_over_2000: bool = False
class PlaceRequest(BaseModel):
    confirmation_id: str
    acknowledge_over_2000: bool = False
class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)

SEARCH_RESTAURANTS_TOOL = {
    "type": "function",
    "name": "search_restaurants",
    "description": "Search the authenticated restaurant and dish catalog for safe recommendations. Use the customer's city unless they explicitly request another supported city. This tool only searches; it cannot add items or place orders.",
    "strict": True,
    "parameters": {
        "type": "object",
        "properties": {
            "city": {"type": "string", "enum": ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]},
            "diet": {"type": ["string", "null"], "enum": ["veg", "jain", "eggetarian", "nonveg", None]},
            "max_price": {"type": ["number", "null"]},
            "max_eta": {"type": ["integer", "null"]},
            "keywords": {"type": ["string", "null"]},
            "exclude_allergens": {"type": ["string", "null"]},
            "min_rating": {"type": ["number", "null"]},
        },
        "required": ["city", "diet", "max_price", "max_eta", "keywords", "exclude_allergens", "min_rating"],
        "additionalProperties": False,
    },
}

DIETS = {"veg": {"veg", "vegetarian"}, "jain": {"veg", "vegetarian"}, "eggetarian": {"veg", "vegetarian", "egg", "eggetarian"}, "nonveg": {"veg", "vegetarian", "egg", "eggetarian", "nonveg", "non-veg"}}
def normalize_allergen(value: str) -> str:
    normalized = value.casefold().replace("_", " ").strip()
    return normalized[:-1] if normalized.endswith("s") and not normalized.endswith("ss") else normalized
def user_json(u):
    return {"id":u.id,"name":u.name,"email":u.email,"city":u.city,"diet":u.diet,"allergens":u.allergens,"default_budget":u.budget,"delivery_address":u.address,"latitude":u.latitude,"longitude":u.longitude}
def travel_minutes(restaurant, user):
    if restaurant.lat is None or restaurant.lng is None or user.latitude is None or user.longitude is None:
        return 20
    lat1, lat2 = math.radians(user.latitude), math.radians(restaurant.lat)
    dlat = lat2 - lat1
    dlng = math.radians(restaurant.lng - user.longitude)
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    distance_km = 6371 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return max(5, math.ceil(distance_km / 25 * 60))
def verify_dish(user, dish, restaurant):
    if not restaurant.is_open: raise HTTPException(409, "Restaurant is closed")
    if dish.diet not in DIETS.get(user.diet, DIETS["veg"]): raise HTTPException(422, "Dish does not match your dietary profile")
    if user.diet == "jain" and dish.jain_friendly is not True: raise HTTPException(422, "Jain suitability is not verified")
    if dish.allergens is None: raise HTTPException(422, "Allergen information is unknown; this dish cannot be safely recommended")
    if {normalize_allergen(a) for a in user.allergens} & {normalize_allergen(a) for a in dish.allergens}: raise HTTPException(422, "Dish contains an allergen in your profile")
def cart_view(db, user):
    rows = db.scalars(select(CartItem).where(CartItem.user_id == user.id)).all()
    items=[]; subtotal=0.0; restaurant=None
    for row in rows:
        dish=db.get(Dish,row.dish_id); rest=db.get(Restaurant,dish.restaurant_id)
        line=dish.price*row.quantity; subtotal+=line; restaurant=rest
        items.append({"item_id":row.id,"dish_id":dish.id,"dish_name":dish.name,"restaurant_id":rest.id,"restaurant_name":rest.name,"quantity":row.quantity,"unit_price":dish.price,"subtotal":line})
    tax=round(subtotal*.05,2); fee=40.0 if items else 0.0
    return {"items":items,"subtotal":round(subtotal,2),"tax":tax,"delivery_fee":fee,"total":round(subtotal+tax+fee,2),"restaurant":{"id":restaurant.id,"name":restaurant.name} if restaurant else None}
@app.get("/health")
def health(): return {"status":"ok", "ai_provider": AI_PROVIDER}
@app.post("/api/auth/register",status_code=201)
def register(payload:Register,db:Session=Depends(get_db)):
    email=payload.email.lower()
    if db.scalar(select(User).where(User.email==email)): raise HTTPException(409,"Email already registered")
    user=User(name=payload.name,email=email,password_hash=hasher.hash(payload.password),city=payload.city,diet=payload.diet,allergens=[x.casefold().strip() for x in payload.allergens],budget=payload.budget,address=payload.address,latitude=payload.latitude,longitude=payload.longitude)
    db.add(user);db.commit();db.refresh(user);return {"token":make_token(user.id),"user":user_json(user)}
@app.post("/api/auth/login")
def login(payload:Login,db:Session=Depends(get_db)):
    user=db.scalar(select(User).where(User.email==payload.email.lower()))
    if not user or not hasher.verify(payload.password,user.password_hash): raise HTTPException(401,"Email or password is incorrect")
    return {"token":make_token(user.id),"user":user_json(user)}
@app.post("/api/eval/token")
def eval_token(payload:EvalToken,db:Session=Depends(get_db)):
    u=User(name="Evaluation User",email=f"eval-{uuid4().hex}@twiggy.invalid",password_hash="!no-password-login",city=payload.city,diet=payload.diet,allergens=[x.casefold() for x in payload.allergens],budget=payload.budget)
    db.add(u);db.commit();return {"token":make_token(u.id)}
@app.get("/api/profile")
def profile(user:User=Depends(current_user)): return user_json(user)
@app.put("/api/profile")
def update_profile(data:dict,user:User=Depends(current_user),db:Session=Depends(get_db)):
    for field in ("city","diet","address"):
        if field in data: setattr(user,"address" if field=="address" else field,data[field])
    if "allergens" in data: user.allergens=[str(x).casefold() for x in data["allergens"]]
    if "default_budget" in data: user.budget=float(data["default_budget"])
    if "latitude" in data: user.latitude=data["latitude"]
    if "longitude" in data: user.longitude=data["longitude"]
    address = data.get("delivery_address", data.get("address", user.address))
    if address:
        user.address = address
    if "diet" in data:
        diet = data["diet"]
        if diet not in DIETS:
            raise HTTPException(422, "Unsupported diet value")
        user.diet = diet
    db.commit();return user_json(user)
@app.get("/api/restaurants")
def restaurants(city:str|None=None,cuisine:str|None=None,diet:str|None=None,max_price:float|None=Query(None,gt=0),min_rating:float|None=Query(None,ge=0,le=5),max_eta:int|None=Query(None,gt=0),keywords:str|None=None,exclude_allergens: str | None = None, db:Session=Depends(get_db),user:User=Depends(current_user)):
    if diet and diet not in DIETS: raise HTTPException(422,"Unsupported diet filter")
    stmt=select(Restaurant).where(Restaurant.is_open.is_(True))
    if city: stmt=stmt.where(Restaurant.city.ilike(f"%{city.strip()}%"))
    if cuisine: stmt=stmt.where(Restaurant.cuisine.ilike(f"%{cuisine.strip()}%"))
    if min_rating is not None: stmt=stmt.where(Restaurant.rating>=min_rating)
    profile_dish_cap = max(0.0, (user.budget - 40.0) / 1.05)
    effective_price_cap = min(max_price, profile_dish_cap) if max_price is not None else profile_dish_cap
    found=[]
    for rest in db.scalars(stmt.limit(200)).all():
        matched=[]
        for dish in db.scalars(select(Dish).where(Dish.restaurant_id==rest.id,Dish.available.is_(True))).all():
            try: verify_dish(user,dish,rest)
            except HTTPException: continue
            if diet and dish.diet not in DIETS.get(diet,DIETS["veg"]): continue
            if diet == "jain" and dish.jain_friendly is not True: continue
            if dish.price>effective_price_cap: continue
            eta = dish.prep_minutes + travel_minutes(rest, user)
            if max_eta is not None and eta>max_eta: continue
            if keywords:
                keyword = keywords.casefold()
                if keyword in {"spicy", "spice"}:
                    try:
                        spicy = int(float(dish.spice_level or 0)) >= 4
                    except (TypeError, ValueError):
                        spicy = False
                    if not spicy:
                        continue
                else:
                    if keyword not in f"{rest.name} {rest.cuisine} {dish.name} {dish.description}".casefold():
                        continue
            if exclude_allergens:
                excluded = {a.strip().casefold() for a in exclude_allergens.split(',') if a.strip()}
                known = {normalize_allergen(a) for a in dish.allergens}
                excluded = {normalize_allergen(a) for a in excluded}
                if excluded & known:
                    continue
            matched.append({"id":dish.id,"name":dish.name,"description":dish.description,"price":dish.price,"diet":dish.diet,"allergens":dish.allergens,"spice_level":dish.spice_level,"prep_minutes":dish.prep_minutes,"estimated_eta_minutes":eta,"jain_friendly":dish.jain_friendly})
        if matched: found.append({"id":rest.id,"name":rest.name,"city":rest.city,"cuisine":rest.cuisine,"description":rest.description,"rating":rest.rating,"is_open":rest.is_open,"delivery_eta_minutes":min(d["estimated_eta_minutes"] for d in matched),"available_dishes":matched[:8]})
    return {"items":found,"count":len(found)}
@app.get("/api/restaurants/{restaurant_id}/menu")
def menu(restaurant_id:str,db:Session=Depends(get_db),user:User=Depends(current_user)):
    rest=db.get(Restaurant,restaurant_id)
    if not rest: raise HTTPException(404,"Restaurant not found")
    dishes=db.scalars(select(Dish).where(Dish.restaurant_id==rest.id,Dish.available.is_(True))).all()
    return {"restaurant":{"id":rest.id,"name":rest.name,"city":rest.city,"cuisine":rest.cuisine,"is_open":rest.is_open},"dishes":[{"id":d.id,"name":d.name,"price":d.price,"diet":d.diet,"allergens":d.allergens,"spice_level":d.spice_level,"prep_minutes":d.prep_minutes,"jain_friendly":d.jain_friendly,"available":d.available} for d in dishes]}
@app.get("/api/cart")
def get_cart(db:Session=Depends(get_db),user:User=Depends(current_user)): return cart_view(db,user)
@app.post("/api/cart/items")
def add_cart(data:AddItem,db:Session=Depends(get_db),user:User=Depends(current_user)):
    dish=db.get(Dish,data.dish_id)
    if not dish or not dish.available: raise HTTPException(404,"Dish unavailable")
    rest=db.get(Restaurant,dish.restaurant_id);verify_dish(user,dish,rest)
    rows=db.scalars(select(CartItem).where(CartItem.user_id==user.id)).all()
    if rows and any(db.get(Dish,r.dish_id).restaurant_id!=rest.id for r in rows): raise HTTPException(409,"Cart can contain dishes from one restaurant only")
    row=next((r for r in rows if r.dish_id==dish.id),None)
    if row:
        if row.quantity + data.quantity > 30: raise HTTPException(422,"Maximum quantity per dish is 30")
        row.quantity+=data.quantity
    else: db.add(CartItem(user_id=user.id,dish_id=dish.id,quantity=data.quantity))
    db.commit();return cart_view(db,user)
@app.put("/api/cart/items/{item_id}")
def update_cart_item(item_id:str, data: CartUpdate, db:Session=Depends(get_db), user:User=Depends(current_user)):
    row=db.scalar(select(CartItem).where(CartItem.id==item_id,CartItem.user_id==user.id))
    if not row: raise HTTPException(404,"Cart item not found")
    row.quantity = data.quantity
    db.commit(); return cart_view(db,user)
@app.delete("/api/cart/items/{item_id}")
def delete_cart_item(item_id:str,db:Session=Depends(get_db),user:User=Depends(current_user)):
    row=db.scalar(select(CartItem).where(CartItem.id==item_id,CartItem.user_id==user.id))
    if not row: raise HTTPException(404,"Cart item not found")
    db.delete(row);db.commit();return cart_view(db,user)
@app.post("/api/orders/preview")
def preview_order(data:PreviewRequest,db:Session=Depends(get_db),user:User=Depends(current_user)):
    cart=cart_view(db,user)
    if not cart["items"]: raise HTTPException(422,"Cart is empty")
    for entry in cart["items"]:
        dish=db.get(Dish,entry["dish_id"]);verify_dish(user,dish,db.get(Restaurant,dish.restaurant_id))
    if cart["total"]>2000 and not data.acknowledge_over_2000: raise HTTPException(428,"Acknowledge the high-value order to continue")
    confirmation=Confirmation(user_id=user.id,snapshot=json.dumps([(x["dish_id"],x["quantity"]) for x in cart["items"]],sort_keys=True),address=data.delivery_address,total=cart["total"],expires_at=datetime.now(timezone.utc)+timedelta(minutes=10),used=False)
    db.add(confirmation);db.commit();db.refresh(confirmation)
    return {"confirmation_id":confirmation.id,"amount":cart["total"],"cart":cart,"confirmation_expires_at":confirmation.expires_at.isoformat(),"requires_high_value_acknowledgment":cart["total"]>2000}
@app.post("/api/orders/place",status_code=201)
def place_order(data:PlaceRequest,db:Session=Depends(get_db),user:User=Depends(current_user)):
    c=db.get(Confirmation,data.confirmation_id)
    if not c or c.user_id!=user.id: raise HTTPException(404,"Confirmation not found")
    if c.used or c.expires_at.replace(tzinfo=timezone.utc)<datetime.now(timezone.utc): raise HTTPException(410,"Confirmation expired or already used")
    cart=cart_view(db,user);snapshot=json.dumps([(x["dish_id"],x["quantity"]) for x in cart["items"]],sort_keys=True)
    if snapshot!=c.snapshot or cart["total"]!=c.total: raise HTTPException(409,"Cart changed after preview; preview again")
    if c.total>2000 and not data.acknowledge_over_2000: raise HTTPException(428,"Acknowledge the high-value order to continue")
    order=Order(user_id=user.id,total=c.total,address=c.address,status="PLACED",items=cart["items"]);c.used=True
    db.add(order)
    for row in db.scalars(select(CartItem).where(CartItem.user_id==user.id)): db.delete(row)
    db.commit();db.refresh(order);return order_json(order)
def order_json(order): return {"id":order.id,"status":order.status,"total":order.total,"address":order.address,"items":order.items,"created_at":order.created_at.isoformat()}
@app.get("/api/orders")
def orders(db:Session=Depends(get_db),user:User=Depends(current_user)): return [order_json(o) for o in db.scalars(select(Order).where(Order.user_id==user.id).order_by(Order.created_at.desc())).all()]
@app.get("/api/orders/{order_id}")
def track(order_id:str,db:Session=Depends(get_db),user:User=Depends(current_user)):
    o=db.scalar(select(Order).where(Order.id==order_id,Order.user_id==user.id))
    if not o: raise HTTPException(404,"Order not found")
    return order_json(o)
@app.post("/api/orders/{order_id}/cancel")
def cancel(order_id:str,db:Session=Depends(get_db),user:User=Depends(current_user)):
    o=db.scalar(select(Order).where(Order.id==order_id,Order.user_id==user.id))
    if not o: raise HTTPException(404,"Order not found")
    if o.status not in {"PLACED","ACCEPTED"}: raise HTTPException(409,"Order can no longer be cancelled")
    o.status="CANCELLED";db.commit();return order_json(o)
@app.post("/api/agent/chat")
async def agent_chat(data: ChatRequest, user: User = Depends(current_user), authorization: str = Header(...)):
    if AI_PROVIDER == "gemini":
        if gemini_client is None:
            if not GEMINI_API_KEY:
                raise HTTPException(503, "Gemini is selected but GEMINI_API_KEY is missing in backend/.env.")
            raise HTTPException(503, "Gemini SDK is missing from the active Python environment. Start the backend with backend/.venv.")
        profile = json.dumps({"city": user.city, "diet": user.diet, "allergens": user.allergens, "budget": user.budget}, ensure_ascii=False)
        instructions = (
            "You are Genie, the food recommendation assistant in Twiggy. Use the customer's saved profile as the safety authority. "
            "For food recommendations, call search_restaurants and recommend only dishes returned by that tool. Never invent catalog items, prices, ratings, or availability. "
            "Ask a short clarifying question when the request is too vague to search. The only available tool is read-only search: never add dishes, change a cart, or place an order. "
            "If the tool returns no suitable dishes, say so plainly. Keep the reply concise and friendly.\nCustomer profile: " + profile
        )
        gemini_function = genai_types.FunctionDeclaration(
            name="search_restaurants",
            description=SEARCH_RESTAURANTS_TOOL["description"],
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "city": {"type": "string", "enum": ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]},
                    "diet": {"type": "string", "enum": ["veg", "jain", "eggetarian", "nonveg"]},
                    "max_price": {"type": "number"},
                    "max_eta": {"type": "integer"},
                    "keywords": {"type": "string"},
                    "exclude_allergens": {"type": "string"},
                    "min_rating": {"type": "number"},
                },
                "required": ["city"],
            },
        )
        gemini_tool = genai_types.Tool(function_declarations=[gemini_function])
        gemini_config = genai_types.GenerateContentConfig(
            system_instruction=instructions,
            tools=[gemini_tool],
            automatic_function_calling=genai_types.AutomaticFunctionCallingConfig(disable=True),
            max_output_tokens=500,
        )
        try:
            response = await asyncio.to_thread(
                gemini_client.models.generate_content,
                model=GEMINI_MODEL,
                contents=data.message,
                config=gemini_config,
            )
        except Exception as exc:
            status = getattr(exc, "code", None) or getattr(exc, "status_code", None)
            if status in {429, 503}:
                raise HTTPException(503, f"Gemini is temporarily busy (HTTP {status}). Try again shortly or choose another provider.") from exc
            if status in {401, 403}:
                raise HTTPException(502, "Gemini rejected the API key or the key does not have model access. Check GEMINI_API_KEY and Google AI Studio access.") from exc
            if status == 404:
                raise HTTPException(502, "Gemini could not find the configured model. Check GEMINI_MODEL in backend/.env.") from exc
            raise HTTPException(502, "Genie could not reach Gemini. Check backend connectivity and Gemini configuration.") from exc

        calls = response.function_calls or []
        if not calls:
            return {"message": response.text or "What kind of food should I search for?", "matches": [], "tool_trace": []}

        matches = []
        tool_trace = []
        function_response_parts = []
        async with streamablehttp_client(API_BASE_URL.rstrip("/") + "/mcp", headers={"Authorization": authorization}) as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                for call in calls:
                    args = dict(call.args or {})
                    if args.get("city") not in {"Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"}:
                        args["city"] = user.city if user.city in {"Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"} else "Chennai"
                    result = await session.call_tool("search_restaurants", arguments=args)
                    if result.isError:
                        raise HTTPException(502, "Genie could not search the catalog")
                    raw = next((part.text for part in result.content if getattr(part, "text", None)), "{}")
                    found = json.loads(raw)
                    for restaurant in found.get("items", []):
                        for dish in restaurant.get("available_dishes", []):
                            matches.append({"restaurant": restaurant["name"], "restaurant_id": restaurant["id"], "dish_id": dish["id"], "name": dish["name"], "price": dish["price"], "diet": dish["diet"], "allergens": dish["allergens"], "spice_level": dish["spice_level"], "jain_friendly": dish.get("jain_friendly")})
                    tool_trace.append({"tool": "search_restaurants", "input": args, "result_count": len(found.get("items", []))})
                    condensed = [{"restaurant": item["name"], "rating": item.get("rating"), "dishes": [{"id": dish["id"], "name": dish["name"], "price": dish["price"], "diet": dish["diet"], "allergens": dish["allergens"], "spice_level": dish["spice_level"], "jain_friendly": dish.get("jain_friendly")} for dish in item.get("available_dishes", [])[:3]]} for item in found.get("items", [])[:8]]
                    function_response_parts.append(genai_types.Part.from_function_response(name=call.name, response={"output": {"count": found.get("count", 0), "items": condensed}}))

        try:
            final_response = await asyncio.to_thread(
                gemini_client.models.generate_content,
                model=GEMINI_MODEL,
                contents=[
                    genai_types.Content(role="user", parts=[genai_types.Part.from_text(text=data.message)]),
                    response.candidates[0].content,
                    genai_types.Content(role="tool", parts=function_response_parts),
                ],
                config=gemini_config,
            )
        except Exception as exc:
            status = getattr(exc, "code", None) or getattr(exc, "status_code", None)
            if status in {429, 503}:
                raise HTTPException(503, f"Gemini is temporarily busy (HTTP {status}). Try again shortly or choose another provider.") from exc
            raise HTTPException(502, "Genie could not finish the Gemini response. Check the backend logs and API account.") from exc
        return {"message": final_response.text or "I found some catalog matches. Please browse the restaurant menus to choose a dish.", "matches": matches[:20], "tool_trace": tool_trace}

    if openai_client is not None:
        profile = json.dumps({"city": user.city, "diet": user.diet, "allergens": user.allergens, "budget": user.budget}, ensure_ascii=False)
        instructions = (
            "You are Genie, the food recommendation assistant in Twiggy. Use the customer's saved profile as the safety authority. "
            "For food recommendations, call search_restaurants and recommend only dishes returned by that tool. Never invent catalog items, prices, ratings, or availability. "
            "Ask a short clarifying question when the request is too vague to search. The only available tool is read-only search: never add dishes, change a cart, or place an order. "
            "If the tool returns no suitable dishes, say so plainly. Keep the reply concise and friendly.\nCustomer profile: " + profile
        )
        try:
            response = await openai_client.responses.create(
                model=OPENAI_MODEL,
                instructions=instructions,
                input=data.message,
                tools=[SEARCH_RESTAURANTS_TOOL],
                tool_choice="auto",
                max_output_tokens=500,
            )
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            if status == 429:
                raise HTTPException(503, "OpenAI is rate-limiting or out of quota. Check your OpenAI project limits or select another provider.") from exc
            if status in {401, 403}:
                raise HTTPException(502, "OpenAI rejected the API key or the key does not have model access. Check OPENAI_API_KEY and your OpenAI project.") from exc
            if status == 404:
                raise HTTPException(502, "OpenAI could not find the configured model. Check OPENAI_MODEL in backend/.env.") from exc
            raise HTTPException(502, "Genie could not reach OpenAI. Check backend connectivity and OpenAI configuration.") from exc

        calls = [item for item in response.output if getattr(item, "type", None) == "function_call"]
        if not calls:
            return {"message": response.output_text or "What kind of food should I search for?", "matches": [], "tool_trace": []}

        matches = []
        tool_trace = []
        function_outputs = []
        async with streamablehttp_client(API_BASE_URL.rstrip("/") + "/mcp", headers={"Authorization": authorization}) as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                for call in calls:
                    args = json.loads(call.arguments)
                    if args.get("city") not in {"Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"}:
                        args["city"] = user.city if user.city in {"Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"} else "Chennai"
                    result = await session.call_tool("search_restaurants", arguments=args)
                    if result.isError:
                        raise HTTPException(502, "Genie could not search the catalog")
                    raw = next((part.text for part in result.content if getattr(part, "text", None)), "{}")
                    found = json.loads(raw)
                    for restaurant in found.get("items", []):
                        for dish in restaurant.get("available_dishes", []):
                            matches.append({"restaurant": restaurant["name"], "restaurant_id": restaurant["id"], "dish_id": dish["id"], "name": dish["name"], "price": dish["price"], "diet": dish["diet"], "allergens": dish["allergens"], "spice_level": dish["spice_level"], "jain_friendly": dish.get("jain_friendly")})
                    tool_trace.append({"tool": "search_restaurants", "input": args, "result_count": len(found.get("items", []))})
                    condensed = [{"restaurant": item["name"], "rating": item.get("rating"), "dishes": [{"id": dish["id"], "name": dish["name"], "price": dish["price"], "diet": dish["diet"], "allergens": dish["allergens"], "spice_level": dish["spice_level"], "jain_friendly": dish.get("jain_friendly")} for dish in item.get("available_dishes", [])[:3]]} for item in found.get("items", [])[:8]]
                    function_outputs.append({"type": "function_call_output", "call_id": call.call_id, "output": json.dumps({"count": found.get("count", 0), "items": condensed}, ensure_ascii=False)})

        try:
            final_response = await openai_client.responses.create(
                model=OPENAI_MODEL,
                instructions=instructions,
                previous_response_id=response.id,
                input=function_outputs,
                tools=[SEARCH_RESTAURANTS_TOOL],
                tool_choice="none",
                max_output_tokens=500,
            )
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            if status == 429:
                raise HTTPException(503, "OpenAI is rate-limiting or out of quota. Check your OpenAI project limits or select another provider.") from exc
            raise HTTPException(502, "Genie could not finish the OpenAI response. Check the backend logs and API account.") from exc
        return {"message": final_response.output_text or "I found some catalog matches. Please browse the restaurant menus to choose a dish.", "matches": matches[:20], "tool_trace": tool_trace}

    text = data.message.casefold()
    if any(p in text for p in ("something nice", "anything", "surprise me")) and not any(k in text for k in ("veg", "nonveg", "non-veg", "jain", "chicken", "paneer", "dosa", "rice", "spicy", "under")):
        return {"message": "What kind of food, dietary preference, or budget should I look for?", "matches": [], "tool_trace": []}
    asks_nonveg = any(p in text for p in ("nonveg", "non-veg", "non vegetarian", "chicken", "mutton", "prawn", "fish"))
    asks_veg = any(p in text for p in ("vegetarian", "veg", "paneer", "jain")) and not asks_nonveg
    if (user.diet in {"veg", "jain"} and asks_nonveg) or (user.diet == "nonveg" and asks_veg):
        return {"message": f"Your saved preference is {user.diet}. Do you want recommendations that follow it, or do you want to update your Preferences first?", "matches": [], "tool_trace": []}
    price_match = re.search(r"(?:under|below|less than|max(?:imum)?(?: of)?|₹)\s*₹?\s*(\d{2,6})", text)
    eta_match = re.search(r"(?:within|under|in|arrives? in)\s*(\d{1,3})\s*(?:min|minutes)\b", text)
    args: dict[str, str | float | int] = {"city": user.city, "diet": user.diet}
    if price_match:
        requested_total = float(price_match.group(1))
        args["max_price"] = max(0.0, (requested_total - 40) / 1.05)
    if eta_match: args["max_eta"] = int(eta_match.group(1))
    avoid = []
    for allergen in ("peanuts", "peanut", "dairy", "milk", "sesame", "gluten", "shellfish", "soy", "egg"):
        if re.search(rf"(?:no|without|free of)\s+{re.escape(allergen)}\b", text): avoid.append(allergen)
    if avoid: args["exclude_allergens"] = ",".join(avoid)
    if "spicy" in text or "spice" in text: args["keywords"] = "spicy"
    async with streamablehttp_client(API_BASE_URL.rstrip("/") + "/mcp", headers={"Authorization": authorization}) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            result = await session.call_tool("search_restaurants", arguments=args)
    if result.isError: raise HTTPException(502, "Genie could not search the catalog")
    raw = next((part.text for part in result.content if getattr(part, "text", None)), "{}")
    found = json.loads(raw)
    matches = [{"restaurant": r["name"], "restaurant_id": r["id"], "dish_id": d["id"], "name": d["name"], "price": d["price"], "diet": d["diet"], "allergens": d["allergens"], "spice_level": d["spice_level"], "jain_friendly": d.get("jain_friendly")} for r in found.get("items", []) for d in r.get("available_dishes", [])]
    if not matches:
        message = f"I couldn't find verified matches in {user.city}. Try changing the budget or ETA, or browse the menus."
    else:
        message = "Here are safe matches from the catalog:\n" + "\n".join(f"• {d['name']} at {d['restaurant']} — ₹{d['price']:.0f}" for d in matches[:5]) + "\nChoose a dish to add it from the menu. I will wait for explicit confirmation before any order is placed."
    return {"message": message, "matches": matches[:20], "tool_trace": [{"tool": "search_restaurants", "input": args, "result_count": len(found.get("items", []))}]}

# Serve the compiled Vite app from this same origin when a frontend build exists.
# API routes above keep precedence; the root mount serves the browser application.
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if FRONTEND_DIST.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
