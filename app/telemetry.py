"""Local-only, minimal metadata. Reservations count attempts, not provider bills."""
import os, sqlite3, time
from datetime import datetime, timezone, timedelta
from uuid import uuid4
from .services import APIProblem

TZ=timezone(timedelta(hours=8))
def day():return datetime.now(TZ).date().isoformat()
def now():return datetime.now(timezone.utc).isoformat(timespec="seconds")
def limit_value(key,default):
    try:return max(0,min(10000,int(os.getenv(key,str(default)))))
    except ValueError:return default
def count(v):return v if type(v) is int and v>=0 else None
def usage_fields(data):
    u=data.get("usage",{}) if isinstance(data,dict) else {}
    if not isinstance(u,dict):u={}
    return tuple(count(u.get(k)) for k in ("prompt_tokens","completion_tokens","prompt_cache_hit_tokens","prompt_cache_miss_tokens"))

class Meter:
    def __init__(self,path):
        self.path=path
        self.limits={"deepseek":limit_value("RP_DAILY_MODEL_CALLS",30),"openalex":limit_value("RP_DAILY_SEARCH_CALLS",90)}
        with self.connect() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS api_attempts(id TEXT PRIMARY KEY,day TEXT NOT NULL,at TEXT NOT NULL,provider TEXT NOT NULL,model TEXT,state TEXT NOT NULL,elapsed REAL,input_tokens INTEGER,output_tokens INTEGER,cache_hit INTEGER,cache_miss INTEGER);
            CREATE INDEX IF NOT EXISTS api_day ON api_attempts(day,provider);
            CREATE TABLE IF NOT EXISTS product_events(id TEXT PRIMARY KEY,at TEXT NOT NULL,event TEXT NOT NULL,project_id TEXT,run_id TEXT,paper_id TEXT,value INTEGER);
            CREATE INDEX IF NOT EXISTS event_run ON product_events(run_id,event);
            """)
    def connect(self):
        return sqlite3.connect(self.path,timeout=10)
    def begin(self,provider,model=None):
        # BEGIN IMMEDIATE makes quota reservation atomic across concurrent requests/processes.
        if provider not in self.limits:raise APIProblem("未识别的数据源")
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            d=day()
            n=c.execute("SELECT COUNT(*) FROM api_attempts WHERE day=? AND provider=?",(d,provider)).fetchone()[0]
            if n>=self.limits[provider]:raise APIProblem("已达本地每日"+("AI" if provider=="deepseek" else "检索")+"请求上限；额度北京时间次日重置")
            rid=uuid4().hex
            c.execute("INSERT INTO api_attempts(id,day,at,provider,model,state) VALUES(?,?,?,?,?,?)",(rid,d,now(),provider,model,"reserved"))
        return rid
    def finish(self,rid,state,elapsed,data=None):
        fields=usage_fields(data)
        with self.connect() as c:
            c.execute("UPDATE api_attempts SET state=?,elapsed=?,input_tokens=?,output_tokens=?,cache_hit=?,cache_miss=? WHERE id=?",(state,elapsed,*fields,rid))
    def summary(self):
        with self.connect() as c:
            result={}
            for provider,limit in self.limits.items():
                rows=c.execute("SELECT state,input_tokens,output_tokens,cache_hit,cache_miss,model FROM api_attempts WHERE day=? AND provider=?",(day(),provider)).fetchall()
                result[provider]={"attempts":len(rows),"limit":limit,"remaining":max(0,limit-len(rows)),"http_json_ok":sum(r[0]=="ok" for r in rows),"unknown_or_failed":sum(r[0]!="ok" for r in rows)}
                if provider=="deepseek":
                    valid=[r for r in rows if r[1] is not None and r[2] is not None]
                    # Missing usage remains unknown; no assumption of zero actual charges.
                    result[provider].update(input_tokens=sum(r[1] for r in valid),output_tokens=sum(r[2] for r in valid),usage_known=len(valid),usage_missing=len(rows)-len(valid))
                    costs=[]
                    for r in valid:
                        if r[5]!="deepseek-flash":continue
                        i,o,h,m=r[1:5]
                        if h is None or m is None or h+m!=i:h,m=0,i
                        costs.append((h*.04+m*2+o*8)/1e6)
                    result[provider].update(flash_peak_estimate_known_cny=round(sum(costs),6),estimated_calls=len(costs))
            return {"date_beijing":day(),"providers":result}

def event(c,name,project=None,run=None,paper=None,value=None,once=False):
    if once:
        key="|".join(str(x or "") for x in (name,project,run,paper))
    else:key=uuid4().hex
    c.execute("INSERT OR IGNORE INTO product_events VALUES(?,?,?,?,?,?,?)",(key,now(),name,project,run,paper,value))

def event_summary(c):
    counts={r[0]:r[1] for r in c.execute("SELECT event,COUNT(*) FROM product_events GROUP BY event")}
    # Cohort begins at V0.3's recorded candidate_ready event (never joins old uninstrumented runs).
    ready=c.execute("SELECT COUNT(DISTINCT run_id) FROM product_events WHERE event='candidates_ready' AND value>0").fetchone()[0]
    useful=c.execute("""SELECT COUNT(DISTINCT a.run_id) FROM product_events a
      JOIN product_events b ON a.run_id=b.run_id
      WHERE a.event='candidates_ready' AND a.value>0 AND b.event='paper_saved'""").fetchone()[0]
    return {"counts":counts,"candidate_runs":ready,"runs_with_save":useful,"save_conversion_proxy":useful/ready if ready else None}
