# Pre-screening and clinician briefing

> Turns a finished intake into a case the doctor can act on: rule-based priority, routing, record checks, AI file reads, a written briefing, an AI differential and a draft report, then puts it on the doctor's worklist at `NEEDS_REVIEW`.

| | |
|---|---|
| **Used by** | Patient (triggers it by finishing intake), Doctor (reads the result) |
| **Where in the app** | Patient: "Finding the right doctor for you", My visits ("Being prepared"). Doctor: `/doctor` worklist, case page tabs **Overview**, **AI Diagnosis**, **Facts & records**, **Review & visit**, **Conversations** |
| **Status** | Implemented (POC) |

## Overview

When a patient finishes intake, the doctor should not have to read a raw chat transcript. Pre-screening is a
background workflow that prepares the case: the clinic's rules set the priority, the case is routed and a time
held, what the patient said is checked against their documents and hospital record, uploaded images are read,
and a briefing, an AI differential and a first draft of the consultation report are written. The case then
waits for the doctor at `NEEDS_REVIEW`.

The key principle: **code decides, AI drafts, the doctor signs.** The priority comes only from the rule
engine and runs before any AI step that could colour it. Routing runs before the file reads and the
differential, so neither can influence it. Every AI step degrades to a documented fallback, and nothing the
AI writes here reaches the patient.

The work is durable. Starting pre-screening claims the case and queues a job in PostgreSQL in one
transaction; a background worker runs it with a lease, retries failures with backoff, and resumes from the last
completed step.

## How it works

### Patient

1. Pre-screening starts by itself once intake is complete: every required field answered and every required
   document uploaded or skipped. Whichever lands last fires it: the closing chat turn, the "stop questions"
   request, a single or batch upload, or a skip. A red-flag (emergency) case skips the completeness gate.
2. The panel shows "Finding the right doctor for you: Your answers are saved..." and the page polls until
   routing appears. My visits shows the stage **Being prepared**.
3. As soon as routing is written (mid-workflow) the appointment picker appears; the patient can book before
   pre-screening finishes. See [Appointments and booking](./05-appointments-and-booking.md).

### System: the workflow steps

`prescreen_trigger.fire_if_ready()` locks the intake session row, checks it is `INGESTING` and
`ready_for_prescreen`, moves it to `ANALYZING`, enqueues a `prescreen` job and commits, all synchronously
in the request. The worker then runs `workflows/prescreen.py`:

| # | Step | What it does | AI? | Fallback |
|---|---|---|---|---|
| 1 | `collect_records` | Splits uploads into documents with extracted text (first 1500 chars) and images/scans | No | n/a |
| 2 | `check_discrepancies` | Compares patient-stated facts and medicines/allergies with document text and the OpenEMR record | Yes | No flags (`generated_by = "fallback"`); also skipped when there is nothing to compare |
| 3 | `evaluate_urgency` | `triage_engine.evaluate()` sets priority, rule codes, evidence, emergency | Never | n/a |
| 4 | `navigate_care` | Department, doctor, appointment type, held time. See [Department routing](./04-department-routing.md) | AI router, checked by code | Keyword rules |
| 5 | `read_files` | AI reads of images and scanned PDFs, summaries of typed documents, within the `FILE_READ_*` caps | Yes | File marked `unavailable` |
| 6 | `write_summary` | The clinician briefing (`summary_writer`) | Yes | Plain listing of recorded facts |
| 7 | `draft_ai_diagnosis` | The AI differential for the doctor | Yes | None; the doctor can generate it from the case page |
| 8 | `draft_report` | First draft of the consultation report (one retry) | Yes | Empty form; the doctor can draft it from the case page |
| 9 | `mark_needs_review` | Status to `NEEDS_REVIEW` | No | n/a |

Each step opens its own database unit of work and records a checkpoint keyed by job and step. A step that raises
fails the run (agno's default "skip on error" is turned off), so a case never reaches `NEEDS_REVIEW` without
routing.

### The briefing

`write_summary` stores a `ClinicalSummary(kind="prescreening")` with: chief complaint, reported symptoms,
relevant history, medications, allergies, context for the clinician (one line per upload, AI reads labelled as
such), and **missing information**. Code adds to the model's missing-information list:

- "Required intake field not collected: {field}" for every required field still missing or closed as
  `NOT_ASKED`.
- When the patient stopped the history early: "Patient stopped the intake questions after {n} (see the AI
  Diagnosis tab)" first, then "Not asked at intake: {topic}" for each topic the sufficiency check named.

