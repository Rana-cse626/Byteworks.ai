# Byteworks.ai V3

**Find the fit. Build the future.**

AI-assisted recruitment management and resume skill-gap analysis, powered by local MiniLM inference and human-led review.

![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white) ![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white) ![MiniLM](https://img.shields.io/badge/AI-all--MiniLM--L6--v2-7952B3) ![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite) ![Cloudflare](https://img.shields.io/badge/Cloudflare-Tunnel-F38020?logo=cloudflare&logoColor=white)

## Overview

Byteworks.ai connects applicants and recruiters through a role-based recruitment portal. It compares resume evidence with job requirements using natural language processing, presents semantic match and missing skill mentions, and supports transparent application tracking and human review.

## Screenshots

### Landing page

![Landing page](screenshots/landing-page.png)

<details>
<summary><strong>Applicant workspace — 6 screenshots</strong></summary>

#### Applicant dashboard
![Applicant dashboard](screenshots/applicant-dashboard.png)

#### Career opportunities
![Career opportunities](screenshots/career-opportunities.png)

#### Job details
![Job details](screenshots/job-details.png)

#### Application form
![Application form](screenshots/application-form.png)

#### AI-powered skill-gap analysis
![Skill-gap analysis](screenshots/skill-gap-analysis.png)

#### AI-assisted evidence overview
![AI evidence overview](screenshots/ai-evidence-overview.png)

</details>

<details>
<summary><strong>HR and recruitment workspace — 3 screenshots</strong></summary>

#### HR dashboard
![HR dashboard](screenshots/hr-dashboard.png)

#### Recruitment analytics
![Recruitment analytics](screenshots/hr-analytics.png)

#### Recent applications
![Recent applications](screenshots/hr-applications.png)

</details>

*Screenshots show demonstration data; personal identifying and contact information has been masked.*

## Key features

- Animated interface with dedicated applicant and HR workspaces.
- Job exploration, resume submission and application tracking.
- PDF, DOCX and UTF-8 TXT resume support (text-based files, up to 5 MB).
- Local MiniLM semantic analysis, required-skill matching and missing skill overview.
- HR evidence verification, manual shortlisting, interview scheduling and status updates.
- Recruitment analytics, application pipeline and role distribution.
- Role-based access for applicants, recruiters, administrators and clients.

## AI skill-gap analysis

The system uses [`sentence-transformers/all-MiniLM-L6-v2`](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) to compare technical CV segments with role requirements using semantic similarity.

| Metric | Calculation |
| --- | --- |
| Semantic match | Non-negative MiniLM cosine similarity × 100 |
| Skill match | Matched required concepts / total required concepts × 100 |
| Skill gaps | Missing required concepts / total required concepts × 100 |
| Overall match | 60% semantic match + 40% skill match (when MiniLM is available) |

Scores describe resume evidence, not hiring suitability or proven proficiency. Missing mentions are topics for investigation. HR makes all interview and hiring decisions after reviewing the evidence.

```mermaid
flowchart LR
    A[Resume upload] --> B[Text extraction]
    B --> C[MiniLM and skill matching]
    C --> D[Evidence overview]
    D --> E[Human HR review]
    E --> F[Application status]
```

## Technology stack

| Layer | Technology |
| --- | --- |
| Frontend | HTML, CSS, JavaScript |
| Backend | Python, FastAPI, Uvicorn |
| AI / NLP | Sentence Transformers, all-MiniLM-L6-v2 |
| Database | SQLite |
| Resume parsing | pypdf, python-docx |
| Deployment | Cloudflare Tunnel, Docker configuration |

## Run locally (Windows / VS Code)

Open the project directory containing `app.py` in VS Code. Python 3.11 or 3.12 is recommended. Run these first-time setup commands in PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-ai.txt
.\.venv\Scripts\python.exe app.py model-setup
.\.venv\Scripts\python.exe app.py demo
```

Start the server:

```powershell
.\.venv\Scripts\python.exe app.py
```

Visit [http://127.0.0.1:8000](http://127.0.0.1:8000). The initial model download requires internet access.

## Cloudflare Tunnel (demo hosting)

Install Cloudflared once:

```powershell
winget install --id Cloudflare.cloudflared
```

**Terminal 1 — Python server** (from the project directory):

```powershell
$env:BYTEWORKS_DATA_DIR = "$PWD\preview-data"
$env:BYTEWORKS_MODEL_DIR = "$PWD\data\models\all-MiniLM-L6-v2"
$env:BYTEWORKS_SECURE_COOKIES = "1"
```

Initialize the separate demo database once:

```powershell
.\.venv\Scripts\python.exe app.py demo
```

Start the server:

```powershell
.\.venv\Scripts\python.exe app.py
```

**Terminal 2 — Cloudflare Tunnel:**

```powershell
cloudflared tunnel --url http://127.0.0.1:8000
```

Open the generated HTTPS URL. If `cloudflared` is not recognized, restart VS Code after installation. To stop hosting, press `Ctrl+C` in the tunnel terminal, then in the server terminal. To restart, repeat the environment settings and server/tunnel startup commands. Quick Tunnel URLs change on restart and require the host computer to remain online.

Use fictional demo data only; anyone with the public Quick Tunnel URL can reach the app. Do not commit CVs, databases, model weights, credentials or virtual environments. GitHub stores the source code; the tunnel connects visitors to the locally running backend.

---

**Byteworks.ai V3** · Talent intelligence · Human-led recruitment
