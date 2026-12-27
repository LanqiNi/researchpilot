"""Explicit offline portfolio demonstration, never requests external services."""
import json
from pathlib import Path
from .services import Services, APIProblem

ROOT=Path(__file__).resolve().parents[1]
class DemoServices(Services):
    demo=True
    def __init__(self):
        super().__init__()
        # Neither real keys nor network transport is used. request() is blocked.
        self.key="";self.model_key="offline-demo";self.model="offline-demo"
        self.fixture=json.loads((ROOT/"evaluation/fixtures.json").read_text(encoding="utf-8"))["cases"][0]
        self.task=json.loads((ROOT/"evaluation/tasks.json").read_text(encoding="utf-8"))[0]
        self.grades={}
        self.records={}
        for name,title,abstract,year,grade in self.fixture["rows"]:
            sid="demo:"+name
            self.grades[sid]=grade
            self.records[name]={"source":"demo","source_id":sid,"title":"[合成示例] "+title,"doi":None,"publication_year":year,"publication_date":None,"authors":[],"venue":"离线模拟题录","landing_url":None,"abstract":abstract,"evidence_scope":"abstract" if abstract else "title"}
    def request(self,*args,**kwargs):
        raise APIProblem("离线演示禁止外部请求")
    def search_one(self,query,year):
        queries=self.task["intent"]["queries"]
        idx=queries.index(query) if query in queries else 0
        return [dict(self.records[k]) for k in self.fixture["rankings"][idx] if not year or self.records[k]["publication_year"]>=year]
    def llm(self,system,data,limit=1200):
        if "question" in data:
            plan=self.task["intent"]
            return {k:plan[k] for k in ("topic","focus","queries")},{}
        items=[]
        labels={2:"high",1:"mid",0:"low",None:"insufficient"}
        for p in data["papers"]:
            text=p.get("abstract")
            scope="abstract" if text else "title"
            items.append({"paper_id":p["paper_id"],"label":labels[self.grades[p["paper_id"]]],"evidence_scope":scope,"source_field":scope,"quote":text or ""})
        return {"items":items},{}
    def assess(self,p,papers):
        out,errors,usage=super().assess(p,papers)
        for a in out.values():a["reason"]=a["reason"].replace("AI 初步判断","离线模拟判断")
        return out,errors,usage