The summary writer is told that a first visit legitimately has nothing on the OpenEMR chart until a doctor
releases it, and never to call an empty record a gap. The discrepancy checker flags only active
contradictions, never something merely absent from one source.

### Doctor

1. **Worklist** (`/doctor`), tabs: **Today**, **Needs action**, **Upcoming**, **Past patients**, **Calendar**.
   **Needs action** groups "Emergency: patient told to call an ambulance", "Waiting for your review" (status
   `NEEDS_REVIEW`, most urgent first, then by appointment time) and "Awaiting a time". A red banner links to
   emergency cases from any other tab. The list shows the doctor's own cases and unassigned cases in their
   department.
2. **Case page header**: name, status and priority badges, "Emergency advice given" when flagged, MRN, the
   department and doctor ("Not yet routed" before routing), and a step bar: Created, Intake, Pre-screening,
   Review, Reviewed, Completed. `FAILED` shows "A workflow step failed"; `REJECTED` shows "Visit rejected by
   the reviewing clinician".
3. **Overview**: AI working diagnosis card, "Referred by" or "Follow-up visit" cards when relevant, Attached
   documents, **Clinician briefing** (badge "AI draft" or "Plain listing", the sections above, a "Missing
   information" warning and "Not collected: ..." badges), **Administrative priority** (rule codes,
   explanations, evidence, "No AI model decides a priority.") and **Proposed routing**.
4. **AI Diagnosis**: the differential, safety alerts and the intake-completion record.
5. **Facts & records** (only when the patient uploaded documents): uploaded documents with AI reads,
   allergies and medications, patient-reported facts.
6. **Review & visit**: consultation form, referral card, **Discrepancies** ("Patient said" vs "Document says" /
   "HMS says", severity "Needs review" or "Info", "Consider requesting: ..."), and the Clinician review record.
7. **Conversations**: the verbatim intake transcript.

Signing the first consultation report on a `NEEDS_REVIEW` case records the `approve` review and moves it to
`APPROVED`.

### Case lifecycle

| Status | Meaning |
|---|---|
| `CREATED` | Case opened, consent not yet given |
| `INGESTING` | Intake in progress |
| `ANALYZING` | Pre-screening claimed or running (including retries) |
| `NEEDS_REVIEW` | Ready for the doctor |
| `APPROVED` | Reviewed (report signed), visit in progress |
| `COMPLETED` | Visit summary released (terminal) |
| `REJECTED` | Declined by consent or by the clinician (terminal) |
| `FAILED` | A workflow exhausted its attempts; pre-screening may be re-run |

`domain/lifecycle.py` is the guard; `services/lifecycle.transition()` is the only writer and audits each change.

## Who sees what

| Information | Patient | Doctor | Admin |
|---|---|---|---|
| Status | Plain stage ("Being prepared", "Upcoming", ...) | Yes | Yes (directory) |
| Priority, rule codes, evidence | No | Yes | No |
| Department, doctor, times | Yes | Yes | Yes (directory) |
| Routing rationale | No | Yes | No |
| Briefing, missing information | No | Yes | No |
| Discrepancies | No | Yes | No |
| AI file reads, AI differential, report draft | No | Yes | No |
| Intake transcript | Own chat | Yes | No |
| Audit trail | No | Yes | No |

Clinician routes require the case's clinic; an admin role alone never opens a case.

## Rules and safeguards

- Pre-screening is claimed exactly once: the session row is locked and the claim, status change and job are one
  transaction; the job's `operation_key` is unique per case and workflow.
- The priority is set only by `triage_engine`, with no LLM, before routing and before any AI read or summary.
- Discrepancies, file reads and document text never feed `triage_engine.evaluate()` or routing.
- File reads and the differential run after routing, so they cannot change department or doctor.
- Uploaded document text is passed to the discrepancy checker as untrusted data, and a cited attachment id is kept
  only if it belongs to the case.
- Every AI step has a fallback and records `generated_by`; a model outage never fails a case.
- A failing step fails the run; nothing is silently skipped.
- `FAILED` releases the case's held time; `COMPLETED` keeps it.
- Nothing produced here is on the patient projection.

## Limits and configuration

