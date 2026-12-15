"""Server-rendered HTML helpers. All dynamic strings must pass through e()."""
from html import escape
from datetime import datetime
import json

def e(value):
    return escape(str(value if value is not None else ""), quote=True)

def csrf(request):
    return f'<input type="hidden" name="csrf" value="{e(request.state.csrf)}">'

def date(value):
    try: return datetime.fromisoformat(value).strftime("%d %b %Y")
    except (ValueError, TypeError): return e(value)

def status(value):
    klass = {"Submitted":"neutral","Under review":"amber","Shortlisted":"green","Interview":"violet","Selected":"green","Not selected":"rose","Withdrawn":"neutral"}.get(value, "neutral")
    return f'<span class="badge {klass}"><span class="dot"></span>{e(value)}</span>'

def score(value):
    n = max(0, min(100, float(value)))
    return f'<div class="score"><strong>{n:g}%</strong><span class="track"><span style="width:{n}%"></span></span></div>'

def chips(items, style=""):
    return '<div class="chips">' + "".join(f'<span class="chip {style}">{e(x)}</span>' for x in items) + '</div>' if items else '<span class="muted">None detected</span>'

def metric(label, val, sub="", icon="◆"):
    return f'<article class="metric"><span class="metric-icon">{icon}</span><p>{e(label)}</p><strong>{e(val)}</strong><small>{e(sub)}</small></article>'

def notice(message, kind=""):
    return f'<div class="notice {e(kind)}" role="status">{e(message)}</div>' if message else ""

def header(request):
    u = request.state.user
    nav = '<a href="/jobs">Explore roles</a>'
    if u:
        nav += '<a href="/dashboard">Workspace</a>'
        if u["role"] == "admin": nav += '<a href="/admin">Administration</a>'
        if u["role"] == "hr" or u["role"] == "admin": nav += '<a href="/review">Recruitment</a>'
        controls = f'<a href="/account" class="user-pill" title="Account settings"><span class="avatar">{e(u["name"][:1].upper())}</span><span>{e(u["name"])}<small>{e(u["role"].upper())}</small></span></a><form method="post" action="/logout">{csrf(request)}<button class="btn ghost small">Sign out</button></form>'
    else:
        controls = '<a class="btn ghost small" href="/login">Sign in</a><a class="btn primary small" href="/register">Get started <span>↗</span></a>'
    return f'<header class="header"><div class="nav-wrap"><a class="brand" href="/" aria-label="Byteworks.ai home"><img src="/static/logo.webp" alt="Byteworks.ai"></a><nav aria-label="Main navigation">{nav}</nav><div class="header-actions">{controls}</div></div></header>'

def footer():
    return '''<footer class="footer"><div class="footer-wrap"><div><a href="/" class="footer-brand">Byteworks<span>.ai</span></a><p>Better hiring conversations, backed by transparent skill evidence.</p></div><div class="footer-links"><a href="/jobs">Open roles</a><a href="/privacy">Privacy &amp; methodology</a><a href="/login">Sign in</a></div></div><div class="footer-bottom"><span>© Byteworks.ai</span><span>Built for people. Powered by evidence.</span></div></footer>'''

def layout(request, title, body, message="", error=False, landing=False):
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#20271f"><title>{e(title)} • Byteworks.ai</title><link rel="stylesheet" href="/static/style.css"><link rel="stylesheet" href="/static/animations.css"><link rel="icon" type="image/webp" href="/static/logo.webp"></head><body><a class="skip" href="#main">Skip to content</a>{header(request)}<main id="main" class="{'landing' if landing else 'shell'}">{notice(message, "error" if error else "")}{body}</main>{footer()}</body></html>'''

def page_title(kicker, headline, desc="", action=""):
    return f'<section class="page-heading"><div><div class="eyebrow"><span></span>{e(kicker)}</div><h1>{e(headline)}</h1><p>{e(desc)}</p></div>{action}</section>'

def job_card(job, action):
    required = json.loads(job["required"])
    symbol = {"AI & Machine Learning":"✳","Product & Engineering":"▦","Infrastructure":"⌘","Technical Operations":"◎"}.get(job["category"], "◇")
    return f'''<article class="job-card"><div class="job-top"><div class="job-icon">{symbol}</div><span class="badge green"><span class="dot"></span>Open</span></div><div class="eyebrow">{e(job["category"])}</div><h3>{e(job["title"])}</h3><p>{e(job["description"])}</p>{chips(required[:4])}<div class="job-foot"><span>{len(required)} core skill areas</span>{action}</div></article>'''

def empty(title, description, action=""):
    return f'<div class="empty"><div class="empty-icon">◇</div><h3>{e(title)}</h3><p>{e(description)}</p>{action}</div>'

def field(label,name,typ="text",placeholder="",value="",required=True,extra=""):
    return f'<label class="field"><span>{e(label)}{" *" if required else ""}</span><input type="{e(typ)}" name="{e(name)}" value="{e(value)}" placeholder="{e(placeholder)}" {"required" if required else ""} {extra}></label>'

def select(label, name, options, selected="", required=True):
    opts = "".join(f'<option value="{e(v)}" {"selected" if str(v)==str(selected) else ""}>{e(t)}</option>' for v,t in options)
    return f'<label class="field"><span>{e(label)}{" *" if required else ""}</span><select name="{e(name)}" {"required" if required else ""}>{opts}</select></label>'

