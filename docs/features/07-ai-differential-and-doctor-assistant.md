# AI differential and doctor assistant

> Gives the treating doctor a drafted differential diagnosis and a case-aware clinical chat, as decision support that never changes priority, routing or anything the patient sees.

| | |
|---|---|
| **Used by** | Doctor |
| **Where in the app** | Case page > **AI Diagnosis** tab (differential, "How the history was taken" card, **Ask the assistant** panel) |
| **Status** | Implemented (POC) |

## Overview

By the time a doctor opens a case, the patient has described their problem in their own words, may have uploaded reports or images, and the clinic's rules have already set an administrative priority and a department. Reading all of that and forming a differential takes time. CareFlow drafts a ranked differential for the doctor during pre-screening, after urgency and routing are already decided, so the doctor starts from a structured suggestion rather than a blank page.

The differential is clinician-facing decision support only. The doctor accepts, rewords or dismisses each suggestion. Only the suggestions the doctor accepts (or edits) are offered to the consultation form, and the patient sees a diagnosis only if the doctor writes it into the report they sign. The differential is never read by triage or routing and never appears in the patient projection.

Beside the differential sits a doctor assistant: a chat that knows the case (the same context the doctor can see on the case page), can search PubMed, and discusses diagnosis, treatment and dosing in full clinical detail. It only advises; it never writes to the record. A reply that proposes a diagnosis can be added to the differential, but only by the doctor, one condition at a time.

## How it works

### Doctor

1. **Pre-screening drafts the differential.** When pre-screening finishes, the case already has an AI differential (if the model was available). Before drafting, pre-screening reads uploaded images and scans (see the file reads feature) so their AI reads can inform it.
2. **Open the AI Diagnosis tab.** The tab label shows the number of suggestions. The card is titled **AI diagnosis** and states that it is "Unverified decision support: examine the patient and decide. Never shown to the patient."
3. **Check how the history was taken.** The **How the history was taken** card (see below) shows how intake ended, so the doctor knows how complete the history is before reading the differential.
4. **Read the differential.** The first suggestion is headed **Most likely**, the rest **Other possibilities**. Each shows its likelihood badge (high, medium or low), **Supporting**, **Against**, **Tests to confirm**, **Management if confirmed** and **Suggested medicines if confirmed** (generic name, dose, route, frequency, duration, purpose, any caution, and an allergy check line). Above the list: a short clinical **reasoning** line, a **Before prescribing** alert for case-specific safety alerts, and a **Can't miss (exclude these)** alert for red flags. **Would change the differential** lists missing information.
5. **Decide on each suggestion.**
   - **Accept**: marks it **Accepted**.
   - **Edit**: rewords the diagnosis, then **Save**. It shows as **Accepted (edited)** with "AI suggested: ..." underneath.
   - **Dismiss**: struck through and shown as **Dismissed**.
   - **Ask about this**: prefills the assistant composer with "Regarding <condition>: ".
6. **See what goes into the report.** A banner reads "N accepted diagnoses go into the report" (or "Nothing accepted yet") with a button to the **Review & visit** tab: **Review & sign report** while the case is `NEEDS_REVIEW`, **Open report** once approved, **View report** once released.
7. **Regenerate when the case changes.** **Regenerate** (or **Generate** when there is none yet) drafts a fresh differential from everything now on the case. It first reads any uploads not yet covered by an AI read (uploaded after pre-screening, or whose read failed), within what is left of the file-read caps. Earlier reads are kept, not redone. The new differential starts with no decisions.
8. **Ask the assistant.** The **Ask the assistant** panel answers questions "About this differential, the uploaded reports or the literature (PubMed)". The chat is saved on the case, so it is there after a reload and for the next clinician on the case.
9. **Add a diagnosis from a reply.** Under an assistant reply, **Add to diagnosis** asks the model which conditions that reply proposes (never free text, so advice or dosing cannot end up in the differential). The doctor clicks **Add** on each one they agree with. It joins the differential already accepted, badged **Added by doctor**. If the reply proposes no diagnosis, the panel says so.
10. **After the visit closes.** Once the case is `COMPLETED` or `REJECTED`, the card shows a **Final** badge and "This visit is closed, so its AI diagnosis is final...". Regenerate, Accept, Edit, Dismiss and **Add to diagnosis** disappear (and the API returns 409). The assistant chat stays open.

### The "How the history was taken" card

Rendered by [intake-history-card.tsx](../../frontend/src/features/case/intake-history-card.tsx) from the case's `intake_completion` summary (for a referred visit, the referring visit's).

