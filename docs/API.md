# CareFlow API Reference

The CareFlow backend is a FastAPI app (`backend/app/main.py`). Every application route lives under
`backend/app/api/v1/*.py` and is mounted by `backend/app/api/v1/router.py` under the prefix
`settings.API_PREFIX`. This document lists all 82 routes: 80 application routes plus `/health` and `/ready`.

| Item | Value |
|---|---|
| Base URL (local) | `http://localhost:8000/api/v1/healthcare` |
| Meta routes | `http://localhost:8000/health`, `http://localhost:8000/ready` (no prefix) |
| Interactive docs | `/docs`, `/redoc`, `/openapi.json` (disabled when `ENVIRONMENT=production`) |

Paths in the tables below are relative to the prefix, e.g. `GET /cases` means
`GET /api/v1/healthcare/cases`.

## How clients reach the API

**Browsers** never call FastAPI directly. The Next.js frontend is a same-origin BFF:
`frontend/src/app/api/careflow/[...path]/route.ts` forwards `/api/careflow/<path>` to
`${BACKEND_URL}/api/v1/healthcare/<path>` (default `BACKEND_URL=http://localhost:8000`). It forwards the
`Cookie` header (the opaque session cookie), `Content-Type`, the query string and the body, and passes back
only `content-type`, `content-disposition` and `cache-control`. OAuth tokens are stored server-side, encrypted,
in `AuthSession`; they never reach browser code or storage. Authenticated server components call FastAPI
directly with the same session cookie.

**API clients** (scripts, tests) may instead send `Authorization: Bearer <Keycloak access token>`.

## Authentication

Implemented in `app/security/oidc.py::authenticate` and `app/security/sessions.py`.

- `AUTH_MODE` must be `oidc`; otherwise every authenticated route returns **503**.
- **Bearer**: if an `Authorization: Bearer` header is present, the token is verified against the Keycloak
  issuer/JWKS (`OIDC_AUDIENCE`). Invalid or expired: **401**. No CSRF check applies to bearer requests.
- **Cookie session**: otherwise the `careflow_session` cookie (HttpOnly, SameSite=Lax) is looked up by hash.
  Missing, revoked or expired: **401** `Sign in is required.` Access tokens are refreshed server-side when within
  30 s of expiry; a failed refresh revokes the session (**401**).
- **CSRF**: on `POST`, `PUT`, `PATCH`, `DELETE` with a cookie session, the `X-CSRF-Token` header must equal the
  `careflow_csrf` cookie (readable by JS, not HttpOnly) and match the hash stored for the session. Otherwise
  **403** `The CSRF token is missing or invalid.` The BFF enforces the same check before forwarding.
- **Roles** come from the Keycloak realm roles `patient`, `clinician`, `admin`
  (`require_roles(...)`; wrong role: **403**). A login with none of them cannot sign in (**403**).
- **Claims used for authorization**: `clinic_id` (clinic scope), `hms_username` (clinician HMS identity),
  `hms_patient_id` (patient MRN link).

### Principals used by the routers

| Principal | Dependency | Meaning |
|---|---|---|
| `PatientPrincipal` | `require_roles("patient")` | Patient routes. Case access additionally requires a persisted `CaseOwner` row. |
| `ClinicianPrincipal` | `require_roles("clinician")` | Clinician routes. Case access requires `principal.clinic_id == case.hospital_id`. |
| `StaffPrincipal` | `require_roles("clinician", "admin")` | Read-only clinic data shared by doctors and admins. |
| `AdminPrincipal` | `require_roles("admin")` | Configuration and administration. Never grants clinical case access. |

`case_for_principal(db, case_id, principal, allow_patient=..., allow_clinician=...)` is the single case gate:
an owner check for patients, a clinic check for clinicians. A case the caller may not see returns **404**
`Patient case not found.` (never 403), so existence is not disclosed. `require_active_clinic` returns **403**
when a clinician's `clinic_id` is not the active clinic.

### Step-up HMS password (gated clinician writes)

`/review`, `/consultation-notes`, `/referrals` and `/finalize` carry the clinician's OpenEMR username and password
in the body. Order of checks:

