"""Development order-status simulator. Run separately with `python -m app.worker`."""
import os
import time
from sqlalchemy import select
from app.database import Base, SessionLocal, engine
from app.models import Order

INTERVAL = max(5, int(os.getenv("TWIGGY_SIMULATOR_INTERVAL_SECONDS", "30")))
TRANSITIONS = {"PLACED":"ACCEPTED", "ACCEPTED":"PREPARING", "PREPARING":"OUT_FOR_DELIVERY", "OUT_FOR_DELIVERY":"DELIVERED"}

def advance():
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        for order in db.scalars(select(Order).where(Order.status.in_(TRANSITIONS.keys()))):
            order.status = TRANSITIONS[order.status]
        db.commit()

if __name__ == "__main__":
    while True:
        advance()
        time.sleep(INTERVAL)