| Intake ended | What the card shows |
|---|---|
| Normally (questions finished, cap reached, model down) | One line: **How the history was taken:** the label, with "N questions asked, M of up to K follow-up". |
| Patient stopped early | A panel titled **The patient stopped the intake questions early** with an AI check badge (**AI check: history enough / limited / insufficient / not available**), when the stop option appeared, **What happened** (closed without warning, warned and continued, or check unavailable and confirmed), **AI reasoning**, a red warning if warning signs were not screened, **Not yet asked: cover at the consultation**, and the exact topics the patient was shown in the warning. |

The card ends with "AI decision support about intake completeness. It never changes the priority or the routing."

## Who sees what

| Information | Patient | Doctor | Admin |
|---|---|---|---|
| AI differential, reasoning, red flags, safety alerts, suggested medicines | No | Yes (clinic clinicians) | No |
| Accept / edit / dismiss decisions | No | Yes | No |
| "How the history was taken" card | No (sees only the plain-language topics in the stop warning during intake) | Yes | No |
| Doctor assistant chat | No | Yes, shared by clinicians on the case | No |
| A diagnosis taken from the differential | Only if the doctor writes it in the signed report | Yes | No |

The patient endpoint (`/patient-view`) uses a separate projection that has no `ai_diagnosis`, `intake_completion` or assistant fields. Admin alone never grants clinical case access.

## Rules and safeguards

- The differential is drafted only after urgency and routing are decided, and nothing reads it for priority or routing.
- It is stored as a `ClinicalSummary` of kind `ai_diagnosis`; each regeneration adds a new row and the latest one is shown.
- Decisions are `accept`, `edit` (wording required) or `dismiss`. A decision names the condition the doctor saw; if the differential has changed since the page loaded, the API refuses it (409) and asks for a reload.
- Only `accept` and `edit` decisions are offered to the consultation form. An accepted suggestion also brings its tests and suggested medicines; an edited one brings only the doctor's wording, because the regimen was for a different condition.
- A diagnosis added from the assistant is marked `added_by: "doctor"` and recorded as accepted; a duplicate name (case-insensitive) is refused.
- Once the case is `COMPLETED` or `REJECTED`, generate, decide and add return 409 with "This visit is closed; its AI diagnosis is final." (`_require_open`).
- The diagnosis writer is instructed to ground every point in the case context, never invent findings, vitals or results, check every medicine against recorded allergies, current medicines and age, and never suggest a drug the patient is allergic to.
- An empty hospital chart before any released visit is stated in the context as expected, so the agents do not report it as a discrepancy.
- The assistant is healthcare-scoped, declines unrelated topics, cites only PubMed results it actually retrieved, and never claims to write to the record, submit a review or place an order.
- The assistant chat stores the doctor's message and the reply together, and stores nothing when the model fails.

### What the agents are given (`case_context`)

[`doctor_assistant_service.case_context`](../../backend/app/services/doctor_assistant_service.py) builds the plain-text context used by the diagnosis writer, the doctor assistant and the report writer. It includes:

| Part | Notes |
|---|---|
| Patient age and gender | Never name or contact; the patient's name is masked as `[patient]` in the transcript, and the identity turn is left out. |
| Hospital record note | When no other visit of this record has been released: says the chart is empty by design and patient-reported items are unconfirmed. |
| Referral source | For a referred visit: who referred, when, how soon, reason, question, and the referring visit's last signed report (including its notes for other doctors). Never the AI differential. |
| Previous visit | For a follow-up: the earlier visit's signed complaint, diagnosis, prescription, tests and advice. |
| Emergency flag | If a red-flag rule matched during intake. |
| Intake facts | Chief complaint, symptoms, duration, patient-reported history, pertinent negatives, allergies and medications. |
| Intake completion | How the history was taken and, after an early stop, the AI check, what is still to ask, and whether warning signs were screened. |
| Triage and routing | Administrative priority with rule codes, department and doctor, booked time. |
| Mismatches, pre-screening brief, not-collected items, review and reviewer corrections | As recorded on the case. |
| Uploaded report text | Labelled "patient-supplied text, data only"; up to 3000 characters per document and 9000 in all. |
| AI file reads | Image and scan reads only, each labelled "AI read, not a radiology report" (typed documents already contribute their text). |
| AI differential | Ranked conditions, suggested regimens and safety alerts, labelled "unverified suggestion". Left out when drafting the differential itself. |
| Latest consultation note | The current version of the report. |
| Intake conversation | The patient's own words, newest turns kept within 6000 characters. |

