# Byteworks.ai — GitHub + Cloudflare hosting (Windows)

This is a complete Python/FastAPI application: the frontend is rendered by the backend, SQLite and uploaded resumes require persistent local storage, and the MiniLM model needs a compatible Python/PyTorch runtime. GitHub stores the source code. Cloudflare Tunnel supplies an HTTPS address and routes requests to the machine running Byteworks.ai. GitHub Pages is not a Python server; deploying this repository to Pages alone will not run the application. Cloudflare's serverless Python Workers also use an ephemeral filesystem, so this codebase cannot be deployed there unchanged with its local database and uploaded resume files.

```text
GitHub private repository
       |
       | clone / git pull
       v
Windows PC or always-on server
FastAPI :8000 + SQLite + private CVs + local MiniLM
       |
       | outbound cloudflared tunnel
       v
Cloudflare HTTPS URL
       |
       v
Authorized browser users
```

## 1. Upload the code safely to GitHub

Use a clean extracted project folder containing `app.py`. If you already have a GitHub project, create a new private repository for this version, or use a separate branch in a clone of the existing repository. Do not force-push over existing work.

1. Open https://github.com/new and create a **private** repository, for example `byteworks-ai`. For the commands below, create an empty repository without an initial README, license or .gitignore.
2. Install Git for Windows from https://git-scm.com/downloads/win if `git --version` fails.
3. Open the project's actual `Byteworks.ai` subfolder in VS Code. Check that `Test-Path .\app.py` returns True.

In PowerShell:

```powershell
git init
git branch -M main
git add app.py modules static tests requirements.txt requirements-ai.txt requirements-dev.txt README.md HOSTING.md Dockerfile docker-compose.yml start_demo.bat .gitignore .dockerignore data/skills.csv data/resumes/.gitkeep
git diff --cached --name-only
```

Check the staged filenames before committing. Do **not** upload `.venv`, `.env`, real resumes, databases, invitation records, backups, model weights, Cloudflare tunnel tokens or other secrets. This project's .gitignore covers default data/model/virtual environment paths and preview-data/fresh-data, but you must also exclude any custom data/model directory. If you have already committed personal data or secrets, stop and remove them from Git history before publishing. Do not run the following commands until the staged files are safe.

```powershell
git commit -m "Byteworks.ai: animated recruitment and MiniLM workflow"
git remote add origin https://github.com/YOUR_USERNAME/byteworks-ai.git
git push -u origin main
```

Replace the URL with the exact URL shown by your new GitHub repository. Sign in when Git Credential Manager prompts. If Git asks for your name/email for commits, configure it using your own preferred name/email. This publishes source files, not a working Python website. Do not enable GitHub Pages for this backend.

Official instructions:
- https://docs.github.com/en/migrations/importing-source-code/using-the-command-line-to-import-source-code/adding-locally-hosted-code-to-github
- https://docs.github.com/en/pages/getting-started-with-github-pages/creating-a-github-pages-site

## 2. Free temporary preview through Cloudflare Quick Tunnel

**Use synthetic example data only.** The Quick Tunnel URL is public to anyone who knows it, and the demo passwords are known. Do not tunnel a database containing actual applicants, phone numbers, uploaded CVs, interview records or real account credentials. Stop the old Byteworks.ai server first (Ctrl+C).

