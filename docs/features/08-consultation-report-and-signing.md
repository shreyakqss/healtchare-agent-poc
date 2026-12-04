# Consultation report and signing

> The doctor's OPD consultation record: AI-drafted and AI-edited on request, but stored only when the doctor signs it with their hospital-system password.

| | |
|---|---|
| **Used by** | Doctor |
| **Where in the app** | Case page > **Review & visit** tab > **Consultation report** card (with **Report assistant**) |
| **Status** | Implemented (POC) |

## Overview

Every visit ends in a written record: what the patient came with, what the doctor found, the diagnosis, the prescription and the advice. Writing it from scratch is slow, and the intake already holds most of the history. CareFlow drafts the record for the doctor in the shape of an OPD consultation record and lets the doctor ask an assistant for targeted changes.

The key principle is that the AI proposes and the doctor signs. Drafts and edits go back to the doctor's form and nothing becomes the report until the doctor saves it with their OpenEMR password. The AI never writes examination findings. Every save is a new signed version, the audit records which sections were still exactly as the AI wrote them, and once the visit summary is released the report is final.

Signing is also the clinical review: signing the first report on a case awaiting review records an `approve` review under the same verified identity. There is no separate review screen. A doctor who cannot proceed declines the case instead.

## How it works

### Doctor

1. **Open the report.** On the **AI Diagnosis** tab, **Review & sign report** (or **Open report**) switches to **Review & visit**. The **Consultation report** card is shown while the case is `NEEDS_REVIEW`, `APPROVED` or `COMPLETED`.
2. **Start from a draft.** With no saved version, the form opens with the AI draft written at pre-screening. If the doctor accepted diagnoses on the AI Diagnosis tab, **Diagnosis** is those diagnoses, and **Investigations** and **Rx** come from the accepted suggestions' tests and regimens when they have any. Sections still holding AI text carry an **AI draft** badge; editing a section removes it.
3. **Draft again if needed.** **Draft report with AI** writes a fresh draft. If the doctor has typed into any section, the browser asks "Replace what you've written with an AI draft? Examination findings are kept." The toast reminds: "AI draft ready - check every section, especially the prescription".
4. **Write the sections.** The form, with a live letterhead preview beside it:

   | Section (UI label) | Hint shown | Stored in |
   |---|---|---|
   | Presenting complaints | One per line with duration | `notes` under `Presenting complaints:` |
   | History of presenting illness | Short clinical lines, including pertinent negatives | `notes` under `History of presenting illness:` |
   | Past history | Medical / surgical; Nil significant if none | `notes` under `Past history:` |
   | Allergies | With reaction; NKDA if none | `notes` under `Allergies:` |
   | Current medications | What the patient already takes | `notes` under `Current medications:` |
   | Examination findings | Yours alone - the AI never writes findings | `notes` under `Examination:` |
   | Diagnosis | Starts from the diagnoses you accepted on the AI Diagnosis tab | `diagnosis` (name only) |
   | Investigations | Test names, one per line | `tests_ordered` |
   | Rx | One per line: Tab. Name strength, 1-0-1 (BD) x days, instructions | `prescription` |
   | Advice | Short plain-language lines for the patient | `follow_up_instructions` |
   | Follow-up | When to review, and when to come back earlier | `follow_up_instructions`, last line, as `Follow-up: ...` |
   | Notes for other doctors | Clinicians only, never shown to the patient | `referral_notes` |

   Under **Diagnosis**, "Accepted on AI Diagnosis, not in the report:" offers one-click chips (and **Add all**) for accepted diagnoses the text does not mention yet. When **Rx** is still an AI draft: "AI draft: verify every medicine, dose and duration before signing."
5. **Ask the report assistant.** In **Report assistant**, the doctor asks for a change ("make the advice simpler", "add: temp 101F, calf tenderness"). The reply proposes complete new text per section with a reason; the doctor clicks **Apply** or **Discard** on each. Applied text is marked as AI-written again.
6. **Sign.** Next to the button, "Confirm as <name> (<username>)" with a password field ("Verified against the hospital system"). The button reads **Sign report & review case** on a `NEEDS_REVIEW` case, **Save report** otherwise, or **Save changes** when editing a saved version. It is disabled until complaints, history or examination has text ("Write the complaint & history or examination findings to sign.") and the password is entered. The password is held in component state only and cleared after a successful save.
7. **Edit until release.** After saving, the card becomes **Release visit summary** with a read-only preview of the full record, the saved "For other doctors (not shown to the patient)" box, and **Edit report**. Each save is a new version ("Version N; earlier versions are kept in the record and the audit trail."). Releasing is covered in [09](./09-visit-release-and-report-pdf.md).
8. **Or decline.** On a `NEEDS_REVIEW` case, **Can't proceed online? Decline this case** opens **Reason for declining** and **Decline case**, which uses the same password. This posts a `reject` review: the case becomes `REJECTED`, the booking is released and the patient is asked to contact the clinic.

