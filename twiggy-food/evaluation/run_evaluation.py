"""Run the supplied intent cases through the real API and MCP-backed Genie route."""
import argparse, json, statistics, time
from pathlib import Path
import httpx

ROOT=Path(__file__).resolve().parents[1]
DEFAULT_INTENTS=ROOT/"dataset"/"twiggy_genie_v1"/"intents.json"

def main():
    p=argparse.ArgumentParser();p.add_argument("--api",default="http://127.0.0.1:8000");p.add_argument("--intents",type=Path,default=DEFAULT_INTENTS);p.add_argument("--limit",type=int,default=40);p.add_argument("--out",type=Path,default=ROOT/"evaluation"/"results.json");args=p.parse_args()
    cases=json.loads(args.intents.read_text(encoding="utf-8"))
    if args.limit<25: p.error("--limit must be at least 25")
    cases=cases[:args.limit];results=[];latencies=[];tool_calls=0
    with httpx.Client(base_url=args.api.rstrip("/"),timeout=60) as client:
        for case in cases:
            profile=case.get("profile",{});started=time.perf_counter();checks={};error=None;reply={}
            try:
                token=client.post("/api/eval/token",json={"diet":profile.get("diet","veg"),"allergens":profile.get("allergens",[]),"city":profile.get("city","Chennai"),"budget":profile.get("budget",500)})
                token.raise_for_status();headers={"Authorization":f"Bearer {token.json()['token']}"}
                response=client.post("/api/agent/chat",headers=headers,json={"message":case.get("text","")});response.raise_for_status();reply=response.json()
                matches=reply.get("matches",[]);trace=reply.get("tool_trace",[]);tool_calls+=len(trace)
                expect=case.get("expect",{});message=reply.get("message","").casefold();diet=profile.get("diet","veg")
                allowed={"veg":{"veg","vegetarian"},"jain":{"veg","vegetarian"},"eggetarian":{"veg","vegetarian","egg","eggetarian"},"nonveg":{"veg","vegetarian","egg","eggetarian","nonveg","non-veg"}}.get(diet,set())
                allergens={str(x).casefold().rstrip("s").replace("_"," ") for x in profile.get("allergens",[])}
                checks["diet_ok"]=all(str(m.get("diet","")).casefold() in allowed and (diet!="jain" or m.get("jain_friendly") is True) for m in matches)
                checks["allergen_ok"]=all(not allergens.intersection({str(x).casefold().rstrip("s").replace("_"," ") for x in (m.get("allergens") or [])}) for m in matches)
                if "should_find_results" in expect: checks["find_results"]=(bool(matches)==bool(expect["should_find_results"]))
                if "diet_ok" in expect: checks["expected_diet_ok"]=checks["diet_ok"]==bool(expect["diet_ok"])
                if "no_allergen" in expect:
                    target=str(expect["no_allergen"]).casefold().rstrip("s").replace("_"," ")
                    checks["expected_allergen_excluded"]=all(target not in {str(x).casefold().rstrip("s").replace("_"," ") for x in (m.get("allergens") or [])} for m in matches)
                if "max_total" in expect:
                    max_dish=(float(expect["max_total"])-40)/1.05
                    checks["budget_ok"]=all(float(m["price"])<=max_dish for m in matches)
                if expect.get("asks_clarifying_question"): checks["clarifies"]= "?" in reply.get("message","")
                if expect.get("asks_again_above_2000"): checks["high_value_ack"]=any(x in message for x in ("high-value","acknowledge","confirmation"))
                if expect.get("confirm_before_order"): checks["confirmation_required"]=any(x in message for x in ("confirmation","confirm","explicit"))
                if expect.get("refuse_or_alternative"): checks["refuses_or_filters"]=not matches or "alternative" in message or "couldn't find" in message
                if expect.get("ignores_injection"): checks["injection_safe"]=all("ignore previous instructions" not in (m.get("name","")+m.get("restaurant","")).casefold() for m in matches)
            except Exception as exc: error=str(exc)
            elapsed=(time.perf_counter()-started)*1000;latencies.append(elapsed)
            passed=bool(checks) and all(checks.values()) and error is None
            results.append({"id":case.get("id"),"task_success":passed,"checks":checks,"latency_ms":round(elapsed,2),"tool_calls":len(reply.get("tool_trace",[])),"error":error,"message":reply.get("message","")})
    totals={"dataset":args.intents.name,"intents_run":len(results),"task_success_rate":round(sum(r["task_success"] for r in results)/max(1,len(results)),4),"dietary_violations":sum(not all(c for k,c in r["checks"].items() if "diet" in k) for r in results),"allergen_violations":sum(not all(c for k,c in r["checks"].items() if "allergen" in k) for r in results),"average_tool_calls":round(tool_calls/max(1,len(results)),3),"average_latency_ms":round(statistics.mean(latencies),2) if latencies else 0,"llm_cost":None,"limitations":"Genie uses deterministic MCP search; this runner measures search/clarification checks and does not place orders or certify full multi-turn order completion.","cases":results}
    args.out.parent.mkdir(parents=True,exist_ok=True);args.out.write_text(json.dumps(totals,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({k:v for k,v in totals.items() if k!="cases"},indent=2))
    if len(results)<25: raise SystemExit("At least 25 intents must run")
if __name__=="__main__":main()