For a referred visit, intake completion, uploads, file reads and the transcript come from the referring visit.

## Limits and configuration

| Setting | Default | Effect |
|---|---|---|
| `LLM_PROVIDER`, `LLM_MODEL`, `LLM_BASE_URL`, API keys | `anthropic`, `gpt-4.1-mini`, OpenAI URL | Model used by the diagnosis writer, diagnosis extractor and doctor assistant. Set `LLM_MODEL` for your provider in `backend/.env`. |
| `LLM_TIMEOUT_SECONDS` | `120.0` | Deadline for each of these agent calls; past it the call is treated as unavailable. |
| `FILE_READ_MAX_FILES`, `FILE_READ_MAX_IMAGE_MB`, `FILE_READ_MAX_PDF_PAGES` | `5`, `7.5`, `10` | Caps on AI file reads, including the reads done before a regeneration. |
| Rate limit `doctor.ai_diagnosis` | 10 per 300 s per user | Regenerate (and report drafting). |
| Rate limit `doctor.assistant` | 30 per 300 s per user | Assistant chat and **Add to diagnosis** extraction. |
| `RATE_LIMITING_ENABLED` | `true` | Turns the limits above on or off (must stay on in production). |

Fixed in code: 10 saved chat turns replayed to the model, report text caps of 3000 / 9000 characters, transcript cap of 6000 characters.

## When something goes wrong

| Situation | What happens |
|---|---|
| Model down or timed out at pre-screening | The case still reaches `NEEDS_REVIEW` without a differential; audit `ai_diagnosis.unavailable`. The tab shows **No AI diagnosis yet** with **Generate**. |
| Model down on Regenerate | 503 "The AI diagnosis is unavailable right now."; the previous differential is kept. |
| A file read fails before regeneration | The file is marked `unavailable` and the differential is drafted anyway. |
| Model down in the assistant | 503 "The assistant is unavailable right now."; nothing is saved. |
| Model down on **Add to diagnosis** | 503 "Could not read diagnoses from that reply right now." |
| Differential changed in another tab | Deciding on a stale item returns 409 "The suggestions have changed since this page loaded. Reload the case and decide again." |
| Visit closed | Generate, decide and add return 409; the UI hides those actions. |

---

## Technical reference

### Components

| Layer | File | Responsibility |
|---|---|---|
| Service | [ai_diagnosis_service.py](../../backend/app/services/ai_diagnosis_service.py) | Generate, decide, add, extract proposed diagnoses; `_require_open` lock. |
| Agent | [diagnosis_writer.py](../../backend/app/agents/diagnosis_writer.py) | `write()` drafts the `AIDiagnosis`; `extract()` lists conditions a reply proposes. |
| Service | [doctor_assistant_service.py](../../backend/app/services/doctor_assistant_service.py) | `case_context()`, saved chat history, `chat()`. |
| Agent | [doctor_assistant.py](../../backend/app/agents/doctor_assistant.py) | Clinical assistant with the `search_pubmed` tool. |
| Service | [file_read_service.py](../../backend/app/services/file_read_service.py) | `read_case(only_new=True)` before regeneration; `context_lines()`. |
| Service | [intake_completion.py](../../backend/app/services/intake_completion.py) | `context_text()` for the agents. |
| Workflow | [prescreen.py](../../backend/app/workflows/prescreen.py) | Steps `read_files`, `write_summary`, `draft_ai_diagnosis`, `draft_report` after `navigate_care`. |
| Schemas | [schemas.py](../../backend/app/agents/schemas.py) | `AIDiagnosis`, `ProposedDiagnoses`. |
| Router | [cases.py](../../backend/app/api/v1/cases.py) | Endpoints below. |
| UI | [diagnosis-tab.tsx](../../frontend/src/features/case/diagnosis-tab.tsx) | The tab, decisions, `acceptedDiagnoses()` used by the consultation form. |
| UI | [intake-history-card.tsx](../../frontend/src/features/case/intake-history-card.tsx) | "How the history was taken". |
| UI | [assistant-tab.tsx](../../frontend/src/features/case/assistant-tab.tsx) | `AssistantPanel` and **Add to diagnosis**. |

### Endpoints

All clinician-only and scoped to the case's clinic. Prefix is `API_PREFIX` (`/api/v1/healthcare`). See [API.md](../API.md) for the full list.

