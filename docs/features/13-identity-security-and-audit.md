# Identity, security and audit

> Keycloak signs people in, FastAPI decides what each person may see and do, the browser holds only an opaque session cookie, clinical sign-offs are re-confirmed with the doctor's hospital-system password, and every case change leaves an audit row.

| | |
|---|---|
| **Used by** | Patient, Doctor, Admin |
| **Where in the app** | Landing page role cards, sign-in and sign-out; every screen through `/api/careflow`; password confirmation ("Confirm as *name*") on review, report, referral and release |
| **Status** | Implemented (POC) |

## Overview

CareFlow handles health information for three kinds of user: patients, doctors and clinic administrators. Each must reach only what is theirs: a patient their own visits, a doctor their own clinic's cases, an administrator their clinic's setup and nothing clinical.

Responsibilities are split. **Keycloak** owns authentication and coarse roles (`patient`, `clinician`, `admin`) and carries two claims for staff: `clinic_id` and `hms_username`. **FastAPI** owns everything finer: who owns a case, which clinic a case belongs to, where a case is in its lifecycle, and whether an action is allowed. **Next.js** is a same-origin backend-for-frontend (BFF): the browser talks only to it, and OAuth tokens never reach browser code or storage.

The key principle is deny by default. A route opens only for the right role, a case opens only for its owner or a clinician of its clinic, and actions that write to the hospital chart need a second, per-action proof of identity from the doctor.

## How it works

### Signing in

1. The landing page offers role cards. A staff member or returning patient goes to `/api/auth/login`, which forwards to FastAPI `GET /auth/login`.
2. FastAPI creates a random `state`, `nonce` and PKCE verifier, stores them in a signed, HttpOnly transaction cookie (`careflow_oidc_transaction`, valid 10 minutes) and redirects to Keycloak with `response_type=code`, `code_challenge_method=S256` and the `careflow-web` client.
3. Keycloak returns to `/api/auth/callback`. FastAPI checks `state`, exchanges the code with the PKCE verifier, and verifies both tokens: RS256 only, keys from the realm's JWKS, issuer, audience (`careflow-api` for the access token, `careflow-web` plus the `nonce` for the ID token), and the same subject in both.
4. The account must hold at least one CareFlow role, or sign-in is refused ("This account has no CareFlow role."). The user row is synced from the claims (keyed by issuer and subject).
5. FastAPI stores the access, refresh and ID tokens encrypted in an `AuthSession` row and sets two cookies: `careflow_session` (random, HttpOnly) and `careflow_csrf` (random, readable by page script). Only SHA-256 hashes of both values are stored. The browser is redirected to the requested page, which must be a same-site relative path; anything else becomes `/`.

### New patient

1. A new patient chooses to start as a new patient. `/api/auth/self-register` calls FastAPI, which creates a Keycloak user `patient-xxxxxxxx` with a random password and the `patient` role, signs it in directly and opens a session.
2. The username and password are returned once, so the patient can save them ("Your account is ready"). Keycloak's own self-registration is off in the realm import.

### Every request

1. Client components call `/api/careflow/<path>` only. For `POST`, `PUT`, `PATCH` and `DELETE` the client sends the `careflow_csrf` value in `x-csrf-token`; the BFF refuses the request with 403 unless header and cookie match, then forwards to `/api/v1/healthcare/<path>` with the cookie, content type and CSRF header. It returns only `content-type`, `content-disposition` and `cache-control`.
2. Server components call FastAPI directly with only the `careflow_session` cookie and render pages with `initial*` data.
3. FastAPI looks up the session by hash, rejects revoked or expired rows, and for unsafe methods checks the double-submit CSRF value against both the cookie and the stored hash. When the access token is within 30 seconds of expiry it is refreshed with the refresh token under a row lock; a failed refresh revokes the session.
4. API clients (scripts, tests) may instead send `Authorization: Bearer <access token>`, verified the same way. Bearer requests carry no cookie, so the CSRF check does not apply.

### Authorization

| Gate | Where | Effect |
|---|---|---|
| Role | `require_roles(...)` on every application route | 403 "This account does not have access to this area." |
| Patient case | `case_for_principal`: a `CaseOwner` row for this user | Otherwise 404 "Patient case not found." (existence is not revealed) |
| Clinician case | `case_for_principal`: `clinician` role and `clinic_id` equal to the case's clinic | Otherwise 404 |
| Clinic lists | `cases_for_principal`: clinician lists filtered to `clinic_id` (403 without one); patient lists joined to `CaseOwner` | No cross-clinic or cross-patient rows |
| Active clinic | `require_active_clinic` on clinic config (for clinicians), roster, own hours and the clinician HMS patient reads | 403 "This account is not assigned to the active clinic." |
| Admin | `admin` role on admin routes; admin alone passes no case gate | An admin-only login cannot list or open cases |
| Pages | `requireRole()` in `lib/auth.ts` | Not signed in: redirect to login; wrong role: `/?access=denied` |

