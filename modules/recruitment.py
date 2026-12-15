"""Transactional, human-led recruitment transitions based on reviewed skill evidence.

An evidence score never advances an application automatically. Every hiring
decision requires an authenticated staff action and a role-specific rationale.
"""
from datetime import datetime, timezone
import hashlib
import json
import re

TERMINAL = {"Selected", "Not selected", "Withdrawn"}
MODES = ("Online", "On-site", "Phone")
OFFSETS = (
    ("+05:30", "India (UTC+05:30)"),
    ("+00:00", "UTC (UTC+00:00)"),
    ("+01:00", "UTC+01:00"), ("+02:00", "UTC+02:00"),
    ("+04:00", "UTC+04:00"), ("+05:45", "UTC+05:45"),
    ("+06:00", "UTC+06:00"), ("+07:00", "UTC+07:00"),
    ("+08:00", "UTC+08:00"), ("+09:00", "UTC+09:00"),
    ("+10:00", "UTC+10:00"), ("+12:00", "UTC+12:00"),
    ("-04:00", "UTC-04:00"), ("-05:00", "UTC-05:00"),
    ("-06:00", "UTC-06:00"), ("-07:00", "UTC-07:00"),
    ("-08:00", "UTC-08:00"),
)

class WorkflowError(ValueError):
    """Invalid user action or stale workflow state."""

