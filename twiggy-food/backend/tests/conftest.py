"""Isolated, offline fixtures shared by the backend test suite."""
import os
from pathlib import Path
import tempfile
from uuid import uuid4

# Set these before test modules import app.main. Tests never touch the local
# Docker PostgreSQL database and never make paid provider requests.
TEST_DB_PATH = Path(tempfile.gettempdir()) / f"twiggy-pytest-{uuid4().hex}.sqlite3"
os.environ["TWIGGY_DATABASE_URL"] = "sqlite:///" + TEST_DB_PATH.as_posix()
os.environ["AI_PROVIDER"] = "deterministic"
os.environ["TWIGGY_API_BASE_URL"] = "http://testserver"

import pytest
from app.database import Base, SessionLocal, engine
from app.models import Dish, Restaurant, User
from app.security import make_token


def _clear_database():
    with engine.begin() as connection:
        for table in reversed(Base.metadata.sorted_tables):
            connection.execute(table.delete())


@pytest.fixture(autouse=True)
def isolated_catalog():
    """Start each test with a tiny known catalog and no users/orders."""
    Base.metadata.create_all(engine)
    _clear_database()
    with SessionLocal() as db:
        db.add_all([
            Restaurant(id="R001", name="Twiggy Chennai", city="Chennai", cuisine="Indian", description="South Indian food", rating=4.6, is_open=True, lat=13.08, lng=80.27),
            Restaurant(id="R002", name="Twiggy Bengaluru", city="Bengaluru", cuisine="Chinese", description="Noodles and rice", rating=4.2, is_open=True, lat=12.97, lng=77.59),
            Restaurant(id="R003", name="Closed Kitchen", city="Chennai", cuisine="Indian", description="Closed", rating=4.9, is_open=False),
        ])
        db.add_all([
            Dish(id="D0001", restaurant_id="R001", name="Paneer Dosa", price=120, diet="veg", allergens=[], spice_level="4", prep_minutes=15, jain_friendly=True, description="Spicy paneer dosa", available=True),
            Dish(id="D0002", restaurant_id="R001", name="Chicken Rice", price=180, diet="nonveg", allergens=["peanuts"], spice_level="2", prep_minutes=20, jain_friendly=False, description="Rice with chicken", available=True),
            Dish(id="D0003", restaurant_id="R001", name="Unverified Curry", price=90, diet="veg", allergens=None, spice_level="1", prep_minutes=10, jain_friendly=None, description="Unknown allergens", available=True),
            Dish(id="D0004", restaurant_id="R002", name="Veg Noodles", price=150, diet="veg", allergens=["soy"], spice_level="3", prep_minutes=18, jain_friendly=False, description="Vegetable noodles", available=True),
            Dish(id="D0005", restaurant_id="R002", name="Unavailable Dosa", price=80, diet="veg", allergens=[], spice_level="1", prep_minutes=10, jain_friendly=True, description="Unavailable", available=False),
            Dish(id="D0006", restaurant_id="R001", name="Large Thali", price=2100, diet="veg", allergens=[], spice_level="2", prep_minutes=25, jain_friendly=True, description="Large meal", available=True),
        ])
        db.commit()
    yield
    _clear_database()


@pytest.fixture
def create_user():
    def create(name="Test User", email=None, city="Chennai", diet="veg", allergens=None, budget=1000, address="Test address"):
        email = email or f"{uuid4().hex}@example.test"
        with SessionLocal() as db:
            user = User(name=name, email=email, password_hash="test-only", city=city, diet=diet, allergens=allergens or [], budget=budget, address=address)
            db.add(user)
            db.commit()
            db.refresh(user)
            return user.id
    return create


@pytest.fixture
def auth_headers(create_user):
    user_id = create_user()
    return {"Authorization": f"Bearer {make_token(user_id)}"}
