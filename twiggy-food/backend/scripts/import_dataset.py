"""Import the provided Twiggy Genie restaurants and dishes CSV files; keeps source IDs."""
import argparse, csv, json
from pathlib import Path
from app.database import Base, SessionLocal, engine
from app.models import Restaurant, Dish

def rows(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))
def boolean(value, default=True):
    if value is None or value == "": return default
    return str(value).strip().casefold() in {"1", "true", "yes", "y", "open", "available"}
def number(row, *keys, default=None):
    value=next((row.get(k) for k in keys if row.get(k) not in (None,"")),None)
    return default if value is None else float(value)
def main():
    p=argparse.ArgumentParser();p.add_argument("--restaurants",required=True);p.add_argument("--dishes",required=True);args=p.parse_args()
    Base.metadata.create_all(engine);counts={"restaurants":0,"dishes":0}
    with SessionLocal() as db:
        for row in rows(args.restaurants):
            rid=str(row.get("id") or row.get("restaurant_id")); entity=db.get(Restaurant,rid)
            if not rid: raise ValueError("Restaurant row is missing source id")
            values={"name":row.get("name") or row.get("restaurant_name"),"city":row.get("city"),"cuisine":row.get("cuisine") or row.get("cuisines") or "Unknown","description":row.get("description") or "","rating":number(row,"rating"),"is_open":boolean(row.get("is_open"),True),"lat":number(row,"lat","latitude"),"lng":number(row,"lng","longitude")}
            if not values["name"] or not values["city"]: raise ValueError(f"Restaurant {rid} needs name and city")
            if entity is None: entity=Restaurant(id=rid,**values);db.add(entity)
            else:
                for key,value in values.items(): setattr(entity,key,value)
            counts["restaurants"]+=1
        db.flush()
        for row in rows(args.dishes):
            did=str(row.get("id") or row.get("dish_id"));rid=str(row.get("restaurant_id"));entity=db.get(Dish,did)
            if not did or not db.get(Restaurant,rid): raise ValueError(f"Dish {did!r} has missing restaurant {rid!r}")
            raw_diet=(row.get("veg_type") or row.get("diet") or "unknown").strip().casefold()
            diet={"egg":"eggetarian","vegetarian":"veg","non-vegetarian":"nonveg"}.get(raw_diet,raw_diet)
            raw_allergens=row.get("allergens")
            if raw_allergens is None or not raw_allergens.strip(): allergens=[]
            elif raw_allergens.strip().casefold() in {"unknown","n/a","null"}: allergens=None
            else:
                try:
                    parsed=json.loads(raw_allergens);allergens=[str(x).casefold() for x in parsed] if isinstance(parsed,list) else [str(parsed).casefold()]
                except (json.JSONDecodeError,TypeError): allergens=[x.strip().casefold() for x in raw_allergens.replace(",",";").split(";") if x.strip()]
            values={"restaurant_id":rid,"name":row.get("name") or row.get("dish_name"),"price":number(row,"price","price_inr",default=0),"diet":diet,"allergens":allergens,"spice_level":row.get("spice_level"),"prep_minutes":int(number(row,"prep_minutes","prep_time",default=15)),"jain_friendly":None if row.get("jain_friendly") in (None,"") else boolean(row.get("jain_friendly"),False),"description":row.get("description") or "","available":boolean(row.get("available"),True)}
            if not values["name"]: raise ValueError(f"Dish {did} has no name")
            if entity is None: db.add(Dish(id=did,**values))
            else:
                for key,value in values.items(): setattr(entity,key,value)
            counts["dishes"]+=1
        db.commit()
    print(json.dumps(counts,indent=2))
if __name__=="__main__":main()
