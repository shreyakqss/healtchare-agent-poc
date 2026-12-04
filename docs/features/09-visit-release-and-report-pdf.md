# Visit release and report PDF

> Releases a signed visit to the patient, writes the approved content to the OpenEMR chart, drafts the follow-up task, and provides the signed record as a PDF on the clinic's letterhead.

| | |
|---|---|
| **Used by** | Doctor, Patient |
| **Where in the app** | Doctor: case page > **Review & visit** > **Release visit summary** card. Patient: **My visits** > the visit > **Your visit summary** |
| **Status** | Implemented (POC) |

## Overview

Signing the consultation report records what happened in the room, but the patient does not see it yet and the hospital chart is not updated. Release is the single, deliberate step that makes the visit final: it produces the patient's visit summary, writes approved content to OpenEMR, drafts the follow-up care task and moves the case to `COMPLETED`.

Release is gated twice. The case must carry an `approve` or `edit` clinical review and at least one signed consultation note, and the releasing doctor re-enters their hospital-system password. Until a visit is released, the chart is legitimately empty of anything CareFlow collected; after release, the report and the AI differential are frozen.

What the patient receives is the doctor's signed text, word for word: diagnosis, prescription, investigations, advice and follow-up. A visit reporter agent also writes a narrative summary for the hospital copy, but the patient's advice is always the doctor's own lines. Both the patient and clinicians can download the released record as a PDF, built only from the last signed note.

## How it works

### Doctor

1. **Sign the report** (see [08](./08-consultation-report-and-signing.md)). The card then reads **Release visit summary**: "The report is saved. Edit it until you release it; releasing generates the patient's summary and the draft follow-up task, and makes the report final."
2. **Release.** Enter the password next to "Confirm as <name> (<username>)" and click **Release visit summary**. On success the toast says "Visit summary released".
3. **After release.** The card becomes **Consultation report (released)** with a **Final** badge: "Released to the patient. The report is final and can no longer be edited." Two buttons appear:
   - **Download consultation record (PDF)** (full OPD record)
   - **Download prescription (PDF)** (the patient's copy)
4. **Check the outputs** further down **Review & visit**: **Final visit summary** (badged **AI draft** when the visit reporter wrote it, **Assembled from notes** when it fell back) and **Care tasks** ("Drafts only. An appointment request to the HMS, never a confirmed booking.").

### Patient

1. Before release the visit shows **Your appointment is booked** (or **Your appointment time has passed**).
2. After release the panel title is **Your visit summary**; the booked time is shown locked.
3. Below it, on the clinic's letterhead image when one is uploaded, the **Prescription & advice** block shows **Doctor**, **Department**, **Consultation** (In person or Video consultation), **Diagnosis**, **Rx** (numbered), **Tests / investigations** and **Advice & follow-up** (the doctor's signed lines, follow-up last).
4. **Download PDF** downloads the prescription and advice sheet.

### What release does, step by step

| Step | What happens |
|---|---|
| Gate (API) | `require_hms_identity` (username = `hms_username` claim, else 403), case in the clinician's clinic, `assert_finalizable` (status `APPROVED`, latest review `approve`/`edit`, at least one note, else 409), then `verify_clinician_async` (401 on a bad password). |
| `write_summary` | The visit reporter writes `visit_reason`, `consultation_overview`, `doctor_notes_summary`, `follow_up_instructions`, `patient_friendly_summary` from the latest note. The signed values then overwrite or add `follow_up_instructions` (the signed lines, even when empty), `prescription`, `tests_ordered`, `diagnosis`, `consultation_mode`, `doctor` and `department`. A non-empty `patient_report` on the note replaces `patient_friendly_summary`. Saved once as `ClinicalSummary(kind="final_visit")`. |
| Chart write (HMS-linked case) | Pushes the "Visit Summary" document, then calls `sync_reviewed_intake` (below). Each is a checkpointed external operation, so a retry does not repeat a completed write. |
| `create_care_task` | Sends an appointment request (department, doctor, appointment type, priority from triage, chosen slot, reason = the signed follow-up or "Follow-up after consultation") and stores a `CareTask` with `status="draft"`, `task_type` `follow_up` when there are follow-up instructions, else `schedule_appointment`. |
| `complete` | Transitions the case to `COMPLETED` (actor `doctor:<finalizer id>`) and mirrors a `case.completed` audit note to OpenEMR. |

