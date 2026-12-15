"""Automated core, persistence and end-to-end role checks."""
import io
import json
import tempfile
import os
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from docx import Document
from reportlab.pdfgen.canvas import Canvas

import app as web
from modules import database as store
from modules import recruitment, minilm
from modules.analyzer import analyze_resume
from modules.pdf_parser import extract_text
from modules.skill_extractor import extract_skills
from modules.similarity import semantic_similarity
from modules.text_cleaner import clean_text

class CoreTests(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(clean_text("  Ｐython\n  SQL "), "Python SQL")
    def test_skill_alias_and_boundaries(self):
        found=extract_skills("K8s, continuous integration, JavaScript, AWS; not gitlabber")
        self.assertIn("Kubernetes",found); self.assertIn("CI/CD",found)
        self.assertIn("Cloud Computing",found);self.assertIn("JavaScript",found)
        self.assertNotIn("Java",found);self.assertNotIn("Git",found)
    def test_analysis(self):
        with patch.object(minilm,"load_model",side_effect=minilm.ModelUnavailable("test fallback")):
            result=analyze_resume("Python and SQL",["Python","SQL","Docker"])
        self.assertEqual(result["matched"],["Python","SQL"])
        self.assertEqual(result["missing"],["Docker"])
        self.assertAlmostEqual(result["score"],69.7,places=1)
        self.assertEqual(analyze_resume("none",["Python"])["score"],0)
        with patch.object(minilm,"load_model",side_effect=minilm.ModelUnavailable("test fallback")):
            self.assertEqual(analyze_resume("Python",["Python"])["score"],100)
        self.assertEqual(semantic_similarity(["Python"],["SQL"]),0)
    def test_text(self):
        self.assertIn("Python",extract_text(b"Python, SQL, Git","resume.txt"))
    def test_pdf(self):
        buffer=io.BytesIO(); c=Canvas(buffer);c.drawString(20,800,"Python and SQL resume");c.save()
        self.assertIn("Python",extract_text(buffer.getvalue(),"resume.pdf"))
    def test_docx(self):
        d=Document();d.add_paragraph("Python, SQL, Docker");b=io.BytesIO();d.save(b)
        self.assertIn("Docker",extract_text(b.getvalue(),"resume.docx"))
    def test_invalid_files(self):
        for content,name in [(b"garbage","resume.pdf"),(b"garbage","resume.docx"),(b"a"*20,"resume.exe"),(b"","resume.txt"),(b"\x00"*20,"resume.txt")]:
            with self.subTest(name=name),self.assertRaises(ValueError): extract_text(content,name)
    def test_password(self):
        p=store.hash_password("GoodPassword!")
        self.assertTrue(store.check_password("GoodPassword!",p))
        self.assertFalse(store.check_password("WrongPassword",p))

class WebTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.old=(store.DATA_DIR,store.DB,store.RESUMES)
        store.DATA_DIR=Path(self.tmp.name);store.DB=store.DATA_DIR/"test.db";store.RESUMES=store.DATA_DIR/"resumes"
        self.model_env=patch.dict(os.environ,{"BYTEWORKS_MODEL_DIR":str(store.DATA_DIR/"test-model")})
        self.model_env.start()
        self.addCleanup(self.model_env.stop)
        web.FAILURES.clear()
        store.init()
        with store.db() as c:
            self.admin=store.create_user(c,"Admin","admin@test.com","testPassword!","admin")
            self.hr=store.create_user(c,"HR","hr@test.com","testPassword!","hr")
            self.client_id=store.create_user(c,"Client","client@test.com","testPassword!","client")
            self.other=store.create_user(c,"Other","other@test.com","testPassword!","applicant")
            c.execute("UPDATE jobs SET client_id=? WHERE id=1",(self.client_id,))
        self.client=TestClient(web.app)
        self.client.__enter__()
    def tearDown(self):
        self.client.__exit__(None,None,None)
        store.DATA_DIR,store.DB,store.RESUMES=self.old
        self.tmp.cleanup()
    def post(self,url,data=None,files=None,follow=True):
        self.client.get("/")
        data=dict(data or {})
        data["csrf"]=self.client.cookies["bw_csrf"]
        return self.client.post(url,data=data,files=files,follow_redirects=follow)
    def login(self,email):
        response=self.post("/login",{"email":email,"password":"testPassword!"})
        self.assertEqual(response.status_code,200)
        self.assertIn("Workspace",response.text)
        return response
    def logout(self):
        self.assertEqual(self.post("/logout").status_code,200)
    def register(self):
        response=self.post("/register",{"name":"New Applicant","email":"new@test.com","password":"testPassword!","role":"admin"})
        self.assertEqual(response.status_code,200)
        with store.db() as c: self.assertEqual(c.execute("SELECT role FROM users WHERE email='new@test.com'").fetchone()[0],"applicant")
        self.login("new@test.com")
    def apply(self,job=1):
        r=self.post(f"/apply/{job}",{"name":"New Applicant","phone":"12345","education":"B.Tech","experience":"Student","location":"India","consent":"yes"},files={"resume":("resume.txt",b"Python SQL Machine Learning Git Docker", "text/plain")},follow=False)
        self.assertEqual(r.status_code,303,r.text[:1000])
        return int(r.headers["location"].split("?")[0].rsplit("/",1)[-1])
    def review_payload(self,aid,action="shortlist"):
        with store.db() as c: a=c.execute("SELECT analysis FROM applications WHERE id=?",(aid,)).fetchone()
        r=json.loads(a["analysis"])
        return {"action":action,"verified":"yes","reviewed_skill":r["required"],"fingerprint":recruitment.digest(r),"note":"PRIVATE SECRET — confirmed documented Python; ask about remaining role skills.","public_note":"We reviewed your CV."}
    def invite_payload(self,revision=0):
        start=(datetime.now(timezone.utc)+timedelta(days=2)).strftime("%Y-%m-%dT%H:%M")
        return {"local_start":start,"offset":"+00:00","mode":"Online","details":"Meeting room: https://example.invalid/meeting","message":"Prepare a Python project example.","revision":str(revision)}
    def db_app(self,aid):
        with store.db() as c: return c.execute("SELECT * FROM applications WHERE id=?",(aid,)).fetchone()
    def db_invite(self,aid):
        with store.db() as c: return c.execute("SELECT * FROM interviews WHERE application_id=?",(aid,)).fetchone()
    def test_animation_asset_and_reduced_motion(self):
        landing=self.client.get("/")
        self.assertIn('href="/static/animations.css"',landing.text)
        asset=self.client.get("/static/animations.css")
        self.assertEqual(asset.status_code,200)
        self.assertIn("text/css",asset.headers["content-type"])
        self.assertIn("@keyframes bw-ring-fill",asset.text)
        self.assertIn("prefers-reduced-motion: reduce",asset.text)
        self.assertIn("prefers-reduced-motion: no-preference",asset.text)
        self.login("hr@test.com")
        dashboard=self.client.get("/dashboard")
        self.assertIn('href="/static/animations.css"',dashboard.text)
        self.assertIn("Recruitment",dashboard.text)
    def test_landing_jobs_and_auth(self):
        self.assertIn("Byteworks.ai",self.client.get("/").text)
        self.assertEqual(self.client.get("/static/logo.webp").status_code,200)
        self.assertIn("AI / ML Engineer",self.client.get("/jobs").text)
        self.assertEqual(self.client.get("/dashboard",follow_redirects=False).status_code,303)
        self.assertEqual(self.client.post("/register",data={"name":"Hacker"}).status_code,403)
        self.register()
        self.assertEqual(self.client.get("/admin").status_code,403)
        self.assertEqual(self.client.get("/review").status_code,403)
    def test_complete_workflow_and_permissions(self):
        self.register(); aid=self.apply()
        self.assertIn("Skill-gap analysis",self.client.get(f"/application/{aid}").text)
        self.assertEqual(self.client.get(f"/application/{aid}/resume").content,b"Python SQL Machine Learning Git Docker")
        res=self.client.get(f"/application/{aid}/report")
        self.assertEqual(res.status_code,200);self.assertTrue(res.content.startswith(b"%PDF"))
        self.assertEqual(self.client.get("/apply/1",follow_redirects=False).status_code,303)
        self.assertEqual(self.post(f"/application/{aid}/review",{"status":"Selected"}).status_code,403)
        self.logout();self.login("other@test.com")
        self.assertEqual(self.client.get(f"/application/{aid}").status_code,403)
        self.assertEqual(self.client.get(f"/application/{aid}/resume").status_code,403)
        self.logout();self.login("hr@test.com")
        self.assertIn("New Applicant",self.client.get("/review?job=1&sort=evidence").text)
        self.assertEqual(self.post(f"/application/{aid}/review",{"status":"Selected"}).status_code,400)
        self.assertEqual(self.post(f"/application/{aid}/interview",self.invite_payload()).status_code,400)
        r=self.client.get(f"/application/{aid}")
        self.assertIn("Review &amp; shortlist by skill",r.text)
        self.assertNotIn('name="status"',r.text)
        payload=self.review_payload(aid)
        partial=dict(payload);partial["reviewed_skill"]=payload["reviewed_skill"][:-1]
        self.assertEqual(self.post(f"/application/{aid}/review",partial).status_code,400)
        bad=dict(payload);bad["fingerprint"]="0"*64
        self.assertEqual(self.post(f"/application/{aid}/review",bad).status_code,400)
        response=self.post(f"/application/{aid}/review",payload)
        self.assertEqual(response.status_code,200)
        self.assertIn("PRIVATE SECRET",response.text)
        self.assertIn("Call for interview",response.text)
        self.assertEqual(self.db_app(aid)["status"],"Shortlisted")
        self.assertIn("CVs verified",self.client.get("/dashboard").text)
        response=self.post(f"/application/{aid}/interview",self.invite_payload())
        self.assertEqual(response.status_code,200)
        self.assertEqual(self.db_app(aid)["status"],"Interview")
        self.assertEqual(self.db_invite(aid)["rsvp"],"Pending")
        self.assertIn("Interview invitation", response.text)
        self.assertIn("Open email draft",response.text)
        self.logout();self.login("new@test.com")
        self.assertIn("Interview invitations",self.client.get("/dashboard").text)
        text=self.client.get(f"/application/{aid}").text
        self.assertIn("Prepare a Python project example.",text);self.assertNotIn("PRIVATE SECRET",text)
        self.assertIn("Verified by HR",text);self.assertIn("Accept invitation",text)
        self.assertEqual(self.post(f"/application/{aid}/rsvp",{"revision":"1","response":"Accepted"}).status_code,200)
        self.assertEqual(self.db_invite(aid)["rsvp"],"Accepted")
        self.assertEqual(self.post(f"/application/{aid}/rsvp",{"revision":"1","response":"Declined"}).status_code,400)
        self.assertEqual(self.post(f"/application/{aid}/interview",self.invite_payload()).status_code,403)
        aid2=self.apply(2)
        self.logout();self.login("client@test.com")
        text=self.client.get("/dashboard").text
        self.assertIn("AI / ML Engineer",text);self.assertNotIn("New Applicant",text);self.assertNotIn("Software Management",text)
        self.assertEqual(self.client.get(f"/application/{aid}/report").status_code,403)
        self.assertEqual(self.client.get("/review").status_code,403)
        self.logout();self.login("new@test.com")
        self.assertEqual(self.post(f"/application/{aid2}/withdraw",{"confirm":"yes"}).status_code,200)
        self.assertIn("Withdrawn",self.client.get(f"/application/{aid2}").text)
    def test_reschedule_cancel_and_record_interview_outcome(self):
        self.register();aid=self.apply();self.logout();self.login("hr@test.com")
        self.assertEqual(self.post(f"/application/{aid}/review",self.review_payload(aid)).status_code,200)
        invalid=self.invite_payload();invalid["local_start"]="2000-01-01T12:00"
        self.assertEqual(self.post(f"/application/{aid}/interview",invalid).status_code,400)
        invalid=self.invite_payload();invalid["offset"]="+50:00"
        self.assertEqual(self.post(f"/application/{aid}/interview",invalid).status_code,400)
        self.assertEqual(self.post(f"/application/{aid}/interview",self.invite_payload()).status_code,200)
        self.assertEqual(self.post(f"/application/{aid}/decision",{"action":"select","attended":"yes","feedback":"Evidence confirmed"}).status_code,400)
        self.logout();self.login("new@test.com")
        self.assertEqual(self.post(f"/application/{aid}/rsvp",{"response":"Declined","revision":"1"}).status_code,200)
        self.logout();self.login("hr@test.com")
        self.assertEqual(self.post(f"/application/{aid}/interview",self.invite_payload(1)).status_code,200)
        self.assertEqual(self.db_invite(aid)["rsvp"],"Pending")
        self.assertEqual(self.db_invite(aid)["revision"],2)
        self.assertEqual(self.post(f"/application/{aid}/cancel-interview",{"revision":"1"}).status_code,400)
        self.assertEqual(self.post(f"/application/{aid}/cancel-interview",{"revision":"2"}).status_code,200)
        self.assertEqual(self.db_app(aid)["status"],"Shortlisted")
        self.assertEqual(self.db_invite(aid)["rsvp"],"Cancelled")
        self.assertEqual(self.post(f"/application/{aid}/interview",self.invite_payload(2)).status_code,200)
        self.logout();self.login("new@test.com")
        self.assertEqual(self.post(f"/application/{aid}/rsvp",{"response":"Accepted","revision":"1"}).status_code,400)
        self.assertEqual(self.post(f"/application/{aid}/rsvp",{"response":"Accepted","revision":"3"}).status_code,200)
        self.logout();self.login("hr@test.com")
        # Simulate the scheduled appointment having elapsed without sleeping.
        with store.db() as c:
            c.execute("UPDATE interviews SET starts_at=? WHERE application_id=?",((datetime.now(timezone.utc)-timedelta(hours=2)).isoformat(timespec="minutes"),aid))
        self.assertEqual(self.post(f"/application/{aid}/decision",{"action":"select","feedback":"Skills confirmed"}).status_code,400)
        response=self.post(f"/application/{aid}/decision",{"action":"select","attended":"yes","feedback":"PRIVATE INTERVIEW FEEDBACK","public_note":"Congratulations, selected."})
        self.assertEqual(response.status_code,200)
        self.assertEqual(self.db_app(aid)["status"],"Selected")
        self.assertTrue(self.db_invite(aid)["completed_at"])
        self.assertEqual(self.post(f"/application/{aid}/interview",self.invite_payload(3)).status_code,400)
        self.logout();self.login("new@test.com")
        text=self.client.get(f"/application/{aid}").text
        self.assertIn("Congratulations, selected.",text);self.assertNotIn("PRIVATE INTERVIEW FEEDBACK",text)
    def test_reanalysis_requires_current_review_and_preserves_role_snapshot(self):
        self.register();aid=self.apply();self.logout();self.login("hr@test.com")
        self.assertEqual(self.post(f"/application/{aid}/review",self.review_payload(aid)).status_code,200)
        self.assertEqual(self.post(f"/application/{aid}/reanalyze").status_code,200)
        self.assertEqual(self.db_app(aid)["verified"],1)
        # Simulate an updated analyzer result by changing the underlying fixture.
        # The production app does not expose any way for HR to modify the uploaded CV.
        a=self.db_app(aid);p=store.RESUMES/a["resume_file"];p.write_bytes(b"Python SQL Git Deep Learning Data Analysis Machine Learning")
        with store.db() as c:
            c.execute("UPDATE jobs SET required=? WHERE id=1",(json.dumps(["Java"]),))
        self.assertEqual(self.post(f"/application/{aid}/reanalyze").status_code,200)
        updated=self.db_app(aid)
        self.assertEqual(updated["verified"],0)
        self.assertEqual(json.loads(updated["analysis"])["required"],json.loads(a["analysis"])["required"])
        self.assertEqual(self.post(f"/application/{aid}/interview",self.invite_payload()).status_code,400)
        self.assertEqual(self.post(f"/application/{aid}/review",self.review_payload(aid,"review")).status_code,200)
        self.assertEqual(self.db_app(aid)["status"],"Shortlisted")
        self.assertEqual(self.post(f"/application/{aid}/interview",self.invite_payload()).status_code,200)
    def test_withdraw_cancels_invitation_and_private_access(self):
        self.register();aid=self.apply();self.logout();self.login("hr@test.com")
        self.assertEqual(self.post(f"/application/{aid}/review",self.review_payload(aid)).status_code,200)
        self.assertEqual(self.post(f"/application/{aid}/interview",self.invite_payload()).status_code,200)
        self.logout();self.login("other@test.com")
        self.assertEqual(self.post(f"/application/{aid}/rsvp",{"response":"Accepted","revision":"1"}).status_code,403)
        self.assertEqual(self.client.get(f"/application/{aid}").status_code,403)
        self.logout();self.login("new@test.com")
        self.assertEqual(self.post(f"/application/{aid}/withdraw",{"confirm":"yes"}).status_code,200)
        self.assertEqual(self.db_invite(aid)["rsvp"],"Cancelled")
        self.assertEqual(self.db_app(aid)["status"],"Withdrawn")
        self.assertEqual(self.post(f"/application/{aid}/rsvp",{"response":"Accepted","revision":"1"}).status_code,400)
    def test_upgrade_db_preserves_existing_application(self):
        self.register();aid=self.apply()
        # Existing v1 database has neither of these new tables.
        with store.db() as c:
            c.execute("DROP TABLE skill_reviews");c.execute("DROP TABLE interviews")
        store.init()
        self.assertEqual(self.db_app(aid)["status"],"Submitted")
        self.assertIsNone(self.db_invite(aid))
    def test_ai_result_visible_in_hr_workflow(self):
        from tests.test_minilm import StubEncoder
        self.register()
        with patch.object(minilm,"load_model",return_value=StubEncoder(.8)):
            aid=self.apply()
        result=json.loads(self.db_app(aid)["analysis"])
        self.assertTrue(result["semantic_available"]);self.assertEqual(result["semantic_match"],80)
        self.assertEqual(self.db_app(aid)["status"],"Submitted")
        self.logout();self.login("hr@test.com")
        html=self.client.get(f"/application/{aid}").text
        self.assertIn("MiniLM active",html);self.assertIn("Select for interview",html)
        self.assertEqual(self.post(f"/application/{aid}/review",self.review_payload(aid,"review")).status_code,200)
        self.assertEqual(self.db_app(aid)["status"],"Under review")
        self.assertEqual(self.post(f"/application/{aid}/decision",{"action":"not_select_review","feedback":"HR confirmed job-related requirements were not demonstrated.","public_note":"Application closed."}).status_code,200)
        self.assertEqual(self.db_app(aid)["status"],"Not selected")
    def test_admin_create_and_disable_user_job(self):
        self.login("admin@test.com")
        self.assertIn("Create account",self.client.get("/admin").text)
        r=self.post("/admin/user",{"name":"New HR","email":"newhr@test.com","role":"hr","password":"testPassword!"})
        self.assertEqual(r.status_code,200)
        with store.db() as c: uid=c.execute("SELECT id FROM users WHERE email='newhr@test.com'").fetchone()[0]
        self.assertEqual(self.post(f"/admin/user/{uid}/toggle").status_code,200)
        self.assertEqual(self.post(f"/admin/user/{self.admin}/toggle").status_code,400)
        r=self.post("/admin/job/new",{"title":"Backend Developer","category":"Engineering","description":"Build APIs","skills":["Python","REST API"],"active":"yes","client_id":str(self.client_id)})
        self.assertEqual(r.status_code,200)
        self.assertIn("Backend Developer",self.client.get("/jobs").text)
        with store.db() as c: jid=c.execute("SELECT id FROM jobs WHERE title='Backend Developer'").fetchone()[0]
        self.assertEqual(self.post(f"/admin/job/{jid}",{"title":"Backend Developer","category":"Engineering","description":"Build APIs","skills":["Python"],"client_id":""}).status_code,200)
        self.assertNotIn("Backend Developer",self.client.get("/jobs").text)
        self.logout()
        self.assertEqual(self.post("/login",{"email":"newhr@test.com","password":"testPassword!"}).status_code,401)
    def test_password_change_revokes_session(self):
        self.login("hr@test.com")
        self.assertIn("Change password",self.client.get("/account").text)
        r=self.post("/account/password",{"current":"testPassword!","new":"NewTestPass2026!","confirm":"NewTestPass2026!"})
        self.assertEqual(r.status_code,200)
        self.assertEqual(self.client.get("/dashboard",follow_redirects=False).status_code,303)
        self.assertEqual(self.post("/login",{"email":"hr@test.com","password":"testPassword!"}).status_code,401)
        self.assertEqual(self.post("/login",{"email":"hr@test.com","password":"NewTestPass2026!"}).status_code,200)
    def test_demo_seed_is_idempotent(self):
        web.seed_demo()
        with store.db() as c: first=c.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
        web.seed_demo()
        with store.db() as c: second=c.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
        self.assertEqual(first,6)
        self.assertEqual(first,second)
    def test_bad_upload_and_consent(self):
        self.register()
        values={"name":"Applicant","phone":"123","education":"B.Tech","experience":"Student","location":"India","consent":"yes"}
        r=self.post("/apply/1",values,files={"resume":("resume.pdf",b"not really a pdf","application/pdf")})
        self.assertEqual(r.status_code,400)
        self.assertIn("not a valid PDF",r.text)
        values.pop("consent")
        r=self.post("/apply/1",values,files={"resume":("resume.txt",b"Python SQL resume","text/plain")})
        self.assertEqual(r.status_code,400)
        with store.db() as c:self.assertEqual(c.execute("SELECT COUNT(*) FROM applications").fetchone()[0],0)

if __name__=="__main__": unittest.main()