### Step-up: the doctor's hospital password

1. Recording a review (`/review`), signing a consultation report (`/consultation-notes`), referring (`/referrals`) and releasing (`/finalize`) each carry a username and the doctor's OpenEMR password, entered under "Confirm as *name*".
2. The username must equal the `hms_username` claim of the signed-in login (403 "Use the hospital-system account assigned to your CareFlow login." otherwise).
3. `clinician_identity.verify_clinician()` checks the password with OpenEMR; a rejection is 401 "Invalid clinician credentials." The verified practitioner is what the action records (`doctor:<id>` in the audit).
4. These four routes share the `clinician.verify` rate limit.

### Signing out and revocation

1. **Sign out** posts to `/api/auth/logout`. FastAPI requires the CSRF value, revokes the session row and returns Keycloak's logout URL (with `id_token_hint`). The BFF clears both cookies even if Keycloak cannot be reached.
2. An admin can revoke every active session of a user with `POST /auth/users/{user_id}/revoke-sessions`.
3. A background task deletes session rows expired or revoked longer than `AUTH_SESSION_RETENTION_DAYS` ago, and expired rate-limit buckets.

## Who sees what

| Information | Patient | Doctor | Admin |
|---|---|---|---|
| OAuth access, refresh and ID tokens | Never (server-side, encrypted) | Never | Never |
| `careflow_session` cookie | HttpOnly, not readable by script | Same | Same |
| Own visits: status, review decision, emergency advice, department, doctor, appointment type, bookable times, `doctor_choice` flag, released summary (after `COMPLETED`), consultation mode, appointment reference, letterhead flag, `referred_by` | Yes (patient-safe projection) | Full case detail | No |
| Priority, triage rules and evidence, routing rationale and keywords, transcript analysis, notes, internal summaries, AI differential, file reads, audit, care-task internals | Never | Yes, own clinic | Never |
| Case audit trail | No | `GET /cases/{id}/audit`, own clinic | No |
| Admin audit events | No | No | Written only; no API reads them |

## Rules and safeguards

