# CareFlow

**AI-assisted outpatient intake, triage, booking and consultation, with the doctor in control. Runs on OpenEMR.**

CareFlow takes a patient from "I have a problem" to a signed consultation record:

1. **Intake.** The patient registers once, describes the problem to an AI intake assistant, and uploads documents.
2. **Triage.** Rules written by the clinic set the visit's priority. A red flag stops intake and tells the patient to
   call an ambulance.
3. **Booking.** The visit is routed to a department, and the patient books a doctor's time straight onto the clinic's
   OpenEMR calendar.
4. **Pre-screening.** Before the visit the doctor gets a briefing: the history, flagged discrepancies, AI reads of
   uploaded scans, and an AI differential diagnosis to accept or dismiss.
5. **Consultation.** The doctor writes the OPD consultation report (the AI may draft it) and signs it with their
   OpenEMR password.
6. **Release.** The patient gets their prescription and advice, on screen and as a PDF, and the signed content is
   written to the hospital chart.

The core principle: **AI drafts and suggests, code decides, the doctor signs.** Priority comes only from
deterministic rules. AI output is labelled decision support and shown only to clinicians. Nothing clinical reaches the
patient or the chart until a doctor has signed it.

> **Proof of concept. Synthetic test data only.** Never point CareFlow at an OpenEMR instance that holds real patient
> records. See [Security status](#security-status).

## Contents

- [Features](#features)
- [How it fits together](#how-it-fits-together)
- [Tech stack](#tech-stack)
- [Getting started](#getting-started)
- [Configuration](#configuration)
- [Everyday commands](#everyday-commands)
- [Project structure](#project-structure)
- [Guarantees enforced in code](#guarantees-enforced-in-code)
- [Troubleshooting](#troubleshooting)
- [Documentation](#documentation)
- [Security status](#security-status)

## Features

| Area | What it does | Guide |
|---|---|---|
| Registration and intake | One-time registration that creates the OpenEMR record. A streamed AI interview asks the clinic's required questions, then a focused history. After 8 questions the patient may stop early; an AI completeness check may warn them, but they can still continue. | [01](docs/features/01-registration-and-intake.md) |
| Documents | Multi-file upload with a label per file (5 MB each, up to 10 at once). Required documents with "skip with a reason". Prescriptions are read for medicine names. Images and scans are read by AI for the doctor. | [02](docs/features/02-documents-and-ai-file-reads.md) |
| Triage and emergencies | Deterministic clinic rules set the priority, with evidence. Red-flag rules stop intake with an ambulance message and no booking. | [03](docs/features/03-triage-and-emergencies.md) |
| Department routing | An AI router, checked against clinic policy, picks the department. Keyword rules are the fallback. | [04](docs/features/04-department-routing.md) |
| Appointments | 30-minute slots from each doctor's OpenEMR office hours, held per case so nobody double-books, and booked the moment the patient confirms. | [05](docs/features/05-appointments-and-booking.md) |
| Pre-screening | A durable background workflow runs triage, routing, discrepancy checks, file reads and the clinician briefing. | [06](docs/features/06-prescreening-and-clinician-briefing.md) |
| AI differential and assistant | Suggested diagnoses the doctor accepts, edits or dismisses, plus a case-aware chat assistant for the doctor. | [07](docs/features/07-ai-differential-and-doctor-assistant.md) |
| Consultation report | A structured OPD record, optionally AI-drafted, signed with the doctor's OpenEMR password, versioned until release. | [08](docs/features/08-consultation-report-and-signing.md) |
| Release and PDF | Releases the visit summary and syncs the chart. PDFs: a prescription copy for the patient, the full OPD record for clinicians. | [09](docs/features/09-visit-release-and-report-pdf.md) |
| Follow-up visits | Revisit a completed visit: same department, previous doctor listed first. Doctors see their own past patients. | [10](docs/features/10-follow-up-visits.md) |
| Referrals | Doctor-to-doctor referral that opens and books a linked visit in another department. | [11](docs/features/11-referrals.md) |
| Administration | Clinic setup, triage rules, doctor onboarding and office hours, letterhead, and an administrative patient directory. | [12](docs/features/12-administration.md) |
| Identity, security and audit | Keycloak sign-in, a same-origin BFF, deny-by-default access, step-up signing, and a full audit trail. | [13](docs/features/13-identity-security-and-audit.md) |

## How it fits together

```mermaid
flowchart LR
    B[Browser] -->|same origin only| FE[Next.js<br/>pages + BFF]
    FE -->|session cookie| API[FastAPI backend]
    FE -->|OIDC login| KC[Keycloak]
    API --> PG[(Postgres<br/>CareFlow data)]
    API -->|FHIR + REST| OE[OpenEMR]
    API -->|doctors, hours, bookings| MDB[(OpenEMR MariaDB)]
    API -->|agents| LLM[LLM provider]
    API -.optional.-> LF[Langfuse]
```

| System | Owns |
|---|---|
| **Next.js frontend** | The patient, doctor and admin screens. It is a same-origin proxy (BFF): the browser never sees an OAuth token or the backend address. |
| **FastAPI backend** | The visit workflow: intake, triage, routing, booking, pre-screening, AI features, signing, release, audit. Stores cases in its own Postgres database. |
| **OpenEMR** | The hospital system and **source of truth** for patients, doctors, office hours, the calendar and chart documents. |
| **Keycloak** | **Logins only**: who you are and your role (`patient`, `clinician`, `admin`). It holds nothing clinical. |
| **Langfuse** (optional) | Traces every AI agent run (prompt, tool calls, response, tokens, latency), grouped per case. |

## Tech stack

| Layer | Choice |
|---|---|
| Frontend | Next.js 16 App Router, React 19, Tailwind CSS v4, TypeScript (strict), Playwright |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2, Pydantic v2, Alembic |
| Agents | agno 2.9 with strict typed outputs; function-step workflows on a durable PostgreSQL job queue |
| LLM | Anthropic (default) or any OpenAI-compatible API |
| Identity | Keycloak 26, OIDC Authorization Code + PKCE, opaque HttpOnly CareFlow sessions |
| Data | PostgreSQL 16; uploads on local disk |
| Hospital system | OpenEMR 8.3 (FHIR + REST API, plus its MariaDB for doctor provisioning) |
| PDF | fpdf2 |
| Tracing | Langfuse (optional), via OpenInference agno instrumentation |

## Getting started

This takes a fresh clone to a running app, about 20 minutes, most of it waiting for containers. Every step ends with
a check; don't move on until it passes. At the end you have an administrator, seven demo doctors across the six
departments with office hours, and every login in the repo-root `.creds` file.

> **Using Claude Code?** Open this repo and ask *"set up CareFlow from scratch"*. [CLAUDE.md](CLAUDE.md#first-time-setup-from-scratch)
> has the same steps written for it, including the ones done here through admin screens. It asks you for the model API
> key and the logins to create.

### Prerequisites

| Tool | Version | Check |
|---|---|---|
| Docker Desktop (or Docker Engine + Compose v2), running | any recent | `docker compose version` |
| Python | 3.12 | `python3.12 --version` |
| Node.js | 20 or newer | `node --version` |
| An LLM API key | Anthropic (default) or any OpenAI-compatible API | |

Commands are for macOS/Linux. On Windows (PowerShell): activate the venv with `.\venv\Scripts\Activate.ps1`, use
`copy` instead of `cp`, and `py -3.12` instead of `python3.12`.

### Services and ports

| Service | Address | Started by |
|---|---|---|
| Frontend | http://localhost:3000 | `npm run dev` |
| Backend API | http://localhost:8000 (`/docs`, `/health`, `/ready`) | `uvicorn` |
| CareFlow Postgres | `localhost:5435`, database `healthcare_agent` | compose `db` |
| OpenEMR | http://localhost:8300 · https://localhost:8443 | compose `openemr` |
| OpenEMR MariaDB | `localhost:3307` | compose `openemr-mariadb` (starts with `openemr`) |
| Keycloak | http://localhost:8500 (admin console at `/admin/`) | compose profile `auth` |
| Langfuse (optional) | http://localhost:2000 | compose profile `tracing` |

All ports bind to `127.0.0.1` only. If one is taken, stop whatever uses it (`lsof -i :8000`) rather than changing
ports: the URLs above are wired into the Keycloak realm, the OpenEMR client and the env files.

### Step 1. Containers

```bash
cp .env.example .env                 # container passwords; the defaults are fine on a laptop
docker compose --profile auth up -d db openemr keycloak
docker compose ps                    # db, openemr-mariadb, openemr, keycloak-db, keycloak
```

OpenEMR installs itself on first boot, which takes **3-5 minutes**. Keycloak takes about a minute and imports
[`infra/keycloak/careflow-realm.json`](infra/keycloak/careflow-realm.json): the `careflow` realm, the `careflow-web`
login client, the `careflow-admin` service client and the roles `patient`, `clinician`, `admin`. No users.

**Check:**
- http://localhost:8300 shows the OpenEMR login page, and `admin` / `OPENEMR_ADMIN_PASSWORD` (default `Careflow@2026`)
  logs in.
- http://localhost:8500/realms/careflow/.well-known/openid-configuration returns JSON.

### Step 2. Backend install and config

```bash
cd backend
python3.12 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

In `backend/.env`:

| Setting | Value |
|---|---|
| `AUTH_SESSION_SECRET` | Output of `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `ANTHROPIC_API_KEY` | Your key. `LLM_PROVIDER=anthropic` and `LLM_MODEL=claude-sonnet-5-5` are already set. For an OpenAI-compatible API, use the commented block instead. |
| `OPENEMR_USERNAME` / `OPENEMR_PASSWORD` | Already `admin` / `Careflow@2026`; change if you changed `OPENEMR_ADMIN_PASSWORD` |
| `OPENEMR_MYSQL_PASSWORD` | Already `Careflow@2026`; must match `OPENEMR_DB_PASSWORD` in the root `.env` |
| `OPENEMR_CLIENT_ID` / `_SECRET` | Step 3 |
| `KEYCLOAK_ADMIN_CLIENT_SECRET` | Step 4 |

### Step 3. Register CareFlow with OpenEMR

From `backend/` with the venv active:

```bash
python scripts/openemr_register_client.py --out .env.openemr-client.json
```

1. Copy `client_id` and `client_secret` from `.env.openemr-client.json` into `backend/.env` as `OPENEMR_CLIENT_ID` and
   `OPENEMR_CLIENT_SECRET`. The file holds a secret and is gitignored; keep it out of commits.
2. In OpenEMR (http://localhost:8300, logged in as `admin`): **Administration → System → API Clients**, open
   *CareFlow*, click **Enable Client**. New clients start disabled.

OpenEMR fixes a client's scopes when it is registered. If a later change adds a scope (referrals added
`user/transaction.*`), register a new client and replace both values. If the APIs are off on an older volume, enable
them under **Administration → Config → Connectors**.

### Step 4. Keycloak service client secret

The `careflow-admin` client creates patient and doctor logins. Its secret is generated on first boot:

1. Open http://localhost:8500/admin/ and log in with `KEYCLOAK_ADMIN_USERNAME` / `KEYCLOAK_ADMIN_PASSWORD` (default
   `admin` / `Careflow@2026`).
2. Switch to the **careflow** realm, then **Clients → careflow-admin → Credentials**, and copy the client secret.
3. Paste it into `backend/.env` as `KEYCLOAK_ADMIN_CLIENT_SECRET`.

### Step 5. Database and API

```bash
python scripts/seed.py               # creates the CareFlow tables (migrations) and syncs the clinic's triage rules
uvicorn app.main:app --reload --no-access-log
```

**Check** (in another terminal):
- `curl localhost:8000/health` returns `{"status":"ok",...}`.
- `curl localhost:8000/ready` returns `"database":"ok"` and `"hospital_system":"ok"`. If `hospital_system` is
  `unavailable`, recheck step 3: the client is enabled, and the id, secret, username and password are right.

### Step 6. Frontend

```bash
cd frontend
npm install
cp .env.example .env.local           # BACKEND_URL and IDENTITY_PROVIDER_ORIGIN; the defaults match this guide
npm run dev
```

**Check:** http://localhost:3000 shows the home page with Patient, Doctor and Admin.

### Step 7. Demo doctors

With the API set up (OpenEMR and Keycloak running, `backend/.env` complete), from `backend/`:

```bash
python scripts/seed_doctors.py --dry-run    # shows who would be created
python scripts/seed_doctors.py
```

This creates seven doctors through the same code path as **Admin → Doctors → Add doctor**. Each is a real OpenEMR
practitioner with a synthetic NPI and their department's specialty, office hours Monday-Saturday 09:00-13:00 and
14:00-18:00 for the next 8 weeks, and a CareFlow login (role `clinician`):

| Username | Department |
|---|---|
| `dr.asha.rao`, `dr.vikram.mehta` | General Medicine (the default department, where most visits land) |
| `dr.neha.kapoor` | Cardiology |
| `dr.arjun.iyer` | Pulmonology |
| `dr.rohan.das` | Orthopedics |
| `dr.meera.nair` | Dermatology |
| `dr.kabir.singh` | ENT |

Each gets its own random password, which is **appended to the repo-root `.creds` file**; nothing is printed. The same
login works in CareFlow (Doctor) and in OpenEMR, and it is the password the "Confirm as" box asks for when the doctor
signs. Rerunning skips doctors that already exist. Their hours run out after 8 weeks: extend them in
**Admin → Doctors**.

**Adding more doctors:** sign in as the administrator (step 8) and use **Admin → Doctors → Add doctor**. Pick the
department and specialty, set the hours, and choose a username and password (9+ characters, three of lowercase,
uppercase, number, symbol). Add the new login to `.creds` yourself. To add one to the seeded set, add a line to
`ROSTER` in [`backend/scripts/seed_doctors.py`](backend/scripts/seed_doctors.py) and rerun it.

### Step 8. Administrator and patients

| Role | How |
|---|---|
| **Administrator** | In the Keycloak console, realm **careflow**: **Users → Create user** (username e.g. `clinic.admin`). On the **Attributes** tab add `clinic_id` = `qss-demo-clinic`. On **Credentials**, set a password with *Temporary* off. On **Role mapping**, assign the realm role `admin`. Add it to `.creds`. The admin role manages the clinic and its doctors; it never opens a case. |
| **Patient** | Click **Patient** on the home page and register. CareFlow creates the login (`patient-xxxxxxxx`) and shows the password once: add it to `.creds`. The identity form then creates the patient's OpenEMR record. |

Keycloak puts attributes into the token only at login: after changing a user's attributes, sign out and in again.
`.creds` is gitignored; keep every test login there.

### Step 9. Try it end to end

1. As a **patient**, describe a problem (e.g. "fever and a sore throat for 3 days"), answer the questions, and
   optionally attach a report.
2. When intake finishes, the visit is routed to a department and **a doctor is assigned automatically**: the one with
   the earliest free time. The patient sees that doctor's time pre-selected and can pick another doctor or time; it
   is booked on the doctor's OpenEMR calendar as soon as they confirm.
3. The patient's **My visits** tab shows the department and the assigned doctor.
4. Sign out, look up that doctor in `.creds`, and sign in as them (**Doctor** on the home page). The case is in their
   worklist with the briefing, document summaries and AI differential. Signing the consultation report asks for the
   same password.

For a fuller walkthrough see [Manual end-to-end testing](docs/MANUAL_E2E_TESTING.md), or run
`python scripts/smoke.py` to push one case through over HTTP.

### Day to day

| To | Run |
|---|---|
| Start everything | `docker compose --profile auth up -d db openemr keycloak`, then the backend (`source venv/bin/activate && uvicorn app.main:app --reload --no-access-log`) and the frontend (`npm run dev`) |
| After pulling changes | `pip install -r requirements.txt` and `python scripts/seed.py` in `backend/`; `npm install` in `frontend/` |
| Add the demo doctors again (e.g. after wiping volumes) | `python scripts/seed_doctors.py` in `backend/` |
| Stop | `Ctrl+C` the backend and frontend, then `docker compose --profile auth stop` |
| Wipe CareFlow cases (keeps OpenEMR and logins) | `python scripts/seed.py --reset`. **Destructive.** |
| Wipe everything, back to step 1 | `docker compose --profile auth down -v`. **Destroys every volume**, including OpenEMR and Keycloak data. |

### Optional extras

- **Agent tracing.** `docker compose --profile tracing up -d`, create a project at http://localhost:2000, then set
  `LANGFUSE_HOST=http://localhost:2000`, `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` in `backend/.env`. Leave them
  unset otherwise, or every run logs export errors.
- **Health-topic search** for patient questions: set `TAVILY_API_KEY`.
- **Sample uploads** (synthetic X-ray, scanned lab report, prescription photo): keep them in a repo-root `test-files/`
  folder, which is gitignored.

## Configuration

`backend/.env` (template: [`backend/.env.example`](backend/.env.example); every setting is defined in
[`app/core/config.py`](backend/app/core/config.py)):

| Setting | Purpose |
|---|---|
| `DATABASE_URL` | CareFlow Postgres (`localhost:5435` with compose) |
| `AUTH_SESSION_SECRET`, `AUTH_COOKIE_SECURE` | Session encryption; `False` for local HTTP, `True` behind HTTPS |
| `KEYCLOAK_ADMIN_CLIENT_ID` / `_SECRET` | Service client that creates patient logins and doctor logins |
| `OPENEMR_CLIENT_ID` / `_SECRET`, `OPENEMR_USERNAME` / `_PASSWORD` | OpenEMR API access |
| `OPENEMR_MYSQL_*` | OpenEMR's MariaDB (`localhost:3307`), used only to provision doctors, office hours and bookings |
| `LLM_PROVIDER` | `anthropic` (default) or `openai` (any OpenAI-compatible endpoint at `LLM_BASE_URL`) |
| `LLM_MODEL`, `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | The model for every agent. The template sets `claude-sonnet-5-5`; always set `LLM_MODEL` explicitly, because the code default is an OpenAI model. |
| `LLM_SUPPORTS_EFFORT` | `true` only for reasoning models (they reject `temperature`) |
| `TAVILY_API_KEY` | Optional health-topic search for patient questions |
| `LANGFUSE_HOST` / `_PUBLIC_KEY` / `_SECRET_KEY` | Optional tracing. Unset means no tracing. |
| `MAX_UPLOAD_MB` (5), `INTAKE_STOP_OFFER_AFTER` (8), `INTAKE_MAX_FOCUSED_QUESTIONS` (6), `FILE_READ_*` | Product limits; see the feature guides |

If the model is missing or down, the app still runs. Intake keeps the transcript but never guesses a fact, and every AI
feature either falls back to a code path or says it is unavailable.

**Clinic policy** lives in [`backend/data/hospitals/qss-demo-clinic.yaml`](backend/data/hospitals/qss-demo-clinic.yaml):
- the clinic's name and timezone;
- departments and the NUCC specialty codes that map doctors into them;
- routing keywords and AI routing policy;
- appointment types;
- required intake fields and documents;
- triage rules (a fallback rule is mandatory).

Edit it in **Admin → Configuration**, which re-syncs the rules on save, or by hand, then run `python scripts/seed.py`.

## Everyday commands

| Where | Command | What it does |
|---|---|---|
| `backend/` | `uvicorn app.main:app --reload --no-access-log` | Run the API |
| `backend/` | `python scripts/seed.py` | Apply migrations and sync triage rules. Safe to rerun; run it after pulling model or rule changes. |
| `backend/` | `python scripts/seed.py --reset` | Drop all CareFlow tables first. **Destructive**, local demo only. |
| `backend/` | `python scripts/migrate.py` | Apply migrations only |
| `backend/` | `python scripts/seed_doctors.py [--dry-run]` | Create the seven demo doctors (skips existing ones) and append their logins to `.creds` |
| `backend/` | `python scripts/smoke.py` | One case end to end over HTTP (API and OpenEMR running) |
| `backend/` | `python scripts/cleanup_self_register_users.py [--confirm]` | Remove self-registered test patients and their cases (dry run without `--confirm`) |
| `backend/` | `ruff check app tests scripts` · `pytest` · `alembic check` | Lint, tests, schema drift |
| `frontend/` | `npm run dev` · `npm run lint` · `npx tsc --noEmit` | Develop, lint, type-check |
| `frontend/` | `npm run build` · `npm run test:e2e` | Production build; Playwright end-to-end tests (builds first) |
| root | `docker compose --profile tracing up -d` | Start self-hosted Langfuse |

Integration tests use the real OpenEMR and Postgres from `backend/.env`; they are skipped with a reason when either is
unreachable. Only the intake LLM agents (and a deliberately failing HMS in a few tests) are ever stubbed. Never run
`npm run build` while `npm run dev` is using the same `.next` folder.

## Project structure

```
backend/
  app/
    api/v1/          thin routers (prefix /api/v1/healthcare) + serializers
    services/        every gate and side effect: intake, attachments, booking, review, reports, referrals, ...
    domain/          pure rules, no I/O: triage_engine, routing, scheduling, lifecycle, intake_fields
    agents/          agno agents (one typed function each, no DB access)
    workflows/       prescreen and finalize, run by a durable job queue
    integrations/hms/openemr/   the OpenEMR adapter (auth, FHIR, REST, provisioning)
    security/        OIDC, sessions, CSRF, role/clinic/ownership authorization, rate limits
    models/ schemas/ core/ db/
  data/hospitals/    clinic policy YAML
  scripts/           seed, migrate, smoke, OpenEMR client registration, test-user cleanup
  tests/
frontend/src/
  app/               routes: /patient, /doctor, /cases/[id], /admin, plus the auth and /api/careflow BFF handlers
  features/          intake, doctor, case, admin screens
  components/ lib/   UI primitives, typed API client, constants
infra/keycloak/      realm import
docs/                feature guides, API reference, architecture, operator guide
```

## Guarantees enforced in code

- **Priority is rule-based only.** `app/domain/triage_engine.py` is pure and deterministic, and every result carries
  rule codes and evidence.
- **Emergencies short-circuit.** A red-flag rule ends intake on the turn it matches, with a code-written ambulance
  message and no booking offer.
- **AI suggests, the doctor signs.** The AI differential, file reads, report drafts and the doctor assistant are
  clinician-only. Only signed content reaches the patient or the chart.
- **Step-up signing.** Signing a report, declining a case, referring and releasing need the doctor's OpenEMR password
  for the username bound to their login.
- **Deny by default.** Patients reach only cases they own. Clinicians reach only their clinic's cases. Admins get no
  clinical access.
- **Patient-safe view.** The patient API excludes priority, rule evidence, internal notes, AI output, audit and task
  internals.
- **Patient words are kept.** Doctor edits are stored alongside, never over, what the patient said. Uploaded documents
  never become facts or reach triage.
- **Everything is audited.** Every status change goes through one function that writes an audit event.

The full list, written for contributors, is in [CLAUDE.md](CLAUDE.md).

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| http://localhost:8300 doesn't load right after `docker compose up` | OpenEMR is still installing; first boot takes 3-5 minutes (`docker compose logs -f openemr`) |
| `/ready` says `hospital_system: unavailable` | The OpenEMR API client is not enabled, or `OPENEMR_CLIENT_ID` / `_SECRET` / `OPENEMR_USERNAME` / `_PASSWORD` are wrong |
| Every AI feature says it is unavailable | `ANTHROPIC_API_KEY` missing, or `LLM_PROVIDER` and `LLM_MODEL` don't match (an OpenAI model with the Anthropic provider) |
| Patient registration returns 500 | `KEYCLOAK_ADMIN_CLIENT_SECRET` not set |
| Admin → Doctors says the account is not linked to a hospital | The admin's Keycloak user has no `clinic_id` attribute (sign out and in after adding it) |
| A doctor is missing from routing | No NPI or facility in OpenEMR, or a specialty code no department maps |
| Patient sees no times to book | No doctor in that department, or their office hours have run out: run `scripts/seed_doctors.py` or extend hours in Admin → Doctors |
| `seed_doctors.py` says the hospital database is unreachable | OpenEMR's MariaDB isn't up, or `OPENEMR_MYSQL_*` in `backend/.env` is wrong |
| Doctor signing fails with 401 / 403 | Wrong OpenEMR password (401), or `hms_username` doesn't match the OpenEMR username (403) |
| Intake answers "the assistant is unavailable" | No model key, wrong `LLM_MODEL`, or the provider is down |
| Tests connect to the wrong database | `DATABASE_URL` must point at port 5435 with compose |

More in the [operator guide](docs/OPERATOR_GUIDE.md#8-troubleshooting).

## Documentation

| Guide | For |
|---|---|
| [Documentation index](docs/README.md) | the map of all docs, features by role, glossary |
| [Feature guides](docs/README.md#features) | one page per feature: how it works, who sees what, rules, limits, technical reference |
| [API reference](docs/API.md) | all endpoints, who may call them, lifecycle gates |
| [Architecture](docs/ARCHITECTURE.md) | code layout, layering, where the LLM is and is not, HMS boundary |
| [Operator guide](docs/OPERATOR_GUIDE.md) | running the stack, logins, doctor setup, configuration |
| [Manual end-to-end testing](docs/MANUAL_E2E_TESTING.md) | walking the full flow by hand |
| [CLAUDE.md](CLAUDE.md) | rules the code enforces, for contributors and coding agents |

## Security status

In place:
- authentication, ownership checks and clinic scoping;
- CSRF protection, rate limits and step-up signing;
- PHI-redacted logs and encrypted token storage.

This is still **not** a production or compliance claim. Before real patient data, these are required:
- MFA or passkeys for staff;
- patient identity proofing and proxy rules;
- clinician assignment, handoff and break-glass policy;
- encrypted storage for the database and uploads;
- hardened infrastructure with TLS;
- tested backup and recovery;
- an independent security and privacy review.

Details: [Identity, security and audit](docs/features/13-identity-security-and-audit.md).