| Setting | Default | Effect |
|---|---|---|
| `WORKFLOW_WORKER_ENABLED` | `true` | Starts the background worker with the API. |
| `WORKFLOW_POLL_SECONDS` | `1.0` | Worker idle poll interval. |
| `WORKFLOW_LEASE_SECONDS` | `300` | Job lease; renewed by a heartbeat every lease/3 seconds (capped at 30 s). An expired lease is recovered by another worker. |
| `WORKFLOW_MAX_ATTEMPTS` | `3` | Attempts before the job is `failed` and the case `FAILED`. Retries back off 30 s, 60 s, 120 s, capped at 10 min. |
| `FILE_READ_MAX_FILES` | `5` | AI file reads per visit. |
| `FILE_READ_MAX_IMAGE_MB` | `7.5` | Largest image sent for an AI read. |
| `FILE_READ_MAX_PDF_PAGES` | `10` | Pages of a scanned PDF sent. |
| `LLM_TIMEOUT_SECONDS` | `120.0` | Model call timeout for the AI steps. |
| `required_intake_fields`, `required_attachment_kinds` (YAML) | per clinic | What "intake complete" means. |

## When something goes wrong

| Situation | What happens |
|---|---|
| Model down for one AI step | That step uses its fallback; the briefing shows "Plain listing"; the case still reaches `NEEDS_REVIEW`. Audits: `ai_diagnosis.unavailable`, `report.ai_draft_unavailable`. |
| OpenEMR down | Discrepancy and summary steps call it for the record; an error fails the attempt and the job retries with backoff. Routing falls back to the YAML roster. |
| Worker crashes mid-run | The lease expires; the next claim recovers it (`workflow.lease_recovered`) and resumes from the last checkpoint. |
| All attempts fail | Case goes to `FAILED` (`workflow.failed` with `attempts_exhausted`). The patient sees "Needs attention". `POST /cases/{id}/prescreen` re-queues and runs it now. |
| Two triggers race (last chat turn and last upload) | The row lock and status check mean only one claims; the other returns without effect. |
| Explicit re-run while a job runs | 409 "Prescreen is already in progress." |

---

## Technical reference

### Components

| Layer | File | Responsibility |
|---|---|---|
| Service | [prescreen_trigger.py](../../backend/app/services/prescreen_trigger.py) | `fire_if_ready()`: lock, check, claim `ANALYZING`, enqueue |
| Service | [workflow_jobs.py](../../backend/app/services/workflow_jobs.py) | Durable jobs: enqueue, claim with `SKIP LOCKED`, lease, heartbeat, retry, exhaust, `run_now` |
| Service | [workflow_operations.py](../../backend/app/services/workflow_operations.py) | Per-step checkpoints |
| Service | [case_repo.py](../../backend/app/services/case_repo.py) | `ready_for_prescreen()`, missing and unasked fields |
| Service | [lifecycle.py](../../backend/app/services/lifecycle.py) | The only status writer |
| Service | [intake_completion.py](../../backend/app/services/intake_completion.py) | How intake ended (feeds missing information) |
| Service | [file_read_service.py](../../backend/app/services/file_read_service.py) | AI reads and `summary_lines()` |
| Service | [ai_diagnosis_service.py](../../backend/app/services/ai_diagnosis_service.py) | Differential |
| Service | [report_service.py](../../backend/app/services/report_service.py) | Draft report |
| Workflow | [prescreen.py](../../backend/app/workflows/prescreen.py) | The nine steps and `run_prescreen` |
| Workflow | [common.py](../../backend/app/workflows/common.py) | `step()` with `on_error="fail"`, checkpoint helpers |
| Agent | [summary_writer.py](../../backend/app/agents/summary_writer.py) | Briefing |
| Agent | [discrepancy_checker.py](../../backend/app/agents/discrepancy_checker.py) | Contradictions only |
| Domain | [lifecycle.py](../../backend/app/domain/lifecycle.py) | Status graph |
| Domain | [triage_engine.py](../../backend/app/domain/triage_engine.py) | Priority |
| UI | [doctor-workspace.tsx](../../frontend/src/features/doctor/doctor-workspace.tsx), [worklist.tsx](../../frontend/src/features/doctor/worklist.tsx) | Worklist |
| UI | [case-view.tsx](../../frontend/src/features/case/case-view.tsx), [case-header.tsx](../../frontend/src/features/case/case-header.tsx), [overview-tab.tsx](../../frontend/src/features/case/overview-tab.tsx), [review-tab.tsx](../../frontend/src/features/case/review-tab.tsx), [discrepancy-flags.tsx](../../frontend/src/features/doctor/discrepancy-flags.tsx) | Case page |
| UI | [patient-results.tsx](../../frontend/src/features/intake/patient-results.tsx), [use-intake-session.ts](../../frontend/src/features/intake/use-intake-session.ts) | Patient waiting state and polling |

### Endpoints

All paths are under `/api/v1/healthcare`. See [API reference](../API.md).