- Every application route requires authentication and a role; there is no anonymous case access. With `AUTH_MODE` other than `oidc`, authentication fails closed (503).
- Patients reach a case only through a persisted `CaseOwner` row; a case id alone is not a capability.
- Clinicians reach only cases whose `hospital_id` equals their `clinic_id`. Admin never implies clinical access.
- Unsafe cookie-authenticated requests need the CSRF double-submit value, checked by the BFF and again by FastAPI against the stored hash.
- Tokens are encrypted with Fernet keys derived from `AUTH_SESSION_SECRET` or a versioned `AUTH_SESSION_KEYS` keyring; rows written under an older key are re-encrypted with the active key on next use.
- Cookies are `SameSite=Lax`, path `/`, and `Secure` unless `AUTH_COOKIE_SECURE=false` (local http only).
- Every status change goes through `services/lifecycle.transition()`, which validates the transition and writes `status.changed`; moving to `REJECTED` or `FAILED` also releases the slot hold. Every other state change writes its own `AuditEvent` in the same unit of work.
- Logs never carry model content. A log filter replaces phone-number-shaped and `MRN-<digits>` tokens before output, Uvicorn's access log is off, unhandled errors return a generic 500 and are logged by exception type, and HMS failures are logged by exception type only.
- API responses carry `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, a `Permissions-Policy`, an `X-Request-ID`, and HSTS over https. Pages get a per-request nonce Content Security Policy (`frontend/src/proxy.ts`). Interactive API docs are off in production.
- In production (`ENVIRONMENT=production`) startup refuses: `DEBUG` on, `AUTH_MODE` not `oidc`, no versioned keyring, rate limiting off, insecure cookies, any non-https URL or CORS origin, or missing OpenEMR credentials. `CORS_ORIGINS` may never contain `*`.
- Test data only: `OPENEMR_*` must never point at an instance holding real patient records. Generated NPIs and self-registered accounts are synthetic.

## Limits and configuration

| Setting | Default | Effect |
|---|---|---|
| `AUTH_MODE` | `oidc` | Anything else disables authentication (every request 503) |
| `OIDC_ISSUER_URL` | `http://localhost:8500/realms/careflow` | Keycloak realm |
| `OIDC_AUDIENCE` | `careflow-api` | Required access-token audience |
| `OIDC_WEB_CLIENT_ID` | `careflow-web` | Public PKCE client; ID-token audience |
| `OIDC_REDIRECT_URI` | `http://localhost:3000/api/auth/callback` | Callback through the BFF |
| `OIDC_JWKS_TTL_SECONDS` | `300` | JWKS cache; refetched once on an unknown key id |
| `AUTH_SESSION_SECRET` | unset | Required (at least 32 characters) when there is no keyring |
| `AUTH_SESSION_KEYS` / `AUTH_ACTIVE_KEY_ID` | empty / `legacy` | Versioned keyring (each key at least 32 bytes); required in production |
| `AUTH_SESSION_HOURS` | `8` | Absolute session lifetime, capped at login by the refresh-token lifetime Keycloak reports |
| `AUTH_SESSION_RETENTION_DAYS` | `7` | How long expired or revoked session rows are kept |
| `AUTH_MAINTENANCE_SECONDS` | `3600` | Cleanup interval |
| `AUTH_COOKIE_SECURE` | `true` | `Secure` flag on the cookies |
| `RATE_LIMITING_ENABLED` | `true` | Turns the limits below on |
| `FRONTEND_URL` | `http://localhost:3000` | Post-logout redirect |
| `CORS_ORIGINS` | `["http://localhost:3000"]` | Explicit origins only |
| `SESSION_TIMEOUT_MINUTES` | `30` | An unfinished intake (`CREATED`/`INGESTING`) idle longer than this stops accepting answers |
| `KEYCLOAK_ADMIN_CLIENT_ID` / `_SECRET` | unset | `careflow-admin` client for self-registration and doctor logins |
| `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` / `LANGFUSE_HOST` | unset / unset / `https://cloud.langfuse.com` | Agent tracing; both keys must be set |
| `BACKEND_URL`, `IDENTITY_PROVIDER_ORIGIN` (frontend env) | `http://localhost:8000`, `http://localhost:8500` | Server-side backend address; Keycloak origin allowed in the CSP `form-action` |

Rate limits (`security/rate_limits.py`, a shared Postgres counter keyed by a SHA-256 of the identity; over the limit returns 429 with `Retry-After`):

| Scope | Limit | Keyed by | Routes |
|---|---|---|---|
| `auth.login` | 20 / 600 s | client IP | `GET /auth/login` |
| `auth.callback` | 30 / 600 s | client IP | `GET /auth/callback` |
| `auth.self_register` | 20 / 600 s | client IP | `POST /auth/self-register` |
| `intake.start` | 10 / 3600 s | user | Start a visit |
| `intake.message` | 60 / 60 s | user | Chat turns |
| `attachment.upload` | 20 / 300 s | user | Uploads |
| `case.prescreen` | 10 / 600 s | user | Manual pre-screen retry |
| `clinician.verify` | 10 / 300 s | user | Review, consultation notes, referrals, finalize |
| `doctor.assistant` | 30 / 300 s | user | Doctor assistant |
| `doctor.ai_diagnosis` | 10 / 300 s | user | AI differential actions |

The realm import (`infra/keycloak/careflow-realm.json`) sets SSO idle timeout 2 hours and maximum lifespan 8 hours, disables Keycloak registration, and maps `clinic_id`, `hms_username` and `hms_patient_id` user attributes into `careflow-web` tokens.

## When something goes wrong