1. Rate limit `clinician.verify` (10 per 5 min per user).
2. `require_hms_identity`: the supplied username must equal the session's `hms_username` claim
   (case-insensitive). Mismatch or missing claim: **403**.
3. Case gate (`case_for_principal`) and lifecycle gates (**409**).
4. `clinician_identity.verify_clinician()` against OpenEMR. Wrong password: **401** `Invalid clinician credentials.`

The verified OpenEMR identity, not the CareFlow login, is what the review, note, referral or release is attributed to.

## Errors

All handled errors return JSON `{"detail": "<message>"}`:

| Source | Status |
|---|---|
| `DomainError` subclasses (`app/core/errors.py`) | Their `status_code`, `detail` is the message |
| `IllegalTransition` (`app/domain/lifecycle.py`) | 409 |
| `RateLimited` | 429 with a `Retry-After` header (seconds) |
| `UploadRejected` (`app/services/attachments.py`) | 400 |
| Request schema validation (FastAPI/Pydantic) | 422, `detail` is the standard list of validation errors |
| Anything unhandled | 500 `The request could not be completed.` (no internals leaked) |

Every response carries `X-Request-ID`; API and meta responses carry `Cache-Control: no-store`.

### Status code conventions

| Code | Meaning here |
|---|---|
| 200 / 201 / 204 | Success. 201 on creates (intake session, upload, review, note, referral, hospital, doctor). 204 on `GET /intake-sessions/active` when there is none and on hospital delete. |
| 400 | Upload rejected (file type, size over `MAX_UPLOAD_MB` = 5 MB, unknown kind). |
| 401 | Not signed in, session or token expired, or wrong clinician HMS password. |
| 403 | Wrong role, CSRF failure, clinic mismatch, HMS username mismatch, consent not granted, admin not linked to a clinic. |
| 404 | Unknown resource, or a case the caller may not access. |
| 409 | Lifecycle gate: the case is in the wrong status, review/notes missing, report already released, slot taken, duplicate referral, and similar state conflicts. |
| 422 | Schema validation; also domain `Unprocessable`, `InvalidConfig` (bad clinic YAML) and `HMSRejected` (OpenEMR refused the data). |
| 429 | Rate limit exceeded; honour `Retry-After`. |
| 503 | A dependency is down: the LLM (assistant, AI diagnosis, report draft), OpenEMR booking, OIDC disabled, or session key not configured. |

## Rate limits

Fixed windows stored in Postgres (`app/security/rate_limits.py`), enforced when `RATE_LIMITING_ENABLED=true`
(required in production). Keyed by client IP for auth routes, by user id elsewhere.

| Scope | Limit | Applied to |
|---|---|---|
| `auth.login` | 20 / 10 min (IP) | `GET /auth/login` |
| `auth.callback` | 30 / 10 min (IP) | `GET /auth/callback` |
| `auth.self_register` | 20 / 10 min (IP) | `POST /auth/self-register` |
| `intake.start` | 10 / hour | `POST /intake-sessions`, `PUT /intake-sessions/profile` |
| `intake.message` | 60 / min | `/messages`, `/messages/stream`, `/stop-questions` |
| `attachment.upload` | 20 / 5 min | `POST /cases/{id}/attachments` (single upload only) |
| `case.prescreen` | 10 / 10 min | `POST /cases/{id}/prescreen` |
| `clinician.verify` | 10 / 5 min | `/review`, `/consultation-notes`, `/referrals`, `/finalize` |
| `doctor.assistant` | 30 / 5 min | `/assistant`, `/report/assistant`, `/ai-diagnosis/proposed` |
| `doctor.ai_diagnosis` | 10 / 5 min | `POST /ai-diagnosis`, `/report/draft` |

## Pagination

`GET /cases` and `GET /cases/my-visits` use keyset pagination ordered by `created_at DESC, id DESC`.
Pass `limit` and the opaque `cursor`; when more rows exist the response has an `X-Next-Cursor` header to send as
the next `cursor`. A malformed cursor returns **422** `Invalid pagination cursor.` Other lists are unpaginated
with fixed caps (past patients and admin patients scan at most 1000 cases).

## Streaming (SSE)

