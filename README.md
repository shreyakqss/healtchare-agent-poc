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

**Prerequisites:** Docker, Node 20+, Python 3.12. Commands below are for macOS/Linux; on Windows activate the venv with
`.\venv\Scripts\Activate.ps1` and use `copy` instead of `cp`.

### Services and ports

| Service | Address | Started by |
|---|---|---|
| Frontend | http://localhost:3000 | `npm run dev` |
| Backend API | http://localhost:8000 (`/docs` OpenAPI UI, `/health`, `/ready`) | `uvicorn` |
| CareFlow Postgres | `localhost:5435` (database `healthcare_agent`) | compose `db` |
| OpenEMR | http://localhost:8300 · https://localhost:8443 | compose `openemr` |
| OpenEMR MariaDB | `localhost:3307` | compose `openemr-mariadb` (started with `openemr`) |
| Keycloak | http://localhost:8500 (console at `/admin/`) | compose profile `auth` |
| Langfuse | http://localhost:2000 | compose profile `tracing` (optional) |

All ports bind to `127.0.0.1` only.

### 1. Environment and containers

```bash
cp .env.example .env      # Docker passwords; change every one outside a laptop
docker compose --profile auth up -d db openemr keycloak
```

Keycloak imports [`infra/keycloak/careflow-realm.json`](infra/keycloak/careflow-realm.json) on first boot. It creates
the `careflow` realm, the `careflow-web` login client, the `careflow-admin` service client and the three roles, with
no users. Its own console login is `admin` / `KEYCLOAK_ADMIN_PASSWORD`.

### 2. OpenEMR (once per fresh volume)

Compose enables the FHIR/REST APIs and the OAuth2 password grant and creates the OpenEMR admin `admin` /
`OPENEMR_ADMIN_PASSWORD`. Log in at http://localhost:8300 to confirm it is up. Then register CareFlow as an API
client (from `backend/`, once the venv in step 3 exists):

```bash
python scripts/openemr_register_client.py --out .env.openemr-client.json
```

Then:

1. Copy the client id and secret into `backend/.env` as `OPENEMR_CLIENT_ID` / `OPENEMR_CLIENT_SECRET`.
2. In OpenEMR, go to **Administration → System → API Clients**, find *CareFlow* and click **Enable Client**. New
   clients start disabled.
3. Set `OPENEMR_USERNAME` / `OPENEMR_PASSWORD` to the OpenEMR user the backend acts as (the compose `admin` works
   locally).

If the APIs are off (for example, an older volume), enable them under **Administration → Config → Connectors**.
OpenEMR fixes scopes at registration, so adding a capability later means registering a new client.

### 3. Backend

```bash
cd backend
python3.12 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Fill in `backend/.env` (see [Configuration](#configuration)). At minimum, set:
- `AUTH_SESSION_SECRET`: generate it with `python -c "import secrets; print(secrets.token_urlsafe(48))"`;
- `KEYCLOAK_ADMIN_CLIENT_SECRET`: in Keycloak, **careflow realm → Clients → careflow-admin → Credentials**;
- the `OPENEMR_*` values from step 2, and `OPENEMR_MYSQL_PASSWORD`;
- the model: `LLM_PROVIDER`, `LLM_MODEL` and its API key.

Then:

```bash
python scripts/seed.py            # migrate the schema and sync the clinic's triage rules
uvicorn app.main:app --reload --no-access-log
```

### 4. Frontend

```bash
cd frontend
npm install
cp .env.example .env.local        # BACKEND_URL, IDENTITY_PROVIDER_ORIGIN
npm run dev
```

Open http://localhost:3000.

### 5. Accounts

| Role | How to get one |
|---|---|
| **Patient** | Click **Patient** on the home page and register. CareFlow creates the login (`patient-xxxxxxxx`) and shows the password once. This needs `KEYCLOAK_ADMIN_CLIENT_SECRET`. |
| **Administrator** | In Keycloak (realm `careflow`): **Users → Create user**, set a password (Temporary off), assign the realm role `admin`, and add the attribute `clinic_id=qss-demo-clinic`. The admin role gives no clinical access. |
| **Doctor** | Sign in as the admin and use **Admin → Doctors → Add doctor**. In one step it creates the OpenEMR practitioner, their office hours and the Keycloak login (role `clinician`, with `clinic_id` and `hms_username`). Manual setup is in the [operator guide](docs/OPERATOR_GUIDE.md#5-how-doctors-are-set-up). |

Keycloak puts attributes in the token only at login, so sign out and in again after changing them. Keep test logins in
the repo-root `.creds` file.

Next steps: walk the whole flow with [Manual end-to-end testing](docs/MANUAL_E2E_TESTING.md), or run
`python scripts/smoke.py` to push one case through over HTTP.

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
| `LLM_MODEL`, `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | The model for every agent. Set `LLM_MODEL` explicitly: the code default is an OpenAI model. |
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
| `backend/` | `python scripts/seed.py` | Migrate and sync triage rules. Run it after pulling model or rule changes. |
| `backend/` | `python scripts/seed.py --reset` | Drop all CareFlow tables first. **Destructive**, local demo only. |
| `backend/` | `python scripts/migrate.py` | Apply migrations only |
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
| Patient registration returns 500 | `KEYCLOAK_ADMIN_CLIENT_SECRET` not set |
| Admin → Doctors says the account is not linked to a hospital | The admin's Keycloak user has no `clinic_id` attribute (sign out and in after adding it) |
| A doctor is missing from routing | No NPI or facility in OpenEMR, or a specialty code no department maps |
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