| Method | Path | Caller | Purpose |
|---|---|---|---|
| POST | `/api/v1/healthcare/intake-sessions/{session_id}/messages` and `/messages/stream` | Patient | Closing turn fires pre-screening |
| POST | `/api/v1/healthcare/intake-sessions/{session_id}/stop-questions` | Patient | Stopping intake fires pre-screening |
| POST | `/api/v1/healthcare/cases/{case_id}/attachments`, `/attachments/batch`, `/attachments/skip` | Patient | Last required document fires pre-screening (batch: once, after all files) |
| POST | `/api/v1/healthcare/cases/{case_id}/prescreen` | Patient | Explicit run from `INGESTING`, `ANALYZING` or `FAILED`; needs consent |
| GET | `/api/v1/healthcare/cases` | Clinician | Worklist |
| GET | `/api/v1/healthcare/cases/{case_id}` | Clinician | Case detail: triage, routing, discrepancies, briefing, AI diagnosis |
| GET | `/api/v1/healthcare/cases/{case_id}/audit` | Clinician | Audit trail |

### Data

- `WorkflowJob` (`workflow_jobs`): `workflow`, unique `operation_key` (`prescreen:{case_id}:v1`), `status`
  (`queued`, `running`, `succeeded`, `failed`), `attempt_count`, `max_attempts`, `available_at`,
  `lease_expires_at`, `locked_by`, `last_error_code`.
- `WorkflowOperation`: step checkpoints `job:{job_id}:step:{name}`.
- `TriageResult`, `RoutingRecommendation`, `ClinicalDiscrepancy` (`field_or_topic`, `patient_stated`,
  `document_says`, `source_kind`, `attachment_id`, `severity`, `requested_document_kind`, `generated_by`).
- `ClinicalSummary` kinds written: `prescreening`, `file_reads`, `ai_diagnosis`, `report_draft`.
- Audit actions: `status.changed`, `workflow.queued`, `workflow.requeued`, `workflow.lease_recovered`,
  `workflow.retry_scheduled`, `workflow.succeeded`, `workflow.failed`, `records.processed`,
  `discrepancy.checked`, `triage.evaluated`, `emergency.flagged`, `routing.recommended`,
  `appointment.slot_held`, `appointment.slot_released`, `file_read.completed`,
  `summary.prescreening_generated`, `ai_diagnosis.generated`, `ai_diagnosis.unavailable`, `report.ai_drafted`,
  `report.ai_draft_unavailable`.

### Flow

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> INGESTING: consent
    CREATED --> REJECTED
    INGESTING --> ANALYZING: fire_if_ready
    INGESTING --> REJECTED
    ANALYZING --> NEEDS_REVIEW: mark_needs_review
    ANALYZING --> FAILED: attempts exhausted
    FAILED --> ANALYZING: re-run
    NEEDS_REVIEW --> APPROVED: report signed
    NEEDS_REVIEW --> REJECTED: clinician declines
    APPROVED --> COMPLETED: release
    COMPLETED --> [*]
    REJECTED --> [*]
```

The guard also allows `ANALYZING -> INGESTING`, `NEEDS_REVIEW -> ANALYZING`, `APPROVED -> NEEDS_REVIEW`,
`FAILED -> INGESTING` and `-> FAILED` from any open state; no current code path takes the first three. A referral
visit walks `INGESTING`, `ANALYZING`, `NEEDS_REVIEW` in one transaction without running this workflow.

### Tests

| File | Proves |
|---|---|
| [test_workflow_jobs.py](../../backend/tests/test_workflow_jobs.py) | Enqueue is idempotent and one worker claims; expired lease is recovered; failed job requeues then succeeds; checkpoints return committed results |
| [test_workflow_failure.py](../../backend/tests/test_workflow_failure.py) | A failing step marks the case `FAILED` and audits it |
| [test_attachments.py](../../backend/tests/test_attachments.py) | Pending documents hold pre-screening back; the last upload or skip fires it; a batch fires it once |
| [test_prescreen_discrepancies.py](../../backend/tests/test_prescreen_discrepancies.py) | The discrepancy step writes its audit event; the triage outcome is identical with or without discrepancies |
| [test_lifecycle.py](../../backend/tests/test_lifecycle.py) | Happy path; review cannot be skipped; terminal states are terminal |
| [test_intake_stop.py](../../backend/tests/test_intake_stop.py) | Every intake close records how it ended, including `patient_stopped` |
| [test_emergency.py](../../backend/tests/test_emergency.py) | A red-flag case is recorded and offered no booking |

### Related

- [Department routing](./04-department-routing.md)
- [Appointments and booking](./05-appointments-and-booking.md)
- [Follow-up visits](./10-follow-up-visits.md)
- [Architecture](../ARCHITECTURE.md)