- **Keycloak unreachable.** The browser cannot reach the Keycloak sign-in page, and a callback whose code exchange fails is sent to `/auth/error`; sign-out still clears the local cookies. Existing sessions keep working until their access token needs a refresh, which then fails and revokes the session (401 "The CareFlow session expired. Sign in again.").
- **Session expired or revoked.** 401; pages redirect to login with a return path.
- **CSRF missing or wrong.** 403 "The CSRF token is missing or invalid." from the BFF or FastAPI.
- **Account disabled** (for example a deactivated doctor's Keycloak login). It cannot sign in, and an existing session ends at its next token refresh. A CareFlow user row marked inactive is refused immediately ("This CareFlow account is disabled.").
- **OpenEMR down during a step-up action.** The password cannot be verified, so review, notes, referral and release do not proceed.
- **Intake idle too long.** 409 "This intake session has been inactive for more than 30 minutes and can no longer accept answers. Please start a new session.", audited once as `session.expired`.
- **One browser, two roles.** The session cookie is per browser, so signing in as another role replaces the first session.
- **Langfuse unreachable.** Spans are exported by a background batch processor; the request itself does not depend on it.

### Data-at-rest and tracing caveats

- The Postgres volume and `UPLOAD_DIR` (uploaded documents, letterheads) are plaintext on local disk. A production deployment needs encrypted storage or a managed database with encryption at rest; only OAuth tokens are encrypted by the application.
- Key custody belongs in a managed secret store; the POC reads keys from `backend/.env`.
- When Langfuse is enabled, every agent run (system prompt, chat history, tool calls and results, response, tokens, latency) is exported, which includes patient content. Traces are grouped per case (`langfuse.session.id` is the case id). Use it only with test data and a Langfuse instance you control.
- Assignment, handoff, coverage, proxy access and break-glass are not modelled: every clinician of a clinic can open every case of that clinic.

---

## Technical reference

### Components

| Layer | File | Responsibility |
|---|---|---|
| Security | [oidc.py](../../backend/app/security/oidc.py) | JWKS cache, RS256 verification, `authenticate()` (bearer or session), `CurrentPrincipal` |
| Security | [sessions.py](../../backend/app/security/sessions.py) | PKCE request, code exchange, self-registration, encrypted session rows, CSRF, refresh, key rewrap, logout, revocation |
| Security | [authorization.py](../../backend/app/security/authorization.py) | `require_roles`, `require_active_clinic`, `require_hms_identity`, `case_for_principal`, `cases_for_principal` |
| Security | [rate_limits.py](../../backend/app/security/rate_limits.py) | Shared fixed-window limits |
| Service | [clinician_identity.py](../../backend/app/services/clinician_identity.py) | Per-action OpenEMR password check |
| Service | [audit.py](../../backend/app/services/audit.py), [lifecycle.py](../../backend/app/services/lifecycle.py) | Only writers of `AuditEvent`/`AdminAuditEvent` and of session status |
| Service | [auth_maintenance.py](../../backend/app/services/auth_maintenance.py) | Retention cleanup of sessions and rate-limit buckets |
| Core | [logging.py](../../backend/app/core/logging.py), [tracing.py](../../backend/app/core/tracing.py), [config.py](../../backend/app/core/config.py), [main.py](../../backend/app/main.py) | Redaction, request ids, Langfuse export, runtime validation, security headers |
| API | [auth.py](../../backend/app/api/v1/auth.py), [audit.py](../../backend/app/api/v1/audit.py) | Login, callback, self-register, me, logout, revoke; case audit trail |
| Integration | [admin_client.py](../../backend/app/integrations/keycloak/admin_client.py) | Keycloak user creation for patients and doctors |
| Frontend | [api/careflow/&#91;...path&#93;/route.ts](../../frontend/src/app/api/careflow/%5B...path%5D/route.ts), [api/auth/](../../frontend/src/app/api/auth/) | BFF proxy and fixed auth handlers |
| Frontend | [lib/auth.ts](../../frontend/src/lib/auth.ts), [lib/api/client.ts](../../frontend/src/lib/api/client.ts), [lib/api/server.ts](../../frontend/src/lib/api/server.ts), [proxy.ts](../../frontend/src/proxy.ts) | Page role gates, CSRF header, server-side calls, CSP |
| Frontend | [credential-fields.tsx](../../frontend/src/features/doctor/credential-fields.tsx) | Step-up password block |
| Infra | [careflow-realm.json](../../infra/keycloak/careflow-realm.json) | Realm, roles, clients, claim mappers |

### Endpoints

Full list: [API.md](../API.md).

| Method | Path | Caller | Purpose |
|---|---|---|---|
| GET | `/api/v1/healthcare/auth/login` | Browser via `/api/auth/login` | Start OIDC code + PKCE |
| GET | `/api/v1/healthcare/auth/callback` | Browser via `/api/auth/callback` | Finish login, set cookies |
| POST | `/api/v1/healthcare/auth/self-register` | Browser via `/api/auth/self-register` | Create and sign in a new patient account |
| GET | `/api/v1/healthcare/auth/me` | Any signed-in user | Roles, `clinic_id`, `hms_username` |
| POST | `/api/v1/healthcare/auth/logout` | Browser via `/api/auth/logout` | Revoke session, return Keycloak logout URL |
| POST | `/api/v1/healthcare/auth/users/{user_id}/revoke-sessions` | Admin | Revoke all of a user's sessions |
| GET | `/api/v1/healthcare/cases/{case_id}/audit` | Clinician (case clinic) | Case audit trail |
| GET | `/health`, `/ready` | Operators | Liveness; readiness of database and OpenEMR (no error details) |

### Data

| Table | Holds |
|---|---|
| `ApplicationUser` | `(issuer, subject)`, username, email, display name, roles, `clinic_id`, `hms_username`, `hms_patient_id`, `active` |
| `AuthSession` | `token_hash`, `csrf_hash`, encrypted tokens, `encryption_key_id`, `client_id`, access and absolute expiry, `revoked_at` |
| `CaseOwner` | Case to patient account binding |
| `RateLimitBucket` | Scope, hashed identity, window start, count |
| `AuditEvent` | `case_id`, `actor` (`patient`, `system:<agent>`, `doctor:<id>`, ...), `action`, JSON `payload` |
| `AdminAuditEvent` | `clinic_id`, `actor` (`admin:<username>`), `action`, `payload` |

Audit actions most relevant here: `status.changed` (every lifecycle move), `consent.recorded`, `intake.session_started`, `intake.identity_submitted`, `session.expired`, `review.recorded`, `consultation.recorded`, `referral.created`, `appointment.booked`, `appointment.cancelled`, `summary.pushed_to_hms`, `reviewed_intake.pushed_to_hms`, `workflow.failed`, and the admin actions listed in [12 Administration](./12-administration.md). The doctor's UI has an audit timeline component (`features/case/audit-tab.tsx`), but the case view does not currently render it; the trail is available through the API.

### Flow

```mermaid
sequenceDiagram
    participant B as Browser
    participant N as Next.js BFF
    participant F as FastAPI
    participant K as Keycloak
    B->>N: GET /api/auth/login
    N->>F: GET /auth/login
    F-->>B: 302 to Keycloak (state, nonce, S256 challenge) + transaction cookie
    B->>K: sign in
    K-->>B: redirect /api/auth/callback?code&state
    B->>N: callback
    N->>F: GET /auth/callback (cookie)
    F->>K: code + verifier
    K-->>F: access, refresh, ID tokens
    F->>F: verify, sync user, store encrypted session
    F-->>B: careflow_session (HttpOnly) + careflow_csrf
    B->>N: POST /api/careflow/... (x-csrf-token)
    N->>N: header == cookie?
    N->>F: forward cookie + CSRF to /api/v1/healthcare/...
    F->>F: session hash, CSRF hash, refresh if near expiry, role and case gates
```

### Tests

| File | What it proves |
|---|---|
| [test_auth_sessions.py](../../backend/tests/test_auth_sessions.py) | PKCE request and safe `return_to`; cookie sessions need CSRF for state changes; HMS username must match the claim |
| [test_oidc_auth.py](../../backend/tests/test_oidc_auth.py) | Issuer and audience enforced; minimal principal mapping; fails closed when OIDC is off; missing token rejected |
| [test_authorization.py](../../backend/tests/test_authorization.py) | A case id is not a capability; no cross-clinic access; admin is not clinical; missing session rejected |
| [test_auth_operations.py](../../backend/tests/test_auth_operations.py) | Shared rate limit stores only a hashed identity; lazy key rewrap; retention cleanup; admin session revocation |
| [test_runtime_config.py](../../backend/tests/test_runtime_config.py) | Session secret and keyring rules; production requires https, secure cookies and HMS credentials |
| [test_production_boundaries.py](../../backend/tests/test_production_boundaries.py) | Security and correlation headers; readiness without error details; collection limits validated |
| [test_logging.py](../../backend/tests/test_logging.py) | Structured logs redact PHI and carry request context; exceptions logged by type; generic 500; access log off |
| [test_clinician_identity.py](../../backend/tests/test_clinician_identity.py), [test_api_gates.py](../../backend/tests/test_api_gates.py) | Step-up password accepted or 401; consent, review and finalize gates |
| [test_lifecycle.py](../../backend/tests/test_lifecycle.py) | Happy path, review cannot be skipped, terminal states are terminal |

### Related

- [01 Registration and intake](./01-registration-and-intake.md)
- [08 Consultation report and signing](./08-consultation-report-and-signing.md)
- [09 Visit release and report PDF](./09-visit-release-and-report-pdf.md)
- [11 Referrals](./11-referrals.md)
- [12 Administration](./12-administration.md)
