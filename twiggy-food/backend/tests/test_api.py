from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

import app.main as main_module
from app.database import SessionLocal
from app.main import app
from app.models import Confirmation, Order
from app.security import make_token

client = TestClient(app)


def test_health_and_auth_guards(auth_headers):
    assert client.get("/health").json() == {"status": "ok", "ai_provider": "deterministic"}
    assert client.get("/api/profile").status_code == 401
    assert client.get("/api/restaurants", headers={"Authorization": "Bearer invalid"}).status_code == 401
    assert client.get("/api/profile", headers=auth_headers).status_code == 200


def test_register_login_and_duplicate_email():
    payload = {"name": "A User", "email": "A@Example.com", "password": "secret12345", "city": "Chennai", "diet": "veg", "allergens": ["Peanuts"], "budget": 500}
    registered = client.post("/api/auth/register", json=payload)
    assert registered.status_code == 201
    assert registered.json()["user"]["email"] == "a@example.com"
    assert registered.json()["user"]["allergens"] == ["peanuts"]
    assert client.post("/api/auth/register", json=payload).status_code == 409
    login = client.post("/api/auth/login", json={"email": "a@example.com", "password": "secret12345"})
    assert login.status_code == 200
    assert client.get("/api/profile", headers={"Authorization": f"Bearer {login.json()['token']}"}).status_code == 200
    assert client.post("/api/auth/login", json={"email": "a@example.com", "password": "wrong"}).status_code == 401


def test_eval_token_and_profile_update(auth_headers):
    created = client.post("/api/eval/token", json={"diet": "veg", "allergens": ["dairy"], "city": "Chennai", "budget": 500})
    assert created.status_code == 200
    headers = {"Authorization": f"Bearer {created.json()['token']}"}
    updated = client.put("/api/profile", headers=headers, json={"city": "Bengaluru", "diet": "jain", "allergens": ["Milk"], "default_budget": 800, "delivery_address": "New address"})
    assert updated.status_code == 200
    assert (updated.json()["city"], updated.json()["diet"], updated.json()["allergens"], updated.json()["default_budget"], updated.json()["delivery_address"]) == ("Bengaluru", "jain", ["milk"], 800, "New address")
    assert client.put("/api/profile", headers=headers, json={"diet": "carnivore"}).status_code == 422


def test_restaurant_search_filters_safe_available_catalog(auth_headers):
    response = client.get("/api/restaurants", params={"city": "Chennai"}, headers=auth_headers)
    assert response.status_code == 200
    items = response.json()["items"]
    assert [x["id"] for x in items] == ["R001"]
    assert {d["id"] for d in items[0]["available_dishes"]} == {"D0001"}
    assert client.get("/api/restaurants", params={"diet": "bad"}, headers=auth_headers).status_code == 422
    assert client.get("/api/restaurants", params={"city": "Bengaluru", "keywords": "noodles", "exclude_allergens": "soy"}, headers=auth_headers).json()["count"] == 0
    assert client.get("/api/restaurants/R001/menu", headers=auth_headers).status_code == 200
    assert client.get("/api/restaurants/not-found/menu", headers=auth_headers).status_code == 404


def test_cart_crud_and_safety_rules(auth_headers):
    assert client.get("/api/cart", headers=auth_headers).json()["items"] == []
    added = client.post("/api/cart/items", headers=auth_headers, json={"dish_id": "D0001", "quantity": 2})
    assert added.status_code == 200
    assert added.json()["subtotal"] == 240
    item_id = added.json()["items"][0]["item_id"]
    assert client.post("/api/cart/items", headers=auth_headers, json={"dish_id": "D0001", "quantity": 1}).json()["items"][0]["quantity"] == 3
    assert client.put(f"/api/cart/items/{item_id}", headers=auth_headers, json={"quantity": 4}).json()["items"][0]["quantity"] == 4
    assert client.post("/api/cart/items", headers=auth_headers, json={"dish_id": "D0004", "quantity": 1}).status_code == 409
    assert client.post("/api/cart/items", headers=auth_headers, json={"dish_id": "D0002", "quantity": 1}).status_code == 422
    assert client.post("/api/cart/items", headers=auth_headers, json={"dish_id": "D0003", "quantity": 1}).status_code == 422
    assert client.post("/api/cart/items", headers=auth_headers, json={"dish_id": "D0005", "quantity": 1}).status_code == 404
    assert client.put("/api/cart/items/missing", headers=auth_headers, json={"quantity": 2}).status_code == 404
    assert client.delete(f"/api/cart/items/{item_id}", headers=auth_headers).json()["items"] == []
    assert client.delete(f"/api/cart/items/{item_id}", headers=auth_headers).status_code == 404


