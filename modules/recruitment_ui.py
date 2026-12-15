"""Recruiter evidence and interview UI components."""
from datetime import datetime, timezone
from urllib.parse import quote
from .ui import e, csrf, field, select, textarea, status, date
from . import recruitment as flow

def pipeline(a, reviewed, invite):
    stage = a["status"]
    states = [
        ("01", "Skill analysis", "CV matched to role requirements", True),
        ("02", "HR evidence review", "Review matched and missing mentions", reviewed),
        ("03", "Shortlist", "Human decision based on CV review", stage in ("Shortlisted","Interview","Selected")),
        ("04", "Interview call", "Send an in-app invitation", bool(invite) and invite["rsvp"] != "Cancelled"),
    ]
    return '<section class="recruit-steps" aria-label="Recruitment workflow">'+''.join(
        f'<div class="recruit-step {"complete" if done else ""}"><span class="step-num">{"✓" if done else n}</span><div><b>{e(t)}</b><small>{e(desc)}</small></div></div>'
        for n,t,desc,done in states)+'</section>'

def evidence_review(request,a,r,review,valid):
    aid=a["id"]
    active=a["status"] not in flow.TERMINAL
    fields=[]
    for s in r["required"]:
        matched=s in r["matched"]
        check=f'<label class="skill-check"><input type="checkbox" required name="reviewed_skill" value="{e(s)}" {"checked" if valid else ""}><span>Reviewed</span></label>' if active else "—"
        prompt="Ask for a practical example or supporting project." if matched else "Ask whether the candidate has this skill or relevant transferable experience."
        fields.append(f'<tr><td><b>{e(s)}</b></td><td><span class="badge {"green" if matched else "amber"}">{"Mention found" if matched else "Not found"}</span></td><td class="skill-prompt">{e(prompt)}</td><td>{check}</td></tr>')
    table='<div class="table-scroll"><table class="skill-review-table"><thead><tr><th>Required skill</th><th>Analyzer evidence</th><th>Interview discussion</th><th>HR check</th></tr></thead><tbody>'+''.join(fields)+'</tbody></table></div>'
    result=f'<section class="panel evidence-review"><div class="panel-heading"><div><span class="eyebrow">Recruiter action • Step 02</span><h2>Review &amp; shortlist by skill</h2></div><span class="badge {"green" if valid else "amber"}">{"Review completed" if valid else "Needs HR review"}</span></div><p class="review-intro">Review each requirement against the actual resume. A missing mention is a question to investigate, not a reason to automatically reject a candidate.</p>'
    if active:
        result+=f'<form method="post" action="/application/{aid}/reanalyze" class="form-actions">{csrf(request)}<button class="btn secondary small">↻ Reanalyze CV with MiniLM</button><a class="btn secondary small" href="/application/{aid}/resume">↓ Download original CV</a></form>'
        result+=f'<form method="post" action="/application/{aid}/review">{csrf(request)}<input type="hidden" name="fingerprint" value="{e(flow.digest(r))}">'+table
        result+='<label class="check"><input type="checkbox" name="verified" required value="yes" '+("checked" if valid else "")+'>I opened the original CV and reviewed every required skill above.</label>'
        result+=textarea("Skill review rationale / interview topics","note",a["note"],"What job-related evidence did you verify, and what skills should HR ask about?",True)
        result+=textarea("Message visible to applicant (optional)","public_note",a["public_note"],"Next steps or feedback")
        result+='<div class="form-actions"><button class="btn secondary" name="action" value="review">'+("Mark under review / save evidence" if a["status"] in ("Submitted","Under review") else "Save updated skill review")+'</button>'
        if a["status"] in ("Submitted","Under review","Shortlisted"):
            result+='<button class="btn primary" name="action" value="shortlist">✓ Select for interview</button>'
        result+='</div></form><p class="fine">Choose Under review when evidence needs further investigation, Select for interview when you have reviewed the role-specific evidence, then Call for interview to schedule. Reject only after recording a job-related rationale; no score threshold makes any of these decisions automatically.</p>'
    else:
        result+=table+'<p class="fine">Application closed. This review is read-only.</p>'
        if a["note"]: result+=f'<h3>Private HR rationale</h3><p class="preserve">{e(a["note"])}</p>'
    if review:
        result+=f'<p class="fine">Last evidence review: {date(review["reviewed_at"])}{" • current" if valid else " • requires renewal or closed"}.</p>'
    return result+'</section>'

