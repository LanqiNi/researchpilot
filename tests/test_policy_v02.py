"""Deterministic regression tests; no real API requests."""
import json, unittest
import httpx
from app.services import Services, Plan, clean_plan, explicit_constraints

class PolicyTest(unittest.TestCase):
    def test_review_and_soft_exclusion(self):
        def index(text):
            out={}
            for i,w in enumerate(text.split()):out.setdefault(w,[]).append(i)
            return out
        rows=[
            {"id":"https://openalex.org/W1","display_name":"A survey of fair federated learning","abstract_inverted_index":index("A literature review."),"publication_year":2024},
            {"id":"https://openalex.org/W2","display_name":"Fair FL client selection","abstract_inverted_index":index("We compare accuracy with methods in a prior survey."),"publication_year":2025},
            {"id":"https://openalex.org/W3","display_name":"Synchronous FL","abstract_inverted_index":index("We compare asynchronous approaches."),"publication_year":2025},
            {"id":"https://openalex.org/W4","display_name":"Older work","publication_year":2022},
        ]
        service=Services(httpx.MockTransport(lambda r:httpx.Response(200,json={"results":rows})))
        service.key=""
        result,errors=service.retrieve(clean_plan(Plan(topic="FL",exclude=["survey","review","asynchronous"],year_from=2023)))
        self.assertFalse(errors)
        self.assertEqual([x["source_id"] for x in result],["https://openalex.org/W2","https://openalex.org/W3"])
        self.assertEqual(result[0]["exclusion_flags"],["survey"])
        self.assertEqual(result[1]["exclusion_flags"],["asynchronous"])

    def test_explicit_constraints(self):
        cases=[
            ("从2023年开始查找，不要综述",(2023,["survey","review"])),
            ("找2024年以后同步FedAvg论文，不要异步算法",(2025,["asynchronous"])),
            ("2024年及以后，比较异步算法",(2024,[])),
            ("Find papers since 2021 excluding reviews",(2021,["survey","review"])),
            ("find papers after 2024",(2025,[])),
            ("近期研究，最好覆盖2024年的CIFAR实验",(None,[])),
            ("2023年以来到2024年之后均有兴趣",(None,[])),
        ]
        for q,expected in cases:
            with self.subTest(q=q):self.assertEqual(explicit_constraints(q),expected)

    def test_intent_model_cannot_add_hard_filters(self):
        mock={"topic":"wireless FL","focus":["latency"],"queries":["wireless FL latency"],"year_from":2050,"exclude":["edge"]}
        svc=Services(httpx.MockTransport(lambda req:httpx.Response(200,json={"choices":[{"message":{"content":json.dumps(mock)}}]})))
        svc.model_key="synthetic"
        result,_=svc.intent("从2023年开始，关注时延，不要综述")
        self.assertEqual(result["year_from"],2023)
        self.assertEqual(result["exclude"],["survey","review"])
        result,_=svc.intent("关注时延")
        self.assertIsNone(result["year_from"]);self.assertEqual(result["exclude"],[])

    def assess(self,change=None):
        item={"paper_id":"fixture-id","label":"high","evidence_scope":"abstract","source_field":"abstract","quote":"jointly allocate fixed uplink bandwidth","reason":"Unsupported 99% accuracy on 100 devices"}
        item.update(change or {})
        svc=Services(httpx.MockTransport(lambda req:httpx.Response(200,json={"choices":[{"message":{"content":json.dumps({"items":[item]})}}]})))
        svc.model_key="mock"
        p=Plan(topic="wireless FL",focus=["uplink bandwidth","fairness"],queries=["wireless FL"])
        res,err,_=svc.assess(p,[{"source_id":"fixture-id","title":"Synthetic client selection","abstract":"We jointly allocate fixed uplink bandwidth."}])
        self.assertFalse(err)
        return res.get("fixture-id")

    def test_evidence_and_reason_policy(self):
        a=self.assess()
        self.assertEqual(a["label"],"high")
        self.assertEqual(a["matched_focus"],["uplink bandwidth"])
        self.assertNotIn("99%",a["reason"])
        self.assertNotIn("100 devices",a["reason"])
        self.assertEqual(a["policy_version"],"0.2")
        self.assertIsNone(self.assess({"quote":"invented"}))
        self.assertIsNone(self.assess({"paper_id":"wrong"}))
        self.assertIsNone(self.assess({"evidence_scope":"title"}))
        self.assertIsNone(self.assess({"label":"perfect"}))

    def test_abstention(self):
        self.assertEqual(self.assess({"label":"insufficient","quote":""})["label"],"insufficient")
        self.assertIsNone(self.assess({"label":"high","quote":""}))
        a=self.assess({"source_field":"title","evidence_scope":"title","quote":"Synthetic client selection"})
        self.assertEqual(a["label"],"insufficient")
if __name__=="__main__":unittest.main()
