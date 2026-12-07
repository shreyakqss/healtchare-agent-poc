# Referrals

> A doctor who has signed their report can send the patient to another department in one signed step: CareFlow opens a linked visit there, books it straight away, and shows the receiving doctor's answer back on the referring visit.

| | |
|---|---|
| **Used by** | Doctor (referring and receiving), Patient |
| **Where in the app** | Case page > **Review & visit** tab > **Referrals** card; Case page > **Overview** tab > **Referred by ...** card; Patient portal > **My visits** |
| **Status** | Implemented (POC) |

## Overview

A general physician who suspects a cardiac cause needs a cardiologist to see the patient, with the history and their own findings in hand. On paper that is a letter, a phone call and a patient who has to book again and repeat their story.

In CareFlow the referring doctor fills a short form (department, optionally a doctor, reason, question, how soon) and signs it with their hospital-system password. That creates a new visit of type `referral` in the target department, owned by the same patient account and linked to the same hospital record (MRN). The visit skips intake and starts at clinician review, and it is booked immediately with the requested doctor or the department's earliest free doctor. There is no accept step. The patient sees it under **My visits** and can change the time like any booking.

The key principles: the patient's own statements travel verbatim, the priority comes only from the clinic's triage rules (the referral's "how soon" is never a priority), and the referring visit's signed report, uploads, AI file reads and intake are linked, not copied. The patient sees who referred them, never why.

## How it works

### Referring doctor

1. Open the case's **Review & visit** tab. The **Referrals** card ("Send the patient to a doctor in another department. Your signed report, their history and uploads go with them, and the visit is booked straight away.") appears while the case is `NEEDS_REVIEW`, `APPROVED` or `COMPLETED`.
2. **Refer patient** stays disabled until the doctor has signed a consultation report ("Sign your consultation report first, so the next doctor has your findings.").
3. Fill the form:

   | Field (UI label) | Notes |
   |---|---|
   | **Department** | Only departments with at least one rostered doctor are listed |
   | **Doctor** | Optional. "Any doctor (earliest free time)" by default; the signed-in doctor is not listed |
   | **Reason for referral** | Required, at least 3 characters (up to 2000) |
   | **Question for the specialist** | Optional: what the referring doctor wants answered |
   | **How soon** | **Routine**, **Within a week** (`soon`) or **Urgent**. The hint says: "Shown to the specialist. The visit's priority still comes from the clinic's triage rules." |

4. Enter the hospital password under "Confirm as *name*" and press **Refer and book**. On success the toast reads "Referred and booked. The patient can see it under My visits."
5. Each referral made is listed on the card with the department, the doctor who holds the booking now, a status badge, the "how soon" badge when not routine, the reason, the appointment time while booked, and **Open visit**. Once the receiving doctor signs, a box shows "*doctor* signed" with their **Diagnosis** and **Advice**.

| Status badge | Meaning (read from the linked visit) |
|---|---|
| **Patient to pick a time** (`awaiting_time`) | No confirmed booking yet (for example the automatic booking failed) |
| **Booked** (`booked`) | A time is on the receiving doctor's OpenEMR calendar |
| **Seen** (`seen`) | The receiving doctor has signed a consultation report |
| **Completed** (`completed`) | The referred visit was released |
| **Cancelled** (`cancelled`) | The referred visit was declined (rejected) |

### Receiving doctor

1. The referred visit appears on the worklist prefixed "Referred by *doctor, department* ·" and starts at `NEEDS_REVIEW`.
2. The **Overview** tab opens with a **Referred by *doctor*** card: department and date, **Reason for referral** with the how-soon badge, "Question for you: ...", and the referring doctor's latest signed report (Diagnosis, Prescription, Tests ordered, Advice, Consultation notes, and Notes for other doctors when present). **Open referring visit** opens the source case.
3. Pre-screening does not run for a referred visit, so the **Clinician briefing** card shows "A referred visit has no intake of its own: the history is in the referral above and on the referring visit." The intake-completion record shown is the referring visit's.
4. The clinician agents (AI differential, doctor assistant, report writer) receive the referral, the question and the referring doctor's signed report, plus the referring visit's intake transcript, uploaded report text, AI file reads and intake-completion record.
5. The receiving doctor consults, signs and releases as for any visit (see [08 Consultation report and signing](./08-consultation-report-and-signing.md)), or declines it with a `reject` review, which releases the booking.

### Patient

1. **My visits** shows the new visit with a **Referral** badge, the patient's own complaint as the title, and "Referred by *doctor, department*".
2. The visit shows the booked doctor and time. The patient may change the time (and, where the priority allows, the doctor) exactly as for a visit they booked themselves (see [05 Appointments and booking](./05-appointments-and-booking.md)).
3. After release, the patient gets the referred visit's summary and PDFs like any other visit.

## Who sees what

| Information | Patient | Doctor | Admin |
|---|---|---|---|
| That the visit is a referral, and "Referred by *doctor, department*" | Yes | Yes | No |
| Department, booked doctor and time | Yes | Yes | Administrative fields only, in Admin > Patients |
| Reason, question, how soon | Never | Yes (both doctors) | No |
| Referring doctor's signed report, including Notes for other doctors | No (they have their own released summary) | Yes, on the **Referred by** card and in agent context | No |
| Priority (from `triage_engine`) and rule evidence | Never | Yes | No |
| Receiving doctor's signed diagnosis and advice on the referring visit | No | Yes | No |
| OpenEMR referral record (LBTref) | No | In OpenEMR | No |

## Rules and safeguards

- Only a clinician of the case's clinic may refer, and only with the HMS username bound to their login (`hms_username` claim) and that account's OpenEMR password. A different username is 403; a wrong password is 401.
- A visit must have at least one signed consultation report before it can refer (409). A `REJECTED` or `FAILED` visit cannot refer (409); a `COMPLETED` one can.
- The source visit must be linked to a hospital record (422 otherwise).
- The target department must exist (422) and have a doctor (409). A named doctor must belong to that department (422) and cannot be the referring doctor (409).
- One open referral per department per visit: a second referral to a department whose referred visit is still `NEEDS_REVIEW` or `APPROVED` is 409. Once that visit is completed or cancelled, a new one is allowed.
- The patient's `PatientFact` and `AllergyMedication` rows are copied as new rows on the referred visit, word for word with their original `source`; nothing on either visit is rewritten.
- Priority is `triage_engine.evaluate()` re-run on the copied statements with the clinic's active rules. The referral's urgency is stored, shown to the receiving doctor and sent to OpenEMR as a risk level, but never becomes a priority.
- The referring visit's notes, uploads, file reads and intake are read from the source case at view time, never duplicated. The AI differential is not passed on.
- The patient projection gains only `referred_by` (who, from where). The reason and question are never on it.
- Referral status is computed from the linked visit every time it is read, so it cannot go stale.
- The OpenEMR referral record is the one chart write made before a visit is released. It is best effort: a failure is audited and never undoes the referral or the booking.

## Limits and configuration

| Setting | Default | Effect |
|---|---|---|
| `OPENEMR_SCOPES` | Includes `user/transaction.read` and `user/transaction.write` | Needed for the LBTref record; the OAuth client must have been registered with them |
| `priority_appointment_map` (hospital YAML) | per clinic | Appointment type of the referred visit, from its triage priority (falls back to `routine_followup` when unmapped) |
| `departments`, `triage_rules` (hospital YAML) | per clinic | Target departments, and the rules that set the referred visit's priority |
| `RATE_LIMITING_ENABLED` | `true` | Enables the `clinician.verify` limit (10 requests per 300 s per user), shared with review, notes and finalize |

Fixed in code: how soon is one of `routine`, `soon`, `urgent`; OpenEMR risk levels map `routine` to Low, `soon` to Medium and `urgent` to High.

## When something goes wrong

- **Booking fails** (OpenEMR down or the time rejected). The referred visit was already committed, so it survives. The held time stays, `appointment.booking_failed` is audited, and the referral shows **Patient to pick a time** until the patient confirms one.
- **No free time.** Nothing is held; the asked-for doctor, or the department's least-loaded doctor, is recorded on the routing and the patient picks a time later.
- **OpenEMR referral record fails** (missing transaction scopes, OpenEMR down). `referral.hms_record_failed` is audited with the exception type only, `hms_recorded` is `false`, and the referral and booking stand. Staff can file it in OpenEMR by hand.
- **Wrong password or username.** 401 or 403 before anything is written.
- **Receiving doctor declines.** A `reject` review moves the referred visit to `REJECTED`, releases the slot hold and cancels the booking; the referring doctor sees **Cancelled**.
- **The patient changes the time or doctor.** The referral row keeps the doctor originally asked for; the card shows whoever holds the booking now.

---

## Technical reference

### Components

| Layer | File | Responsibility |
|---|---|---|
| Service | [referral_service.py](../../backend/app/services/referral_service.py) | Validation, linked visit, verbatim copy, triage, routing, booking, OpenEMR record, state and context text |
| Model | [referral.py](../../backend/app/models/referral.py) | `Referral` row: who, from where, to where, reason, question, urgency, `hms_reference` |
| Service | [appointment_service.py](../../backend/app/services/appointment_service.py) | `book()` puts the held time on the doctor's calendar |
| Service | [doctor_assistant_service.py](../../backend/app/services/doctor_assistant_service.py) | `case_context()` reads the referring visit for the receiving doctor's agents |
| Integration | [openemr/client.py](../../backend/app/integrations/hms/openemr/client.py), [openemr/rest.py](../../backend/app/integrations/hms/openemr/rest.py) | `record_referral()`: LBTref transaction with NPIs of both doctors |
| API | [cases.py](../../backend/app/api/v1/cases.py), [serializers.py](../../backend/app/api/v1/serializers.py) | `POST /cases/{id}/referrals`; `referral`, `referrals_made`, `referred_by` projections |
| Frontend | [referral-card.tsx](../../frontend/src/features/doctor/referral-card.tsx) | Referrals card and form (rendered by [review-tab.tsx](../../frontend/src/features/case/review-tab.tsx)) |
| Frontend | [overview-tab.tsx](../../frontend/src/features/case/overview-tab.tsx) | **Referred by** card |
| Frontend | [doctor-workspace.tsx](../../frontend/src/features/doctor/doctor-workspace.tsx), [visits-panel.tsx](../../frontend/src/features/intake/visits-panel.tsx) | Worklist prefix; patient's **Referral** badge |

### Endpoints

Full list: [API.md](../API.md).

| Method | Path | Caller | Purpose |
|---|---|---|---|
| POST | `/api/v1/healthcare/cases/{case_id}/referrals` | Clinician (HMS password) | Refer and book; returns the referring case detail with `referrals_made` |
| GET | `/api/v1/healthcare/cases/{case_id}` | Clinician | `referral` (incoming, with `source_report`) and `referrals_made` (outgoing, with state and outcome) |
| GET | `/api/v1/healthcare/cases/my-visits` | Patient | Lists the referred visit with `visit_type: "referral"` and `referred_by` |
| GET | `/api/v1/healthcare/cases/{case_id}/patient-view` | Patient | Safe projection with `referred_by` only |
| POST | `/api/v1/healthcare/cases/{case_id}/appointment-slot` | Patient | Change the referred visit's time |

Request body: `doctor_username`, `doctor_password`, `to_department_id`, `to_doctor_id` (optional), `reason`, `question` (optional), `urgency` (`routine` default).

### Data

| Item | Detail |
|---|---|
| `Referral` | `source_case_id`, `case_id` (unique), `from_doctor_id/name`, `from_department_name`, `to_department_id/name`, `to_doctor_id/name` (as asked), `reason`, `question`, `urgency`, `hms_reference` |
| Referred `PatientCase` | `visit_type="referral"`, same `hms_patient_id`, `hospital_id` and `CaseOwner` as the source |
| Referred `IntakeSession` | `channel="referral"`, `consent_status` copied from the source, moved `CREATED` > `INGESTING` > `ANALYZING` > `NEEDS_REVIEW` through `lifecycle.transition` |
| `TriageResult`, `RoutingRecommendation` | Written for the referred visit; the routing rationale starts "Referred to *department* by *doctor*" |

Audit actions:

| Action | On case | Actor | Payload |
|---|---|---|---|
| `referral.received` | referred | `doctor:<id>` | `referral_id`, `from_case` |
| `triage.evaluated` | referred | `system:urgency_evaluator` | `priority`, `rule_codes`, `basis: "referral"` |
| `status.changed` (x3) | referred | `doctor:<id>` | `from`, `to` |
| `routing.recommended` | referred | `doctor:<id>` | `department_id`, `doctor_id`, `basis: "referral"`, `appointment_type` |
| `referral.created` | source | `doctor:<id>` | `referral_id`, `case_id`, `to_department`, `to_doctor`, `urgency`, `carried_statements` |
| `appointment.booked` / `appointment.booking_failed` | referred | `doctor:<id>` | slot, practitioner, `hms_appointment_id`, `basis: "referral"` |
| `referral.hms_recorded` / `referral.hms_record_failed` | source | `doctor:<id>` | `reference` / `error_type` |

### Flow

```mermaid
sequenceDiagram
    participant D as Referring doctor
    participant API as POST /referrals
    participant RS as referral_service
    participant TE as triage_engine
    participant EMR as OpenEMR
    D->>API: department, reason, how soon + HMS password
    API->>API: rate limit, hms_username match, clinic scope
    API->>EMR: verify_clinician (password)
    API->>RS: create(source, input, identity)
    RS->>RS: validate (signed note, MRN, department, one open per department)
    RS->>RS: new case visit_type=referral, copy statements verbatim
    RS->>TE: evaluate(copied facts) -> priority
    RS->>RS: NEEDS_REVIEW, route, hold earliest/asked-for slot, commit
    RS->>EMR: book appointment (failure: patient picks a time)
    RS->>EMR: LBTref transaction (best effort)
    API-->>D: referrals_made with live status
```

### Tests

| File | What it proves |
|---|---|
| [test_referrals.py](../../backend/tests/test_referrals.py) | 409 before a signed note; the linked visit is `referral` at `NEEDS_REVIEW` in the target department with a rule-based priority and the verbatim facts; one open referral per department; the patient sees `referred_by` and never the reason; the receiving doctor's diagnosis comes back as `seen`; unknown department 422; patient can change the time; booking failure keeps the referral; OpenEMR record failure never undoes it; a declined referral is `cancelled`, releases the booking and allows a new one; a rejected visit cannot refer; release closes the loop as `completed`; a completed visit can still refer; the receiving doctor's agents get the referral, question, signed report and linked intake |

### Related

- [05 Appointments and booking](./05-appointments-and-booking.md)
- [03 Triage and emergencies](./03-triage-and-emergencies.md)
- [08 Consultation report and signing](./08-consultation-report-and-signing.md)
- [09 Visit release and report PDF](./09-visit-release-and-report-pdf.md)
- [10 Follow-up visits](./10-follow-up-visits.md)
- [13 Identity, security and audit](./13-identity-security-and-audit.md)
