"""Local-only ResearchPilot MVP. Do not expose to public networks."""
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from .services import Plan, clean_plan, Services, APIProblem, explicit_constraints

from .telemetry import Meter, event, event_summary

STATIC=Path(__file__).parent/"static"
def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
def ident(): return uuid.uuid4().hex
def dumps(x): return json.dumps(x,ensure_ascii=False)
def loads(x): return json.loads(x) if x else None

SCHEMA="""
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,name TEXT NOT NULL,description TEXT NOT NULL,stage TEXT NOT NULL,plan TEXT,created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS papers(id TEXT PRIMARY KEY,doi TEXT UNIQUE,record TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sources(source_id TEXT PRIMARY KEY,paper_id TEXT NOT NULL REFERENCES papers(id),record TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,plan TEXT NOT NULL,status TEXT NOT NULL,stage TEXT NOT NULL,kind TEXT NOT NULL,started TEXT NOT NULL,finished TEXT,error TEXT,usage TEXT,elapsed REAL);
CREATE TABLE IF NOT EXISTS results(run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,paper_id TEXT NOT NULL REFERENCES papers(id),rank INTEGER NOT NULL,record TEXT NOT NULL,assessment TEXT,new INTEGER NOT NULL,PRIMARY KEY(run_id,paper_id));
CREATE TABLE IF NOT EXISTS project_papers(project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,paper_id TEXT NOT NULL REFERENCES papers(id),first_seen TEXT NOT NULL,last_seen TEXT NOT NULL,saved INTEGER NOT NULL DEFAULT 0,feedback TEXT,PRIMARY KEY(project_id,paper_id));
"""

class ProjectInput(BaseModel):
    name:str=Field(min_length=1,max_length=100)
    stage:str=Field(default="本科科研",max_length=30)
    description:str=Field(default="",max_length=1000)
class IntentInput(BaseModel):
    question:str=Field(min_length=1,max_length=2000)
    use_ai:bool=False
class RunInput(BaseModel):
    plan:Plan|None=None
    refresh:bool=False
class SavedInput(BaseModel):
    saved:bool
    run_id:str|None=None
class FeedbackInput(BaseModel): feedback:str|None=None