### What reaches the OpenEMR chart (`sync_reviewed_intake`)

| Written | Source | Rule |
|---|---|---|
| Encounter with a SOAP note | Reason for visit (subjective), the signed `notes` (assessment), prescription and follow-up (plan); objective left empty | Best effort: an install that cannot take an encounter does not fail release. |
| Medical problems | Lines the doctor signed under **Past history:** (`intake_sync.signed_problems`), up to the next heading | "Nil", "Nil significant", "None", "NKDA" and similar write nothing. Never raw intake history facts. |
| Allergies and medications | Patient-stated entries (`source="patient"`) | HMS imports are not echoed back; intake sentinels ("None reported by patient" etc.) are dropped. |
| "CareFlow reviewed intake" document | The reviewed payload: transcript, facts (without sentinels), entries, signed problems, triage, routing, latest signed note | A readable record so model output is never presented as a diagnosis. |

Anything whose name is already on the chart (case-insensitive) is skipped, so a problem, allergy or medicine from an earlier visit or entered in OpenEMR is not written twice.

## Who sees what

| Information | Patient | Doctor | Admin |
|---|---|---|---|
| Diagnosis, Rx, investigations, advice and follow-up (signed) | Yes, after release | Yes | No |
| Visit reporter narrative (`consultation_overview`, `doctor_notes_summary`, `patient_friendly_summary`) | Not rendered in the patient UI | Shown in **Final visit summary** | No |
| Complaints, history, past history, medications, examination | No | Yes (full PDF and case page) | No |
| Allergies | As a banner on the patient PDF | Yes | No |
| Notes for other doctors | Never | Case page only; never printed | No |
| Care task (priority, request reference) | No | Yes | No |
| Patient copy PDF | Yes (own visits) | Yes | No |
| Full OPD record PDF | No (403) | Yes | No |

The patient projection carries `final_summary` only once the case is `COMPLETED`; it never carries triage priority, rule evidence, notes, audit or task internals.

## Rules and safeguards

- `/finalize` returns 409 unless the case is `APPROVED` with an `approve`/`edit` review and a signed note; a released case cannot be finalised again (409).
- The patient's advice and follow-up are always the doctor's signed lines; model-written advice never reaches the patient.
- The chart is written only at release. Problems come only from the signed Past history; allergies and medicines only from patient statements; existing chart entries are skipped.
- The care task is always a draft. If OpenEMR refuses the appointment request, the task is still created (without a reference) for staff to place by hand.
- `COMPLETED` is terminal: the report (`/consultation-notes`, `/report/*`) and the AI differential are final (409).
- A failed release leaves the case `APPROVED` with its booking, so it can be released again.
- The PDF is built only from the last signed `ConsultationNote` of a `COMPLETED` case, never from the AI differential, the visit reporter narrative or anything unsigned. `referral_notes` is never printed.
- A patient can only reach `/patient-report.pdf`, which is always the patient copy; the copy parameter exists only on the clinician route.

### The PDF

| Element | Patient copy (`PRESCRIPTION & ADVICE`) | Full copy (`OPD CONSULTATION RECORD`) |
|---|---|---|
| Letterhead | Uploaded letterhead image across the top of every page; otherwise a text header with the clinic name, address and phone/email (OpenEMR facility over the clinic YAML) | Same |
| Details grid | Patient, Age / Sex, MRN, Date, Doctor, Department, Consultation | Same |
| Allergy banner | "Allergies: ..." when signed allergies exist | Not shown (Allergies is a section) |
| Sections (empty ones skipped) | Diagnosis, Investigations, Rx (numbered), Advice, Follow-up | Presenting complaints, History of presenting illness, Past history, Allergies, Current medications, Examination, then the patient sections |
| Signature | Doctor name and "Signed <date, time, zone>" | Same |
| Footer | "Electronically signed record. Generated from the doctor's signed consultation report." and page n/N | Same |

The note is split back into sections exactly as the consultation form wrote it (`report_pdf.sections_of`, which also reads the legacy `Complaint and history:` heading). Built-in PDF fonts are Latin-1 only, so text is folded first: dashes, curly quotes, bullets, ellipsis, `≥`/`≤`, `℞`, non-breaking spaces and arrows become ASCII equivalents, and any other non-Latin-1 character becomes `?`. Dates use the clinic's `hospital.timezone`, else UTC.

