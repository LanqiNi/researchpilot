"""OpenAI-compatible gateway checks with mocked transport only."""
import os,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from app.services import Services,APIProblem
from app.telemetry import Meter
class GatewayTest(unittest.TestCase):
    def test_custom_endpoint_meter_key_and_body(self):
        def mock(req):
            self.assertEqual(str(req.url),"https://gateway.example/v1/chat/completions")
            self.assertEqual(req.headers["Authorization"],"Bearer mock-gateway")
            body=json.loads(req.content)
            self.assertEqual(body["model"],"example/deepseek")
            self.assertNotIn("thinking",body)
            self.assertEqual(body["response_format"],{"type":"json_object"})
            return httpx.Response(200,json={"choices":[{"message":{"content":"{}"}}],"usage":{"prompt_tokens":123,"completion_tokens":10}})
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{"LLM_BASE_URL":"https://gateway.example/v1/","LLM_API_KEY":"mock-gateway","LLM_MODEL":"example/deepseek","DEEPSEEK_API_KEY":"mock-official","RP_DAILY_MODEL_CALLS":"1"},clear=True):
            svc=Services(httpx.MockTransport(mock))
            svc.meter=Meter(Path(d)/"test.sqlite")
            svc.llm("JSON",{})
            p=svc.meter.summary()["providers"]
            self.assertEqual(p["deepseek"]["input_tokens"],123)
            self.assertEqual(p["deepseek"]["estimated_calls"],0)
            self.assertEqual(p["openalex"]["attempts"],0)
            with self.assertRaises(APIProblem):svc.llm("JSON",{})
    def test_no_leak_of_official_key_to_custom_provider(self):
        with patch.dict(os.environ,{"LLM_BASE_URL":"https://gateway.example/v1","LLM_MODEL":"example/deepseek","DEEPSEEK_API_KEY":"mock-official"},clear=True):
            svc=Services(httpx.MockTransport(lambda r:self.fail("must not call")))
            with self.assertRaises(APIProblem):svc.llm("JSON",{})
    def test_reject_insecure_gateway(self):
        with patch.dict(os.environ,{"LLM_BASE_URL":"http://gateway.example/v1"},clear=True):
            with self.assertRaises(ValueError):Services()
    def test_alias_never_priced_as_official(self):
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{"LLM_BASE_URL":"https://gateway.example/v1","LLM_MODEL":"deepseek-flash","LLM_API_KEY":"mock-gateway","LLM_JSON_MODE":"0"},clear=True):
            def mock(req):
                self.assertNotIn("response_format",json.loads(req.content))
                return httpx.Response(200,json={"choices":[{"message":{"content":"{}"}}],"usage":{"prompt_tokens":1000,"completion_tokens":100}})
            svc=Services(httpx.MockTransport(mock));svc.meter=Meter(Path(d)/"test.sqlite")
            svc.llm("JSON",{})
            self.assertEqual(svc.meter.summary()["providers"]["deepseek"]["estimated_calls"],0)
    def test_reasoning_budget_and_invalid_output_usage(self):
        from app.services import Plan
        with patch.dict(os.environ,{"LLM_BASE_URL":"https://gateway.example/v1","LLM_MODEL":"example/deepseek","LLM_API_KEY":"mock-gateway"},clear=True):
            def mock(req):
                self.assertEqual(json.loads(req.content)["max_tokens"],4096)
                return httpx.Response(200,json={"choices":[{"finish_reason":"length","message":{"content":"{\"items\":"}}],"usage":{"prompt_tokens":600,"completion_tokens":4096}})
            svc=Services(httpx.MockTransport(mock))
            p={"source_id":"mock","title":"Synthetic title","abstract":"Synthetic abstract"}
            a,errors,u=svc.assess(Plan(topic="test"),[p])
            self.assertFalse(a);self.assertIn("Token 上限",errors[0])
            self.assertEqual(u[0]["completion_tokens"],4096)
            self.assertEqual(u[0]["response_status"],"invalid_output")
    def test_complete_fenced_json_only(self):
        with patch.dict(os.environ,{"LLM_BASE_URL":"https://gateway.example/v1","LLM_MODEL":"example/deepseek","LLM_API_KEY":"mock-gateway"},clear=True):
            def mock(req):
                return httpx.Response(200,json={"choices":[{"finish_reason":"stop","message":{"content":"```json\n{}\n```"}}]})
            self.assertEqual(Services(httpx.MockTransport(mock)).llm("JSON",{})[0],{})
