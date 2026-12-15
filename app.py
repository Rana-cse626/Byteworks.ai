"""Byteworks.ai — role-based resume evidence and recruitment workspace."""
import argparse
import csv
import getpass
import hashlib
import hmac
import io
import json
import os
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request, HTTPException
from starlette.responses import HTMLResponse, RedirectResponse, Response, FileResponse
from starlette.staticfiles import StaticFiles
from starlette.datastructures import UploadFile
from starlette.concurrency import run_in_threadpool

from modules import database as store
from modules.analyzer import analyze_resume
from modules.pdf_parser import extract_text, MAX_BYTES
from modules.skill_extractor import load_skills
from modules.report_generator import generate_report
from modules.ui import *
from modules import recruitment as recruitment
from modules import minilm
from modules.recruitment_ui import pipeline, evidence_review, invitation_panel, schedule_panel, decision_panel

ROOT = Path(__file__).resolve().parent
SECURE = os.environ.get("BYTEWORKS_SECURE_COOKIES", "0") == "1"
SESSION_AGE = 60 * 60 * 12

@asynccontextmanager
async def lifespan(app):
    store.init()
    yield

app = FastAPI(title="Byteworks.ai", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()

def cookie(response, name, value, age=SESSION_AGE):
    response.set_cookie(name, value, max_age=age, httponly=True, secure=SECURE, samesite="lax", path="/")

@app.middleware("http")
async def security(request: Request, call_next):
    request.state.user = None
    tc = request.cookies.get("bw_csrf", "")
    request.state.csrf = tc if len(tc)==43 and all(c.isalnum() or c in "_-" for c in tc) else secrets.token_urlsafe(32)
    session = request.cookies.get("bw_session")
    if session and len(session) < 150:
        with store.db() as c:
            request.state.user = c.execute(
                "SELECT u.* FROM users u JOIN sessions s ON s.user_id=u.id WHERE s.token=? AND s.expires>? AND u.active=1",
                (token_hash(session), int(time.time()))).fetchone()
    # Content-Length check plus a streaming body cap, including chunked uploads.
    if request.method == "POST":
        try:
            length = int(request.headers.get("content-length", "0"))
        except ValueError:
            return HTMLResponse("Invalid request length", status_code=400)
        if length > MAX_BYTES + 512_000:
            return HTMLResponse("Request exceeds the upload size limit.", status_code=413)
        original_receive = request._receive
        total = 0
        async def bounded_receive():
            nonlocal total
            msg = await original_receive()
            total += len(msg.get("body", b""))
            if total > MAX_BYTES + 512_000:
                raise HTTPException(413, "Request exceeds the upload size limit.")
            return msg
        request._receive = bounded_receive
    response = await call_next(request)
    if tc != request.state.csrf:
        cookie(response, "bw_csrf", request.state.csrf)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; script-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    if not request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response

def page(request,title,body,message="",error=False,code=200,landing=False):
    return HTMLResponse(layout(request,title,body,message,error,landing),status_code=code)

def redirect(url, message=""):
    if message:
        url += ("&" if "?" in url else "?") + "message=" + quote(message)
    return RedirectResponse(url, 303)

def user(request, *roles):
    current = request.state.user
    if not current:
        raise HTTPException(401,"Please sign in to continue.")
    if roles and current["role"] not in roles:
        raise HTTPException(403,"Your account does not have access to this workspace.")
    return current

async def form(request):
    values = await request.form(max_files=1,max_fields=100,max_part_size=64_000)
    token = values.get("csrf","")
    if not isinstance(token,str) or not hmac.compare_digest(token,request.state.csrf):
        await values.close()
        raise HTTPException(403,"Your session form expired. Refresh the page and try again.")
    return values

def val(f,key,maxlen=3000,required=True):
    v=f.get(key,"")
    if not isinstance(v,str): raise ValueError("Invalid form field.")
    v=v.strip()
    if required and not v: raise ValueError(f"Please complete {key.replace('_',' ')}.")
    if len(v)>maxlen: raise ValueError(f"{key.replace('_',' ').capitalize()} is too long.")
    return v

def msg(request): return request.query_params.get("message","")[:300]

@app.exception_handler(HTTPException)
async def http_error(request, exc):
    if exc.status_code == 401: return redirect("/login", exc.detail)
    return page(request,"Request error",page_title("Workspace",f"Error {exc.status_code}",str(exc.detail)) + '<a class="btn dark" href="/">Return home</a>',code=exc.status_code)

@app.exception_handler(404)
async def not_found(request,exc):
    return page(request,"Not found",page_title("Workspace","Page not found","That page may have moved.")+'<a class="btn dark" href="/">Back home</a>',code=404)

def get_job(job_id, active=False):
    with store.db() as c:
        row=c.execute("SELECT * FROM jobs WHERE id=?"+(" AND active=1" if active else ""), (job_id,)).fetchone()
    if not row: raise HTTPException(404,"This role is not available.")
    return row

def get_app(app_id):
    with store.db() as c:
        row=c.execute("""SELECT a.*,j.title,j.category,j.client_id,u.email
        FROM applications a JOIN jobs j ON j.id=a.job_id JOIN users u ON u.id=a.user_id WHERE a.id=?""",(app_id,)).fetchone()
    if not row: raise HTTPException(404,"Application not found.")
    return row

def accessible_app(request,app_id,staff_only=False):
    u=user(request)
    a=get_app(app_id)
    if u["role"] in ("hr","admin"): return a
    if not staff_only and u["role"]=="applicant" and a["user_id"]==u["id"]: return a
    raise HTTPException(403,"You cannot access this application.")

def list_jobs(active=False):
    with store.db() as c:
        return c.execute("SELECT * FROM jobs"+(" WHERE active=1" if active else "")+" ORDER BY id").fetchall()

def all_apps(where="",params=()):
    with store.db() as c:
        return c.execute("""SELECT a.*,j.title,j.category,u.email FROM applications a
        JOIN jobs j ON j.id=a.job_id JOIN users u ON u.id=a.user_id """+where+" ORDER BY a.created DESC,a.id DESC",params).fetchall()

def analysis(a): return json.loads(a["analysis"])

def job_grid(request,jobs):
    u=request.state.user
    def action(j):
        if u and u["role"]!="applicant": return f'<a class="btn secondary small" href="/jobs/{j["id"]}">View details ↗</a>'
        return f'<a class="btn dark small" href="/jobs/{j["id"]}">Explore role ↗</a>'
    return '<div class="jobs-grid">'+''.join(job_card(j,action(j)) for j in jobs)+'</div>' if jobs else empty("No open roles","New opportunities will appear here.")

@app.get("/")
async def home(request:Request):
    body="""<section class="hero"><div class="hero-inner"><div><div class="eyebrow"><span></span>Talent intelligence • Human-led recruitment</div><h1>Find the fit.<br> <em>Build the future.</em></h1><p>Byteworks.ai connects ambitious talent with modern engineering teams. Discover opportunities, share your skills and follow your application journey — all in one place.</p><div class="hero-buttons"><a class="btn primary" href="/jobs">Explore opportunities ↗</a><a class="btn ghost" href="/login">Open my workspace</a></div><div class="hero-proof"><span>Transparent skill analysis</span><span>Private resume uploads</span><span>Human-led review</span></div></div>
    <div class="hero-visual"><div class="preview"><div class="preview-top"><div><h3>Skill evidence overview</h3><small>Illustrative example • AI / ML Engineer</small></div><span class="badge green">Example</span></div><div class="preview-body"><div class="ring" style="--pct:84%"><div><strong>84%</strong><small>Evidence score</small></div></div><div><span class="eyebrow">Role alignment</span><h3>Review-ready insights.</h3><p>Identify relevant CV evidence and skills to discuss, without replacing human judgment.</p></div></div><div class="preview-row"><b>Python</b><span class="chip positive">Evidence found</span></div><div class="preview-row"><b>Machine Learning</b><span class="chip positive">Evidence found</span></div><div class="preview-row"><b>Deep Learning</b><span class="chip gap">Discuss</span></div></div><div class="preview-badge">✳ &nbsp; Human review first</div></div></div></section>
    <div class="trust-strip"><div class="trust-inner"><div><span>◎</span> Role-specific analysis</div><div><span>▦</span> Centralized recruitment pipeline</div><div><span>◇</span> Clear application status</div></div></div>
    <section class="section"><div class="section-head"><div><span class="eyebrow"><span></span>Find your next move</span><h2>Explore open roles.</h2><p>Join a team that values real skills and continuous growth.</p></div><a class="btn secondary" href="/jobs">All opportunities ↗</a></div>"""+job_grid(request,list_jobs(True))+"""</section>
    <section class="feature-band"><div class="section"><div class="section-head"><div><span class="eyebrow">Simple, thoughtful workflow</span><h2>From resume to next steps.</h2></div></div><div class="steps"><article class="step"><small>01 / APPLY</small><h3>Make your move</h3><p>Pick a role, share your basic information and upload your CV.</p></article><article class="step"><small>02 / ANALYZE</small><h3>Discover skill evidence</h3><p>See detected role-related skill concepts and areas worth discussing.</p></article><article class="step"><small>03 / REVIEW</small><h3>Stay in the loop</h3><p>HR verifies your CV and updates your status. Your dashboard keeps you informed.</p></article></div></div></section>"""
    return page(request,"Home",body,msg(request),landing=True)

@app.get("/privacy")
async def privacy(request:Request):
    return page(request,"Privacy & methodology",page_title("Trust & transparency","Privacy and methodology","How your information is handled in this application.")+'''<section class="panel text-content"><h2>Resume processing</h2><p>Resumes and basic application information remain in the server's SQLite database and private resume folder. Uploaded files are accessible only to the applicant and authorized HR/administration users; clients see aggregate status for their assigned roles.</p><h2>Transparent skill matching</h2><p>Local text extraction and alias matching identify explicit required-skill mentions. When the official all-MiniLM-L6-v2 model is installed, it encodes role-relevant technical CV fragments and the job brief on the local CPU. The combined evidence score weights semantic cosine at 60% and required-skill coverage at 40%. When the model is unavailable the interface labels the separate concept-based evidence score as a fallback and leaves semantic and overall AI match uncomputed. Contact/profile lines are filtered from semantic input where possible and the separate personal-information fields are not used for scoring. Only model weights are downloaded during explicit setup; resume analysis uses local files and does not call an external AI service. Scores are not predictions of job performance or proof of proficiency.</p><h2>Human review</h2><p>Applicants are never automatically accepted or rejected. HR must evaluate the actual CV, discuss skills, and decide status manually. This deployment is intended for a local demonstration; configure retention, backups, transport security, access policies and appropriate consent before collecting real applicant data.</p><h2>Data rights</h2><p>Contact the operator of your installation for account or record correction, export and deletion.</p></section>''')

@app.get("/jobs")
async def jobs(request:Request):
    return page(request,"Open roles",page_title("Careers","Find your opportunity","Explore engineering and operations roles, with transparent skill requirements.")+job_grid(request,list_jobs(True)),msg(request))

@app.get("/jobs/{job_id}")
async def job_detail(request:Request,job_id:int):
    j=get_job(job_id,True); u=request.state.user
    action = '<a class="btn primary" href="/login">Sign in to apply ↗</a> <a class="btn secondary" href="/register">Create applicant account</a>'
    if u and u["role"]=="applicant":
        with store.db() as c: prev=c.execute("SELECT id FROM applications WHERE user_id=? AND job_id=?",(u["id"],job_id)).fetchone()
        action=f'<a class="btn primary" href="/application/{prev["id"]}">View your application</a>' if prev else f'<a class="btn primary" href="/apply/{job_id}">Apply for this role ↗</a>'
    elif u: action='<a class="btn dark" href="/dashboard">Go to workspace</a>'
    body=page_title(j["category"],j["title"],j["description"],'<a class="btn secondary" href="/jobs">← All roles</a>')+f'<section class="panel"><div class="panel-heading"><h2>Required skill areas</h2><span class="badge green">Open</span></div>{chips(json.loads(j["required"]))}<p class="fine">Your resume will be compared to these skill concepts. Missing mentions may simply mean they are not documented, not that you lack the skill.</p><div class="form-actions">{action}</div></section>'
    return page(request,j["title"],body)

def auth_page(request,register=False,message="",error=False,code=200):
    name=field("Full name","name",placeholder="Your full name",extra='maxlength="100" autocomplete="name"') if register else ""
    title="Create your applicant account" if register else "Welcome back"
    action="/register" if register else "/login"
    link='<a class="link" href="/login">Already registered? Sign in</a>' if register else '<a class="link" href="/register">New applicant? Create an account</a>'
    body=f'<div class="auth"><aside class="auth-aside"><div class="eyebrow"><span></span>Byteworks.ai workspace</div><h1>Opportunity meets evidence.</h1><p>One connected workspace for applicants, HR teams, administrators and clients.</p><div class="hero-proof"><span>Private by design</span><span>Readable results</span></div></aside><section class="auth-card"><h2>{title}</h2><p>{"Register to apply for open positions." if register else "Sign in using your assigned account. Your role determines your workspace."}</p><form method="post" action="{action}">{csrf(request)}{name}{field("Email address","email","email","you@example.com",extra="maxlength=200 autocomplete=email")}{field("Password","password","password","At least 10 characters" if register else "Enter your password",extra=("minlength=10 maxlength=128 autocomplete=new-password" if register else "maxlength=128 autocomplete=current-password"))}<button class="btn dark block">{"Create account" if register else "Sign in"} ↗</button></form><p class="fine">{link}</p></section></div>'
    return page(request,title,body,message,error,code)

@app.get("/login")
async def login_page(request:Request):
    return redirect("/dashboard") if request.state.user else auth_page(request,message=msg(request))

@app.get("/register")
async def register_page(request:Request):
    return redirect("/dashboard") if request.state.user else auth_page(request,True)

# Simple per-process throttle for a local deployment. Add proxy-level rate limiting for production.
FAILURES={}
@app.post("/login")
async def login(request:Request):
    f=await form(request)
    try: email=val(f,"email",200).lower(); pw=val(f,"password",128)
    except ValueError as exc: return auth_page(request,message=str(exc),error=True,code=400)
    key=request.client.host if request.client else "local"
    now=time.time()
    recent=[t for t in FAILURES.get(key,[]) if now-t<300]
    if len(recent)>=10: return auth_page(request,message="Too many sign-in attempts. Try again in five minutes.",error=True,code=429)
    with store.db() as c:
        u=c.execute("SELECT * FROM users WHERE email=? AND active=1",(email,)).fetchone()
        if not u or not store.check_password(pw,u["password"]):
            FAILURES[key]=recent+[now]
            return auth_page(request,message="Email or password is incorrect.",error=True,code=401)
        t=secrets.token_urlsafe(32)
        if request.cookies.get("bw_session"): c.execute("DELETE FROM sessions WHERE token=?",(token_hash(request.cookies["bw_session"]),))
        c.execute("DELETE FROM sessions WHERE expires<=?",(int(now),))
        c.execute("INSERT INTO sessions VALUES(?,?,?)",(token_hash(t),u["id"],int(now)+SESSION_AGE))
    FAILURES.pop(key,None)
    res=redirect("/dashboard"); cookie(res,"bw_session",t); return res

@app.post("/register")
async def register(request:Request):
    f=await form(request)
    try:
        with store.db() as c: store.create_user(c,val(f,"name",100),val(f,"email",200),val(f,"password",128),"applicant")
    except (ValueError,sqlite3.IntegrityError) as exc:
        return auth_page(request,True,"Email is already registered." if isinstance(exc,sqlite3.IntegrityError) else str(exc),True,400)
    return redirect("/login","Account created. Sign in to continue.")

@app.post("/logout")
async def logout(request:Request):
    await form(request)
    t=request.cookies.get("bw_session")
    if t:
        with store.db() as c: c.execute("DELETE FROM sessions WHERE token=?",(token_hash(t),))
    res=redirect("/");res.delete_cookie("bw_session",path="/");return res

@app.get("/account")
async def account(request:Request):
    u=user(request)
    body=page_title("Account","Account settings","Manage your password and view your assigned account role.",'<a class="btn secondary" href="/dashboard">← Dashboard</a>')
    body+=f'<div class="split"><section class="panel"><h2>Your account</h2><div class="details" style="margin-top:18px"><div><small>Name</small><b>{e(u["name"])}</b></div><div><small>Email</small><b>{e(u["email"])}</b></div><div><small>Role</small><b>{e(u["role"])}</b></div></div></section><section class="panel"><h2 style="margin-bottom:18px">Change password</h2><form method="post" action="/account/password">{csrf(request)}{field("Current password","current","password",extra="maxlength=128 autocomplete=current-password")}{field("New password","new","password",extra="minlength=10 maxlength=128 autocomplete=new-password")}{field("Confirm new password","confirm","password",extra="minlength=10 maxlength=128 autocomplete=new-password")}<button class="btn dark">Change password</button></form><p class="fine">Changing your password signs out all active sessions.</p></section></div>'
    return page(request,"Account settings",body,msg(request))

@app.post("/account/password")
async def password_change(request:Request):
    u=user(request); f=await form(request)
    try:
        current=val(f,"current",128);new=val(f,"new",128);confirm=val(f,"confirm",128)
        if not store.check_password(current,u["password"]): raise ValueError("Current password is incorrect.")
        if len(new)<10: raise ValueError("New password must contain at least 10 characters.")
        if new!=confirm: raise ValueError("New passwords do not match.")
    except ValueError as exc: return redirect("/account",str(exc))
    with store.db() as c:
        c.execute("UPDATE users SET password=? WHERE id=?",(store.hash_password(new),u["id"]))
        c.execute("DELETE FROM sessions WHERE user_id=?",(u["id"],))
    response=redirect("/login","Password changed. Sign in with your new password.")
    response.delete_cookie("bw_session",path="/")
    return response

def apply_page(request,j,message="",error=False,code=200):
    u=user(request,"applicant")
    body=page_title("New application",f'Apply • {j["title"]}',"Tell us about yourself. We will analyze role-related CV evidence.",'<a class="btn secondary" href="/jobs">← Open roles</a>')+f'''<div class="wide-left"><section class="panel"><div class="panel-heading"><h2>Basic information</h2><span class="badge neutral">Applicant</span></div><form method="post" action="/apply/{j["id"]}" enctype="multipart/form-data">{csrf(request)}<div class="form-grid">{field("Full name","name",value=u["name"],extra='maxlength="100"')}{field("Phone number","phone","tel","e.g. +91 98765 43210",extra="maxlength=40")}{field("Education","education",placeholder="e.g. B.Tech in CSE",extra="maxlength=200")}{field("Experience","experience",placeholder="e.g. Student / 2 years",extra="maxlength=200")}{field("Location","location",placeholder="City, country",extra="maxlength=150")}</div><p class="fine">Account email: {e(u["email"])}</p><div class="field"><span>Resume (CV) *</span><input name="resume" type="file" accept=".pdf,.docx,.txt" required><small class="muted">PDF, DOCX or UTF-8 TXT • up to 5 MB • text-based documents only</small></div><label class="check"><input required type="checkbox" name="consent" value="yes">I agree to resume processing for this application and understand a human reviewer makes decisions.</label><button class="btn primary">Submit application ↗</button></form></section><aside><section class="panel"><span class="eyebrow">Role requirements</span><h2 style="margin:8px 0 14px">{e(j["title"])}</h2>{chips(json.loads(j["required"]))}<div class="callout" style="margin-top:18px">Your CV is checked for listed skill concepts. Mentioned skills are not proof of proficiency, and missing terms are not automatic rejection criteria.</div></section></aside></div>'''
    return page(request,"Apply",body,message,error,code)

@app.get("/apply/{job_id}")
async def apply_get(request:Request,job_id:int):
    u=user(request,"applicant"); j=get_job(job_id,True)
    with store.db() as c: prev=c.execute("SELECT id FROM applications WHERE user_id=? AND job_id=?",(u["id"],job_id)).fetchone()
    return redirect(f'/application/{prev["id"]}',"You already applied for this role.") if prev else apply_page(request,j)

@app.post("/apply/{job_id}")
async def apply_post(request:Request,job_id:int):
    u=user(request,"applicant");j=get_job(job_id,True);f=await form(request);path=None
    try:
        name=val(f,"name",100);phone=val(f,"phone",40);education=val(f,"education",200);experience=val(f,"experience",200);location=val(f,"location",150)
        if f.get("consent")!="yes": raise ValueError("Please confirm consent to process your resume.")
        upload=f.get("resume")
        if not isinstance(upload,UploadFile): raise ValueError("Upload a resume file.")
        filename=Path((upload.filename or "").replace("\\","/")).name[:180]
        content=await upload.read(MAX_BYTES+1)
        text=extract_text(content, filename)
        result=await run_in_threadpool(analyze_resume,text,json.loads(j["required"]),role_title=j["title"],role_description=j["description"],redact_terms=(name,phone,location))
        stored=secrets.token_hex(20)+Path(filename).suffix.lower()
        path=store.RESUMES/stored
        with store.db() as c:
            if not c.execute("SELECT 1 FROM jobs WHERE id=? AND active=1",(job_id,)).fetchone(): raise ValueError("This role is no longer open.")
            if c.execute("SELECT 1 FROM applications WHERE user_id=? AND job_id=?",(u["id"],job_id)).fetchone(): raise ValueError("You already applied for this role.")
            path.write_bytes(content)
            now=store.now()
            aid=c.execute("INSERT INTO applications(user_id,job_id,name,phone,education,experience,location,resume_file,resume_name,analysis,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (u["id"],job_id,name,phone,education,experience,location,stored,filename,json.dumps(result),now,now)).lastrowid
            c.execute("INSERT INTO history(application_id,actor_id,status,message,created) VALUES(?,?,?,?,?)",(aid,u["id"],"Submitted","Application received.",now))
        return redirect(f"/application/{aid}","Application submitted successfully.")
    except (ValueError,sqlite3.IntegrityError,OSError) as exc:
        if path: path.unlink(missing_ok=True)
        return apply_page(request,j,str(exc) if isinstance(exc,ValueError) else "Unable to save application. Please try again.",True,400)
    finally:
        await f.close()

def apps_table(rows, staff=False):
    if not rows: return empty("No applications yet","Applications appear here after a resume is submitted.",'<a class="btn secondary" href="/jobs">Explore roles</a>' if not staff else "")
    lines=[]
    for a in rows:
        r=analysis(a)
        candidate=f'<td><b>{e(a["name"])}</b><small>{e(a["email"])}</small></td>' if staff else ""
        score_kind="MiniLM overall" if r.get("semantic_available") else "Fallback evidence"
        evidence=score(r["score"])+f'<span class="skill-count">{score_kind}</span>'
        if staff:
            sem=f'{r["semantic_match"]:g}%' if r.get("semantic_available") else "N/A"
            gap=r.get("gap",round(100-r["coverage"],1))
            evidence+=f'<span class="skill-count">Semantic: {e(sem)} • Skill: {r["coverage"]:g}% • Gap: {gap:g}%</span><span class="skill-count">{len(r["matched"])}/{len(r["required"])} matched • {len(r["missing"])} gaps</span>' 
        action="Analyze CV" if staff and a["status"]=="Submitted" else ("Review skills" if staff else "Details")
        lines.append(f'<tr>{candidate}<td><b>{e(a["title"])}</b><small>BW-{a["id"]:04}</small></td><td>{status(a["status"])}</td><td>{evidence}</td><td>{date(a["created"])}</td><td><a class="btn secondary small" href="/application/{a["id"]}">{action} ↗</a></td></tr>')
    return '<div class="table-scroll"><table><thead><tr>'+('<th>Candidate</th>' if staff else '')+'<th>Role</th><th>Status</th><th>Evidence</th><th>Submitted</th><th>Action</th></tr></thead><tbody>'+''.join(lines)+'</tbody></table></div>'

@app.get("/dashboard")
async def dashboard(request:Request):
    u=user(request)
    if u["role"]=="applicant":
        rows=all_apps("WHERE a.user_id=?",(u["id"],))
        body=page_title("Applicant workspace",f'Welcome, {u["name"].split()[0]}.',"Track all your applications, view evidence and stay informed.",'<a class="btn primary" href="/jobs">Find a role ↗</a>')
        body+='<div class="metrics">'+metric("Applications",len(rows),"Total submitted","▦")+metric("Shortlisted",sum(a["status"]=="Shortlisted" for a in rows),"Ready for interview","◎")+metric("Interviews",sum(a["status"]=="Interview" for a in rows),"Current status","◇")+metric("Selected",sum(a["status"]=="Selected" for a in rows),"Current status","✓")+'</div>'
        with store.db() as c:
            invites=c.execute("""SELECT i.*,a.id aid,j.title FROM interviews i JOIN applications a ON a.id=i.application_id JOIN jobs j ON j.id=a.job_id WHERE a.user_id=? AND a.status='Interview' AND i.rsvp!='Cancelled' ORDER BY i.starts_at""",(u["id"],)).fetchall()
        if invites:
            body+='<section class="panel"><div class="panel-heading"><h2>Interview invitations</h2><span class="badge amber">'+str(sum(i["rsvp"]=="Pending" for i in invites))+' awaiting response</span></div><div class="invitation-list">'+''.join(f'<article class="invitation-row"><div><b>{e(i["title"])}</b><p>{e(recruitment.slot_label(i["starts_at"]))} • {e(i["mode"])}</p><small>Response: {e(i["rsvp"])}</small></div><a class="btn primary small" href="/application/{i["aid"]}#interview">View invitation ↗</a></article>' for i in invites)+'</div></section>'
        body+='<section class="panel"><div class="panel-heading"><div><span class="eyebrow">My pipeline</span><h2>Applications</h2></div></div>'+apps_table(rows)+'</section><section class="panel"><h2>What happens next?</h2><p style="margin-top:10px">HR reviews your uploaded resume, verifies supporting evidence and communicates updates through your application timeline. Your skill score is informational only.</p></section>'
    elif u["role"]=="client":
        with store.db() as c:
            assigned=c.execute("SELECT * FROM jobs WHERE client_id=? ORDER BY id",(u["id"],)).fetchall()
        rows=all_apps("WHERE j.client_id=?",(u["id"],))
        body=page_title("Client workspace",f'Welcome, {u["name"].split()[0]}.',"Monitor aggregate recruitment status for your assigned roles.")
        body+='<div class="metrics">'+metric("Assigned roles",len(assigned),"Your portfolio","▦")+metric("Applications",len(rows),"Across assigned roles","◎")+metric("Interviews",sum(a["status"]=="Interview" for a in rows),"Current pipeline","◇")+metric("Selected",sum(a["status"]=="Selected" for a in rows),"Current pipeline","✓")+'</div>'
        body+=dashboard_charts(rows,assigned,store.STATUSES)
        body+='<section class="panel"><h2>Assigned roles</h2>'+(''.join(f'<div class="admin-row"><div><b>{e(j["title"])}</b><p>{e(j["category"])}</p></div><span class="badge neutral">{sum(a["job_id"]==j["id"] for a in rows)} applications</span></div>' for j in assigned) or empty("No assigned roles","Ask your administrator to assign a role."))+'<p class="fine">Client access is aggregate only. Candidate details and CVs are private.</p></section>'
    else:
        rows=all_apps(); active=list_jobs(True); alljobs=list_jobs()
        body=page_title("HR & recruitment" if u["role"]=="hr" else "Administration workspace",f'Good to see you, {u["name"].split()[0]}.',"Monitor your recruitment pipeline and review CV evidence.",'<a class="btn primary" href="/review">Review applications ↗</a>')
        body+='<div class="metrics">'+metric("Applications",len(rows),"All roles","▦")+metric("Shortlisted",sum(a["status"]=="Shortlisted" for a in rows),"Ready for interview calls","✳")+metric("CVs verified",sum(a["verified"] for a in rows),"Manually confirmed","✓")+metric("Interviews",sum(a["status"]=="Interview" for a in rows),"Interview stage","◎")+'</div>'
        with store.db() as c:
            pending=c.execute("""SELECT i.*,a.name,a.id aid,j.title FROM interviews i JOIN applications a ON a.id=i.application_id JOIN jobs j ON j.id=a.job_id WHERE a.status='Interview' AND i.rsvp!='Cancelled' ORDER BY i.starts_at LIMIT 8""").fetchall()
        if pending:
            body+='<section class="panel"><div class="panel-heading"><h2>Interview calls</h2><a class="link" href="/review?status=Interview">View interview pipeline</a></div><div class="invitation-list">'+''.join(f'<article class="invitation-row"><div><b>{e(i["name"])} · {e(i["title"])}</b><p>{e(recruitment.slot_label(i["starts_at"]))} • {e(i["mode"])}</p><small>Response: {e(i["rsvp"])}</small></div><a class="btn secondary small" href="/application/{i["aid"]}#interview">Manage interview ↗</a></article>' for i in pending)+'</div></section>'
        ai_count=sum(bool(analysis(a).get("semantic_available")) for a in rows)
        body+=f'<section class="panel ai-runtime"><div class="panel-heading"><div><span class="eyebrow">Semantic engine</span><h2>all-MiniLM-L6-v2</h2></div><span class="badge {"green" if minilm.model_files_present() else "amber"}">{"Local model files found" if minilm.model_files_present() else "Model setup required"}</span></div><p><b>{ai_count} / {len(rows)}</b> applications have a real MiniLM semantic result. Open a CV and reanalyze it to update earlier evidence-only records. Scores are never used to make automatic hiring decisions.</p></section>'
        body+=dashboard_charts(rows,alljobs,store.STATUSES)
        gaps={}
        for a in rows:
            for skill in analysis(a)["missing"]: gaps[skill]=gaps.get(skill,0)+1
        ordered=sorted(gaps.items(),key=lambda kv:(-kv[1],kv[0]))[:8]
        maxgap=max([1,*gaps.values()])
        gapbars=''.join(f'<div class="chart-row"><span>{e(skill)}</span><div class="chart-track gold"><i style="width:{count/maxgap*100}%"></i></div><b>{count}</b></div>' for skill,count in ordered)
        body+='<section class="panel"><div class="panel-heading"><div><span class="eyebrow">Skill evidence</span><h2>Most frequent missing mentions</h2></div></div>'+('<div class="chart">'+gapbars+'</div>' if gapbars else empty("No missing skill mentions","This chart updates when resumes are submitted."))+'<p class="fine">Counts reflect missing mentions in CVs against submitted role requirements, not actual proficiency gaps.</p></section>' 
        body+='<section class="panel"><div class="panel-heading"><div><span class="eyebrow">Latest activity</span><h2>Recent applications</h2></div><a class="link" href="/review">View all</a></div>'+apps_table(rows[:6],True)+'</section>'
        if u["role"]=="admin": body+='<section class="panel"><h2>Administration</h2><p style="margin:10px 0">Manage staff accounts, roles, client assignments and open positions.</p><a class="btn dark" href="/admin">Manage workspace ↗</a></section>'
    return page(request,"Dashboard",body,msg(request))

@app.get("/review")
async def review(request:Request):
    user(request,"hr","admin")
    jobs=list_jobs(); role=request.query_params.get("job",""); stage=request.query_params.get("status",""); order=request.query_params.get("sort","evidence" if role.isdigit() else "recent")
    rows=all_apps()
    if role.isdigit(): rows=[a for a in rows if str(a["job_id"])==role]
    if stage in store.STATUSES: rows=[a for a in rows if a["status"]==stage]
    # Score comparison is role-specific, not across unrelated jobs.
    if order=="evidence" and role.isdigit():
        # Keep model-derived and fallback scores in separate groups; never
        # compare numerically across different scoring methods or snapshots.
        def sort_key(a):
            r=analysis(a)
            return (str(r.get("method","legacy")),json.dumps(r["required"]),r.get("role_description",""),-r["score"])
        rows=sorted(rows,key=sort_key)
    body=page_title("Review queue","Applications","Analyze each CV against the role, verify all skill evidence, shortlist and invite candidates.",'<a class="btn secondary" href="/dashboard">← Dashboard</a>')
    body+='<section class="panel"><div class="panel-heading"><h2>Candidate pipeline</h2><span class="badge neutral">'+str(len(rows))+' results</span></div><form class="filter" method="get" action="/review">'+select("Role","job",[("","All roles")]+[(j["id"],j["title"]) for j in jobs],role,False)+select("Status","status",[("","All stages")]+[(s,s) for s in store.STATUSES],stage,False)+select("Sort","sort",[("recent","Newest first"),("evidence","Evidence (single role)")],order,False)+'<button class="btn dark">Filter</button><a class="btn secondary" href="/review">Reset</a></form><p class="fine" style="margin-bottom:12px">Select one role to compare role-specific evidence. Score ordering groups methods and role snapshots separately: MiniLM overall matches and fallback scores are not directly compared. Open Analyze CV to review skills, select for interview and send an invitation. Scores never change applications automatically.</p>'+apps_table(rows,True)+'</section>'
    return page(request,"Review queue",body,msg(request))

@app.get("/application/{app_id}")
async def application(request:Request,app_id:int):
    a=accessible_app(request,app_id); u=request.state.user; staff=u["role"] in ("hr","admin"); r=analysis(a)
    with store.db() as c:
        history=c.execute("SELECT * FROM history WHERE application_id=? ORDER BY id DESC",(app_id,)).fetchall()
        review=c.execute("SELECT * FROM skill_reviews WHERE application_id=?",(app_id,)).fetchone() if staff else None
        invite=c.execute("SELECT * FROM interviews WHERE application_id=?",(app_id,)).fetchone()
        valid=recruitment.review_valid(c,a) if staff else False
    details=''.join(f'<div><small>{e(k)}</small><b>{e(v)}</b></div>' for k,v in [("Name",a["name"]),("Email",a["email"]),("Phone",a["phone"]),("Education",a["education"]),("Experience",a["experience"]),("Location",a["location"])])
    body=page_title(f'Application BW-{app_id:04}',a["title"],f'Submitted {date(a["created"])} • {a["name"]}', '<a class="btn secondary" href="/review">← Review queue</a>' if staff else '<a class="btn secondary" href="/dashboard">← Dashboard</a>')
    if staff: body+=pipeline(a,valid,invite)
    body+='<div class="wide-left"><div>'
    if not staff and invite: body+=invitation_panel(request,a,invite,staff=False)
    body+=analysis_panel(r)
    if staff: body+=evidence_review(request,a,r,review,valid)
    body+=f'<section class="panel"><div class="panel-heading"><h2>Applicant information</h2></div><div class="details">{details}</div><div class="form-actions"><a class="btn secondary" href="/application/{app_id}/resume">Download CV ↓</a><a class="btn secondary" href="/application/{app_id}/report">Download report ↓</a></div><p class="fine">Resume: {e(a["resume_name"])}</p></section></div><aside>'
    body+=f'<section class="panel"><div class="panel-heading"><h2>Application status</h2>{status(a["status"])}</div><div class="callout">CV verification: <b>{"Verified by HR" if a["verified"] else "Pending verification"}</b></div>'
    if a["status"]=="Shortlisted": body+='<p class="review-intro">HR has shortlisted this candidate. An interview invitation will appear here when scheduled.</p>'
    if a["public_note"]: body+=f'<p class="preserve">{e(a["public_note"])}</p>'
    if not staff and a["status"] in ("Submitted","Under review","Shortlisted","Interview"):
        body+=f'<form method="post" action="/application/{app_id}/withdraw" class="form-actions">{csrf(request)}<label class="check"><input type="checkbox" name="confirm" required value="yes">Confirm withdrawal</label><button class="btn danger small">Withdraw application</button></form>'
    body+='</section>'
    if staff:
        body+=invitation_panel(request,a,invite,True)
        body+=schedule_panel(request,a,invite,valid)
        body+=decision_panel(request,a,invite,valid)
    body+='<section class="panel"><div class="panel-heading"><h2>Timeline</h2></div><div class="timeline">'+''.join(f'<div class="timeline-item"><b>{e(h["status"])}</b><br><small>{date(h["created"])}</small><p>{e(h["message"])}</p></div>' for h in history)+'</div></section></aside></div>'
    return page(request,"Application",body,msg(request))

def revision_value(f):
    raw=val(f,"revision",12)
    if not raw.isdigit(): raise ValueError("Invalid invitation revision.")
    return int(raw)

@app.post("/application/{app_id}/reanalyze")
async def reanalyze(request:Request,app_id:int):
    u=user(request,"hr","admin"); a=accessible_app(request,app_id,True); await form(request)
    try:
        recruitment.assert_active(a)
        previous=analysis(a)
        with (store.RESUMES/a["resume_file"]).open("rb") as file:
            raw=file.read(MAX_BYTES+1)
        # Compare the same role requirement snapshot that applied on submission.
        job=get_job(a["job_id"])
        result=await run_in_threadpool(analyze_resume,extract_text(raw,a["resume_name"]),previous["required"],
            role_title=previous.get("role_title") or job["title"],
            role_description=previous.get("role_description") or job["description"],
            redact_terms=(a["name"],a["phone"],a["location"]))
        with store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            changed=recruitment.replace_analysis(c,app_id,u["id"],result,recruitment.digest(previous),store.now())
    except (ValueError,OSError) as exc:
        raise HTTPException(400,str(exc) if isinstance(exc,ValueError) else "The original resume is unavailable.")
    return redirect(f"/application/{app_id}","Skill analysis refreshed; review the new evidence." if changed else "CV reanalyzed. Skill evidence is unchanged.")

@app.post("/application/{app_id}/review")
async def update_review(request:Request,app_id:int):
    u=user(request,"hr","admin");accessible_app(request,app_id,True); f=await form(request)
    try:
        action=val(f,"action",40);note=val(f,"note",3000);public=val(f,"public_note",3000,False);fingerprint=val(f,"fingerprint",64)
        if f.get("verified")!="yes": raise ValueError("Confirm you opened the original CV and reviewed the required skills.")
        reviewed=[v for v in f.getlist("reviewed_skill") if isinstance(v,str)]
        with store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            stage=recruitment.save_review(c,app_id,u["id"],action,reviewed,note,public,fingerprint,store.now())
    except ValueError as exc: raise HTTPException(400,str(exc))
    return redirect(f"/application/{app_id}","Candidate shortlisted. You can now call them for an interview." if action=="shortlist" else "Skill evidence review saved.")

@app.post("/application/{app_id}/interview")
async def invite_interview(request:Request,app_id:int):
    u=user(request,"hr","admin");accessible_app(request,app_id,True); f=await form(request)
    try:
        slot=recruitment.parse_slot(val(f,"local_start",30),val(f,"offset",6))
        mode=val(f,"mode",20);details=val(f,"details",2000);message=val(f,"message",3000,False);revision=revision_value(f)
        with store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            recruitment.schedule(c,app_id,u["id"],slot,mode,details,message,revision,store.now())
    except ValueError as exc: raise HTTPException(400,str(exc))
    return redirect(f"/application/{app_id}","Interview invitation sent to the applicant's dashboard.")

@app.post("/application/{app_id}/rsvp")
async def rsvp(request:Request,app_id:int):
    u=user(request,"applicant");accessible_app(request,app_id); f=await form(request)
    try:
        response=val(f,"response",20);revision=revision_value(f)
        with store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            recruitment.respond(c,app_id,u["id"],response,revision,store.now())
    except ValueError as exc: raise HTTPException(400,str(exc))
    return redirect(f"/application/{app_id}","Your interview response has been shared with HR.")

@app.post("/application/{app_id}/cancel-interview")
async def cancel_interview(request:Request,app_id:int):
    u=user(request,"hr","admin");accessible_app(request,app_id,True); f=await form(request)
    try:
        with store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            recruitment.cancel(c,app_id,u["id"],revision_value(f),store.now())
    except ValueError as exc: raise HTTPException(400,str(exc))
    return redirect(f"/application/{app_id}","Interview cancelled. The candidate remains shortlisted.")

@app.post("/application/{app_id}/decision")
async def record_decision(request:Request,app_id:int):
    u=user(request,"hr","admin");accessible_app(request,app_id,True); f=await form(request)
    try:
        action=val(f,"action",40);feedback=val(f,"feedback",3000);public=val(f,"public_note",3000,False)
        if action in ("select","not_select_interview") and f.get("attended")!="yes":
            raise ValueError("Confirm the interview actually took place.")
        with store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            stage=recruitment.decide(c,app_id,u["id"],action,feedback,public,store.now())
    except ValueError as exc: raise HTTPException(400,str(exc))
    return redirect(f"/application/{app_id}","Recruitment outcome recorded: "+stage+".")

@app.post("/application/{app_id}/withdraw")
async def withdraw(request:Request,app_id:int):
    u=user(request,"applicant"); a=accessible_app(request,app_id); f=await form(request)
    if f.get("confirm")!="yes": raise HTTPException(400,"Please confirm withdrawal.")
    now=store.now()
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        changed=c.execute("UPDATE applications SET status='Withdrawn',updated=? WHERE id=? AND status IN ('Submitted','Under review','Shortlisted','Interview')",(now,app_id))
        if not changed.rowcount: raise HTTPException(400,"This application can no longer be withdrawn.")
        c.execute("UPDATE interviews SET rsvp='Cancelled',updated=? WHERE application_id=? AND completed_at=''",(now,app_id))
        c.execute("INSERT INTO history(application_id,actor_id,status,message,created) VALUES(?,?,?,?,?)",(app_id,u["id"],"Withdrawn","Applicant withdrew the application.",now))
    return redirect(f"/application/{app_id}","Application withdrawn.")

@app.get("/application/{app_id}/resume")
async def download_resume(request:Request,app_id:int):
    a=accessible_app(request,app_id)
    path=store.RESUMES/a["resume_file"]
    if not path.is_file(): raise HTTPException(404,"Resume file not found.")
    return FileResponse(path,filename=a["resume_name"],media_type="application/octet-stream")

@app.get("/application/{app_id}/report")
async def report(request:Request,app_id:int):
    a=accessible_app(request,app_id)
    return Response(generate_report(a,analysis(a)),media_type="application/pdf",headers={"Content-Disposition":f'attachment; filename="byteworks-review-{app_id}.pdf"'})

def admin_page(request,message="",error=False,code=200):
    u=user(request,"admin")
    with store.db() as c:
        users=c.execute("SELECT id,name,email,role,active FROM users ORDER BY id").fetchall()
    clients=[x for x in users if x["role"]=="client" and x["active"]]
    accounts=''.join(f'<tr><td><b>{e(x["name"])}</b><small>{e(x["email"])}</small></td><td><span class="badge neutral">{e(x["role"])}</span></td><td><span class="badge {"green" if x["active"] else "rose"}">{"Active" if x["active"] else "Disabled"}</span></td><td><form method="post" action="/admin/user/{x["id"]}/toggle">{csrf(request)}<button class="btn secondary small" {"disabled" if x["id"]==u["id"] else ""}>{"Disable" if x["active"] else "Enable"}</button></form></td></tr>' for x in users)
    projects=''.join(f'<div class="admin-row"><div><b>{e(j["title"])}</b><p>{"Open" if j["active"] else "Closed"} • {len(json.loads(j["required"]))} skill areas</p></div><a class="btn secondary small" href="/admin/job/{j["id"]}">Edit role ↗</a></div>' for j in list_jobs())
    body=page_title("Administrator controls","Manage workspace","Control account access, job descriptions, skill requirements and client assignments.",'<a class="btn secondary" href="/dashboard">← Dashboard</a>')
    body+=f'<div class="split"><section class="panel"><div class="panel-heading"><h2>Create account</h2></div><form method="post" action="/admin/user">{csrf(request)}{field("Full name","name",extra="maxlength=100")}{field("Email","email","email",extra="maxlength=200")}{field("Initial password","password","password",extra="minlength=10 maxlength=128")}{select("Account role","role",[(r,r.upper()) for r in store.ROLES],"hr")}<button class="btn primary">Create account</button></form><p class="fine">Only administrators can provision HR, client and administrator accounts.</p></section><section class="panel"><div class="panel-heading"><h2>Development roles</h2><a class="btn dark small" href="/admin/job/new">+ New role</a></div>{projects}</section></div>'
    body+='<section class="panel"><div class="panel-heading"><h2>Users</h2><span class="badge neutral">'+str(len(users))+' accounts</span></div><div class="table-scroll"><table><thead><tr><th>User</th><th>Role</th><th>Access</th><th>Action</th></tr></thead><tbody>'+accounts+'</tbody></table></div></section>'
    return page(request,"Administration",body,message,error,code)

@app.get("/admin")
async def admin(request:Request): return admin_page(request,msg(request))

@app.post("/admin/user")
async def admin_create_user(request:Request):
    user(request,"admin"); f=await form(request)
    try:
        with store.db() as c: store.create_user(c,val(f,"name",100),val(f,"email",200),val(f,"password",128),val(f,"role",30))
    except (ValueError,sqlite3.IntegrityError) as exc: return admin_page(request,"Email is already registered." if isinstance(exc,sqlite3.IntegrityError) else str(exc),True,400)
    return redirect("/admin","Account created.")

@app.post("/admin/user/{uid}/toggle")
async def admin_toggle_user(request:Request,uid:int):
    u=user(request,"admin");await form(request)
    if uid==u["id"]: raise HTTPException(400,"You cannot disable your own account.")
    with store.db() as c:
        changed=c.execute("UPDATE users SET active=1-active WHERE id=?",(uid,))
        if not changed.rowcount: raise HTTPException(404,"Account not found.")
        c.execute("DELETE FROM sessions WHERE user_id=?",(uid,))
    return redirect("/admin","Account access updated.")

def job_editor(request,j=None,message="",error=False,code=200):
    user(request,"admin")
    with store.db() as c: clients=c.execute("SELECT id,name,email FROM users WHERE role='client' AND active=1 ORDER BY name").fetchall()
    required=json.loads(j["required"]) if j else []
    catalog=load_skills()
    skills=''.join(f'<label class="check"><input type="checkbox" name="skills" value="{e(s)}" {"checked" if s in required else ""}>{e(s)}</label>' for s in catalog)
    endpoint=f'/admin/job/{j["id"]}' if j else '/admin/job/new'
    body=page_title("Administrative controls","Edit development role" if j else "Create development role","Existing applications keep the requirements and analysis captured at submission.",'<a class="btn secondary" href="/admin">← Administration</a>')
    body+=f'<section class="panel"><form method="post" action="{endpoint}">{csrf(request)}<div class="form-grid">{field("Role title","title",value=j["title"] if j else "",extra="maxlength=120")}{field("Category","category",value=j["category"] if j else "",extra="maxlength=100")}</div>{textarea("Description","description",j["description"] if j else "",required=True)}{select("Assigned client","client_id",[("","No client")]+[(c["id"],c["name"]+" • "+c["email"]) for c in clients],j["client_id"] if j else "",False)}<label class="check"><input type="checkbox" name="active" value="yes" {"checked" if not j or j["active"] else ""}>Accept applications for this role</label><h3 style="margin:20px 0 13px">Required skill concepts</h3><div class="form-grid">{skills}</div><button class="btn primary">Save role</button></form></section>'
    return page(request,"Job editor",body,message,error,code)

@app.get("/admin/job/new")
async def new_job(request:Request): return job_editor(request)

@app.get("/admin/job/{jid}")
async def edit_job(request:Request,jid:int): return job_editor(request,get_job(jid))

async def save_job(request,j=None):
    user(request,"admin");f=await form(request)
    try:
        t=val(f,"title",120);cat=val(f,"category",100);desc=val(f,"description",3000)
        req=list(dict.fromkeys(f.getlist("skills")))
        if not req or any(s not in load_skills() for s in req): raise ValueError("Choose at least one valid skill concept.")
        client=val(f,"client_id",30,False);client_id=int(client) if client else None
        active=int(f.get("active")=="yes")
        with store.db() as c:
            if client_id and not c.execute("SELECT 1 FROM users WHERE id=? AND role='client' AND active=1",(client_id,)).fetchone(): raise ValueError("Invalid client account.")
            if j: c.execute("UPDATE jobs SET title=?,category=?,description=?,required=?,active=?,client_id=? WHERE id=?",(t,cat,desc,json.dumps(req),active,client_id,j["id"]))
            else: c.execute("INSERT INTO jobs(title,category,description,required,active,client_id) VALUES(?,?,?,?,?,?)",(t,cat,desc,json.dumps(req),active,client_id))
    except (ValueError,TypeError) as exc: return job_editor(request,j,str(exc),True,400)
    return redirect("/admin","Role saved.")

@app.post("/admin/job/new")
async def save_new_job(request:Request): return await save_job(request)

@app.post("/admin/job/{jid}")
async def save_existing_job(request:Request,jid:int): return await save_job(request,get_job(jid))

def seed_demo():
    """Explicit opt-in synthetic accounts and cases only."""
    store.init()
    demo=[
        ("Demo Administrator","admin@byteworks.ai","admin"),
        ("Demo HR","hr@byteworks.ai","hr"),
        ("Demo Applicant","applicant@byteworks.ai","applicant"),
        ("Demo Client","client@byteworks.ai","client"),
    ]
    with store.db() as c:
        ids={}
        for name,email,role in demo:
            existing=c.execute("SELECT id,role FROM users WHERE email=?",(email,)).fetchone()
            if existing:
                if existing["role"]!=role: raise ValueError("A demo email exists with an unexpected role.")
                ids[role]=existing["id"]
            else: ids[role]=store.create_user(c,name,email,"DemoPass2026!",role)
        # Assign first role if not already assigned to another client.
        j=c.execute("SELECT * FROM jobs WHERE category='AI & Machine Learning' ORDER BY id LIMIT 1").fetchone()
        if j:
            c.execute("UPDATE jobs SET client_id=? WHERE id=? AND client_id IS NULL",(ids["client"],j["id"]))
            if not c.execute("SELECT 1 FROM applications WHERE user_id=? AND job_id=?",(ids["applicant"],j["id"])).fetchone():
                text="Synthetic demo resume. Skills: Python, SQL, machine learning, pandas, Git. Sample experience only."
                stored=secrets.token_hex(20)+".txt";(store.RESUMES/stored).write_text(text,encoding="utf-8")
                r=analyze_resume(text,json.loads(j["required"]),role_title=j["title"],role_description=j["description"],redact_terms=("Demo Applicant","Demo city"));now=store.now()
                aid=c.execute("INSERT INTO applications(user_id,job_id,name,phone,education,experience,location,resume_file,resume_name,analysis,created,updated,status,verified,public_note) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (ids["applicant"],j["id"],"Demo Applicant","0000000000","B.Tech (sample)","Sample experience","Demo city",stored,"demo-resume.txt",json.dumps(r),now,now,"Under review",0,"We are reviewing your application.")).lastrowid
                c.execute("INSERT INTO history(application_id,actor_id,status,message,created) VALUES(?,?,?,?,?)",(aid,ids["applicant"],"Submitted","Synthetic demo application received.",now))
                c.execute("INSERT INTO history(application_id,actor_id,status,message,created) VALUES(?,?,?,?,?)",(aid,ids["hr"],"Under review","Synthetic demo review.",now))
        examples=[
            ("Sample Candidate A","Software Management","Agile, Scrum, SDLC, Jira, testing","Under review",0),
            ("Sample Candidate B","DevOps Engineer","Docker, Kubernetes, Linux, AWS, Git, CI/CD","Submitted",0),
            ("Sample Candidate C","Software Troubleshooter","Linux, debugging, networking, technical support","Under review",0),
            ("Sample Candidate D","AI / ML Engineer","Python, SQL, ML, deep learning, pandas, Git","Submitted",0),
            ("Sample Candidate E","DevOps Engineer","Linux, Terraform, Docker","Under review",0),
        ]
        for index,(name,title,skills,stage,verified) in enumerate(examples,1):
            email=f"synthetic-{index}@example.invalid"
            existing=c.execute("SELECT id FROM users WHERE email=?",(email,)).fetchone()
            if existing: continue
            job=c.execute("SELECT * FROM jobs WHERE title=? ORDER BY id LIMIT 1",(title,)).fetchone()
            if not job: continue
            uid=store.create_user(c,name,email,secrets.token_urlsafe(24),"applicant")
            text=f"Synthetic resume for demonstration. Skills: {skills}."
            stored=secrets.token_hex(20)+".txt"
            (store.RESUMES/stored).write_text(text,encoding="utf-8")
            result=analyze_resume(text,json.loads(job["required"]),role_title=job["title"],role_description=job["description"],redact_terms=(name,"Demo location")); now=store.now()
            aid=c.execute("INSERT INTO applications(user_id,job_id,name,phone,education,experience,location,resume_file,resume_name,analysis,created,updated,status,verified) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (uid,job["id"],name,"0000000000","Synthetic education","Synthetic experience","Demo location",stored,"synthetic-resume.txt",json.dumps(result),now,now,stage,verified)).lastrowid
            c.execute("INSERT INTO history(application_id,actor_id,status,message,created) VALUES(?,?,?,?,?)",(aid,uid,"Submitted","Synthetic demo application.",now))
            if stage!="Submitted":
                c.execute("INSERT INTO history(application_id,actor_id,status,message,created) VALUES(?,?,?,?,?)",(aid,ids["hr"],stage,"Synthetic demo status.",now))
    print("Demo accounts ready. Four named demo account passwords: DemoPass2026!")

def main():
    parser=argparse.ArgumentParser(description="Byteworks.ai recruitment workspace")
    parser.add_argument("command",nargs="?",choices=["run","init","demo","model-setup"],default="run")
    parser.add_argument("--admin-email",default="admin@byteworks.ai")
    parser.add_argument("--admin-name",default="Administrator")
    parser.add_argument("--host",default="127.0.0.1")
    parser.add_argument("--port",type=int,default=8000)
    args=parser.parse_args()
    store.init()
    if args.command=="model-setup":
        print("Preparing official all-MiniLM-L6-v2 for local CPU inference. The first download requires internet.")
        try:
            target=minilm.setup_model()
        except minilm.ModelUnavailable as exc:
            print("Model setup failed:",exc)
            parser.exit(1)
        print("MiniLM model ready:",target)
    elif args.command=="init":
        password=os.environ.get("BYTEWORKS_ADMIN_PASSWORD") or getpass.getpass("New administrator password (10+ chars): ")
        with store.db() as c:
            store.create_user(c,args.admin_name,args.admin_email,password,"admin")
        print("Administrator account created.")
    elif args.command=="demo": seed_demo()
    else:
        import uvicorn
        uvicorn.run(app,host=args.host,port=args.port)
if __name__=="__main__": main()