Responses are `application/pdf` with `Content-Disposition: attachment; filename="..."` and `Cache-Control: no-store`. Filenames are `consultation-record-<MRN>-<YYYY-MM-DD>.pdf` or `prescription-<MRN>-<YYYY-MM-DD>.pdf` (the first 8 characters of the case id when there is no MRN).

## Limits and configuration

| Setting | Default | Effect |
|---|---|---|
| `WORKFLOW_MAX_ATTEMPTS` | `3` | Attempts for the finalize job; retries back off from 30 s (capped at 10 min) in the background worker. |
| `LLM_TIMEOUT_SECONDS` | `120.0` | Deadline for the visit reporter; past it the fallback summary is used. |
| `OPENEMR_*` | see `backend/.env` | The hospital system written at release. |
| Rate limit `clinician.verify` | 10 per 300 s per user | Release (shared with signing and referring). |
| `hospital.timezone` (clinic YAML) | none (UTC) | Time zone for PDF dates and the signature line. |
| Letterhead upload | none | Admin-uploaded image used on the PDF and the patient's visit summary. |

## When something goes wrong

| Situation | What happens |
|---|---|
| Visit reporter unavailable | A fallback summary is assembled from the notes (`generated_by="fallback"`); release continues. The signed lines still form the patient's view. |
| Visit Summary document or reviewed-intake write fails | Audit `summary.push_to_hms_failed` or `reviewed_intake.push_to_hms_failed`, the step fails and the job is retried; the case stays `APPROVED`. After the last attempt, audit `workflow.failed` with `attempts_exhausted`. |
| Encounter or SOAP note refused | Logged and skipped; the rest of the chart write continues. |
| Appointment request refused | Draft task without a reference; audit `care_task.hms_request_failed`; the case still completes. |
| Release already running | 409 "Finalize is already in progress." |
| Wrong password / wrong account | 401 / 403. |
| PDF requested before release | 409 "The prescription can be downloaded once the visit summary is released." |
| Letterhead image cannot be drawn | Falls back to the text header. |
| Case not linked to OpenEMR | No chart writes; release still completes. |

---

## Technical reference

### Components

| Layer | File | Responsibility |
|---|---|---|
| Workflow | [finalize.py](../../backend/app/workflows/finalize.py) | `write_summary`, `create_care_task`, `complete`. |
| Agent | [visit_reporter.py](../../backend/app/agents/visit_reporter.py) | Narrative visit summary from the clinician's notes. |
| Service | [consultation_service.py](../../backend/app/services/consultation_service.py) | `assert_finalizable` gate. |
| Service | [workflow_jobs.py](../../backend/app/services/workflow_jobs.py) | `run_now`, retries, keeps a failed finalize `APPROVED`. |
| Service | [intake_sync.py](../../backend/app/services/hms/intake_sync.py) | `reviewed_payload`, `signed_problems`, sentinel filtering. |
| Integration | [client.py](../../backend/app/integrations/hms/openemr/client.py) | `OpenEMRClient.sync_reviewed_intake`, `_record_visit`. |
| Service | [report_pdf.py](../../backend/app/services/report_pdf.py) | `render`, `sections_of`, `_latin1`, letterhead sheet. |
| Service | [letterhead.py](../../backend/app/services/letterhead.py) | Stored letterhead per clinic. |
| Router | [cases.py](../../backend/app/api/v1/cases.py) | `/finalize`, PDF and letterhead routes. |
| Serializer | [serializers.py](../../backend/app/api/v1/serializers.py) | `patient_case_detail` exposes `final_summary` only when `COMPLETED`. |
| UI | [consultation-form.tsx](../../frontend/src/features/doctor/consultation-form.tsx) | **Release visit summary**, PDF buttons. |
| UI | [review-tab.tsx](../../frontend/src/features/case/review-tab.tsx) | **Final visit summary** and **Care tasks** cards. |
| UI | [patient-results.tsx](../../frontend/src/features/intake/patient-results.tsx) | Patient's **Your visit summary** and **Download PDF**. |

### Endpoints

See [API.md](../API.md).