`POST /intake-sessions/{session_id}/messages/stream` returns `text/event-stream`. Each frame is
`data: <TurnEvent JSON>` followed by a blank line; idle periods send `: ping` comments. `TurnEvent`:

| `type` | Fields | Meaning |
|---|---|---|
| `token` | `text` | A chunk of the assistant reply. |
| `done` | `response` (`MessageResponse`) | Final frame of a successful turn: full reply, transcript, missing fields, `intake_complete`. |
| `error` | `status`, `detail` | Final frame on failure. The HTTP status is already 200, so errors (including 403/409/429 gates) arrive here instead. |

`POST /intake-sessions/{session_id}/messages` runs the same turn and returns the `done` payload as plain JSON.

---

## Public and auth

| Route | Caller | Purpose | Request | Response | Notes |
|---|---|---|---|---|---|
| `GET /health` | Public | Liveness | none | `{status, version}` | Always 200. |
| `GET /ready` | Public | Readiness | none | `{status, checks: {database, hospital_system}}` | 503 `not_ready` if Postgres or OpenEMR is unreachable. |
| `GET /auth/login` | Public | Start Keycloak login (PKCE, state, nonce) | query `return_to` (relative path only) | 302 to Keycloak | Sets the short-lived `careflow_oidc_transaction` cookie (10 min). |
| `GET /auth/callback` | Public (Keycloak redirect) | Complete login | query `code`, `state`, `error` | 303 to `return_to` | Sets `careflow_session` and `careflow_csrf`. 401 on bad state/transaction/tokens; 403 if no CareFlow role or the account is disabled. |
| `POST /auth/self-register` | Public | New-patient signup: creates a Keycloak `patient` account and signs it in | query `return_to` (default `/patient`) | `{username, password, return_to}` | Credentials are returned once. Sets session and CSRF cookies. No OpenEMR record is created here. |
| `GET /auth/me` | Any signed-in user | Current principal | none | `{user_id, subject, username, email, display_name, roles, clinic_id, hms_username}` | |
| `POST /auth/logout` | Cookie session | Revoke the session | none | `{logout_url}` (Keycloak end-session URL) | CSRF required when a session exists; clears both cookies. |
| `POST /auth/users/{user_id}/revoke-sessions` | Admin | Revoke all sessions of a user | none | `{revoked}` | |

## Patient

All routes in this section require `PatientPrincipal`. Case routes use `case_for_principal(..., allow_clinician=False)`,
so only the case owner gets through.

### Intake sessions (`/intake-sessions`)

| Route | Purpose | Request | Response | Notes |
|---|---|---|---|---|
| `POST /intake-sessions` | Start (or resume) a visit | `StartSessionRequest`: `visit_type` `new` or `follow_up`, `follow_up_of` (required iff follow-up) | `SessionResponse` (201) | Returns the existing active session if one is open. A returning patient's case reuses the last linked MRN. 409 if `follow_up_of` is not one of the account's own COMPLETED visits. |
| `GET /intake-sessions/follow-up-options` | Own completed visits a follow-up may name | none | `list[PreviousVisitResponse]` | Signed diagnosis, prescription, tests, advice only. |
| `PUT /intake-sessions/profile` | Edit own OpenEMR registration | `ProfileRequest` (same fields as the identity form) | `LinkedPatientRecord` | Looked up by the account's MRN, never a search. 409 before the first registration. 422 `HMSRejected` on invalid data. |
| `GET /intake-sessions/greeting` | Opening assistant text | none | `{text}` | |
| `GET /intake-sessions/past-attachments` | Documents from this account's earlier visits | none | `list[AttachmentResponse]` | |
| `GET /intake-sessions/linked-record` | Identity-form prefill from own OpenEMR record | none | `LinkedPatientRecord` or `null` | By MRN only. |
| `GET /intake-sessions/active` | The account's open intake, for resume | none | `ActiveIntakeResponse` or 204 | |
| `GET /intake-sessions/{session_id}` | Session state | none | `SessionResponse` | Owner only (404 otherwise). |
| `POST /intake-sessions/{session_id}/consent` | Record consent | `ConsentRequest`: `granted` | `SessionResponse` | 409 if consent was already recorded. |
| `POST /intake-sessions/{session_id}/identity` | Submit the one-shot identity form; creates or updates the OpenEMR patient | `IdentityFormRequest`: `name`, `birth_date` (not future), `gender`, `address_line1`, `city`, `state`, `postal_code`, `country`, `contact_preference` (required); `phone`, `email`, `address_line2` | `SessionResponse` | 403 without consent; 409 if already submitted, session closed or expired (`SESSION_TIMEOUT_MINUTES`, default 30); 422 if required identity fields are still missing or OpenEMR rejects them. |
| `POST /intake-sessions/{session_id}/messages` | One clinical intake turn | `MessageRequest`: `content` (1 to 4000 chars) | `MessageResponse` | 403 without consent; 409 before the identity form, after intake closed, or after timeout. When the turn closes intake, pre-screening may fire. |
| `POST /intake-sessions/{session_id}/messages/stream` | Same turn as SSE | `MessageRequest` | `text/event-stream` of `TurnEvent` | Errors arrive as an `error` frame. See Streaming. |
| `POST /intake-sessions/{session_id}/stop-questions` | Patient stops the focused history | `StopQuestionsRequest`: `confirm` | `StopQuestionsResponse`: `outcome` `stopped` or `warning`, `assessment`, `missing_topics`, `red_flags_unscreened`, `emergency_number`, `message` | 409 if stopping is not offered yet (`can_stop_questions` false). `warning` keeps intake open; resend with `confirm: true` to stop anyway. `stopped` may fire pre-screening. |

