# Appointments and booking

> Offers the patient real open times from the doctors' OpenEMR calendars and books the chosen one straight onto the doctor's calendar the moment the patient confirms.

| | |
|---|---|
| **Used by** | Patient (picks and changes the time), Doctor (sees the booked time), Admin (publishes doctors' hours) |
| **Where in the app** | Patient: "Choose your appointment" / "Your appointment is booked" panel, **My visits**. Doctor: worklist tabs **Today**, **Upcoming**, **Calendar**; case **Overview** "Proposed slot". Admin: Admin > Doctors |
| **Status** | Implemented (POC) |

## Overview

A patient who has finished intake should leave with an appointment, not a promise of a call back. CareFlow
reads each doctor's published "In Office" hours from the OpenEMR calendar, cuts them into half-hour times,
removes anything already booked or held by another CareFlow case, and shows the patient every doctor in the
routed department with their next free times.

Booking is instant. When the patient presses **Confirm appointment**, the time is written to the doctor's
OpenEMR calendar as an "Office Visit" with no clinician approval. The clinician's review prepares the visit
and gates the consultation notes and release; it never gates the booking. Changing the time moves the booking,
and a case the clinician rejects gives its time back.

Two things are deliberately not instant: a red-flag (emergency) case is never offered a time at all, and the
follow-up a doctor asks for after the visit is only a draft request (`CareTask.status = "draft"`) for staff.

## How it works

### Patient

1. **Intake closes and pre-screening routes the case.** While routing runs, the panel reads "Finding the right
   doctor for you". The routing step already holds the earliest free time for the case, so the default time
   is reserved even before the patient chooses.
2. **"Choose your appointment".** The picker (`AppointmentSlotPicker`) shows:
   - **Earliest available** (or **Your doctor from your last visit** on a follow-up) with **Choose this**.
   - **All doctors in {department}**: one card per doctor with "Next available: ...", the doctor's weekly
     hours, times grouped by day (**Today**, **Tomorrow**, then dates) and **More times (n)**. A doctor seen at the
     previous visit carries a **Seen you before** badge. Times another patient holds are greyed out and struck
     through ("Already booked by another patient").
   - When the patient may not choose the doctor (high priority, or the case is already approved), a single list
     of **Other times** instead of doctor cards.
3. **Select, then confirm.** Picking a time shows **Your selection** with **Cancel** and **Confirm appointment**.
   Confirming books it; a toast reads "Booked with {doctor}, {time}."
4. **Booked.** The panel title becomes "Your appointment is booked" with **Appointment booked**, the doctor,
   department and time, and the note "It's on your doctor's calendar. You can change it here if your plans change."
5. **Change.** **Change** reopens the picker ("Pick a new doctor or time, then confirm.", **Keep current**).
   "Your current booking stays until you confirm a new one." Confirming a new time books it, then cancels the old
   calendar entry. Picking another doctor's time moves the case to that doctor.
6. **After the time passes.** The panel shows "Your appointment time has passed" / **Past appointment**, and
   the time can no longer be changed ("For a new problem, start a new visit from the intake form.").
7. **After release.** The completed visit shows **Your visit** with the time fixed, followed by the signed
   prescription and advice.
8. **My visits.** Every visit is listed with its stage: In progress, Being prepared, Upcoming, Completed or
   Needs attention, and its department/doctor, or "Not booked yet".

### Doctor

1. The worklist (`/doctor`) orders the signed-in doctor's cases by appointment time: **Today** (with "Time
   passed" for a past time), **Upcoming**, and under **Needs action** "Awaiting a time" for open cases with no
   time. **Calendar** shows booked and proposed times on a calendar view.
2. The case **Overview** tab shows "Proposed slot" in the routing card. The "Clinician review" card notes:
   "The appointment is already booked by the patient and does not wait for this."
3. The doctor's own weekly hours appear at the top of the workspace (read-only; only an admin changes them).

### Admin

Admin > Doctors creates a doctor in OpenEMR with their "In Office" hours, extends or replaces those hours, and
deactivates or reactivates the doctor. These are the only hours the slot generator reads.

### What generates the times

| Source | When used | Shape |
|---|---|---|
| Doctor's "In Office" blocks (OpenEMR calendar category 2) | Whenever the doctor has any | 30-minute times inside each block, skipping the past and any non-cancelled patient appointment. Ids `hours-{practitioner}-{yyyymmddTHHMM}` |
| FHIR `Slot` search | Doctor has no "In Office" blocks | Whatever OpenEMR returns (OpenEMR 8.3 has no Slot endpoint, so usually nothing) |
| Synthetic business hours (`scheduling.fallback_slots`) | No doctor in the department produced a single time | 30-minute times 09:00 to 17:00 clinic time on the doctor's FHIR working days (Monday to Friday if none), up to 14 days ahead. Ids `fallback-...` |

At routing, up to 8 free times per doctor are collected, sorted earliest first (fewer open cases first at the
same time). When the patient opens or confirms the picker, the list is rebuilt live from the calendar, so a time
freed since routing comes back and a time taken since drops out.

## Who sees what

| Information | Patient | Doctor | Admin |
|---|---|---|---|
| Department, doctor, open times | Yes | Yes (assigned doctor, proposed slot) | No |
| Other patients' held times | Greyed out, no identity | No | No |
| Doctors' weekly hours | Yes, per offered doctor | Own hours | Yes (edits them) |
| Whether doctor choice is allowed | Yes (`doctor_choice`), never why | Implied by priority | No |
| Priority, routing rationale | No | Yes | No |
| Booked time | Yes | Yes (worklist, calendar) | Yes (Admin > Patients directory) |
| OpenEMR calendar entry | No | In OpenEMR | In OpenEMR |
| Draft care task after release | No | Yes | No |

## Rules and safeguards

- Confirming a time books it immediately in OpenEMR as an "Office Visit" (category 5, status "Pending"),
  with no clinician step.
- One time per case: a `SlotHold` row, unique per (practitioner, start). Two patients confirming the same time at
  once cannot both win; the loser sees "That time was just taken by another patient. Please pick another."
- The same patient confirming twice at once (two tabs) waits on a row lock and replaces the first pick instead
  of being told someone else took it.
- `provisioning.book_appointment` refuses an exact double booking already in OpenEMR.
- Changing the time books the new time first, then cancels the old entry; if the new booking fails, the old one stands.
- A rejected case releases its hold and cancels its calendar entry. A failed case releases its hold. A
  completed case keeps its time.
- High-priority cases (`NO_DOCTOR_CHOICE = {"high"}`) see one time per start time across the department and
  cannot pick the doctor. Once a case is `APPROVED`, only the assigned doctor's times are offered.
- A red-flag case is never offered a time; `select_slot` refuses it.
- A doctor no longer on the roster cannot be picked ("That doctor is no longer taking appointments.").
- A passed booking cannot be changed; past times are never offered.
- Booking needs an OpenEMR-linked patient and a slot with a practitioner.
- `COMPLETED` and `REJECTED` cases cannot change their time.
- `integrations/hms/openemr/provisioning.py` is the only code that writes OpenEMR's database directly: doctors,
  their "In Office" hours, and the patient's confirmed booking.
- After release, the follow-up the doctor asked for becomes a `CareTask` that is always `draft`. It is filed
  in OpenEMR only as a chart note request ("CareFlow appointment request"), never as a calendar event.

## Limits and configuration

| Setting | Default | Effect |
|---|---|---|
| `hospital.timezone` (YAML) | `UTC` when absent | Clinic clock for OpenEMR's bare calendar times and synthetic hours. |
| `hospital.hms_facility_id` (YAML) | `3` when absent | OpenEMR facility written on the booking. |
| `priority_appointment_map` (YAML) | `routine_followup` | Appointment type label shown with the booking. |
| `appointment_types[]` (YAML) | none | Ids and labels for those types. `duration_minutes` is validated but slots are always 30 minutes. |
| `OPENEMR_MYSQL_HOST` / `_PORT` / `_DB` (env) | `localhost` / `3307` / `openemr` | OpenEMR database used for bookings and hours. |
| `OPENEMR_MYSQL_USER` / `_PASSWORD` (env) | unset | Required for direct writes; without them booking returns 503. |

Code constants: 30-minute interval, 8 times per doctor at routing, synthetic window 09:00 to 17:00 and 14 days
(`domain/scheduling.py`, `workflows/prescreen.py`).

## When something goes wrong

| Situation | What the user sees |
|---|---|
| Another patient took the time | 409 "That time was just taken by another patient. Please pick another." |
| Time no longer offered | 409 "That time is no longer available. Please pick another." |
| OpenEMR refuses or is unreachable at booking | 503 "Could not book that time in the hospital system. Please try again or pick another." Nothing CareFlow wrote is kept. |
| Patient not linked to OpenEMR | 422 "This visit is not linked to a hospital record yet, so it cannot be booked online." |
| Old booking cannot be cancelled after a move | Logged; the stale entry stays on the calendar for staff. The new booking stands. |
| Live calendar unreachable while listing times | Each doctor falls back to their routing-time times. |
| No times at all | "No open time found yet. The clinic will reach out to schedule." |
| Emergency case | Emergency notice only; booking attempts return 409. |
| Case fails pre-screening after booking | Hold released; the calendar entry is not cancelled automatically. |
| OpenEMR refuses the post-release appointment request | The `CareTask` is still drafted; `care_task.hms_request_failed` is audited. |

---

## Technical reference

### Components

| Layer | File | Responsibility |
|---|---|---|
| Domain | [scheduling.py](../../backend/app/domain/scheduling.py) | `slots_within_hours`, `fallback_slots`, `weekly_hours`, `chosen_slot` |
| Domain | [routing.py](../../backend/app/domain/routing.py) | `doctor_choice`, `one_per_time`, `by_earliest`, `doctor_first` |
| Service | [appointment_service.py](../../backend/app/services/appointment_service.py) | `patient_options`, `select_slot` (instant booking), `release_booking`, `cancel_booking`, `passed_booking` |
| Service | [slot_hold_service.py](../../backend/app/services/slot_hold_service.py) | `department_slots`, `live_options`, `hold`, `hold_first_free`, `release` |
| Service | [lifecycle.py](../../backend/app/services/lifecycle.py) | Releases the hold on `REJECTED` / `FAILED` |
| Service | [review_service.py](../../backend/app/services/review_service.py) | Cancels the booking on reject |
| Integration | [client.py](../../backend/app/integrations/hms/openemr/client.py) | `available_slots`, `office_hours`, `book_appointment`, `cancel_appointment`, `request_appointment` |
| Integration | [provisioning.py](../../backend/app/integrations/hms/openemr/provisioning.py) | Direct OpenEMR writes: office hours, `book_appointment`, `cancel_appointment` |
| Workflow | [finalize.py](../../backend/app/workflows/finalize.py) | `create_care_task`: draft task plus chart-note request |
| UI | [appointment-slot-picker.tsx](../../frontend/src/features/intake/appointment-slot-picker.tsx) | Patient picker |
| UI | [patient-results.tsx](../../frontend/src/features/intake/patient-results.tsx) | Panel titles around the picker |
| UI | [visits-panel.tsx](../../frontend/src/features/intake/visits-panel.tsx) | My visits |
| UI | [doctor-workspace.tsx](../../frontend/src/features/doctor/doctor-workspace.tsx) | Today / Needs action / Upcoming / Calendar |

### Endpoints

All paths are under `/api/v1/healthcare`. See [API reference](../API.md).

| Method | Path | Caller | Purpose |
|---|---|---|---|
| GET | `/api/v1/healthcare/cases/{case_id}/patient-view` | Patient | Live times, `doctor_choice`, `slot_confirmed`, `slot_passed`, weekly hours |
| POST | `/api/v1/healthcare/cases/{case_id}/appointment-slot` | Patient | Body `{slot_id}`: hold and book (or move) the time |
| GET | `/api/v1/healthcare/cases/my-visits` | Patient | My visits list |
| GET | `/api/v1/healthcare/cases` | Clinician | Worklist with `appointment_start` |
| GET | `/api/v1/healthcare/hospital/my-hours` | Clinician | Own weekly hours |
| GET | `/api/v1/healthcare/hms/slots` | Clinician | Open slots for a department/practitioner, minus holds |
| GET | `/api/v1/healthcare/hms/appointment-requests` | Clinician | Proposed appointment requests in OpenEMR |
| POST | `/api/v1/healthcare/cases/{case_id}/review` | Clinician | A `reject` decision releases the booking |

### Data

- `SlotHold` (`slot_holds`): `case_id` (unique), `practitioner_id`, `slot_start`; unique (`practitioner_id`, `slot_start`).
- `RoutingRecommendation`: `suggested_slot` (default held at routing), `slot_options`, `selected_slot_id`.
- `PatientCase.hms_appointment_id`: OpenEMR calendar event id once booked.
- `CareTask`: `task_type` `follow_up` or `schedule_appointment`, `status = "draft"`, `hms_reference`, `payload.slot`.
- Audit actions: `appointment.slot_held`, `appointment.slot_released`, `appointment.slot_selected`,
  `appointment.booked` (`slot_id`, `practitioner_id`, `hms_appointment_id`, `replaces`), `appointment.cancelled`,
  `routing.doctor_changed`, `care_task.drafted`, `care_task.hms_request_failed`.

### Flow

```mermaid
sequenceDiagram
    participant P as Patient
    participant API as appointment_service
    participant H as slot_hold_service
    participant O as OpenEMR
    P->>API: POST /appointment-slot {slot_id}
    API->>API: emergency? locked? passed? (409)
    API->>H: live_options (calendar now, holds flagged)
    API->>API: slot offered, not taken, doctor still rostered
    API->>H: hold (unique practitioner+start, 409 on clash)
    API->>O: book_appointment "Office Visit"
    O-->>API: event id
    API->>API: commit, audit appointment.booked
    API->>O: cancel previous event (best effort)
```

### Tests

| File | Proves |
|---|---|
| [test_scheduling.py](../../backend/tests/test_scheduling.py) | Half-hour times fill office hours earliest first, skip the past and booked time, stop at count; OpenEMR rows split into hours and bookings; weekly hours grouping |
| [test_slot_holds.py](../../backend/tests/test_slot_holds.py) | Held times are not offered or defaulted; simultaneous picks cannot both win; confirming books and changing moves the booking; reject releases, complete keeps; failed case releases; freed time comes back, taken time drops out; picking another doctor's time moves the case; urgent patients get one time each; approved cases only see the assigned doctor; a doctor who left the roster cannot be picked |
| [test_instant_booking.py](../../backend/tests/test_instant_booking.py) | A confirmed time lands on the doctor's OpenEMR calendar as an Office Visit and moves with the patient |
| [test_emergency.py](../../backend/tests/test_emergency.py) | A red-flag case stops intake and is offered no booking |
| [test_workflow_failure.py](../../backend/tests/test_workflow_failure.py) | An HMS refusing the post-release appointment request still finalizes with a draft task |
| [test_openemr_fhir.py](../../backend/tests/test_openemr_fhir.py) | The proposed appointment body never books |

### Related

- [Department routing](./04-department-routing.md)
- [Pre-screening and clinician briefing](./06-prescreening-and-clinician-briefing.md)
- [Follow-up visits](./10-follow-up-visits.md)
