# Follow-up visits and past patients

> A patient can come back about the problem of an earlier, released visit: the follow-up goes to the same department, offers the same doctor first, and puts what that doctor signed in front of intake, the doctor and the clinician agents.

| | |
|---|---|
| **Used by** | Patient, Doctor |
| **Where in the app** | Patient portal > **Book a visit** ("What is this visit about?"), **My visits**; Doctor workspace > **Past patients** tab; Case page > **Overview** tab > **Follow-up visit** card |
| **Status** | Implemented (POC) |

## Overview

Patients often return about the same problem: a review after a course of treatment, a result to discuss, a symptom that has not settled. Treating that as a brand-new visit loses the thread. The doctor has to rediscover what was diagnosed and prescribed, and the patient may land in a different department with a different doctor.

CareFlow lets the patient say, before intake starts, that this visit is a follow-up of one of their own completed visits. Every visit carries a type: `new`, `follow_up`, or `referral` (opened by a doctor, see [11 Referrals](./11-referrals.md)). A follow-up is routed to the earlier visit's department unless a clinic triage rule names one, lists the earlier doctor's times first, and gives the intake assistant, the doctor and the clinician agents a short account of that visit.

The key principle: only what the doctor signed and released is carried over (diagnosis, prescription, tests and advice), which is the same record the patient already received. The AI differential and the "Notes for other doctors" are never carried over.

Doctors get the reverse view: **Past patients** lists the signed-in doctor's own patients whose visit is over, grouped by hospital record, never the whole clinic's.

## How it works

### Patient

1. On **Book a visit**, the card **What is this visit about?** offers two choices: **New health concern** ("Something you haven't seen us about before.") and **Follow-up visit** ("About a problem from one of your previous visits."). The follow-up choice is disabled with "Available once you have a completed visit." until the account has one.
2. Choosing **Follow-up visit** shows **Which visit is this a follow-up to?**: up to 20 of the account's own completed visits, newest first. Each row shows the first line of the signed diagnosis (or the complaint), the date, doctor and department, and "You came in with: ..." when both a diagnosis and a complaint exist. A note says: "The doctor you saw last is offered first when you book. You can still pick any doctor in that department."
3. **Start follow-up** opens the session. The assistant's opening line names the earlier visit: "Welcome back. This is a follow-up to your visit with *doctor* on *date* for **diagnosis**. How have you been since then, and what would you like the doctor to know today?"
4. Once the identity step is complete, a **Follow-up visit** banner above the chat shows "About your visit on *date* with *doctor* (*department*)." and the earlier diagnosis.
5. Intake runs as usual (see [01 Registration and intake](./01-registration-and-intake.md)). The question planner, the focused-history interviewer and the "is this enough?" check all receive the earlier visit's signed summary, so the questions can be about how the problem has gone since.
6. When booking, the earlier doctor's times are listed first with a **Seen you before** label, and the default header reads "Your doctor from your last visit" when that doctor has a free time. The patient may pick any of the department's doctors, unless the visit's priority removes doctor choice (see [05 Appointments and booking](./05-appointments-and-booking.md)).
7. Under **My visits**, the visit shows a **Follow-up** badge and "Follow-up to *diagnosis or complaint* (*date*)".

### Doctor

1. On the worklist, a follow-up is prefixed **Follow-up ·**.
2. On the case **Overview** tab, the **Follow-up visit** card reads "Follows up the visit on *date* with *doctor*, *department*." and shows **Complaint then**, **Diagnosis**, **Prescription**, **Tests advised** and **Advice** from the earlier visit's last signed report. **Open that visit** opens the earlier case.
3. The AI differential, the doctor assistant and the report writer all receive a block headed "FOLLOW-UP of the patient's previous visit (signed by the treating doctor)" in their case context.

### Doctor: Past patients

1. The **Past patients** tab in the doctor workspace lists one row per patient (by MRN), newest last visit first: name, age, sex, MRN, last complaint, "Last visit *date*" and the visit count.
2. Expanding a row lists that patient's visits with this doctor (date, complaint, doctor or department, status). Each visit links to its case page.
3. **Search name, MRN, complaint or doctor** and the range selector (**Last 30 days**, **Last 90 days** (default), **Last year**, **All time**) filter the list in the browser.
4. Empty states: "No past patients yet" ("Your patients appear here once their visit is over.") or "No past patients match".

## Who sees what