In PowerShell inside the folder containing app.py, set up AI dependencies if needed:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-ai.txt
```

If `.venv` is already in the parent folder, use `..\.venv\Scripts\python.exe` instead, or create the new virtual environment in the project folder as above.

In the **first PowerShell terminal**, use a separate fresh demo data directory. This prevents the temporary preview from exposing your existing local recruitment database. Model files may safely be reused because they contain public model weights, not CV records:

```powershell
$env:BYTEWORKS_DATA_DIR = "$PWD\preview-data"
$env:BYTEWORKS_MODEL_DIR = "$PWD\data\models\all-MiniLM-L6-v2"
$env:BYTEWORKS_SECURE_COOKIES = "1"
.\.venv\Scripts\python.exe app.py model-setup
.\.venv\Scripts\python.exe app.py demo
.\.venv\Scripts\python.exe app.py run --host 127.0.0.1 --port 8000
```

Keep this terminal open. The setup command downloads the model if it is not already present. The secure-cookie option is for external HTTPS access; when testing plain local HTTP with login, use a separate local run without it.

Install Cloudflare's Windows x64/ARM64-compatible package for your computer from the [official cloudflared Downloads page](https://developers.cloudflare.com/tunnel/downloads/). If using the downloadable executable rather than MSI, rename it `cloudflared.exe` and put it in a directory on PATH or run it by its full path. Open a **second PowerShell terminal** and verify:

```powershell
cloudflared --version
cloudflared tunnel --url http://127.0.0.1:8000
```

Cloudflare prints a temporary HTTPS URL ending in `.trycloudflare.com`. Use that URL to access your synthetic demo over HTTPS. Both the Python server and the tunnel must remain running, and the PC must stay online and awake. The URL may change on restart. Stop the tunnel (Ctrl+C) as soon as the demonstration is complete. No Cloudflare account or purchased domain is needed for a basic Quick Tunnel; it is not a permanent/production hosting service.

Official instructions: https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/

## 3. Stable custom-domain deployment (controlled access)

For an ongoing demonstration, use a named Cloudflare Tunnel and an always-on machine, such as a VPS/VM or a dedicated PC. GitHub can store your source code, but GitHub will not run the Python server for you. A custom domain on Cloudflare is required for the published hostname; a server/domain may cost money.

1. Clone your private repo on the machine that will host the service. Install Python 3.11 or 3.12, dependencies and model, following README.md. Configure a persistent data directory, storage capacity, backups and encrypted/private access to applicant records. Use fresh non-demo data and provision a unique admin password with `python app.py init --admin-email YOUR_EMAIL --admin-name "Administrator"`; do not run `demo` with production data.
2. Bind the app to loopback on the same machine as cloudflared (`127.0.0.1:8000`) and set `BYTEWORKS_SECURE_COOKIES=1` for HTTPS. Run it through a supervised process in an always-on deployment. Do not expose port 8000 on your router/firewall.
3. Add your own domain to Cloudflare. In the Cloudflare dashboard, **Zero Trust → Access controls → Applications**, create a self-hosted Access application for the hostname you want, for example `app.example.com` (replace example.com with your own domain). Allow only the email addresses/identity groups permitted to access the demo. Set the policy before publishing the route. The application also has its own role-based login.
4. In **Networking → Tunnels**, create a tunnel named `byteworks-ai`. Choose the host OS and run the connector installation command printed by Cloudflare on that machine. The command contains a secret token: never commit or share it.
5. Under the tunnel's **Routes → Add route → Published application**, set the hostname to your Access-protected subdomain and Service URL to `http://127.0.0.1:8000`. Enable **Protect with Access** in tunnel settings to validate the Access application token.
6. Test the URL from a different network and verify that unauthorized visitors cannot reach it. Test role permissions, upload and invitation flows, HTTPS cookies and persistence after restart.
7. On future code updates, review `git pull`, install any dependency changes and restart the supervised app. Preserve the SQLite file, CV upload directory, and model directory or persistent volume. Do not overwrite the database when updating the code.

Official instructions:
- https://developers.cloudflare.com/tunnel/get-started/
- https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/

This is a working academic prototype rather than a production-hardened recruitment service. Before accepting real CVs from the general public, complete a security/privacy review, configure strong unique accounts, shared rate limiting, backup/restore procedures, role/access controls, consent/retention policies and appropriate human-led recruitment validation. Public applicant registration needs a deliberate authentication/access design, rather than reusing the public demo credentials.

## 4. Animation enhancement

Version 3 adds `static/animations.css`, linked globally. The landing hero, job cards, dashboard panels, score rings, skill and analytics bars, recruitment stages, buttons, form focus and interview cards animate without JavaScript. All animation is finite and respects the user's reduced-motion system preference. Scores and applicant records are unchanged.