### Own cases (`/cases`)

| Route | Purpose | Request | Response | Notes |
|---|---|---|---|---|
| `GET /cases/my-visits` | The account's visits | query `limit` (1 to 100, default 50), `cursor` | `list[PatientVisitItem]` | Cursor paginated. |
| `GET /cases/{case_id}/patient-view` | Safe patient projection | none | `PatientCaseResponse` | Excludes priority, rule evidence, notes, internal summaries, audit and task internals. |
| `POST /cases/{case_id}/attachments` | Upload one document | multipart `file`, `kind` (default `other`), `uploaded_by` (`patient`) | `AttachmentResponse` (201) | 403 without consent; 409 on a COMPLETED/REJECTED case; 400 on file type, size or unknown kind. A prescription has its medicine names read at upload. May fire pre-screening. |
| `POST /cases/{case_id}/attachments/batch` | Upload several documents | multipart `files[]`, `kinds[]` (one per file), `uploaded_by` | `list[AttachmentResponse]` (201) | 422 if counts differ, none given, or more than 10. Every file is checked before any is stored. Pre-screening is considered once after the batch. |
| `POST /cases/{case_id}/attachments/skip` | Decline a required document | `AttachmentSkipRequest`: `kind`, `reason` | `AttachmentSkipResponse` `{ok}` | Satisfies the attachment gate. 422 on unknown kind. May fire pre-screening. |
| `POST /cases/{case_id}/prescreen` | Manually run pre-screening (rules, routing, briefing) | none | `PatientCaseResponse` | 403 without consent; 409 unless status is INGESTING, ANALYZING or FAILED. Normally automatic via `prescreen_trigger.fire_if_ready()`. |
| `POST /cases/{case_id}/appointment-slot` | Pick (or move) an appointment time | `AppointmentSlotRequest`: `slot_id` | `PatientCaseResponse` | Books straight onto the doctor's OpenEMR calendar; a move cancels the previous booking. 409 on emergency cases, COMPLETED/REJECTED, a passed appointment, a taken or vanished slot, or an unrostered doctor. 422 before routing or without an MRN. 503 if OpenEMR booking fails. |
| `GET /cases/{case_id}/letterhead` | The owning clinic's letterhead image | none | image, inline | 404 if none uploaded. |
| `GET /cases/{case_id}/patient-report.pdf` | Prescription and advice PDF | none | `application/pdf` attachment | Always the patient copy. 409 until the case is COMPLETED with a signed note. |
| `GET /cases/{case_id}/attachments/{attachment_id}/file` | View an uploaded file | none | file, inline | Patient (owner) **or** clinician (same clinic). 404 if the file or stored blob is missing. |

### Patient-facing clinic data

