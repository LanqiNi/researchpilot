"""Final-stage opt-in collector. Dry-run by default; no API calls unless --execute.
Uses the actual MVP retrieval/assessment adapters; saves local candidate snapshots for blind labeling.
"""
import argparse,json,os,sys,time
from pathlib import Path
HERE=Path(__file__).resolve().parent

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--mvp",type=Path,default=HERE.parent)
    ap.add_argument("--tasks",nargs="+",default=["T01"],help="task IDs; default one bounded pilot")
    ap.add_argument("--execute",action="store_true",help="actually send requests; may incur charges")
    ap.add_argument("--ai",action="store_true",help="enable DeepSeek candidate assessments")
    ap.add_argument("--intent",action="store_true",help="also test intent parsing separately")
    ap.add_argument("--ledger",type=Path,help="same local SQLite file used by MVP; defaults to data/researchpilot.sqlite")
    ap.add_argument("--output",type=Path,default=HERE/"live_snapshot.json")
    args=ap.parse_args()
    tasklist=json.loads((HERE/"tasks.json").read_text(encoding="utf-8"))
    selected=[t for t in tasklist if t["id"] in args.tasks]
    if len(set(args.tasks))!=len(selected): ap.error("unknown task ID")
    if args.intent and not args.ai:ap.error("--intent requires --ai")
    # single and multi use independently executed retrieval, same manual query first for baseline;
    # total request counts bounded by the MVP adapters.
    print("Tasks:",[t["id"] for t in selected])
    print("Maximum OpenAlex requests:",sum(1+len(t["intent"]["queries"]) for t in selected))
    print("Maximum LLM requests:",len(selected)*(2*args.ai+args.intent))
    if not args.execute:
        print("DRY RUN: no network requests.");return
    if args.output.exists(): ap.error("output exists; choose a new filename")
    env=args.mvp/".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            if line.strip() and not line.lstrip().startswith("#") and "=" in line:
                key,value=line.split("=",1)
                if key.strip() in {"OPENALEX_API_KEY","DEEPSEEK_API_KEY","DEEPSEEK_MODEL","LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL", "LLM_JSON_MODE", "RP_DAILY_MODEL_CALLS","RP_DAILY_SEARCH_CALLS"}:
                    os.environ.setdefault(key.strip(),value.strip().strip('"').strip("'"))
    sys.path.insert(0,str(args.mvp.resolve()))
    from app.services import Services, Plan, clean_plan, APIProblem
    svc=Services()
    if args.ai and not svc.model_key:ap.error("AI requested but no local model key; no requests sent")
    from app.telemetry import Meter
    ledger=args.ledger or args.mvp/"data"/"researchpilot.sqlite"
    ledger.parent.mkdir(parents=True,exist_ok=True)
    svc.meter=Meter(ledger)
    snapshots=[]
    order={"high":0,"mid":1,"unreviewed":2,"insufficient":3,"low":4}
    for t in selected:
        row={"id":t["id"],"question":t["question"],"manual_plan":t["intent"],"errors":[]}
        plan=clean_plan(Plan(**t["intent"]))
        try:
            start=time.perf_counter()
            a,ae=svc.retrieve(plan.model_copy(update={"queries":plan.queries[:1]}))
            row["baseline_seconds"]=time.perf_counter()-start
            start=time.perf_counter()
            b,be=svc.retrieve(plan)
            row["multi_seconds"]=time.perf_counter()-start
            row["errors"]+=ae+be
            # Canonical identity DOI when available, otherwise source ID.
            ident=lambda x:x["doi"] or x["source_id"]
            row["baseline"]=[ident(x) for x in a]
            row["multi"]=[ident(x) for x in b]
            row["papers"]={ident(x):x for x in a+b}
            if args.ai:
                start=time.perf_counter()
                assessments,errors,usage=svc.assess(plan,b)
                row["assessment_seconds"]=time.perf_counter()-start
                row["errors"]+=errors
                row["usage"]=usage
                row["assessments"]={ident(x):assessments[x["source_id"]] for x in b if x["source_id"] in assessments}
                row["ai"]=[ident(x) for x in sorted(b,key=lambda x:order.get(assessments.get(x["source_id"],{}).get("label","unreviewed"),2))]
            if args.intent:
                try:
                    start=time.perf_counter();draft,usage=svc.intent(t["question"])
                    row["intent_eval"]={"draft":draft,"usage":usage,"seconds":time.perf_counter()-start}
                except APIProblem as e:
                    row["errors"].append("intent: "+str(e))
                    if e.usage:row["intent_error_usage"]=e.usage
        except APIProblem as e:row["errors"].append(str(e))
        snapshots.append(row)
    args.output.write_text(json.dumps({"mode":"live","model":svc.model if args.ai else None,"model_provider":"custom" if svc.custom_model_endpoint else "deepseek_official","tasks":snapshots},ensure_ascii=False,indent=2),encoding="utf-8")
    print("Saved",args.output)
if __name__=="__main__":main()
