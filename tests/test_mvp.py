"""Offline integration tests with explicitly synthetic records."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlparse
import httpx
from fastapi.testclient import TestClient
from app.main import create_app
from app.services import Services

def paper(n, doi=None, abstract=True):
    return {"id":f"https://openalex.org/W{n}","display_name":f"Synthetic test {n}",
            "doi":doi,"publication_year":2024,"authorships":[],
            "abstract_inverted_index":{"wireless":[0],"learning":[1]} if abstract else None}

class MVPTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.records=[paper(1,"10.9999/test"),paper(2,"10.9999/TEST"),paper(3,abstract=False)]
        self.fail=False
        self.fake_ai=False
        self.service=Services(transport=httpx.MockTransport(self.mock))
        self.service.key=""
        self.service.model_key="test-key" # sent only to synthetic mock
        self.app=create_app(Path(self.tmp.name)/"db.sqlite",self.service,testing=True)
        self.client=TestClient(self.app)
        self.pid=self.client.get("/api/projects").json()[0]["id"]
    def tearDown(self):
        self.app.state.executor.shutdown(wait=True)
        self.client.close()
        self.tmp.cleanup()
    def mock(self,r):
        if r.url.host=="api.openalex.org":
            return httpx.Response(503 if self.fail else 200,json={"results":self.records})
        if r.url.host=="api.deepseek.com":
            data=json.loads(json.loads(r.content)["messages"][1]["content"])
            if "question" in data:
                reply={"topic":"wireless learning","focus":["latency"],"queries":["wireless learning"]}
            else:
                reply={"items":[{"paper_id":p["paper_id"],"label":"high","evidence_scope":"abstract" if p["abstract"] else "title","source_field":"abstract" if p["abstract"] else "title","quote":"fabricated quote" if self.fake_ai else ("wireless learning" if p["abstract"] else p["title"]),"reason":"测试"} for p in data["papers"]]}
            return httpx.Response(200,json={"choices":[{"message":{"content":json.dumps(reply)}}],"usage":{"total_tokens":123}})
        raise AssertionError("Unexpected outbound request")
    def project(self,pid=None):return self.client.get("/api/projects/"+(pid or self.pid)).json()
    def run_job(self,ai=False,refresh=False,pid=None):
        pid=pid or self.pid
        body={"refresh":True} if refresh else {"plan":{"topic":"wireless learning","queries":["wireless learning","latency"],"use_ai":ai}}
        resp=self.client.post(f"/api/projects/{pid}/runs",json=body)
        self.assertEqual(resp.status_code,200,resp.text)
        rid=resp.json()["run_id"]
        for _ in range(200):
            row=self.client.get("/api/runs/"+rid).json()
            if row["status"] not in ("queued","running","cancel_requested"):return row
            time.sleep(.02)
        self.fail("Task stuck")
    def test_search_refresh_and_isolation(self):
        self.assertEqual(self.run_job()["status"],"completed")
        p=self.project()
        self.assertEqual(len(p["results"]),2)
        self.assertTrue(all(x["new"] for x in p["results"]))
        self.assertTrue(all(x["assessment"] is None for x in p["results"]))
        first=p["results"][0]["paper_id"]
        base=f"/api/projects/{self.pid}/papers/{first}"
        for _ in range(2):self.assertEqual(self.client.put(base+"/saved",json={"saved":True}).status_code,200)
        self.assertEqual(self.client.put(base+"/feedback",json={"feedback":"yes"}).status_code,200)
        self.records.append(paper(4))
        self.assertEqual(self.run_job(refresh=True)["status"],"completed")
        p=self.project()
        self.assertEqual(sum(x["new"] for x in p["results"]),1)
        self.assertEqual(len(p["saved"]),1)
        self.assertEqual(p["saved"][0]["feedback"],"yes")
        other=self.client.post("/api/projects",json={"name":"Other"}).json()["id"]
        self.run_job(pid=other)
        self.assertEqual(self.project(other)["saved"],[])
        self.assertTrue(all(x["new"] for x in self.project(other)["results"]))
        self.assertEqual(self.client.delete(f"/api/projects/{self.pid}").status_code,200)
        self.assertEqual(len(self.project(other)["results"]),3)
    def test_failed_retrieval_preserves_previous(self):
        self.run_job()
        self.fail=True
        self.assertEqual(self.run_job(refresh=True)["status"],"failed")
        self.assertEqual(len(self.project()["results"]),2)
    def test_ai_evidence_and_manual(self):
        r=self.client.post(f"/api/projects/{self.pid}/intent",json={"question":"中文问题","use_ai":False}).json()
        self.assertEqual(r["mode"],"manual")
        r=self.client.post(f"/api/projects/{self.pid}/intent",json={"question":"中文问题","use_ai":True}).json()
        self.assertEqual(r["mode"],"ai")
        self.assertEqual(self.run_job(ai=True)["status"],"completed")
        self.assertEqual({x["assessment"]["label"] for x in self.project()["results"]},{"high","insufficient"})
        self.fake_ai=True
        self.assertEqual(self.run_job(ai=True)["status"],"partial")
        self.assertTrue(all(x["assessment"] is None for x in self.project()["results"]))
    def test_api_validation_and_static(self):
        self.assertEqual(self.client.get("/").status_code,200)
        self.assertIn('id="queries"',self.client.get("/").text)
        self.assertEqual(self.client.get("/app.js").status_code,200)
        self.assertEqual(self.client.post(f"/api/projects/{self.pid}/runs",json={}).status_code,422)
        self.assertEqual(self.client.post(f"/api/projects/{self.pid}/runs",json={"refresh":True}).status_code,422)
        self.assertEqual(self.client.get("/api/config",headers={"Origin":"https://evil.example"}).status_code,403)
        self.assertEqual(self.client.post("/api/projects",json={"name":"  "}).status_code,422)

if __name__=="__main__":
    unittest.main()