| Route | Purpose | Response |
|---|---|---|
| `GET /hospital/intake-config` | What intake needs from the active clinic | `{hospital: {id, name, timezone}, required_intake_fields, required_attachment_kinds, llm_configured}` |

## Clinician

All routes require `ClinicianPrincipal`. Case routes use `case_for_principal(..., allow_patient=False)`.

### Worklist and case detail

| Route | Purpose | Request | Response | Notes |
|---|---|---|---|---|
| `GET /cases` | Clinic worklist | query `limit` (1 to 1000, default 50), `cursor` | `list[CaseListItem]` | Scoped to the clinician's `clinic_id` (403 if none). Cursor paginated. |
| `GET /cases/past-patients` | The signed-in doctor's own past patients | query `q` (max 100), `days` (1 to 3650) | `list[PastPatientItem]` | Resolved server-side from `hms_username`; empty if the login is not a rostered practitioner. |
| `GET /cases/{case_id}` | Full clinician view | none | `CaseDetailResponse` | Transcript, facts, allergies/medications, attachments, triage, routing, discrepancies, pre-screening summary, `ai_diagnosis`, `file_reads`, `intake_completion`, `report_draft`, assistant chat history, previous visit, referrals, review, notes, final summary, care tasks. |
| `GET /cases/{case_id}/reviews` | Review history | none | `list[ReviewResponse]` | |
| `GET /cases/{case_id}/audit` | Audit trail | none | `list[AuditEventResponse]` | |

### Review, consultation, referral, release (HMS password required)

| Route | Purpose | Request | Response | Gates |
|---|---|---|---|---|
| `POST /cases/{case_id}/review` | Record a review decision (used for declining) | `ReviewRequest`: `decision` (`approve`, `edit`, `reject`), `reviewer_username`, `reviewer_password`, `edits`, `comment` | `ReviewResponse` (201) | 409 unless NEEDS_REVIEW. Edits go to `ClinicalReview.edits`; facts are never rewritten. A reject releases any booking. |
| `POST /cases/{case_id}/consultation-notes` | Sign a consultation report (new version each save) | `ConsultationNoteRequest`: `doctor_username`, `doctor_password`, `consultation_mode` (`in_person`, `virtual`), `notes` (required), `diagnosis`, `prescription`, `tests_ordered`, `follow_up_instructions`, `referral_notes`, `patient_report`, `ai_drafted_sections` (max 16) | `ConsultationNoteResponse` (201) | 409 on COMPLETED (report final). On NEEDS_REVIEW, signing records an `approve` review with the same verified identity first. Otherwise 409 unless an approve/edit review exists. |
| `POST /cases/{case_id}/referrals` | Refer to another department; opens a linked, booked visit | `ReferralRequest`: `doctor_username`, `doctor_password`, `to_department_id`, `to_doctor_id`, `reason` (3 to 2000), `question`, `urgency` (`routine`, `soon`, `urgent`) | `CaseDetailResponse` (201, the referring case) | 409 if REJECTED/FAILED, no signed note, department has no doctor, self-referral, or an open referral to that department already exists. 422 without an MRN, unknown department, or doctor not in it. |
| `POST /cases/{case_id}/finalize` | Release the visit summary, write the chart, draft the care task | `FinalizeRequest`: `finalizer_username`, `finalizer_password` | `CaseDetailResponse` | 409 unless APPROVED, an approve/edit review exists, and at least one note is signed. Runs the `finalize` workflow. |

### Decision support (no HMS password)