## Who sees what

| Information | Patient | Doctor | Admin |
|---|---|---|---|
| AI draft (`report_draft`) and assistant proposals | No | Yes | No |
| Signed report: complaints, HPI, past history, allergies, medications, examination | No (in-app); allergies appear as a banner on the patient PDF | Yes | No |
| Diagnosis, investigations, Rx, advice and follow-up | Yes, after release | Yes | No |
| Notes for other doctors (`referral_notes`) | Never | Yes (and the receiving doctor's agents on a referral) | No |
| All earlier versions | No | Yes (**Consultation notes** card) | No |
| Which sections were AI-written at signing | No | Audit trail | No |

## Rules and safeguards

- The AI draft and every assistant edit are returned to the form only. The signed `ConsultationNote` is created only by `consultation_service.record_note` after the HMS password check.
- The writer never invents examination findings: a draft always comes back with an empty examination section, and the editor may change examination only to record findings the doctor states in their request, in their words.
- Drafting and editing run only while the case is `NEEDS_REVIEW` or `APPROVED` (409 otherwise, so not before pre-screening and not after release).
- The writer charts in terse clinical lines with standard abbreviations, never comments on missing or unconfirmed data, uses plain language only for advice and follow-up, and returns plain text (markdown tables, bullets and emphasis are stripped by `report_service.plain_text`).
- The draft's diagnosis lists only the diagnoses the doctor accepted; with none accepted, the most likely one marked "(provisional)". Name only, never the reasoning.
- The draft prescription respects recorded allergies and current medicines, one medicine per line with a definite dose.
- `/consultation-notes` requires the clinician role and the case's clinic, the submitted `doctor_username` must equal the session's `hms_username` claim (case-insensitive; otherwise 403), and the password must verify against OpenEMR (`verify_clinician`, otherwise 401).
- Before pre-screening (no review possible yet) `/consultation-notes` returns 409. On `NEEDS_REVIEW` the first signature records an `approve` `ClinicalReview` ("Reviewed by signing the consultation report.") with the same identity, so a signed review always precedes the note. On a `COMPLETED` case it returns 409 "The visit summary has been released; the consultation report is final."
- Every save is a new `ConsultationNote` row; earlier versions are kept and the latest is the report.
- The audit event for each save records the sections still exactly as the AI wrote them (`ai_drafted_sections`).
- Reviewer edits go to `ClinicalReview.edits`; `PatientFact` rows are never rewritten.

## Limits and configuration

| Setting | Default | Effect |
|---|---|---|
| `LLM_PROVIDER`, `LLM_MODEL`, API keys | see `backend/.env` | Model for the report writer and editor. |
| `LLM_TIMEOUT_SECONDS` | `120.0` | Deadline for a draft or an edit proposal. |
| Rate limit `doctor.ai_diagnosis` | 10 per 300 s per user | **Draft report with AI**. |
| Rate limit `doctor.assistant` | 30 per 300 s per user | Report assistant. |
| Rate limit `clinician.verify` | 10 per 300 s per user | Signing, declining (and releasing, referring). |

Request limits: `ai_drafted_sections` at most 16 entries; report assistant instruction up to 2000 characters.

## When something goes wrong

| Situation | What happens |
|---|---|
| Model down at pre-screening | The draft step retries once; if it still fails, audit `report.ai_draft_unavailable` and the form opens empty (the doctor can use **Draft report with AI**). The case is not failed. |
| Model down on **Draft report with AI** | 503 "The report draft is unavailable right now."; the form is unchanged. |
| Model down in the report assistant | 503 "The report assistant is unavailable right now." |
| Request not about the report | The editor returns no edits and says so in its reply. |
| Wrong password or OpenEMR unreachable | 401 "Invalid clinician credentials."; nothing is stored. |
| Username not the one on the CareFlow login | 403 "Use the hospital-system account assigned to your CareFlow login." |
| Case not yet reviewable, or already released | 409 with the reason. |

---

## Technical reference

### Components

| Layer | File | Responsibility |
|---|---|---|
| Service | [report_service.py](../../backend/app/services/report_service.py) | `write_draft`, `draft`, `propose_edit`, `accepted_diagnoses`, `plain_text`, draftable-status gate. |
| Agent | [report_writer.py](../../backend/app/agents/report_writer.py) | Report Writer (draft) and Report Editor (edit proposals). |
| Service | [consultation_service.py](../../backend/app/services/consultation_service.py) | `record_note` (versioned, signed) and `assert_finalizable`. |
| Service | [review_service.py](../../backend/app/services/review_service.py) | `record_review` (`/review`) and `record_decision` (also used on first signature). |
| Service | [clinician_identity.py](../../backend/app/services/clinician_identity.py) | `verify_clinician` against OpenEMR's login. |
| Security | [authorization.py](../../backend/app/security/authorization.py) | `require_hms_identity` binds the username to the `hms_username` claim. |
| Workflow | [prescreen.py](../../backend/app/workflows/prescreen.py) | `draft_report` step (one retry). |
| Schemas | [schemas.py](../../backend/app/agents/schemas.py), [requests.py](../../backend/app/schemas/requests.py) | `ReportDraft`, `ReportEditProposal`; `ConsultationNoteRequest`, `ReviewRequest`. |
| UI | [consultation-form.tsx](../../frontend/src/features/doctor/consultation-form.tsx) | Template, compose/parse of `notes` and instructions, AI badges, report assistant, sign, decline, release. |
| UI | [credential-fields.tsx](../../frontend/src/features/doctor/credential-fields.tsx) | The "Confirm as" password field. |
| UI | [review-tab.tsx](../../frontend/src/features/case/review-tab.tsx) | Hosts the form; **Clinician review** and **Consultation notes** cards. |

### Endpoints

Clinician-only, scoped to the case's clinic. See [API.md](../API.md).

| Method | Path | Caller | Purpose |
|---|---|---|---|
| POST | `/api/v1/healthcare/cases/{case_id}/report/draft` | Doctor | AI draft of all sections (examination empty). Stored as `report_draft`, returned to the form. |
| POST | `/api/v1/healthcare/cases/{case_id}/report/assistant` | Doctor | `{instruction, sections}` returns `{reply, edits[]}`. Nothing stored. |
| POST | `/api/v1/healthcare/cases/{case_id}/consultation-notes` | Doctor | Sign a new version: `doctor_username`, `doctor_password`, `notes`, `diagnosis`, `prescription`, `tests_ordered`, `follow_up_instructions`, `referral_notes`, `ai_drafted_sections`. 201. |
| POST | `/api/v1/healthcare/cases/{case_id}/review` | Doctor | `{decision, reviewer_username, reviewer_password, comment?, edits?}`. The UI uses it only to decline (`reject`). |
| GET | `/api/v1/healthcare/cases/{case_id}/reviews` | Doctor | All reviews. |

### Data

| Item | Detail |
|---|---|
| `ConsultationNote` | `doctor_id` / `doctor_name` (verified identity), `consultation_mode` (UI sends `in_person`), `notes` (headed clinical sections), `diagnosis`, `prescription`, `tests_ordered`, `follow_up_instructions` (advice lines, then `Follow-up: ...`), `referral_notes`, optional `patient_report`. One row per save. |
| `ClinicalSummary(kind="report_draft")` | The AI draft (clinician-only), latest used to prefill the form. |
| `ClinicalReview` | `approve` written on first signature of a `NEEDS_REVIEW` case; `reject` from **Decline case**. |
| Statuses | `NEEDS_REVIEW` to `APPROVED` on first signature; `NEEDS_REVIEW` to `REJECTED` on decline. |

AuditEvent actions:

| Action | Payload |
|---|---|
| `report.ai_drafted` | Draft written (pre-screening or on request). |
| `report.ai_draft_unavailable` | Pre-screening draft failed after its retry. |
| `report.ai_edit_proposed` | `sections` the proposal touches. |
| `review.recorded` | `decision`, `edited_fields`. Followed by the lifecycle transition event. |
| `consultation.recorded` | `mode`, `version`, `has_prescription`, `has_follow_up`, `ai_drafted_sections`. |

### Flow

```mermaid
sequenceDiagram
    participant D as Doctor (form)
    participant API as /consultation-notes
    participant ID as clinician_identity
    participant RS as review_service
    participant CS as consultation_service
    D->>API: sections + password + ai_drafted_sections
    API->>API: require_hms_identity (username = hms_username claim) else 403
    API->>CS: record_note
    CS->>CS: COMPLETED? 409. Not NEEDS_REVIEW and not approved? 409
    CS->>ID: verify_clinician else 401
    alt case is NEEDS_REVIEW
        CS->>RS: record_decision(approve), status APPROVED
    end
    CS->>CS: new ConsultationNote version, audit consultation.recorded
```

### Tests

| File | What it proves |
|---|---|
| [test_api_gates.py](../../backend/tests/test_api_gates.py) | `/consultation-notes` and `/review` 409 before pre-screening; a rejected login is 401; a second review 409s. |
| [test_clinician_identity.py](../../backend/tests/test_clinician_identity.py) | Identity returned on success, 401 on rejection, async variant. |
| [test_report_pdf.py](../../backend/tests/test_report_pdf.py) | `test_sections_of_splits_the_signed_note_like_the_form`: the stored headings and `Follow-up:` line round-trip. |
| [test_e2e_live.py](../../backend/tests/test_e2e_live.py) | Real-model journey including drafting and signing. |

### Related

- [07 AI differential and doctor assistant](./07-ai-differential-and-doctor-assistant.md)
- [09 Visit release and report PDF](./09-visit-release-and-report-pdf.md)
- [02 Documents and AI file reads](./02-documents-and-ai-file-reads.md)