| Information | Patient | Doctor | Admin |
|---|---|---|---|
| Follow-up options (own completed visits: date, department, doctor, complaint, signed diagnosis, prescription, tests, advice) | Yes, own account only | No (not needed) | No |
| Follow-up banner and "Follow-up to ..." line in My visits | Yes | No | No |
| **Follow-up visit** card on the case (earlier visit's signed report) | No | Yes, clinic scope | No |
| Earlier visit in agent context (intake planner, interviewer, AI differential, doctor assistant, report writer) | Indirectly, through the intake questions | Yes | No |
| Earlier visit's AI differential, "Notes for other doctors" | Never | Not carried over (still on the earlier case itself) | No |
| Past patients list | No | Own patients only | No (Admin > Patients is a separate, non-clinical directory, see [12 Administration](./12-administration.md)) |

## Rules and safeguards

- A follow-up can only name one of the same account's own visits whose session is `COMPLETED`; anything else is refused with 409 "A follow-up can only be about one of your own completed visits."
- `visit_type="follow_up"` requires `follow_up_of`, and a new visit must not send one (422 otherwise).
- Only the last signed consultation note of the earlier visit is summarised: diagnosis, prescription, tests ordered and the advice/follow-up instructions, plus the patient's own complaint from that visit. Nothing else is copied; the follow-up stores only the link (`follow_up_of`).
- Department: a triage rule's `specialty_hint` wins; otherwise the earlier visit's department is the routing hint. Follow-ups never go to the AI department router.
- Doctor: the earlier doctor's times are ordered first and flagged; the default hold goes to that doctor's earliest free time when there is one. Other doctors in the department remain selectable.
- Urgency still comes from `triage_engine` on this visit's own answers. Nothing from the earlier visit sets a priority.
- Past patients is resolved server-side from the clinician's `hms_username` claim against the live roster. A clinician not linked to a rostered practitioner gets an empty list. The list is built from the same clinic-scoped case query the worklist uses, so it never exposes a case the doctor could not already open.
- A visit counts as "past" when it is completed, or its confirmed booking time has passed. A default time the patient never confirmed does not count. Emergency-flagged cases and rejected cases are not listed.

## Limits and configuration

| Setting | Default | Effect |
|---|---|---|
| `triage_rules.rules[].specialty_hint` (hospital YAML) | per rule | Overrides the earlier visit's department when the rule fires |
| `ai_routing.enabled` (hospital YAML) | per clinic | Has no effect on follow-ups: they are never sent to the AI router |
| `priority_appointment_map` (hospital YAML) | per clinic | Appointment type for the follow-up, as for any visit |

Fixed in code: the follow-up picker lists at most 20 completed visits (`visit_history.follow_up_options`), and Past patients scans the newest 1000 clinic cases (`past_patients.MAX_CASES_SCANNED`). The `/cases/past-patients` endpoint accepts `q` (up to 100 characters) and `days` (1 to 3650); the current UI loads without them and filters in the browser.

## When something goes wrong

- **An active session already exists.** Starting a visit returns the patient's active session instead of creating a new one, so a follow-up request does not open a second visit.
- **The earlier case is deleted.** `follow_up_of` is set to null (`ON DELETE SET NULL`); the follow-up then behaves as a visit with no previous-visit context.
- **The earlier visit has no signed note.** Only `COMPLETED` visits are offered, and release requires a signed note, so this does not arise through the UI. The summary would fall back to the visit's creation date and empty fields.
- **Model down.** Intake degrades as described in [01 Registration and intake](./01-registration-and-intake.md); the previous-visit text is context only and nothing is guessed from it.
- **The earlier doctor has no free time.** The ordering simply has nothing to put first; the earliest free time in the department is held, and the audit records `assigned_by` as `earliest` rather than `previous_doctor`.
- **Past patients cannot load.** The doctor page treats a failed fetch as an empty list, so the tab shows the empty state rather than an error.

---

## Technical reference

### Components

| Layer | File | Responsibility |
|---|---|---|
| Service | [visit_history.py](../../backend/app/services/visit_history.py) | Follow-up options, parent check, `PreviousVisit` summary and its plain-text context |
| Service | [intake_service.py](../../backend/app/services/intake_service.py) | `start_session` stores `visit_type`/`follow_up_of`; passes the previous visit to the planner, interviewer and sufficiency check |
| Workflow | [prescreen.py](../../backend/app/workflows/prescreen.py) | `navigate_care`: department hint, no AI router for follow-ups, `doctor_first` ordering and default hold |
| Domain | [routing.py](../../backend/app/domain/routing.py) | `doctor_first()`: previous doctor's slots first, flagged `previous_doctor` |
| Service | [appointment_service.py](../../backend/app/services/appointment_service.py) | `patient_options()`: same ordering when the patient views or changes times |
| Service | [doctor_assistant_service.py](../../backend/app/services/doctor_assistant_service.py) | `case_context()`: "FOLLOW-UP of the patient's previous visit" block for clinician agents |
| Service | [past_patients.py](../../backend/app/services/past_patients.py) | Doctor's own past patients, grouped by MRN |
| API | [intake.py](../../backend/app/api/v1/intake.py), [cases.py](../../backend/app/api/v1/cases.py), [serializers.py](../../backend/app/api/v1/serializers.py) | Routes and projections (`previous_visit`, `follow_up_title`) |
| Frontend | [visit-start.tsx](../../frontend/src/features/intake/visit-start.tsx) | "What is this visit about?" picker |
| Frontend | [patient-portal.tsx](../../frontend/src/features/intake/patient-portal.tsx), [use-intake-session.ts](../../frontend/src/features/intake/use-intake-session.ts) | Follow-up banner and opening line |
| Frontend | [appointment-slot-picker.tsx](../../frontend/src/features/intake/appointment-slot-picker.tsx), [visits-panel.tsx](../../frontend/src/features/intake/visits-panel.tsx) | "Seen you before", My visits badge |
| Frontend | [overview-tab.tsx](../../frontend/src/features/case/overview-tab.tsx) | **Follow-up visit** card |
| Frontend | [past-patients.tsx](../../frontend/src/features/doctor/past-patients.tsx), [doctor-workspace.tsx](../../frontend/src/features/doctor/doctor-workspace.tsx) | Past patients tab |

### Endpoints

All paths are under the prefix `/api/v1/healthcare`. Full list: [API.md](../API.md).

| Method | Path | Caller | Purpose |
|---|---|---|---|
| GET | `/api/v1/healthcare/intake-sessions/follow-up-options` | Patient | The account's completed visits that can be followed up |
| POST | `/api/v1/healthcare/intake-sessions` | Patient | Start a visit: `{"visit_type": "new" \| "follow_up", "follow_up_of": <case id> \| null}` |
| GET | `/api/v1/healthcare/cases/my-visits` | Patient | Visit list with `visit_type`, `follow_up_of`, `follow_up_title`, `follow_up_at` |
| GET | `/api/v1/healthcare/cases/{case_id}` | Clinician | Case detail with `visit_type` and `previous_visit` |
| GET | `/api/v1/healthcare/cases/past-patients` | Clinician | The signed-in doctor's own past patients (`q`, `days` optional) |

### Data

| Item | Detail |
|---|---|
| `PatientCase.visit_type` | `new` (default), `follow_up`, or `referral` |
| `PatientCase.follow_up_of` | FK to `patient_cases.id`, `ON DELETE SET NULL`, indexed |
| `PreviousVisit` (dataclass) | `case_id`, `visit_at`, department and doctor, `complaint`, `diagnosis`, `prescription`, `tests`, `advice` (from `ConsultationNote.follow_up_instructions`) |
| `PastPatientItem` / `PastVisitItem` | Response models for Past patients; no clinical field beyond the chief complaint |

Audit actions:

| Action | Actor | Payload |
|---|---|---|
| `intake.session_started` | `patient` | `visit_type`, `follow_up_of` (plus `channel`, `hms_linked`) |
| `routing.recommended` | `system:care_navigator` | `basis: "follow_up"` when the earlier department is kept; `assigned_by: "previous_doctor"` when the earlier doctor holds the default time |

### Flow

```mermaid
sequenceDiagram
    participant P as Patient
    participant API as FastAPI
    participant VH as visit_history
    participant WF as prescreen.navigate_care
    participant D as Doctor
    P->>API: GET follow-up-options
    API->>VH: follow_up_options(owner)
    VH-->>P: own COMPLETED visits (signed summary)
    P->>API: POST intake-sessions (follow_up, follow_up_of)
    API->>VH: parent_for(owner, case) or 409
    Note over API: intake: planner + interviewer get context_text(previous)
    API->>WF: pre-screening
    WF->>WF: hint = rule specialty_hint or previous department (no AI router)
    WF->>WF: doctor_first(slots, previous doctor), hold first free
    D->>API: GET cases/{id}
    API-->>D: previous_visit (Follow-up visit card)
```

### Tests

| File | What it proves |
|---|---|
| [test_follow_up_visits.py](../../backend/tests/test_follow_up_visits.py) | `doctor_first` puts and flags the previous doctor first; a follow-up without `follow_up_of` is 422; a visit that is not the patient's own is 409; options list only completed visits with the signed fields; a returning patient reuses the MRN and skips identity |
| [test_past_patients.py](../../backend/tests/test_past_patients.py) | Grouping per patient newest first, skipping upcoming, unconfirmed and emergency visits; filtering by doctor, search (including MRN) and recency |
| [test_routing.py](../../backend/tests/test_routing.py) | `test_rule_hint_beats_keywords` (the hint mechanism a follow-up's department uses) and `test_urgent_patients_get_no_doctor_choice` (when the patient cannot pick the doctor) |

### Related

- [01 Registration and intake](./01-registration-and-intake.md)
- [04 Department routing](./04-department-routing.md)
- [05 Appointments and booking](./05-appointments-and-booking.md)
- [08 Consultation report and signing](./08-consultation-report-and-signing.md)
- [11 Referrals](./11-referrals.md)
- [12 Administration](./12-administration.md)
