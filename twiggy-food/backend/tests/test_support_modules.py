import csv
import sys

import pytest
from sqlalchemy import select

from app.database import SessionLocal
from app.models import Dish, Order, Restaurant
from app.mcp_server import api, mcp
from app.worker import advance
from scripts import import_dataset


def test_order_worker_advances_only_active_orders(create_user):
    user_id = create_user()
    with SessionLocal() as db:
        db.add_all([
            Order(user_id=user_id, total=100, address="Here", items=[], status="PLACED"),
            Order(user_id=user_id, total=100, address="Here", items=[], status="DELIVERED"),
        ])
        db.commit()
    advance()
    with SessionLocal() as db:
        statuses = sorted(db.scalars(select(Order.status)).all())
    assert statuses == ["ACCEPTED", "DELIVERED"]


def test_import_dataset_helpers_and_idempotent_main(tmp_path, monkeypatch, capsys):
    restaurants_path = tmp_path / "restaurants.csv"
    dishes_path = tmp_path / "dishes.csv"
    with restaurants_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=["id", "name", "city", "cuisine", "rating", "is_open"])
        writer.writeheader()
        writer.writerow({"id": "RCSV", "name": "CSV Kitchen", "city": "Pune", "cuisine": "Indian", "rating": "4.5", "is_open": "yes"})
    with dishes_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=["id", "restaurant_id", "name", "price", "diet", "allergens", "available"])
        writer.writeheader()
        writer.writerow({"id": "DCSV", "restaurant_id": "RCSV", "name": "CSV Meal", "price": "99", "diet": "vegetarian", "allergens": "peanuts, soy", "available": "true"})
    assert import_dataset.boolean("closed") is False
    assert import_dataset.boolean(None) is True
    assert import_dataset.number({"price": "12.5"}, "price") == 12.5
    monkeypatch.setattr(sys, "argv", ["import_dataset", "--restaurants", str(restaurants_path), "--dishes", str(dishes_path)])
    import_dataset.main()
    assert '"restaurants": 1' in capsys.readouterr().out
    import_dataset.main()
    assert '"dishes": 1' in capsys.readouterr().out
    with SessionLocal() as db:
        assert db.get(Restaurant, "RCSV").city == "Pune"
        imported = db.get(Dish, "DCSV")
        assert imported.diet == "veg" and imported.allergens == ["peanuts", "soy"]


def test_mcp_catalog_exposes_expected_tools():
    tools = mcp._tool_manager.list_tools()
    names = {tool.name for tool in tools}
    assert names == {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order", "track_order", "cancel_order"}


@pytest.mark.asyncio
async def test_mcp_api_refuses_calls_without_forwarded_user_token():
    with pytest.raises(ValueError, match="Bearer token required"):
        await api(None, "GET", "/api/cart")

