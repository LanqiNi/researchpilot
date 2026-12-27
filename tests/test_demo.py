"""Offline demonstration must never expose real URLs or charge request budgets."""
import tempfile,time,unittest
from pathlib import Path
from fastapi.testclient import TestClient
from app.main import create_app
from app.demo import DemoServices
from app.services import APIProblem
class DemoTest(unittest.TestCase):
    def test_demo_isolated(self):
        with tempfile.TemporaryDirectory() as d:
            svc=DemoServices()
            with self.assertRaises(APIProblem):svc.request("GET","https://api.openalex.org")
            app=create_app(Path(d)/"demo.sqlite",svc,testing=True)
            try:
                with TestClient(app) as api:
                    self.assertTrue(api.get("/api/config").json()["demo"])
                    p=api.get("/api/projects").json()[0]["id"]
                    plan=api.post(f"/api/projects/{p}/intent",json={"question":"demo","use_ai":True}).json()["plan"]
                    run=api.post(f"/api/projects/{p}/runs",json={"plan":plan}).json()["run_id"]
                    for _ in range(100):
                        if api.get(f"/api/runs/{run}").json()["status"]=="completed":break
                        time.sleep(.02)
                    result=api.get(f"/api/projects/{p}").json()["results"]
                    self.assertEqual(len(result),8)
                    self.assertTrue(all(x["source"]=="demo" and x["landing_url"] is None and x["doi"] is None and x["source_id"].startswith("demo:") for x in result))
                    self.assertTrue(all(x["assessment"] for x in result))
                    m=api.get("/api/metrics").json()["usage"]["providers"]
                    self.assertEqual(m["openalex"]["attempts"]+m["deepseek"]["attempts"],0)
            finally:app.state.executor.shutdown(wait=True)