def textarea(label,name,value="",placeholder="",required=False):
    return f'<label class="field"><span>{e(label)}{" *" if required else ""}</span><textarea name="{e(name)}" rows="3" maxlength="3000" placeholder="{e(placeholder)}" {"required" if required else ""}>{e(value)}</textarea></label>'

def analysis_panel(result):
    ai=bool(result.get("semantic_available"))
    coverage=float(result["coverage"])
    gap=float(result.get("gap",round(100-coverage,1)))
    display_score=float(result["score"])
    semantic=result.get("semantic_match")
    model_label="MiniLM active" if ai else "Skill evidence only"
    score_label="Overall match" if ai else "Fallback evidence"
    model_id=result.get("semantic_model","sentence-transformers/all-MiniLM-L6-v2")
    overview=result.get("overview") or f'{len(result["matched"])} of {len(result["required"])} required concepts were mentioned. Reanalyze with MiniLM for semantic comparison.'
    semantic_metric=f'{float(semantic):g}%' if ai else 'Not computed'
    overall_metric=f'{display_score:g}%' if ai else 'Not computed'
    ai_bar=f'<div class="track"><span style="width:{float(semantic)}%"></span></div>' if ai else '<div class="ai-na">Model result unavailable</div>'
    model_note=(f'<p class="fine">Encoded {int(result.get("evidence_chunks",0))} technical CV segment(s) locally. Cosine similarity is scaled to 0–100%; it is not a probability of suitability.</p>' if ai else
        f'<div class="callout"><b>MiniLM semantic score unavailable.</b><p>{e(result.get("semantic_reason") or "This application was analyzed before the MiniLM upgrade.")} Run <code>python -m pip install -r requirements-ai.txt</code> and <code>python app.py model-setup</code>, then HR can reanalyze the CV. The fallback score below is not a semantic or overall AI match.</p></div>')
    return f'''<section class="panel"><div class="panel-heading"><div><span class="eyebrow">AI-assisted screening</span><h2>Skill-gap analysis</h2></div><span class="badge {"green" if ai else "amber"}">{e(model_label)}</span></div>
    <p class="ai-model-id">{e(model_id)} • local inference</p>
    <div class="analysis-score"><div class="ring" style="--pct:{max(0,min(100,display_score))}%"><div><strong>{display_score:g}%</strong><small>{e(score_label)}</small></div></div><div><h3>Role alignment</h3><p>Compare contextual technical evidence and explicit required-skill mentions. Confirm proficiency with the applicant; these scores are not hiring decisions.</p><div class="bar-label"><span>Semantic match (MiniLM)</span><b>{e(semantic_metric)}</b></div>{ai_bar}<div class="bar-label"><span>Skill match (required concepts)</span><b>{coverage:g}%</b></div><div class="track"><span style="width:{coverage}%"></span></div><div class="bar-label"><span>Skill gaps (missing mentions)</span><b>{gap:g}%</b></div><div class="track alt"><span style="width:{gap}%"></span></div></div></div>
    <div class="ai-metrics"><div><small>Overall AI match</small><strong>{e(overall_metric)}</strong></div><div><small>Semantic match</small><strong>{e(semantic_metric)}</strong></div><div><small>Skill match</small><strong>{coverage:g}%</strong></div><div><small>Skill gaps</small><strong>{gap:g}%</strong></div></div>
    {model_note}
    <div class="split"><div class="skill-box"><h3>Matched skills <span class="count">{len(result["matched"])}</span></h3>{chips(result["matched"],"positive")}</div><div class="skill-box"><h3>Skill gaps to discuss <span class="count">{len(result["missing"])}</span></h3>{chips(result["missing"],"gap")}</div></div><div class="skill-box"><h3>All detected skill concepts</h3>{chips(result["extracted"])}</div>
    <div class="ai-insight"><span class="eyebrow">AI-assisted evidence overview</span><h3>What HR should review</h3><p>{e(overview)}</p><p class="fine">This overview is a deterministic summary of the model score and detected skill concepts, not generated hiring advice. No candidate is automatically accepted or rejected.</p></div><p class="fine">Method: {e(result["method"])}. Explicit mentions are not proof of proficiency. A missing mention is not proof a skill is absent.</p></section>'''

def dashboard_charts(applications, jobs, statuses):
    counts = {s:sum(a["status"]==s for a in applications) for s in statuses}
    max_count=max([1,*counts.values()])
    bars = "".join(f'<div class="chart-row"><span>{e(s)}</span><div class="chart-track"><i style="width:{counts[s]/max_count*100}%"></i></div><b>{counts[s]}</b></div>' for s in statuses)
    role_counts = [(j["title"],sum(a["job_id"]==j["id"] for a in applications)) for j in jobs]
    max_role=max([1,*[v for _,v in role_counts]])
    roles = "".join(f'<div class="chart-row"><span>{e(s)}</span><div class="chart-track gold"><i style="width:{v/max_role*100}%"></i></div><b>{v}</b></div>' for s,v in role_counts)
    return f'<div class="split"><section class="panel"><div class="panel-heading"><div><span class="eyebrow">Pipeline</span><h2>Application status</h2></div><span class="badge neutral">Live</span></div><div class="chart">{bars}</div></section><section class="panel"><div class="panel-heading"><div><span class="eyebrow">Distribution</span><h2>Applicants by role</h2></div></div><div class="chart">{roles or "<p>No assigned roles.</p>"}</div></section></div>'
