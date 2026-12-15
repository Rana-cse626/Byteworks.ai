"""SQLite persistence and password-based authentication."""
import os
import sqlite3
import secrets
import hashlib
import hmac
import json
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("BYTEWORKS_DATA_DIR", ROOT / "data")).resolve()
DB = DATA_DIR / "byteworks.db"
RESUMES = DATA_DIR / "resumes"

ROLES = ("applicant", "hr", "admin", "client")
STATUSES = ("Submitted", "Under review", "Shortlisted", "Interview", "Selected", "Not selected", "Withdrawn")
JOBS = [
    ("AI / ML Engineer", "AI & Machine Learning", "Build practical machine learning solutions, explore data and help ship dependable models.", ["Python","SQL","Machine Learning","Deep Learning","Data Analysis","Git"]),
    ("Software Management", "Product & Engineering", "Coordinate software delivery, requirements, testing and cross-functional project execution.", ["Agile","Project Management","Requirements Analysis","SDLC","Jira","Testing"]),
    ("DevOps Engineer", "Infrastructure", "Improve deployment automation, observability and reliable cloud infrastructure.", ["Linux","Git","Docker","CI/CD","Kubernetes","Cloud Computing","Terraform","Monitoring"]),
    ("Software Troubleshooter", "Technical Operations", "Investigate software defects, resolve incidents and support reliable systems.", ["Debugging","Linux","Networking","Incident Management","Technical Support","Testing"]),
]
def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

@contextmanager
def db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()

def init():
    RESUMES.mkdir(parents=True, exist_ok=True)
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
          id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE COLLATE NOCASE,
          password TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('applicant','hr','admin','client')),
          active INTEGER NOT NULL DEFAULT 1, created TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions (
          token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS jobs (
          id INTEGER PRIMARY KEY, title TEXT NOT NULL, category TEXT NOT NULL, description TEXT NOT NULL,
          required TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, client_id INTEGER REFERENCES users(id));
        CREATE TABLE IF NOT EXISTS applications (
          id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
          job_id INTEGER NOT NULL REFERENCES jobs(id), name TEXT NOT NULL, phone TEXT NOT NULL,
          education TEXT NOT NULL, experience TEXT NOT NULL, location TEXT NOT NULL,
          resume_file TEXT NOT NULL, resume_name TEXT NOT NULL, analysis TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'Submitted', verified INTEGER NOT NULL DEFAULT 0,
          note TEXT NOT NULL DEFAULT '', public_note TEXT NOT NULL DEFAULT '',
          created TEXT NOT NULL, updated TEXT NOT NULL,
          UNIQUE(user_id, job_id));
        CREATE TABLE IF NOT EXISTS skill_reviews (
          application_id INTEGER PRIMARY KEY REFERENCES applications(id) ON DELETE CASCADE,
          reviewer_id INTEGER NOT NULL REFERENCES users(id),
          analysis_digest TEXT NOT NULL,
          reviewed_skills TEXT NOT NULL,
          rationale TEXT NOT NULL,
          reviewed_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS interviews (
          application_id INTEGER PRIMARY KEY REFERENCES applications(id) ON DELETE CASCADE,
          recruiter_id INTEGER NOT NULL REFERENCES users(id),
          starts_at TEXT NOT NULL,
          mode TEXT NOT NULL CHECK(mode IN ('Online','On-site','Phone')),
          details TEXT NOT NULL,
          message TEXT NOT NULL,
          rsvp TEXT NOT NULL DEFAULT 'Pending' CHECK(rsvp IN ('Pending','Accepted','Declined','Cancelled')),
          revision INTEGER NOT NULL DEFAULT 1,
          feedback TEXT NOT NULL DEFAULT '',
          completed_at TEXT NOT NULL DEFAULT '',
          created TEXT NOT NULL,
          updated TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS history (
          id INTEGER PRIMARY KEY, application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
          actor_id INTEGER NOT NULL REFERENCES users(id), status TEXT NOT NULL, message TEXT NOT NULL,
          created TEXT NOT NULL);
        """)
        if not c.execute("SELECT 1 FROM jobs LIMIT 1").fetchone():
            c.executemany("INSERT INTO jobs(title,category,description,required) VALUES(?,?,?,?)",
                [(t,cat,d,json.dumps(skills)) for t,cat,d,skills in JOBS])

def hash_password(password):
    salt = secrets.token_bytes(16)
    value = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
    return salt.hex() + ":" + value.hex()

def check_password(password, stored):
    try:
        salt, digest = stored.split(":")
        actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1)
        return hmac.compare_digest(actual, bytes.fromhex(digest))
    except (ValueError, TypeError):
        return False

def create_user(c, name, email, password, role):
    if role not in ROLES:
        raise ValueError("Invalid role.")
    if len(password) < 10 or len(password) > 128:
        raise ValueError("Password must contain 10–128 characters.")
    email = email.strip().lower()
    if not name.strip() or len(name) > 100 or len(email) > 200 or email.count("@") != 1 or "." not in email.rsplit("@",1)[-1] or any(x.isspace() for x in email):
        raise ValueError("Enter a valid name and email address.")
    return c.execute("INSERT INTO users(name,email,password,role,created) VALUES(?,?,?,?,?)",
                     (name.strip(), email, hash_password(password), role, now())).lastrowid
