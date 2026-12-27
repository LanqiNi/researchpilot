"""Quota persistence, metering and product event attribution; no live network."""
import tempfile,unittest,os,json,time
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
import httpx
from fastapi.testclient import TestClient
from app.telemetry import Meter
from app.services import Services,APIProblem
from app.main import create_app

class MetricsTest(unittest.TestCase):
    def test_persistent_atomic_caps(self):
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{"RP_DAILY_MODEL_CALLS":"2","RP_DAILY_SEARCH_CALLS":"1"}):
            path=Path(t)/"db.sqlite"
            meter=Meter(path)
            def attempt(_):
                try:return meter.begin("deepseek","deepseek-flash")
                except APIProblem:return None
            with ThreadPoolExecutor(max_workers=5) as ex:ids=[x for x in ex.map(attempt,range(5)) if x]
            self.assertEqual(len(ids),2)
            meter.finish(ids[0],"ok",0.2,{"usage":{"prompt_tokens":1000,"completion_tokens":200,"prompt_cache_hit_tokens":500,"prompt_cache_miss_tokens":500}})
            meter.finish(ids[1],"failed",0.2)
            restored=Meter(path)
            with self.assertRaises(APIProblem):restored.begin("deepseek")
            d=restored.summary()["providers"]["deepseek"]
            self.assertEqual(d["remaining"],0);self.assertEqual(d["usage_missing"],1)
            self.assertAlmostEqual(d["flash_peak_estimate_known_cny"],.00262)
    def test_actual_attempt_limit(self):
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{"RP_DAILY_SEARCH_CALLS":"1"}):
            service=Services(httpx.MockTransport(lambda req:httpx.Response(503)))
            service.meter=Meter(Path(t)/"db.sqlite")
            for _ in range(2):
                with self.assertRaises(APIProblem):service.search_one("synthetic",None)
            r=service.meter.summary()["providers"]["openalex"]
            self.assertEqual(r["attempts"],1);self.assertEqual(r["unknown_or_failed"],1)
    def test_product_cohort_and_idempotent_save(self):
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{"RP_DAILY_SEARCH_CALLS":"5"}):
            service=Services(httpx.MockTransport(lambda req:httpx.Response(200,json={"results":[{"id":"https://openalex.org/W123","display_name":"Synthetic test","publication_year":2024}]})))
            app=create_app(Path(t)/"db.sqlite",service,testing=True)
            try:
                with TestClient(app) as c:
                    pid=c.get("/api/projects").json()[0]["id"]
                    rid=c.post(f"/api/projects/{pid}/runs",json={"plan":{"topic":"test"}}).json()["run_id"]
                    for _ in range(100):
                        if c.get(f"/api/runs/{rid}").json()["status"]=="completed":break
                        time.sleep(.01)
                    paper=c.get(f"/api/projects/{pid}").json()["results"][0]["paper_id"]
                    base=f"/api/projects/{pid}/papers/{paper}/saved"
                    for _ in range(2):self.assertEqual(c.put(base,json={"saved":True,"run_id":rid}).status_code,200)
                    m=c.get("/api/metrics").json()
                    self.assertEqual(m["product"]["candidate_runs"],1)
                    self.assertEqual(m["product"]["counts"]["paper_saved"],1)
                    self.assertEqual(m["product"]["runs_with_save"],1)
                    self.assertEqual(m["usage"]["providers"]["openalex"]["attempts"],1)
                    c.delete(f"/api/projects/{pid}")
                    self.assertEqual(c.get("/api/metrics").json()["product"]["candidate_runs"],0)
                    self.assertEqual(c.get("/api/metrics").json()["usage"]["providers"]["openalex"]["attempts"],1)
            finally:app.state.executor.shutdown(wait=True)
if __name__=="__main__":unittest.main()