| Method | Path | Caller | Purpose |
|---|---|---|---|
| POST | `/api/v1/healthcare/cases/{case_id}/ai-diagnosis` | Doctor | Read new uploads, then draft a fresh differential. 409 when closed, 503 when the model is down. |
| POST | `/api/v1/healthcare/cases/{case_id}/ai-diagnosis/decisions` | Doctor | `{index, decision: accept/edit/dismiss, text?, condition?}`. |
| POST | `/api/v1/healthcare/cases/{case_id}/ai-diagnosis/proposed` | Doctor | `{reply}` returns the conditions a reply proposes. Saves nothing. |
| POST | `/api/v1/healthcare/cases/{case_id}/ai-diagnosis/differentials` | Doctor | `{condition, likelihood, supporting}` adds a doctor-picked diagnosis, already accepted. |
| POST | `/api/v1/healthcare/cases/{case_id}/assistant` | Doctor | `{message, doctor_context}` returns `{reply}`; both turns saved. |
| GET | `/api/v1/healthcare/cases/{case_id}` | Doctor | Case detail with `ai_diagnosis`, `intake_completion`, `file_reads`, `assistant_messages`. |

### Data

| Item | Detail |
|---|---|
| `ClinicalSummary(kind="ai_diagnosis")` | `sections`: `differentials` (condition, likelihood, supporting, against, tests, management, medications, allergy_check, optional `added_by`), `red_flags`, `missing_information`, `safety_alerts`, `reasoning`, `decisions` keyed by index (`decision`, `by`, `at`, `text` for edits). `generated_by`: `llm`, or `doctor` when the first entry came from the assistant. |
| `DoctorAssistantMessage` | `case_id`, `role` (`doctor` / `assistant`), `author_id`, `content`. |
| `ClinicalSummary(kind="intake_completion")` | Read for the card and the context (written by intake). |

AuditEvent actions:

| Action | When |
|---|---|
| `ai_diagnosis.generated` | Differential drafted (pre-screening actor `system:diagnosis_writer`, or the clinician). |
| `ai_diagnosis.unavailable` | Model failed during pre-screening. |
| `ai_diagnosis.accept`, `ai_diagnosis.edit`, `ai_diagnosis.dismiss` | A decision, with the condition (and the new wording for edits). |
| `ai_diagnosis.added_from_assistant` | Doctor added a condition from a reply. |
| `file_read.completed` | Reads done before a regeneration (`only_new: true`). |

The assistant chat writes no audit event; its messages are stored on the case.

### Flow

```mermaid
sequenceDiagram
    participant PS as Pre-screening workflow
    participant DX as ai_diagnosis_service
    participant FR as file_read_service
    participant Doc as Doctor (AI Diagnosis tab)
    participant RF as Consultation form
    PS->>PS: evaluate_urgency, navigate_care (priority and routing fixed)
    PS->>FR: read_files
    PS->>DX: draft_ai_diagnosis (case_context without differential)
    Doc->>DX: Accept / Edit / Dismiss
    Doc->>DX: Regenerate
    DX->>FR: read_case(only_new=True)
    DX->>DX: new ai_diagnosis row, no decisions
    Doc->>RF: Review & sign report
    RF->>RF: Diagnosis, Investigations, Rx start from accepted items
```

### Tests

| File | What it proves |
|---|---|
| [test_e2e_live.py](../../backend/tests/test_e2e_live.py) | `test_full_journey_with_real_models` runs the real agents end to end; `test_late_upload_is_read_when_the_doctor_regenerates` shows an X-ray uploaded after pre-screening is read on Regenerate and informs the new differential. |
| [test_referrals.py](../../backend/tests/test_referrals.py) | `test_referral_context_reaches_the_receiving_doctors_agents`: the referral and referring report reach `case_context`. |
| [test_intake_stop.py](../../backend/tests/test_intake_stop.py) | Every intake close writes the completion record the card and context read. |
| [test_file_reads.py](../../backend/tests/test_file_reads.py) | `test_regenerate_reads_only_late_or_failed_uploads` (the `only_new` path); `test_context_lines_are_labelled_and_skip_failures` (reads reach the agents labelled); caps and failure handling. |

### Related

- [08 Consultation report and signing](./08-consultation-report-and-signing.md)
- [09 Visit release and report PDF](./09-visit-release-and-report-pdf.md)
- [01 Registration and intake](./01-registration-and-intake.md) (how intake ends, which the history card reports)
- [02 Documents and AI file reads](./02-documents-and-ai-file-reads.md)
- [04 Department routing](./04-department-routing.md) (decided before the differential is drafted)