def digest(result):
    return hashlib.sha256(json.dumps(result, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()

def parse_slot(local, offset, now=None):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", local):
        raise WorkflowError("Choose a valid interview date and time.")
    if offset not in dict(OFFSETS):
        raise WorkflowError("Choose a supported UTC offset.")
    try:
        dt = datetime.fromisoformat(local + offset)
    except ValueError:
        raise WorkflowError("Choose a valid interview date and time.") from None
    if dt <= (now or datetime.now(timezone.utc)):
        raise WorkflowError("The interview must be scheduled in the future.")
    return dt.isoformat(timespec="minutes")

def slot_label(value):
    dt = datetime.fromisoformat(value)
    offset = dt.strftime("%z")
    return dt.strftime("%d %b %Y, %I:%M %p") + " (UTC" + offset[:3] + ":" + offset[3:] + ")"

def current(c, aid):
    a = c.execute("SELECT * FROM applications WHERE id=?", (aid,)).fetchone()
    if not a:
        raise WorkflowError("Application not found.")
    return a

def audit(c, aid, actor, stage, message, now):
    c.execute("INSERT INTO history(application_id,actor_id,status,message,created) VALUES(?,?,?,?,?)",
              (aid,actor,stage,message,now))

def assert_active(a):
    if a["status"] in TERMINAL:
        raise WorkflowError("This application is closed.")

def review_valid(c, a):
    review = c.execute("SELECT * FROM skill_reviews WHERE application_id=?", (a["id"],)).fetchone()
    return bool(a["verified"] and review and review["analysis_digest"] == digest(json.loads(a["analysis"])))

def save_review(c, aid, actor, action, reviewed, rationale, public, fingerprint, now):
    a = current(c, aid); assert_active(a)
    result = json.loads(a["analysis"])
    if fingerprint != digest(result):
        raise WorkflowError("The skill analysis changed. Reload the page and review the updated evidence.")
    if set(reviewed) != set(result["required"]):
        raise WorkflowError("Review every required skill, including missing mentions, before proceeding.")
    if not rationale.strip():
        raise WorkflowError("Record the relevant CV evidence and skill gaps to discuss.")
    if action not in ("review", "shortlist"):
        raise WorkflowError("Use the dedicated evidence review or shortlist action.")
    if action == "shortlist" and a["status"] not in ("Submitted","Under review","Shortlisted"):
        raise WorkflowError("This candidate has already progressed beyond shortlisting.")
    stage = "Shortlisted" if action == "shortlist" else ("Under review" if a["status"] == "Submitted" else a["status"])
    c.execute("""INSERT INTO skill_reviews(application_id,reviewer_id,analysis_digest,reviewed_skills,rationale,reviewed_at)
        VALUES(?,?,?,?,?,?) ON CONFLICT(application_id) DO UPDATE SET
        reviewer_id=excluded.reviewer_id,analysis_digest=excluded.analysis_digest,
        reviewed_skills=excluded.reviewed_skills,rationale=excluded.rationale,reviewed_at=excluded.reviewed_at""",
        (aid,actor,fingerprint,json.dumps(result["required"]),rationale,now))
    c.execute("UPDATE applications SET status=?,verified=1,note=?,public_note=?,updated=? WHERE id=?",
              (stage,rationale,public,now,aid))
    audit(c,aid,actor,stage,"HR reviewed the CV against all required skill areas and shortlisted this application." if action=="shortlist" else "HR reviewed the role-specific CV evidence.",now)
    return stage

def replace_analysis(c, aid, actor, result, expected_digest, now):
    a = current(c, aid); assert_active(a)
    if digest(json.loads(a["analysis"])) != expected_digest:
        raise WorkflowError("The saved analysis changed. Reload and try again.")
    if digest(result) != expected_digest:
        c.execute("UPDATE applications SET analysis=?,verified=0,updated=? WHERE id=?",
                  (json.dumps(result),now,aid))
        # Retain prior private rationale for audit/context; mark the verification stale.
        audit(c,aid,actor,a["status"],"HR refreshed the CV skill analysis. Evidence review must be renewed.",now)
        return True
    return False

def schedule(c, aid, actor, starts_at, mode, details, message, expected_revision, now):
    a = current(c, aid); assert_active(a)
    if a["status"] not in ("Shortlisted","Interview"):
        raise WorkflowError("Shortlist this candidate using the skill review first.")
    if not review_valid(c, a):
        raise WorkflowError("Complete the current skill evidence review before inviting this candidate.")
    if mode not in MODES or not details.strip():
        raise WorkflowError("Enter a valid interview mode and contact or meeting details.")
    if datetime.fromisoformat(starts_at) <= datetime.fromisoformat(now):
        raise WorkflowError("The interview must be in the future.")
    existing = c.execute("SELECT * FROM interviews WHERE application_id=?", (aid,)).fetchone()
    revision = existing["revision"] if existing else 0
    if expected_revision != revision:
        raise WorkflowError("The invitation changed. Reload the application.")
    if existing and existing["completed_at"]:
        raise WorkflowError("The interview has already been completed.")
    c.execute("""INSERT INTO interviews(application_id,recruiter_id,starts_at,mode,details,message,rsvp,revision,created,updated)
        VALUES(?,?,?,?,?,?,'Pending',?,?,?) ON CONFLICT(application_id) DO UPDATE SET
        recruiter_id=excluded.recruiter_id,starts_at=excluded.starts_at,mode=excluded.mode,
        details=excluded.details,message=excluded.message,rsvp='Pending',revision=excluded.revision,updated=excluded.updated""",
        (aid,actor,starts_at,mode,details,message,revision+1,now,now))
    c.execute("UPDATE applications SET status='Interview',updated=? WHERE id=?", (now,aid))
    audit(c,aid,actor,"Interview",("Interview rescheduled: " if existing else "Interview invitation: ")+slot_label(starts_at)+".",now)

def respond(c, aid, actor, response, revision, now):
    a = current(c, aid)
    inv = c.execute("SELECT * FROM interviews WHERE application_id=?", (aid,)).fetchone()
    if a["user_id"] != actor or a["status"] != "Interview" or not inv or inv["completed_at"] or inv["rsvp"] != "Pending":
        raise WorkflowError("This invitation is not awaiting your response.")
    if inv["revision"] != revision or datetime.fromisoformat(inv["starts_at"]) <= datetime.fromisoformat(now):
        raise WorkflowError("This invitation has changed or expired. Ask HR for an updated invitation.")
    if response not in ("Accepted","Declined"):
        raise WorkflowError("Choose accept or decline.")
    c.execute("UPDATE interviews SET rsvp=?,updated=? WHERE application_id=?",(response,now,aid))
    c.execute("UPDATE applications SET updated=? WHERE id=?",(now,aid))
    audit(c,aid,actor,"Interview",f"Applicant {response.lower()} the interview invitation.",now)

def cancel(c, aid, actor, revision, now):
    a = current(c, aid); assert_active(a)
    inv = c.execute("SELECT * FROM interviews WHERE application_id=?", (aid,)).fetchone()
    if a["status"] != "Interview" or not inv or inv["revision"] != revision or inv["rsvp"] == "Cancelled" or inv["completed_at"]:
        raise WorkflowError("This invitation cannot be cancelled.")
    c.execute("UPDATE interviews SET rsvp='Cancelled',updated=? WHERE application_id=?",(now,aid))
    c.execute("UPDATE applications SET status='Shortlisted',updated=? WHERE id=?",(now,aid))
    audit(c,aid,actor,"Shortlisted","HR cancelled the interview. The candidate remains shortlisted.",now)

def decide(c, aid, actor, action, feedback, public, now):
    a = current(c, aid); assert_active(a)
    if not review_valid(c, a):
        raise WorkflowError("Complete the current skill evidence review first.")
    if not feedback.strip():
        raise WorkflowError("Record your job-related decision rationale.")
    inv = c.execute("SELECT * FROM interviews WHERE application_id=?",(aid,)).fetchone()
    if action in ("select","not_select_interview"):
        if a["status"] != "Interview" or not inv or inv["rsvp"] in ("Declined","Cancelled") or inv["completed_at"]:
            raise WorkflowError("A valid interview is required to record an interview outcome.")
        if datetime.fromisoformat(inv["starts_at"]) > datetime.fromisoformat(now):
            raise WorkflowError("Record the outcome only after the scheduled interview has taken place.")
        c.execute("UPDATE interviews SET feedback=?,completed_at=?,updated=? WHERE application_id=?",(feedback,now,now,aid))
        stage = "Selected" if action == "select" else "Not selected"
    elif action == "not_select_review":
        if a["status"] not in ("Under review","Shortlisted"):
            raise WorkflowError("Close at CV review only before an interview is invited.")
        stage = "Not selected"
        # Keep original evidence rationale plus a private decision explanation.
        c.execute("UPDATE applications SET note=note || ? WHERE id=?",("\n\nDecision rationale: "+feedback,aid))
    else:
        raise WorkflowError("Invalid recruitment action.")
    c.execute("UPDATE applications SET status=?,public_note=?,updated=? WHERE id=?",(stage,public,now,aid))
    audit(c,aid,actor,stage,"HR recorded a manual recruitment decision after review.",now)
    return stage
