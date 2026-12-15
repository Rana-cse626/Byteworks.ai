"""Model score unit tests; a real model smoke test runs only when installed.

Stub vectors verify the scoring pipeline, not the quality of model predictions.
The stub is never used by the production application.
"""
import unittest
from unittest.mock import patch
from math import sqrt
from modules import minilm
from modules.analyzer import analyze_resume
from modules.skill_extractor import load_skills
from modules.ui import analysis_panel

class StubEncoder:
    def __init__(self,cosine=.8):
        self.calls=[]; self.cosine=cosine
    def encode(self, texts, **kwargs):
        self.calls.append((list(texts),kwargs))
        vectors=[]
        for text in texts:
            if "Required technical skills:" in text:
                v=[1.,0.]
            else:
                v=[self.cosine,sqrt(1-self.cosine*self.cosine)]
            vectors.append(v+[0.]*(minilm.MODEL_DIM-2))
        return vectors

class MiniLMTests(unittest.TestCase):
    def test_model_formula_and_gap(self):
        encoder=StubEncoder(.8)
        result=analyze_resume("Built Python and SQL tools.",["Python","SQL","Docker","Kubernetes"],
            role_title="Developer",role_description="Build software and deployments",encoder=encoder)
        self.assertTrue(result["semantic_available"])
        self.assertEqual(result["semantic_model"],minilm.MODEL_ID)
        self.assertEqual(result["semantic_match"],80)
        self.assertEqual(result["coverage"],50)
        self.assertEqual(result["gap"],50)
        self.assertEqual(result["overall_match"],68)
        self.assertEqual(result["score"],68)
        self.assertEqual(result["missing"],["Docker","Kubernetes"])
        self.assertEqual(encoder.calls[0][1]["normalize_embeddings"],True)
        self.assertIn("Build software and deployments",encoder.calls[0][0][0])
        html=analysis_panel(result)
        self.assertIn("MiniLM active",html); self.assertIn("Overall AI match",html)
        self.assertIn("68%",html); self.assertIn("80%",html)

    def test_negative_cosine_clamped(self):
        r=analyze_resume("Worked on Python projects.",["Python","Docker"],encoder=StubEncoder(-.6))
        self.assertEqual(r["semantic_match"],0)
        self.assertEqual(r["semantic_cosine"],-.6)
        self.assertEqual(r["overall_match"],20)

    def test_fallback_is_not_an_ai_score(self):
        with patch.object(minilm,"load_model",side_effect=minilm.ModelUnavailable("Model missing")):
            r=analyze_resume("Python SQL",["Python","SQL","Docker"])
        self.assertFalse(r["semantic_available"])
        self.assertIsNone(r["semantic_match"]);self.assertIsNone(r["overall_match"])
        self.assertEqual(r["score"],69.7)
        html=analysis_panel(r)
        self.assertIn("Fallback evidence",html);self.assertIn("Not computed",html)
        self.assertNotIn("MiniLM active",html)

    def test_no_skill_evidence_does_not_invent_model_result(self):
        encoder=StubEncoder()
        r=analyze_resume("A purely generic resume statement.",["Docker"],encoder=encoder)
        self.assertFalse(r["semantic_available"]); self.assertFalse(encoder.calls)

    def test_evidence_filter_and_bound(self):
        text="Name: Demo Python Person\nGender: Sample\nPhone: 1234567890\nAddress: Demo City\nPython data analysis by Demo Python Person in Demo City; Contact job@example.com or 1234567890.\n"+"\n".join(f"Python project number {i}." for i in range(200))
        evidence=minilm.technical_evidence(text,load_skills(),("Demo Python Person","Demo City"))
        joined=" ".join(evidence)
        self.assertLessEqual(len(evidence),minilm.MAX_SNIPPETS)
        self.assertIn("Python data analysis",joined)
        for private in ("Demo Python Person","Demo City","job@example.com","1234567890","Gender:"):
            self.assertNotIn(private,joined)

    @unittest.skipUnless(minilm.model_files_present(),"Real model files not available; run python app.py model-setup")
    def test_real_model_smoke(self):
        # This exercises actual downloaded weights, not the injected encoder.
        r=analyze_resume("Built Python machine learning pipelines with SQL and Git.",["Python","SQL","Machine Learning","Git"],
            role_title="AI / ML Engineer",role_description="Build machine learning solutions.")
        self.assertTrue(r["semantic_available"],r.get("semantic_reason"))
        self.assertEqual(r["semantic_model"],minilm.MODEL_ID)
        self.assertTrue(0<=r["semantic_match"]<=100)
        self.assertTrue(0<=r["overall_match"]<=100)
        self.assertEqual(r["coverage"],100)

if __name__=="__main__": unittest.main()