| Route | Purpose | Request | Response | Gates |
|---|---|---|---|---|
| `POST /cases/{case_id}/assistant` | Doctor assistant chat (discussion only, never writes the record) | `DoctorAssistantRequest`: `message` (max 4000), `doctor_context` (max 300), `transcript` (ignored, kept for old clients) | `DoctorAssistantResponse` `{reply}` | Available at any status. History kept server-side per case. 503 if the model is down (nothing saved). |
| `POST /cases/{case_id}/ai-diagnosis` | Regenerate the AI differential | none | `SummaryResponse` | 409 on COMPLETED/REJECTED. Reads uploads not yet covered by file reads first. 503 if the model is down (previous differential kept). |
| `POST /cases/{case_id}/ai-diagnosis/proposed` | Extract diagnoses named in an assistant reply | `AIDiagnosisExtractRequest`: `reply` (max 20000) | `list[dict]` | Saves nothing. 503 if the model is down. |
| `POST /cases/{case_id}/ai-diagnosis/differentials` | Add a doctor-picked diagnosis to the differential | `AIDiagnosisAddRequest`: `condition`, `likelihood` (`high`, `medium`, `low`), `supporting` (max 10) | `SummaryResponse` | 409 on COMPLETED/REJECTED; 422 if blank or already listed. |
| `POST /cases/{case_id}/ai-diagnosis/decisions` | Accept, edit or dismiss one suggestion | `AIDiagnosisDecisionRequest`: `index` (0 to 20), `decision` (`accept`, `edit`, `dismiss`), `text`, `condition` | `SummaryResponse` | 409 on COMPLETED/REJECTED or if `condition` no longer matches `index` (stale page); 404 if no differential or index; 422 if `edit` has no text. |
| `POST /cases/{case_id}/report/draft` | AI first draft of the consultation report, returned to the form | none | `dict[str, str]` (section to text) | 409 unless NEEDS_REVIEW or APPROVED. Nothing is stored until signing. 503 if the model is down. |
| `POST /cases/{case_id}/report/assistant` | Proposed edits to the report being written | `ReportAssistantRequest`: `instruction` (max 2000), `sections` | `dict` | 409 unless NEEDS_REVIEW or APPROVED. Proposals only. 503 if the model is down. |

**AI file reads** have no endpoint of their own. They run during pre-screening and on `POST /ai-diagnosis`
(only new or failed uploads), and are returned as `CaseDetailResponse.file_reads`
(`ClinicalSummary.kind="file_reads"`, labelled "AI read, not a radiology report").

### Report PDF

| Route | Purpose | Request | Response | Gates |
|---|---|---|---|---|
| `GET /cases/{case_id}/report.pdf` | Released consultation record | query `copy` = `full` (OPD record, default) or `patient` | `application/pdf` attachment | 409 until COMPLETED with a signed note. Built from the last signed note. |

### Clinic data for clinicians

| Route | Caller | Purpose | Response | Notes |
|---|---|---|---|---|
| `GET /hospital/config` | Clinician or admin | Active clinic config plus HMS facility record | dict: `hospital_id`, clinic YAML, `hospital` (with `has_letterhead`) | Clinicians: 403 unless their clinic is the active one. |
| `GET /hospital/roster` | Clinician | Doctors cases can be routed to | `RosterResponse` `{source: hms or config, doctors}` | Active clinic only. |
| `GET /hospital/my-hours` | Clinician | Own weekly consulting hours (read-only) | `list[WeeklyHoursResponse]` | Active clinic only; empty if no `hms_username` match. |
| `GET /hospital/hospitals/{hospital_id}/letterhead/file` | Clinician or admin | Clinic letterhead image | image, inline | 404 if none. |

## Admin

All routes require `AdminPrincipal`. Admin never grants clinical case access.

### Hospital configuration (`/hospital/hospitals`)

Every write validates the YAML (`hospital_config.validate`: needs a fallback rule, departments, etc.; failure is
**422**), re-syncs triage rules to the database, and writes an admin audit event.

| Route | Purpose | Request | Response | Notes |
|---|---|---|---|---|
| `GET /hospital/hospitals` | List clinic configs | none | list of `{id, name, active, departments, doctors, rules, has_letterhead}` | |
| `POST /hospital/hospitals` | Create a clinic | `NewHospitalRequest`: `hospital_id` (`^[a-z0-9][a-z0-9-]{1,62}$`), `yaml` (optional) | summary (201) | 422 if it already exists or is invalid. |
| `GET /hospital/hospitals/{hospital_id}/json` | Read config as JSON | none | dict | 404 unknown; 422 invalid id or unparsable YAML. |
| `PUT /hospital/hospitals/{hospital_id}/json` | Save config from JSON | raw JSON object | saved config | 422 on validation failure. |
| `GET /hospital/hospitals/{hospital_id}/yaml` | Read raw YAML | none | `{hospital_id, yaml}` | |
| `PUT /hospital/hospitals/{hospital_id}/yaml` | Save raw YAML | `HospitalYamlRequest`: `yaml` | saved config | 422 on invalid YAML, validation failure, or `hospital.id` not matching the filename. |
| `POST /hospital/hospitals/{hospital_id}/activate` | Make it the active clinic | none | summary | |
| `DELETE /hospital/hospitals/{hospital_id}` | Delete a clinic config | none | 204 | 422 if it is the active clinic. |
| `POST /hospital/hospitals/{hospital_id}/letterhead` | Upload letterhead | multipart `file` (PNG or JPEG, under 2 MB) | summary | 422 on type or size. |