def invitation_panel(request,a,invite,staff):
    if not invite: return ""
    aid=a["id"]
    rsvp=invite["rsvp"]
    colour={"Pending":"amber","Accepted":"green","Declined":"rose","Cancelled":"neutral"}[rsvp]
    started=datetime.fromisoformat(invite["starts_at"])<=datetime.now(timezone.utc)
    heading="Interview invitation" if staff else "You have an interview invitation" if rsvp!="Cancelled" else "Interview cancelled"
    body=f'<section class="panel interview-card" id="interview"><div class="panel-heading"><div><span class="eyebrow">Interview call</span><h2>{e(heading)}</h2></div><span class="badge {colour}">{e(rsvp)}</span></div>'
    if invite["completed_at"]:
        body+='<div class="callout">Interview outcome recorded.</div>'
    elif rsvp=="Cancelled":
        body+='<div class="callout">This invitation is cancelled. Do not attend the old appointment.</div>'
    elif started and rsvp=="Pending":
        body+='<div class="callout">The scheduled time has passed. Contact HR for a new invitation if needed.</div>'
    body+=f'<div class="interview-time"><span class="eyebrow">Scheduled date &amp; time</span><strong>{e(flow.slot_label(invite["starts_at"]))}</strong><span class="badge neutral">{e(invite["mode"])}</span></div><div class="invite-details"><small>Meeting / location / contact</small><p class="preserve">{e(invite["details"])}</p></div>'
    if invite["message"]:
        body+=f'<div class="invite-details"><small>Message from HR</small><p class="preserve">{e(invite["message"])}</p></div>'
    if a["status"]=="Interview" and rsvp=="Pending" and not started and not invite["completed_at"] and not staff:
        body+=f'<form method="post" action="/application/{aid}/rsvp" class="form-actions">{csrf(request)}<input type="hidden" name="revision" value="{invite["revision"]}"><button class="btn primary" name="response" value="Accepted">✓ Accept invitation</button><button class="btn secondary" name="response" value="Declined">Decline</button></form>'
    if staff and a["status"]=="Interview" and rsvp!="Cancelled" and not invite["completed_at"]:
        if rsvp!="Declined":
            subject=f"Byteworks.ai interview invitation — {a['title']}"
            text=f"Hello {a['name']},\n\nWe invite you to interview for {a['title']}.\n{flow.slot_label(invite['starts_at'])}\nMode: {invite['mode']}\nMeeting details: {invite['details']}\n\n{invite['message']}\n\nPlease respond in your Byteworks.ai account.\n"
            mailto="mailto:"+quote(a["email"],safe="@")+ "?subject="+quote(subject)+"&body="+quote(text)
            body+=f'<a class="btn secondary small" href="{e(mailto)}">Open email draft ↗</a><p class="fine">The invitation is already visible in the applicant portal. The email draft opens your mail client; it is not sent automatically.</p>'
        body+=f'<form class="form-actions" method="post" action="/application/{aid}/cancel-interview">{csrf(request)}<input type="hidden" name="revision" value="{invite["revision"]}"><button class="btn danger small">Cancel interview</button></form>'
    if staff and invite["feedback"]:
        body+=f'<div class="invite-details"><small>Private outcome feedback</small><p class="preserve">{e(invite["feedback"])}</p></div>'
    return body+'</section>'

def schedule_panel(request,a,invite,valid):
    if a["status"] not in ("Shortlisted","Interview"): return ""
    aid=a["id"]
    if not valid:
        return '<section class="panel"><h2>Call for interview</h2><p>Complete the current skill evidence review before sending an invitation.</p></section>'
    if invite and invite["completed_at"]: return ""
    slot=invite["starts_at"][:16] if invite and datetime.fromisoformat(invite["starts_at"])>datetime.now(timezone.utc) else ""
    offset=invite["starts_at"][-6:] if invite else "+05:30"
    mode=invite["mode"] if invite else "Online"
    return f'''<section class="panel interview-schedule"><div class="panel-heading"><div><span class="eyebrow">Recruiter action • Step 04</span><h2>{"Reschedule interview" if invite else "Call for interview"}</h2></div><span class="badge green">Evidence reviewed</span></div>
    <p class="review-intro">Invite the shortlisted candidate to discuss relevant skill evidence and gaps. The applicant will receive the invitation in their dashboard.</p>
    <form method="post" action="/application/{aid}/interview">{csrf(request)}<input type="hidden" name="revision" value="{invite["revision"] if invite else 0}">
    {field("Interview date and time","local_start",typ="datetime-local",value=slot)}
    {select("Time zone / UTC offset","offset",flow.OFFSETS,offset)}
    {select("Interview mode","mode",[(s,s) for s in flow.MODES],mode)}
    {textarea("Meeting link, office address or phone instructions","details",invite["details"] if invite else "","Enter joining instructions",True)}
    {textarea("Invitation message (optional)","message",invite["message"] if invite else "","What should the applicant prepare?")}
    <button class="btn primary block">{"Send updated invitation" if invite else "Send interview invitation"} ↗</button></form><p class="fine">A new invitation resets the candidate's response to Pending. No automatic email is sent.</p></section>'''

def decision_panel(request,a,invite,valid):
    if not valid or a["status"] in flow.TERMINAL: return ""
    aid=a["id"]
    if a["status"] in ("Under review","Shortlisted"):
        return f'<section class="panel"><h2>Close after CV review</h2><p class="review-intro">Use only if HR has assessed the job-related evidence and decided not to proceed.</p><form method="post" action="/application/{aid}/decision">{csrf(request)}{textarea("Private decision rationale","feedback","","Explain the job-related reasons, not just a score.",True)}{textarea("Message to applicant (optional)","public_note",a["public_note"],"Respectful next steps or feedback")}<button class="btn danger small" name="action" value="not_select_review">Reject application after review</button></form></section>'
    if a["status"]=="Interview" and invite and invite["rsvp"] not in ("Declined","Cancelled") and not invite["completed_at"]:
        if datetime.fromisoformat(invite["starts_at"])>datetime.now(timezone.utc):
            return '<section class="panel"><h2>Interview outcome</h2><p>Available after the scheduled interview. Confirm actual attendance and record skill-related feedback.</p></section>'
        return f'<section class="panel"><h2>Record interview outcome</h2><form method="post" action="/application/{aid}/decision">{csrf(request)}<label class="check"><input type="checkbox" name="attended" value="yes" required>I confirm the interview took place.</label>{textarea("Private skill-based interview feedback","feedback","","Document observed evidence, strengths and gaps.",True)}{textarea("Message to applicant (optional)","public_note",a["public_note"],"Next steps or feedback")}<div class="form-actions"><button class="btn primary" name="action" value="select">Select candidate</button><button class="btn danger" name="action" value="not_select_interview">Not selected</button></div></form></section>'
    return ""