| Method | Path | Caller | Purpose |
|---|---|---|---|
| POST | `/api/v1/healthcare/cases/{case_id}/finalize` | Doctor | `{finalizer_username, finalizer_password}`; runs the finalize workflow, returns the case detail. |
| GET | `/api/v1/healthcare/cases/{case_id}/report.pdf?copy=full\|patient` | Doctor | Full OPD record (default `full`) or the patient copy. 409 before `COMPLETED`. |
| GET | `/api/v1/healthcare/cases/{case_id}/patient-report.pdf` | Patient (owner) | The patient copy only. 409 before `COMPLETED`. |
| GET | `/api/v1/healthcare/cases/{case_id}/patient-view` | Patient (owner) | Safe projection, with `final_summary` once released. |
| GET | `/api/v1/healthcare/cases/{case_id}/letterhead` | Patient (owner) | The case clinic's letterhead image for the visit summary. |

### Data

| Item | Detail |
|---|---|
| `ClinicalSummary(kind="final_visit")` | Reporter fields plus the signed `follow_up_instructions` (list of lines), `prescription`, `tests_ordered`, `diagnosis`, `consultation_mode`, `doctor`, `department`. `generated_by`: `llm` or `fallback`. |
| `CareTask` | `status="draft"`, `task_type`, `priority`, `hms_reference`, `payload` (department, doctor, appointment_type, slot, approved_by, edits_applied, finalized_by, finalized_by_name), `notes`. |
| Status | `APPROVED` to `COMPLETED` (terminal). |

AuditEvent actions:

| Action | When |
|---|---|
| `summary.final_generated` | Final summary saved. |
| `summary.pushed_to_hms` / `summary.push_to_hms_failed` | Visit Summary document write. |
| `reviewed_intake.pushed_to_hms` / `reviewed_intake.push_to_hms_failed` | Chart sync. |
| `care_task.drafted`, `care_task.hms_request_failed` | Care task. |
| Lifecycle transition event | `APPROVED` to `COMPLETED`. |
| `workflow.succeeded`, `workflow.retry_scheduled`, `workflow.failed` | Job outcome. |

Downloading a PDF writes no audit event.

### Flow

```mermaid
flowchart TD
    A["Release visit summary (password)"] --> B{"hms_username matches?"}
    B -- no --> X1[403]
    B -- yes --> C{"APPROVED, approve/edit review, signed note?"}
    C -- no --> X2[409]
    C -- yes --> D{"OpenEMR password valid?"}
    D -- no --> X3[401]
    D -- yes --> E["write_summary: visit reporter + signed lines"]
    E --> F["Push Visit Summary, sync_reviewed_intake"]
    F -- failure --> R["Retry later; case stays APPROVED"]
    F --> G["create_care_task (draft)"]
    G --> H["COMPLETED: PDFs available, report and differential final"]
```

### Tests

| File | What it proves |
|---|---|
| [test_api_gates.py](../../backend/tests/test_api_gates.py) | `/finalize` 409 before review, 401 on a rejected login, care task attributed to the verified identity, second release 409. |
| [test_consultation_service.py](../../backend/tests/test_consultation_service.py) | A completed case cannot be finalised again. |
| [test_workflow_failure.py](../../backend/tests/test_workflow_failure.py) | An HMS refusing the appointment request still completes with a draft task and `care_task.hms_request_failed`. |
| [test_intake_sync.py](../../backend/tests/test_intake_sync.py) | Problems are the signed Past history lines; nil or missing writes nothing. |
| [test_hms_intake_sync.py](../../backend/tests/test_hms_intake_sync.py) | Sentinel facts and entries are dropped; provenance travels. |
| [test_openemr_client.py](../../backend/tests/test_openemr_client.py) | `sync_reviewed_intake` opens an encounter with the clinician's note, survives an install without encounters, writes patient-stated rows only; appointment requests never book. |
| [test_report_pdf.py](../../backend/tests/test_report_pdf.py) | Section split, patient copy contents, full copy without notes for other doctors, 409 before release, role-scoped routes. |

### Related

- [07 AI differential and doctor assistant](./07-ai-differential-and-doctor-assistant.md)
- [08 Consultation report and signing](./08-consultation-report-and-signing.md)
- [05 Appointments and booking](./05-appointments-and-booking.md) (the booking is separate from the draft care task)