### Doctors (`/admin/doctors`)

Scoped to the admin's own `clinic_id` (`doctor_onboarding_service.clinic_for`: 403 if unset or unknown).
Another clinic's doctor returns 404. Writes go to OpenEMR (`integrations/hms/openemr/provisioning.py`) and Keycloak.

| Route | Purpose | Request | Response | Notes |
|---|---|---|---|---|
| `GET /admin/doctors` | Doctors, departments, clinic date | none | `{clinic: {id, name, today}, doctors, departments}` | |
| `POST /admin/doctors/preview` | Validate the add form and show hours as patients will | `NewDoctorRequest` | dict | Writes nothing. |
| `POST /admin/doctors` | Add a doctor (OpenEMR user, Keycloak login, hours) | `NewDoctorRequest`: `title`, `first_name`, `last_name`, `email`, `phone`, `username` (3 to 32, lowercased), `password`, `department_id`, `specialty_code`, `licence`, `days`, `ranges`, `start_date`, `weeks` (1 to 26) | dict (201) | 422 listing form problems. NPI is generated (synthetic). |
| `GET /admin/doctors/{provider_id}` | Editable details | none | dict | |
| `PUT /admin/doctors/{provider_id}` | Edit details | `UpdateDoctorRequest`: `title`, `email`, `phone`, `specialty_code`, `licence` (extra fields refused) | dict | 409 if inactive; 422 if the specialty leaves the department or is unknown. |
| `POST /admin/doctors/{provider_id}/extend-hours` | Continue published hours | `ExtendHoursRequest`: `weeks` (1 to 26) | dict | 409 if inactive; 422 if no hours published. |
| `POST /admin/doctors/{provider_id}/hours/preview` | Preview an hours change | `ChangeHoursRequest`: `days`, `ranges`, `start_date`, `weeks` | dict | Writes nothing; lists held times that would fall outside. |
| `PUT /admin/doctors/{provider_id}/hours` | Replace hours from `start_date` | `ChangeHoursRequest` | dict | 422 on form problems; 409 if patients hold times outside the new hours. |
| `GET /admin/doctors/{provider_id}/removal` | What removal would do (erase or deactivate) and blockers | none | dict | |
| `DELETE /admin/doctors/{provider_id}` | Remove or deactivate | none | dict | 409 while the doctor has open cases. |
| `POST /admin/doctors/{provider_id}/reactivate` | Reactivate | none | dict | 409 if already active. |

### Patients directory

| Route | Purpose | Response | Notes |
|---|---|---|---|
| `GET /admin/patients` | Administrative directory of the admin's clinic | `list[AdminPatientItem]` | Name, MRN, age, sex, visits (status, department, doctor, appointment). No clinical fields; never opens a case. 403 if the admin has no `clinic_id`. At most 1000 newest cases. |

## HMS (OpenEMR read-only window, `/hms`)

