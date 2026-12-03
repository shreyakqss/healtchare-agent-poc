# CareFlow

**AI-assisted outpatient intake, triage, booking and consultation, with the doctor in control. Runs on OpenEMR.**

CareFlow takes a patient from "I have a problem" to a signed consultation record:

1. The patient registers once, then describes their problem to an AI intake assistant and uploads their documents.
2. Rules written by the clinic set the visit's priority. Red flags stop intake and tell the patient to call an
   ambulance.
3. The visit is routed to a department, and the patient books a doctor's time on the clinic's calendar straight away.
4. Before the visit, the doctor gets a briefing: the history, flagged discrepancies, AI reads of uploaded scans, and an
   AI differential diagnosis to accept or dismiss.
5. The doctor writes the consultation report (the AI may draft it) and signs it with their hospital-system password.
6. On release, the patient gets their prescription and advice (on screen and as a PDF), and the hospital chart is
   updated.

The core principle: **AI drafts and suggests, code decides, the doctor signs.** Priority comes only from
deterministic rules. AI output reaching the doctor is labelled as decision support. Nothing clinical reaches the
patient or the hospital chart until a doctor has signed it.

> **Proof of concept. Synthetic test data only.** Never point CareFlow at an OpenEMR instance that holds real patient
> records. See [Security and compliance status](#security-and-compliance-status).

## Documentation

| Read this | For |
|---|---|
| [Documentation index](docs/README.md) | everything below, plus a feature map by role |
| [Feature guides](docs/README.md#features) | one page per feature: how it works, who sees what, rules, limits, and a technical reference |
| [API reference](docs/API.md) | every endpoint, who may call it, and its gates |
| [Architecture](docs/ARCHITECTURE.md) | code layout, layering rules, where the LLM is and is not |
| [Operator guide](docs/OPERATOR_GUIDE.md) | running, logins, doctor setup, configuration, troubleshooting |
| [Manual end-to-end testing](docs/MANUAL_E2E_TESTING.md) | walking the full flow by hand as each role |
| [CLAUDE.md](CLAUDE.md) | the non-negotiable rules the code enforces (written for contributors and coding agents) |

## Features at a glance

| Area | What it does | Guide |
|---|---|---|
| Registration and intake | One-time registration that creates the OpenEMR record; a streamed AI interview: the clinic's required questions, then a focused history. The patient may stop early once 8 questions are asked, with an AI completeness check and a warning they can bypass. | [01](docs/features/01-registration-and-intake.md) |
| Documents | Multi-file upload with a label per file (5 MB each). Required documents with "skip with reason". Prescriptions are read for medicine names. Images and scans are read by AI for the doctor. | [02](docs/features/02-documents-and-ai-file-reads.md) |
| Triage and emergencies | Deterministic clinic rules set the priority, with evidence. Red-flag rules stop intake with an ambulance message. | [03](docs/features/03-triage-and-emergencies.md) |
| Department routing | An AI router, checked against clinic policy, picks the department; keyword rules are the fallback. | [04](docs/features/04-department-routing.md) |
| Appointments | Slots from each doctor's OpenEMR office hours, held while choosing, booked on confirm. | [05](docs/features/05-appointments-and-booking.md) |
| Pre-screening | A durable background workflow: triage, routing, discrepancy check, file reads, and the clinician briefing. | [06](docs/features/06-prescreening-and-clinician-briefing.md) |
| AI differential and assistant | A differential diagnosis the doctor accepts, edits or rejects, plus a case-aware chat assistant for the doctor. | [07](docs/features/07-ai-differential-and-doctor-assistant.md) |
| Consultation report | A structured OPD record, optionally AI-drafted, signed with the doctor's HMS password, versioned until release. | [08](docs/features/08-consultation-report-and-signing.md) |
| Release and PDF | Releases the visit summary, syncs the chart, and downloads PDFs: a prescription copy for the patient, the full record for clinicians. | [09](docs/features/09-visit-release-and-report-pdf.md) |
| Follow-up visits | Revisit a completed visit; it goes to the same department, with the same doctor listed first. | [10](docs/features/10-follow-up-visits.md) |
| Referrals | Doctor-to-doctor referral that opens and books a linked visit in another department. | [11](docs/features/11-referrals.md) |
| Administration | Clinic setup, doctor onboarding and office hours, letterhead, and an administrative patient directory. | [12](docs/features/12-administration.md) |
| Identity, security and audit | Keycloak sign-in, a same-origin BFF, deny-by-default access, step-up signing, and a full audit trail. | [13](docs/features/13-identity-security-and-audit.md) |

## Stack

| Layer | Choice |
|---|---|
| Frontend | Next.js 16 App Router, React 19, Tailwind v4, TypeScript strict |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2, Pydantic v2, Alembic |
| Agent layer | agno 2.9 agents with strict typed outputs; function-step workflows on a durable PostgreSQL job queue |
| LLM | Anthropic (default) or any OpenAI-compatible API, set by `LLM_PROVIDER` / `LLM_MODEL` |
| Identity | Keycloak 26, OIDC Authorization Code + PKCE, opaque HttpOnly CareFlow sessions |
| Storage | PostgreSQL 16; uploads on local disk |
| Hospital system | OpenEMR 8 over FHIR and REST, behind the `HMSClient` boundary |
| PDF | fpdf2 (server-generated reports) |
| Tracing (optional) | Langfuse, via OpenInference agno instrumentation |

## Run locally

Prerequisites: Docker, Node 20+, Python 3.12. Commands are shown for macOS/Linux; on Windows activate the venv with
`.\venv\Scripts\Activate.ps1` and use `copy` instead of `cp`.

### Ports

| Service | URL | Notes |
|---|---|---|
| Frontend (Next.js) | http://localhost:3000 | what you open in the browser |
| Backend (FastAPI) | http://localhost:8000 | `/docs` for the OpenAPI UI, `/health` for liveness |
| Postgres | localhost:5432 | this project's own `healthcare_agent` database only |
| Keycloak (identity) | http://localhost:8500 | admin console at `/admin/master/console/` |
| OpenEMR (HMS) | http://localhost:8300 (HTTP), https://localhost:8443 (HTTPS) | the hospital system CareFlow talks to |
| OpenEMR's own MariaDB | internal only | OpenEMR's database, separate from Postgres |

### 1. Start the containers

```bash
docker compose --profile auth up -d db openemr keycloak
```

This also starts `openemr-mariadb`. `infra/keycloak/careflow-realm.json` is imported on Keycloak's first boot: it
creates the `careflow` realm, the `careflow-web` client and the `patient` / `clinician` / `admin` realm roles, with no
users. Keycloak's own admin login is `admin` / `KEYCLOAK_ADMIN_PASSWORD`.

Every default credential is a published, local-development-only value. Copy [`.env.example`](.env.example) to `.env` in
the repo root and change every password before running this anywhere but a laptop.

### 2. OpenEMR one-time setup

On a fresh install, `docker-compose.yml` enables the REST/FHIR APIs and the OAuth2 password grant and creates the
admin login `admin` / `OPENEMR_ADMIN_PASSWORD`. Log in at http://localhost:8300 to confirm it is up. Then, from
`backend/` after step 3's venv exists, register the CareFlow OAuth client:

```bash
python scripts/openemr_register_client.py --base-url http://localhost:8300 --out .env.openemr-client.json
```

Copy the client id and secret into `backend/.env` as `OPENEMR_CLIENT_ID` / `OPENEMR_CLIENT_SECRET`, then:

- In OpenEMR, go to **Administration → System → API Clients**, find the *CareFlow* client and click **Enable Client**.
  Clients registered this way start disabled.
- Set `OPENEMR_USERNAME` / `OPENEMR_PASSWORD` in `backend/.env` to the OpenEMR user the backend authenticates as.

If the APIs are not enabled (an older volume, for example), turn them on under **Administration → Config →
Connectors**: "OpenEMR Standard FHIR REST API", "OpenEMR Standard REST API" and "OAuth2 Password Grant". Adding a
capability later means registering a new client, because OpenEMR fixes scopes at registration time.

### 3. Backend

```bash
cd backend
python3.12 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"   # paste as AUTH_SESSION_SECRET in .env
# fill in OPENEMR_* from step 2 and the model settings (LLM_PROVIDER, LLM_MODEL, ANTHROPIC_API_KEY or OPENAI_API_KEY)
python scripts/migrate.py
python scripts/seed.py            # tables + triage-rule sync; --reset to pick up a model change
uvicorn app.main:app --reload --no-access-log
```

If the model is not configured or is down, the API still runs. Intake keeps the transcript but never guesses a fact,
and every AI feature falls back to a code path or says it is unavailable.

### 4. Frontend

```bash
cd frontend
npm install
cp .env.example .env.local
npm run dev
```

### 5. Create users

In Keycloak (http://localhost:8500/admin/master/console/#/careflow/users), create one user per role: **Create user →
Credentials** (set a password with **Temporary** off) **→ Role mapping**.

- **Patient**: role `patient`.
- **Clinician**: role `clinician`, plus the attributes `clinic_id=<clinic id>` and `hms_username=<their OpenEMR
  username>`. Sign out and in again after setting attributes. Admins normally onboard doctors through **Admin →
  Doctors**, which does this for you (see the [operator guide](docs/OPERATOR_GUIDE.md)).
- **Administrator**: role `admin`. This grants no clinical case access.

## Surfaces

| Route | Who | Purpose |
|---|---|---|
| `/patient` | signed-in patient | book a visit (intake chat, documents, appointment), My visits, Documents, Profile, released visit summary and PDF |
| `/doctor` | clinician in the active clinic | worklist, past patients, consultation, referrals, release |
| `/cases/[id]` | clinician in the case's clinic | full case: briefing, AI diagnosis, documents, history, audit |
| `/admin` | administrator | clinic setup, doctors and hours, letterhead, patient directory (no clinical access) |

## Guarantees enforced in code

- **Priority is rule-based only.** `app/domain/triage_engine.py` is pure and deterministic, and every result carries
  rule codes and evidence. No model ever sets a priority.
- **Emergencies short-circuit.** A red-flag rule ends intake on the turn it matches, with a code-written ambulance
  message and no booking offer.
- **AI suggests, the doctor signs.** The AI differential, file reads, report drafts and the doctor assistant are
  clinician-only decision support. Only what a doctor signs reaches the patient or the chart.
- **Step-up signing.** Signing a report, declining a case, referring and releasing each need the doctor's OpenEMR
  password for the username bound to their Keycloak account.
- **Deny by default.** Patients reach only cases they own. Clinicians reach only their clinic's cases. The admin role
  grants no clinical access.
- **Patient-safe projection.** The patient API never returns priority, rule evidence, internal notes, AI output, audit
  or task internals.
- **Patient words are kept.** Doctor edits are stored alongside, never over, what the patient said. Uploaded documents
  never become facts or reach triage.
- **Everything is audited.** Every status change goes through one function that writes an audit event.

## Verification

```bash
# backend/
ruff check app tests scripts
pytest                       # integration tests need Postgres + OpenEMR and skip with a reason otherwise
python scripts/smoke.py      # end-to-end over HTTP; API and OpenEMR must be running
alembic check

# frontend/
npm run lint
npx tsc --noEmit
npm run build                # never while `next dev` is running on the same .next
npm run test:e2e
```

## Security and compliance status

Authentication, ownership checks, clinic scoping, CSRF protection, step-up signing, PHI-redacted logs and encrypted
token storage are in place. This is still **not** a production or compliance claim. Before real patient data, the
following are required: MFA or passkeys for staff, patient identity proofing and proxy rules, clinician
assignment/handoff/break-glass policy, encrypted storage for the database and uploads, hardened infrastructure with TLS,
tested backup and recovery, and an independent security and privacy review. See
[Identity, security and audit](docs/features/13-identity-security-and-audit.md).