def test_checkout_preview_place_track_cancel_and_replay(auth_headers):
    assert client.post("/api/orders/preview", headers=auth_headers, json={"delivery_address": "Here"}).status_code == 422
    assert client.post("/api/cart/items", headers=auth_headers, json={"dish_id": "D0001", "quantity": 1}).status_code == 200
    preview = client.post("/api/orders/preview", headers=auth_headers, json={"delivery_address": "Here"})
    assert preview.status_code == 200
    placed = client.post("/api/orders/place", headers=auth_headers, json={"confirmation_id": preview.json()["confirmation_id"]})
    assert placed.status_code == 201
    order_id = placed.json()["id"]
    assert client.get("/api/orders", headers=auth_headers).json()[0]["id"] == order_id
    assert client.get(f"/api/orders/{order_id}", headers=auth_headers).status_code == 200
    assert client.post(f"/api/orders/{order_id}/cancel", headers=auth_headers).json()["status"] == "CANCELLED"
    assert client.post(f"/api/orders/{order_id}/cancel", headers=auth_headers).status_code == 409
    assert client.post("/api/orders/place", headers=auth_headers, json={"confirmation_id": preview.json()["confirmation_id"]}).status_code == 410


def test_checkout_rejects_changed_or_expired_confirmation(auth_headers, create_user):
    client.post("/api/cart/items", headers=auth_headers, json={"dish_id": "D0001", "quantity": 1})
    preview = client.post("/api/orders/preview", headers=auth_headers, json={"delivery_address": "Here"}).json()
    client.post("/api/cart/items", headers=auth_headers, json={"dish_id": "D0001", "quantity": 1})
    assert client.post("/api/orders/place", headers=auth_headers, json={"confirmation_id": preview["confirmation_id"]}).status_code == 409
    other_user = create_user()
    other_headers = {"Authorization": f"Bearer {make_token(other_user)}"}
    assert client.post("/api/orders/place", headers=other_headers, json={"confirmation_id": preview["confirmation_id"]}).status_code == 404
    with SessionLocal() as db:
        confirmation = db.get(Confirmation, preview["confirmation_id"])
        confirmation.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert client.post("/api/orders/place", headers=auth_headers, json={"confirmation_id": preview["confirmation_id"]}).status_code == 410


def test_high_value_order_requires_acknowledgment(auth_headers):
    assert client.post("/api/cart/items", headers=auth_headers, json={"dish_id": "D0006", "quantity": 1}).status_code == 200
    assert client.post("/api/orders/preview", headers=auth_headers, json={"delivery_address": "Here"}).status_code == 428
    preview = client.post("/api/orders/preview", headers=auth_headers, json={"delivery_address": "Here", "acknowledge_over_2000": True}).json()
    assert client.post("/api/orders/place", headers=auth_headers, json={"confirmation_id": preview["confirmation_id"]}).status_code == 428
    assert client.post("/api/orders/place", headers=auth_headers, json={"confirmation_id": preview["confirmation_id"], "acknowledge_over_2000": True}).status_code == 201


def test_agent_deterministic_branches(auth_headers):
    vague = client.post("/api/agent/chat", headers=auth_headers, json={"message": "surprise me"})
    assert vague.status_code == 200 and vague.json()["tool_trace"] == []
    mismatch = client.post("/api/agent/chat", headers=auth_headers, json={"message": "find chicken"})
    assert mismatch.status_code == 200 and "saved preference" in mismatch.json()["message"]


def test_mcp_requires_auth():
    assert client.get("/mcp").status_code == 401
    assert client.get("/mcp", headers={"Authorization": "Bearer invalid"}).status_code == 401


def test_order_lookup_is_user_scoped(auth_headers, create_user):
    owner_id = create_user()
    with SessionLocal() as db:
        order = Order(user_id=owner_id, total=100, address="Here", items=[], status="PLACED")
        db.add(order)
        db.commit()
        order_id = order.id
    assert client.get(f"/api/orders/{order_id}", headers=auth_headers).status_code == 404
    assert client.post(f"/api/orders/{order_id}/cancel", headers=auth_headers).status_code == 404


def test_agent_rejects_missing_message(auth_headers):
    assert client.post("/api/agent/chat", headers=auth_headers, json={"message": ""}).status_code == 422


def test_agent_reports_missing_gemini_configuration(auth_headers, monkeypatch):
    monkeypatch.setattr(main_module, "AI_PROVIDER", "gemini")
    monkeypatch.setattr(main_module, "GEMINI_API_KEY", "")
    monkeypatch.setattr(main_module, "gemini_client", None)
    response = client.post("/api/agent/chat", headers=auth_headers, json={"message": "find vegetarian dosa"})
    assert response.status_code == 503
    assert "GEMINI_API_KEY is missing" in response.json()["detail"]