def create_app(db_path=None,services=None,testing=False):
    path=Path(db_path or os.getenv("RP_DB_PATH","data/researchpilot.sqlite"))
    path.parent.mkdir(parents=True,exist_ok=True)
    service=services or Services()
    executor=ThreadPoolExecutor(max_workers=1)
    launch_lock=threading.Lock()
    meter=Meter(path)
    service.meter=meter
    @contextmanager
    def db():
        con=sqlite3.connect(path,timeout=10)
        con.row_factory=sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        try:
            with con: yield con
        finally: con.close()
    with db() as c:
        c.executescript(SCHEMA)
        c.execute("UPDATE runs SET status='interrupted',stage='interrupted',finished=? WHERE status IN ('queued','running','cancel_requested')",(now(),))
        if c.execute("SELECT COUNT(*) FROM projects").fetchone()[0]==0:
            c.execute("INSERT INTO projects VALUES (?,?,?,?,?,?)",(ident(),"无线边缘联邦学习","关注固定总带宽下的客户端选择、通信时延和长期公平性","本科科研",None,now()))
    app=FastAPI(title="ResearchPilot",version="0.3.0",docs_url=None,redoc_url=None)
    app.state.executor=executor
    @app.middleware("http")
    async def local_guard(request:Request,call_next):
        # Loopback only and reject cross-origin writes / DNS rebinding.
        host=request.headers.get("host","").split(":")[0]
        allowed={"127.0.0.1","localhost"} | ({"testserver"} if testing else set())
        origin=request.headers.get("origin")
        if host not in allowed or (origin and origin!=f"http://{request.headers.get('host')}"):
            return JSONResponse({"detail":"仅允许本地同源访问"},status_code=403)
        response=await call_next(request)
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        return response
    def project(c,pid):
        row=c.execute("SELECT * FROM projects WHERE id=?",(pid,)).fetchone()
        if not row: raise HTTPException(404,"课题不存在")
        d=dict(row);d["plan"]=loads(d["plan"]);return d
    def run_row(c,rid):
        row=c.execute("SELECT * FROM runs WHERE id=?",(rid,)).fetchone()
        if not row: raise HTTPException(404,"批次不存在")
        d=dict(row);d["plan"]=loads(d["plan"]);d["usage"]=loads(d["usage"]);return d
    def rows(c,rid,pid):
        return [dict(loads(x["record"]),paper_id=x["paper_id"],new=bool(x["new"]),saved=bool(x["saved"]),feedback=x["feedback"],assessment=loads(x["assessment"])) for x in c.execute("""SELECT r.*, pp.saved,pp.feedback FROM results r JOIN project_papers pp ON pp.paper_id=r.paper_id AND pp.project_id=? WHERE r.run_id=? ORDER BY r.rank""",(pid,rid))]
    def snapshots(c,pid):
        p=project(c,pid)
        runlist=[run_row(c,x[0]) for x in c.execute("SELECT id FROM runs WHERE project_id=? ORDER BY rowid DESC",(pid,))]
        chosen=next((r for r in runlist if r["status"] in ("completed","partial") or (r["status"] in ("running","cancel_requested") and r["stage"]=="analysis")),None)
        saved=[]
        for x in c.execute("SELECT pp.*,p.record FROM project_papers pp JOIN papers p ON p.id=pp.paper_id WHERE pp.project_id=? AND pp.saved=1 ORDER BY pp.last_seen DESC",(pid,)):
            rec=loads(x["record"])
            last=c.execute("""SELECT r.record,r.assessment,r.new FROM results r JOIN runs s ON s.id=r.run_id WHERE s.project_id=? AND r.paper_id=? ORDER BY s.rowid DESC LIMIT 1""",(pid,x["paper_id"])).fetchone()
            if last: rec=loads(last["record"])
            saved.append(dict(rec,paper_id=x["paper_id"],saved=True,feedback=x["feedback"],new=False,assessment=loads(last["assessment"]) if last else None))
        return {"project":p,"runs":runlist,"results":rows(c,chosen["id"],pid) if chosen else [],"saved":saved,"display_run_id":chosen["id"] if chosen else None}
    def cancelled(rid):
        with db() as c: return run_row(c,rid)["status"]=="cancel_requested"
    def execute(rid,pid,p):
        t=time.monotonic()
        try:
            if cancelled(rid):
                with db() as c:c.execute("UPDATE runs SET status='cancelled',stage='cancelled',finished=? WHERE id=?",(now(),rid))
                return
            with db() as c: c.execute("UPDATE runs SET status='running',stage='retrieval' WHERE id=? AND status='queued'",(rid,))
            candidates,errors=service.retrieve(p)
            if cancelled(rid):
                with db() as c:c.execute("UPDATE runs SET status='cancelled',stage='cancelled',finished=? WHERE id=?",(now(),rid))
                return
            # Publish candidates first; a successful retrieval is durable even if AI fails.
            with db() as c:
                c.execute("BEGIN IMMEDIATE")
                if run_row(c,rid)["status"]=="cancel_requested":
                    c.execute("UPDATE runs SET status='cancelled',stage='cancelled',finished=? WHERE id=?",(now(),rid));return
                for rank,x in enumerate(candidates,1):
                    found=c.execute("SELECT paper_id FROM sources WHERE source_id=?",(x["source_id"],)).fetchone()
                    if not found and x["doi"]: found=c.execute("SELECT id FROM papers WHERE doi=?",(x["doi"],)).fetchone()
                    paper_id=found[0] if found else ident()
                    if not found:c.execute("INSERT INTO papers VALUES (?,?,?)",(paper_id,x["doi"],dumps(x)))
                    else:c.execute("UPDATE papers SET record=? WHERE id=?",(dumps(x),paper_id))
                    c.execute("INSERT INTO sources VALUES (?,?,?) ON CONFLICT(source_id) DO UPDATE SET record=excluded.record",(x["source_id"],paper_id,dumps(x)))
                    if c.execute("SELECT 1 FROM results WHERE run_id=? AND paper_id=?",(rid,paper_id)).fetchone():continue
                    new=not c.execute("SELECT 1 FROM project_papers WHERE project_id=? AND paper_id=?",(pid,paper_id)).fetchone()
                    at=now()
                    c.execute("""INSERT INTO project_papers(project_id,paper_id,first_seen,last_seen) VALUES (?,?,?,?) ON CONFLICT(project_id,paper_id) DO UPDATE SET last_seen=excluded.last_seen""",(pid,paper_id,at,at))
                    c.execute("INSERT INTO results VALUES (?,?,?,?,?,?)",(rid,paper_id,rank,dumps(x),None,int(new)))
                c.execute("UPDATE runs SET stage='analysis',error=? WHERE id=?",("；".join(errors) or None,rid))
                event(c,"candidates_ready",pid,rid,value=len(candidates),once=True)
            usage=[]
            if p.use_ai and candidates and not cancelled(rid):
                if not service.model_key:errors.append("未配置模型，仅展示基础检索")
                else:
                    assessments,ai_errors,usage=service.assess(p,candidates);errors+=ai_errors
                    if len(assessments)<min(8,len(candidates)):errors.append("部分候选未通过 AI 证据校验")
                    with db() as c:
                        for row in c.execute("SELECT paper_id, record FROM results WHERE run_id=?",(rid,)).fetchall():
                            a=assessments.get(loads(row["record"])["source_id"])
                            if a:c.execute("UPDATE results SET assessment=? WHERE run_id=? AND paper_id=?",(dumps(a),rid,row["paper_id"]))
            with db() as c:
                status="partial" if errors or cancelled(rid) else "completed"
                if cancelled(rid): errors.append("已停止后续分析；保留基础结果")
                c.execute("UPDATE runs SET status=?,stage='done',finished=?,error=?,usage=?,elapsed=? WHERE id=?",(status,now(),"；".join(errors) or None,dumps(usage),time.monotonic()-t,rid))
                event(c,"run_"+status,pid,rid,once=True)
        except Exception as e:
            error=str(e) if isinstance(e,APIProblem) else "检索或数据库处理失败"
            with db() as c:
                c.execute("UPDATE runs SET status='failed',stage='failed',finished=?,error=?,elapsed=? WHERE id=?",(now(),error,time.monotonic()-t,rid))
                event(c,"run_failed",pid,rid,once=True)
    @app.get("/")
    def index():return FileResponse(STATIC/"index.html")
    @app.get("/app.js")
    def js():return FileResponse(STATIC/"app.js",media_type="application/javascript")
    @app.get("/api/config")
    def config():return {"openalex_key":bool(service.key),"ai_available":bool(service.model_key),"model":service.model,"ai_max_per_run":8,"demo":bool(getattr(service,"demo",False))}
    @app.get("/api/metrics")
    def metrics():
        with db() as c:return {"usage":meter.summary(),"product":event_summary(c)}
    @app.get("/api/projects")
    def projects():
        with db() as c:return [project(c,r[0]) for r in c.execute("SELECT id FROM projects ORDER BY created,id")]
    @app.post("/api/projects")
    def create(q:ProjectInput):
        if not q.name.strip():raise HTTPException(422,"名称不能为空")
        with db() as c:
            pid=ident();c.execute("INSERT INTO projects VALUES (?,?,?,?,?,?)",(pid,q.name.strip(),q.description,q.stage,None,now()));return project(c,pid)
    @app.patch("/api/projects/{pid}")
    def update(pid:str,q:ProjectInput):
        if not q.name.strip():raise HTTPException(422,"名称不能为空")
        with db() as c:
            project(c,pid);c.execute("UPDATE projects SET name=?,description=?,stage=? WHERE id=?",(q.name.strip(),q.description,q.stage,pid));return project(c,pid)
    @app.delete("/api/projects/{pid}")
    def delete(pid:str):
        with db() as c:
            project(c,pid)
            if c.execute("SELECT 1 FROM runs WHERE project_id=? AND status IN ('queued','running','cancel_requested')",(pid,)).fetchone():raise HTTPException(409,"请先等待任务结束或取消")
            c.execute("DELETE FROM product_events WHERE project_id=?",(pid,))
            c.execute("DELETE FROM projects WHERE id=?",(pid,))
            c.execute("DELETE FROM sources WHERE paper_id NOT IN (SELECT paper_id FROM project_papers)")
            c.execute("DELETE FROM papers WHERE id NOT IN (SELECT paper_id FROM project_papers)")
        return {"ok":True}
    @app.get("/api/projects/{pid}")
    def get_project(pid:str):
        with db() as c:return snapshots(c,pid)
    @app.post("/api/projects/{pid}/intent")
    def intent(pid:str,q:IntentInput):
        with db() as c:project(c,pid)
        if q.use_ai and service.model_key:
            try:
                plan,usage=service.intent(q.question)
                with db() as c:event(c,"intent_ai",pid)
                return {"plan":plan,"mode":"ai","usage":usage}
            except APIProblem as e: warning=str(e)
        else: warning="手动模式：请填写适合检索的英文主题和检索式"
        year,exclude=explicit_constraints(q.question)
        with db() as c:event(c,"intent_manual",pid)
        return {"plan":Plan(topic=q.question.strip()[:300] or "科研主题",queries=[],year_from=year,exclude=exclude,use_ai=False).model_dump(),"mode":"manual","warning":warning}
    @app.post("/api/projects/{pid}/runs")
    def start(pid:str,q:RunInput):
        with launch_lock,db() as c:
            proj=project(c,pid)
            if c.execute("SELECT 1 FROM runs WHERE status IN ('queued','running','cancel_requested')").fetchone():raise HTTPException(409,"已有任务运行，请等待或取消")
            try:p=clean_plan(Plan.model_validate(proj["plan"]) if q.refresh and proj["plan"] else q.plan)
            except (ValueError,AttributeError,TypeError):raise HTTPException(422,"请先确认有效检索策略") from None
            if q.refresh and not proj["plan"]:raise HTTPException(422,"尚无已确认策略")
            rid=ident()
            c.execute("UPDATE projects SET plan=? WHERE id=?",(dumps(p.model_dump()),pid))
            c.execute("INSERT INTO runs(id,project_id,plan,status,stage,kind,started) VALUES(?,?,?,?,?,?,?)",(rid,pid,dumps(p.model_dump()),"queued","queued","更新" if q.refresh else "检索",now()))
            event(c,"run_started",pid,rid,once=True)
        executor.submit(execute,rid,pid,p)
        return {"run_id":rid}
    @app.get("/api/runs/{rid}")
    def get_run(rid:str):
        with db() as c:return run_row(c,rid)
    @app.post("/api/runs/{rid}/cancel")
    def cancel(rid:str):
        with db() as c:
            r=run_row(c,rid)
            if r["status"] in ("queued","running"):c.execute("UPDATE runs SET status='cancel_requested' WHERE id=?",(rid,))
        return {"ok":True}
    @app.put("/api/projects/{pid}/papers/{paper_id}/saved")
    def save(pid:str,paper_id:str,q:SavedInput):
        with db() as c:
            old=c.execute("SELECT saved FROM project_papers WHERE project_id=? AND paper_id=?",(pid,paper_id)).fetchone()
            if not old:raise HTTPException(404,"文献不属于此课题")
            c.execute("UPDATE project_papers SET saved=? WHERE project_id=? AND paper_id=?",(int(q.saved),pid,paper_id))
            if q.saved and not old[0]:
                matched=c.execute("SELECT 1 FROM results r JOIN runs s ON s.id=r.run_id WHERE r.run_id=? AND s.project_id=? AND r.paper_id=?",(q.run_id,pid,paper_id)).fetchone()
                event(c,"paper_saved",pid,q.run_id if matched else None,paper_id,once=bool(matched))
        return {"ok":True}
    @app.put("/api/projects/{pid}/papers/{paper_id}/feedback")
    def feedback(pid:str,paper_id:str,q:FeedbackInput):
        if q.feedback not in ("yes","no",None):raise HTTPException(422,"无效反馈")
        with db() as c:
            n=c.execute("UPDATE project_papers SET feedback=? WHERE project_id=? AND paper_id=?",(q.feedback,pid,paper_id)).rowcount
            if not n:raise HTTPException(404,"文献不属于此课题")
            event(c,"feedback_set",pid,paper=paper_id,value={"yes":1,"no":0,None:None}[q.feedback])
        return {"ok":True}
    return app

app=create_app()