| Route | Caller | Purpose | Request | Response | Notes |
|---|---|---|---|---|---|
| `GET /hms/status` | Clinician or admin | Connection and record counts | none | `HMSStatus` | |
| `GET /hms/patients` | Clinician | Search patients | query `q` (2 to 64), `limit` (max 50) | `list[HMSPatient]` | Active clinic only (all `/hms` clinician routes). |
| `GET /hms/patients/{mrn}` | Clinician | One patient | none | `HMSPatient` | 404 unknown MRN. |
| `GET /hms/patients/{mrn}/documents` | Clinician | Patient documents | query `limit` (max 50) | `list[HMSDocument]` | 404 unknown MRN. |
| `GET /hms/patients/{mrn}/documents/{reference}/file` | Clinician | Proxy a document's content | none | file, inline | HMS credentials never reach the browser. 404 if missing or forbidden. |
| `GET /hms/practitioners` | Clinician | Practitioners | query `limit` (1 to 100) | `list[HMSPractitioner]` | |
| `GET /hms/slots` | Clinician | Open slots | query `department_id` (required), `practitioner_id`, `limit` (max 50) | `list[HMSSlot]` | Excludes held times. |
| `GET /hms/appointment-requests` | Clinician | Appointment requests on file | query `limit` (1 to 100) | `list[AppointmentRequestResult]` | |

## Key gated flows

**Intake to pre-screening.** `POST /intake-sessions` then `/consent` (`granted: true`) then `/identity` then
`/messages` (or `/messages/stream`) until `intake_complete`, plus uploads or skips for each
`required_attachment_kinds`. Whichever of the closing turn, `/stop-questions`, upload or skip lands last calls
`prescreen_trigger.fire_if_ready()`, which moves the case INGESTING to ANALYZING and enqueues the `prescreen`
workflow, ending at NEEDS_REVIEW. Red-flag rules stop intake with an emergency message and the case is never
offered a booking (`/appointment-slot` returns 409).

**Booking.** After routing, the patient picks a slot from `PatientCaseResponse.routing.slot_options`;
`/appointment-slot` books it in OpenEMR immediately. No clinician approval is involved.

**Review and consultation.** On NEEDS_REVIEW the doctor signs `/consultation-notes`, which records an `approve`
review (case moves to APPROVED) and the first note version. `/review` with `reject` declines instead. Each later
save adds a note version until release.

**Release.** `/finalize` needs APPROVED, an approve/edit review, and a signed note. It writes allergies, medicines
and signed past-history problems to the OpenEMR chart, produces the visit summary, drafts a `CareTask`
(always `draft`) and moves the case to COMPLETED, after which notes, report drafting and AI diagnosis changes 409
and the PDFs become available.

## Lifecycle gates at a glance

Statuses: CREATED, INGESTING, ANALYZING, NEEDS_REVIEW, APPROVED, COMPLETED, REJECTED, FAILED.

| Endpoint | Allowed when | Otherwise |
|---|---|---|
| `POST /intake-sessions/{id}/identity` | Consent GRANTED; status CREATED or INGESTING; not timed out; identity not yet submitted | 403 / 409 |
| `POST /intake-sessions/{id}/messages[/stream]` | As above, plus identity form complete | 403 / 409 (stream: `error` frame) |
| `POST /intake-sessions/{id}/stop-questions` | As above, plus stop offered (`can_stop_questions`) | 403 / 409 |
| `POST /cases/{id}/attachments[/batch]`, `/attachments/skip` | Consent GRANTED; upload: not COMPLETED/REJECTED | 403 / 409 |
| `POST /cases/{id}/prescreen` | Consent GRANTED; INGESTING, ANALYZING or FAILED | 403 / 409 |
| `POST /cases/{id}/appointment-slot` | Not emergency; not COMPLETED/REJECTED; routing exists; appointment not passed | 409 / 422 |
| `POST /cases/{id}/review` | NEEDS_REVIEW | 409 |
| `POST /cases/{id}/consultation-notes` | NEEDS_REVIEW (signing approves) or an approve/edit review exists; not COMPLETED | 409 |
| `POST /cases/{id}/report/draft`, `/report/assistant` | NEEDS_REVIEW or APPROVED | 409 |
| `POST /cases/{id}/ai-diagnosis`, `/differentials`, `/decisions` | Not COMPLETED or REJECTED | 409 |
| `POST /cases/{id}/assistant` | Any status | none |
| `POST /cases/{id}/referrals` | Not REJECTED or FAILED; a signed note exists; no open referral to that department | 409 |
| `POST /cases/{id}/finalize` | APPROVED; approve/edit review; at least one signed note | 409 |
| `GET /cases/{id}/report.pdf`, `/patient-report.pdf` | COMPLETED with a signed note | 409 |
