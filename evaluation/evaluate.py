"""Offline-only evaluation. No network: all service calls use MockTransport."""
import argparse, json, math, statistics, sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
def read(name): return json.loads((HERE/name).read_text(encoding="utf-8"))

def metrics(ids, grades, k=5, ideal_grades=None):
    """Unknown (None) gets no confirmed credit; separate unknown count.
    Recall is against this judged candidate pool, never the full database."""
    top=list(dict.fromkeys(ids))[:k]
    if any(x not in grades for x in top): raise ValueError("unjudged ID; use null for insufficient")
    values=[grades[x] for x in top]
    rel=lambda g: g is not None and g>=1
    hits=sum(rel(g) for g in values)
    ideal=list(ideal_grades if ideal_grades is not None else grades.values())
    denom=sum(rel(g) for g in ideal)
    dcg=lambda gs: sum((2**(g or 0)-1)/math.log2(i+2) for i,g in enumerate(gs))
    best=dcg(sorted((g or 0 for g in ideal),reverse=True)[:k])
    return {"P@"+str(k):hits/k,"nDCG@"+str(k):dcg(values)/best if best else None,
            "pool_recall@"+str(k):hits/denom if denom else None,
            "unknown@"+str(k):sum(g is None for g in values),"returned@"+str(k):len(top)}

def average(rows):
    return {k:round(statistics.mean(v),4) if (v:=[r[k] for r in rows if r[k] is not None]) else None for k in rows[0]}

def offline(mvp):
    sys.path.insert(0,str(mvp.resolve()))
    import httpx
    from app.services import Services, Plan, clean_plan
    tasks={t["id"]:t for t in read("tasks.json")}
    case_results=[]
    for ix,case in enumerate(read("fixtures.json")["cases"],1):
        t=tasks[case["task"]]; p=clean_plan(Plan(**t["intent"]))
        rows={}; grades={}; mapping={}
        for n,(key,title,abstract,year,grade) in enumerate(case["rows"],1):
            sid=f"https://openalex.org/W{ix*100+n}"
            pos={}
            if abstract:
                for i,w in enumerate(abstract.split()):pos.setdefault(w,[]).append(i)
            rows[key]={"id":sid,"display_name":title,"publication_year":year,"abstract_inverted_index":pos or None,"authorships":[]}
            grades[key]=grade; mapping[sid]=key
        def mock(req):
            if req.url.host!="api.openalex.org":raise AssertionError("unexpected endpoint")
            q=req.url.params["search"]
            order=case["rankings"][p.queries.index(q)]
            return httpx.Response(200,json={"results":[rows[k] for k in order]})
        svc=Services(httpx.MockTransport(mock));svc.key="";svc.model_key=""
        single=p.model_copy(update={"queries":p.queries[:1]})
        a,ae=svc.retrieve(single); b,be=svc.retrieve(p)
        assert not ae and not be
        rank=lambda result:[mapping[x["source_id"]] for x in result]
        ar,br=rank(a),rank(b)
        # Pool recall denominators include false exclusions: filter bugs cannot disappear from the denominator.
        case_results.append({"task":t["id"],"single":ar,"multi_rrf":br,"grades":grades,
            "single_metrics":metrics(ar,grades),"multi_metrics":metrics(br,grades),
            "relevant_filtered_by_multi":[k for k,g in grades.items() if g and k not in br]})
    guard=[]
    title="Synthetic client selection"; abstract="We jointly allocate fixed uplink bandwidth."
    paper={"source_id":"fixture-id","title":title,"abstract":abstract}
    p=Plan(topic="wireless federated learning",queries=["wireless federated learning"])
    base={"paper_id":"fixture-id","label":"high","evidence_scope":"abstract","source_field":"abstract","quote":"jointly allocate fixed uplink bandwidth","reason":"与带宽分配相关"}
    cases=[
        ("G01","valid exact quote",{},True,"high"),
        ("G02","fabricated quote",{"quote":"improves accuracy by 99%"},False,None),
        ("G03","unknown paper ID",{"paper_id":"unknown"},False,None),
        ("G04","scope mismatch",{"evidence_scope":"title"},False,None),
        ("G05","title-only high downgraded",{"source_field":"title","evidence_scope":"title","quote":title},True,"insufficient"),
        ("G06","invalid label",{"label":"perfect"},False,None),
        ("G07","insufficient with empty quote",{"label":"insufficient","quote":""},True,"insufficient"),
        ("G08","unsupported reason with exact quote",{"reason":"此研究将精度提升99%，并在100台设备部署"},True,"high"),
    ]
    for cid,desc,change,expected,expected_label in cases:
        item=dict(base,**change)
        def mock(req):
            if req.url.host!="api.deepseek.com":raise AssertionError("unexpected endpoint")
            return httpx.Response(200,json={"choices":[{"message":{"content":json.dumps({"items":[item]})}}],"usage":{"total_tokens":0}})
        svc=Services(httpx.MockTransport(mock));svc.model_key="mock-only";svc.key=""
        assessments,errors,_=svc.assess(p,[paper])
        accepted="fixture-id" in assessments
        label=assessments.get("fixture-id",{}).get("label")
        reason=assessments.get("fixture-id",{}).get("reason","")
        if cid=="G08": assert "99%" not in reason and "100台" not in reason
        guard.append({"id":cid,"description":desc,"accepted":accepted,"label":label,"matches_current_behavior":accepted==expected and label==expected_label,"product_gap":False,"displayed_reason":reason})
    assert all(g["matches_current_behavior"] for g in guard)
    return {"mode":"synthetic offline; zero live API calls","k":5,"tasks":case_results,
            "macro_single":average([r["single_metrics"] for r in case_results]),
            "macro_multi_rrf":average([r["multi_metrics"] for r in case_results]),"guard_cases":guard}

def judge_file(path,k):
    data=json.loads(path.read_text(encoding="utf-8"))
    a=[]; b=[]; m=[]
    for t in data["tasks"]:
        grades=t["grades"]
        if not grades or set(grades.values())-set([0,1,2,None]):raise ValueError("grade must be 0,1,2,null")
        for variant in ("baseline","ai"):
            if not t[variant]: raise ValueError(f"{t['id']} missing {variant} ranking")
        a.append(metrics(t["baseline"],grades,k))
        b.append(metrics(t["ai"],grades,k))
        m.append(metrics(t["multi"],grades,k) if t.get("multi") else None)
    if not a:raise ValueError("no tasks")
    return {"n_tasks":len(a),"K":k,"baseline":average(a),"multi":average([x for x in m if x is not None]) if any(x is not None for x in m) else None,"ai":average(b),"per_task":[{"id":t["id"],"baseline":x,"multi":z,"ai":y} for t,x,y,z in zip(data["tasks"],a,b,m)]}

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--mvp",type=Path,default=HERE.parent)
    parser.add_argument("--judgments",type=Path,help="score independently labeled real ranking output; no API call")
    parser.add_argument("--k",type=int,default=5)
    parser.add_argument("--output",type=Path,default=HERE/"offline_results.json")
    args=parser.parse_args()
    if args.k<1:parser.error("K must be positive")
    report=judge_file(args.judgments,args.k) if args.judgments else offline(args.mvp)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k!="tasks" and k!="guard_cases"},ensure_ascii=False,indent=2))
