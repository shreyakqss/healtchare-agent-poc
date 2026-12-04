# Registration and intake

> The patient registers once, then describes the problem in a chat that collects the clinic's required fields and a short focused history, so the doctor starts the visit with a structured record.

| | |
|---|---|
| **Used by** | Patient (intake), Doctor (reads the result) |
| **Where in the app** | Patient portal: **Book a visit** / **Intake form** tab, **Profile** tab. Doctor case view: **AI Diagnosis** tab ("How the history was taken") |
| **Status** | Implemented (POC) |

## Overview

Before a clinician sees a patient, the clinic needs to know who they are and why they are coming in. CareFlow splits that into two steps. The first is a one-time registration form that creates the patient's record in OpenEMR (the hospital system). The second is a chat with an intake assistant that asks the clinic's required questions one at a time, then a few focused history questions the way a clinician would.

The model only understands and phrases. Code decides which field to ask next, when a field is closed, when intake ends, and whether a message triggers an emergency stop. The patient's own words are stored unchanged; the model may only attach a clinic term (`normalized`) chosen from the clinic's own vocabulary.

Patients can also ask questions mid-intake ("what is metformin for?"). Those are answered from a narrowly scoped reference, checked by a second agent before delivery, and the chat then continues with the next open field.

## How it works

### Patient

1. **Start a visit.** On the **Book a visit** tab (labelled **Intake form** until a profile exists) the card **What is this visit about?** offers **New health concern** or **Follow-up visit** (enabled once the patient has a completed visit). The button reads **Start visit** or **Start follow-up**. Follow-ups are covered in [10-follow-up-visits.md](./10-follow-up-visits.md).
2. **Consent.** Starting the visit creates the session and records consent in the same click (`POST .../consent` with `granted: true`). A declined consent moves the case to `REJECTED`.
3. **Registration (first visit only).** A patient with no complete OpenEMR record sees **Your details**: **Full name**, **Date of birth**, **Gender**, **Contact preference**, **Phone** or **Email** (whichever the preference needs), **Address**, **Address line 2**, **City**, **State**, **Postal code**, **Country**, plus the consent checkbox ("I understand this is a demo and agree to the processing of the information I share..."). **Register & continue** creates the patient in OpenEMR and stores the MRN on the case.
4. **Returning patients skip the form.** A later visit reuses the MRN from the account (`hms_patient_id` claim) or from the account's most recent registered case. On consent, `identity_from_profile` reads that OpenEMR record and fills the identity step, so the chat opens directly. If OpenEMR is unreachable or the record lacks name, birth date or sex, the form is shown instead, prefilled from the record ("Filled in from your last visit...").
5. **The conversation.** The assistant greets the patient (or, on a follow-up, names the earlier visit). The patient types in the composer ("Describe what brings you in today..."); replies stream in token by token. The **Your intake** checklist on the right ticks off each required field and then shows **A few details for your doctor** while the focused history runs.
6. **Phase 1, required fields.** The clinic's `required_intake_fields` not covered by the form (in the demo clinic: reason for visit, symptom, duration, history, medication, allergy) are asked one at a time by `question_planner`.
7. **Phase 2, focused history.** Once every required field is closed, `clinical_interviewer` asks up to `INTAKE_MAX_FOCUSED_QUESTIONS` questions (site, onset, severity, associated symptoms, red flags, exposures). It ends early when it judges the doctor has enough.
8. **Stop questions (optional).** During the focused history, once `INTAKE_STOP_OFFER_AFTER` questions have been asked in total, a bar appears: "You can stop the questions here and go straight to booking..." with **Stop questions**. See [Stopping the questions early](#stopping-the-questions-early).
9. **Close.** The assistant sends a closing message and the composer disappears. If the clinic still needs required documents, an alert **One more step before the care team can start** lists them (see [02-documents-and-ai-file-reads.md](./02-documents-and-ai-file-reads.md)).
10. **Finding the right doctor.** While pre-screening runs, the panel **Finding the right doctor for you** says "Your answers are saved. We're matching you with a department and doctor...". The page polls the patient view every 2 seconds for up to 90 attempts (about 3 minutes) until the case leaves `ANALYZING`, then the doctor and time picker replaces it. **Check for updates** refetches manually.

### Patient profile

The **Profile** tab shows **No profile yet** until the first registration. After that it shows the same form as **Your profile** with **Save changes**, which writes to the patient's own OpenEMR record (`PUT /intake-sessions/profile`, looked up by the account's MRN, never by a search).

### Stopping the questions early

1. **Stop questions** calls `POST .../stop-questions` with `confirm: false`.
2. The server asks `clinical_interviewer.assess_sufficiency` whether the history is enough, inside `INTAKE_STOP_ASSESS_TIMEOUT_S`. The verdict is `enough`, `limited` or `insufficient`; a model failure or timeout gives `unavailable` (never a guess).
3. `enough`: intake closes at once with "Thank you, I have stopped the questions here...".
4. Otherwise the patient sees a warning, **Your doctor may need a little more information** (or **Stop the questions now?** when the check was unavailable), with up to 3 plain-language topics under "They would still like to know:". If warning signs were not screened, it adds "If your symptoms get severe before your visit, call {emergency number} straight away."
5. The patient chooses **Keep answering** or **Stop anyway and continue to booking** (**Stop and continue to booking** when unchecked). Confirming closes intake; the warning never blocks. Sending another answer discards the warning, and the next stop runs a fresh check. A repeat request at the same point reuses the stored check (`intake_stop_check`).

### Doctor

The **AI Diagnosis** tab shows the intake history card. For an ordinary close it is one line: "How the history was taken: {reason} ({n} questions asked, {f} of up to {max} follow-up)." For a patient stop it is a fuller card, **The patient stopped the intake questions early**, with the AI verdict badge, **What happened**, **AI reasoning**, a red-flag warning if applicable, **Not yet asked: cover at the consultation** (up to 6 clinical topics) and the exact topics the patient was shown. Pre-screening also adds "Patient stopped the intake questions after N (see the AI Diagnosis tab)" and each "Not asked at intake: ..." topic to the briefing's missing information.

## Who sees what

| Information | Patient | Doctor | Admin |
|---|---|---|---|
| Identity form values / profile | Own record (form, Profile tab) | Yes (case demographics) | Name and MRN only (Admin > Patients directory, no clinical fields) |
| Chat transcript | Own conversation | Yes | No |
| Captured fields checklist | Own, with sentinel labels ("No known allergies (NKA)", "Not asked") | Facts and entries with source | No |
| `normalized` clinic term on a fact | No | Stored on the fact | No |
| Stop check: verdict and up to 3 plain topics | Yes (warning only) | Yes | No |
| Stop check: up to 6 clinical topics, rationale, red-flag flag | No | Yes (AI Diagnosis tab) | No |
| `intake_completion` record (how intake ended) | No | Yes | No |
| Priority, rule codes, evidence | Never | Yes | No |

## Rules and safeguards

- Registration happens once. The identity form creates the OpenEMR record; later visits reuse the MRN and never search by name or date of birth. Patient self-service search or linking of existing records is disabled.
- The model chooses wording only. Which field is asked, when a field closes and when intake ends are code (`intake_service._process_turn`).
- A field closes only when the turn result says the patient `answered`, `denied` or `declined`. `not_answered` or a model failure leaves it open.
- The patient's words are kept verbatim in `PatientFact.value`. `normalized` survives only if it exactly matches a term from `hospital_config.clinic_vocabulary()` (rule and routing keywords); anything else is dropped.
- Denied symptoms are stored as `negative` facts (pertinent negatives). They are never matched by routing or triage.
- `PatientFact` rows are append-only. A later, different reason for visit is treated as a correction: both rows stay, the latest is shown.
- Sentinels are never shown raw: `intake_fields.display()` renders them. `NONE_REPORTED` is written only for a denial, never for any other answer.
- Patient questions are classified by scope. `out_of_scope`, `restricted_healthcare` (diagnose, prescribe, decide urgency, book, change the record) and `urgent_safety` get fixed, code-written replies. Only `personal_record`, `clinic` and `general_health` reach `patient_assistant`, each with its own reference (see [Technical reference](#endpoints)).
- External health search receives only a generic, identifier-free `health_topic`, and only for `general_health`.
- Every generated answer is checked by `answer_guard`; a `block` decision replaces it with "I could not provide a safe, reliable answer to that question...".
- The stop check and the `intake_completion` record are clinician decision support. They are never read by triage or routing and never appear on the patient projection; the patient sees only the plain-language topics in the warning.
- The red-flag check runs on every turn (see [03-triage-and-emergencies.md](./03-triage-and-emergencies.md)). An emergency ends intake on that turn with a code-written message.
- Patient-facing prose agents use markdown and no em dashes; the patient's own bubble is rendered as plain text.

## Limits and configuration

| Setting | Default | Effect |
|---|---|---|
| `required_intake_fields` (YAML) | Demo clinic: reason_for_visit, symptom, duration, name, age, gender, history, medication, allergy, contact_preference | Fields that must be closed. `name`, `age`, `gender`, `contact_preference` come from the form; the rest from the chat. Unknown fields are refused by `validate()`. |
| `INTAKE_MAX_FOCUSED_QUESTIONS` | 6 | Cap on focused-history questions. |
| `INTAKE_STOP_OFFER_AFTER` | 8 | Questions asked (both phases) before **Stop questions** is offered. Offered only during the focused history. |
| `INTAKE_STOP_ASSESS_TIMEOUT_S` | 25.0 | Time limit for the sufficiency check; past it the verdict is `unavailable`. |
| `LLM_INTERACTIVE_TIMEOUT_SECONDS` | 45.0 | Deadline for every live-chat agent call (extractor, planner, interviewer, assistant, guard, assessor). |
| `SESSION_TIMEOUT_MINUTES` | 30 | An unfinished session idle longer than this rejects further answers (409) and is no longer resumed. |
| `TAVILY_API_KEY` | unset | Enables external search for `general_health` questions. Unset: the assistant answers from general knowledge with an empty result list. |

Code constants (not configurable): `MAX_ASSISTANT_QUESTIONS = 18` (backstop on chat questions), `MAX_FAILED_TURNS = 3`, at most 3 patient topics and 6 doctor topics from the stop check, rate limits `intake.start` 10 per hour and `intake.message` 60 per minute per user.

## When something goes wrong

| Situation | What happens |
|---|---|
| Fact extractor down or slow | The message is stored but nothing is extracted or closed; the patient sees "I could not process that message because the healthcare assistant is unavailable right now. Please try again." After `MAX_FAILED_TURNS` (3) such turns in a row, intake closes with "Sorry, the assistant is having trouble right now..." (`ended_by = assistant_down`). |
| Question planner down | The code-written fallback question is used ("Could you tell me {field prompt}?"). The checklist shows "The AI assistant is running in fallback mode..." when no model key is configured. |
| Clinical interviewer down | Intake closes with the standard closing message (`ended_by = assistant_down`). |
| Patient assistant or guard down | Fixed reply "I cannot answer that reliably because the healthcare assistant is unavailable right now..." plus the next question. |
| Reference unavailable | "I cannot answer that reliably because the supporting report or clinic information is not available right now." |
| Sufficiency check down or over 25 s | Verdict `unavailable`; the patient is asked to confirm the stop; the doctor's card says the AI could not check. |
| Intake ends with fields open (question cap, model down) | Each open field is closed with `NOT_ASKED` so the case can reach pre-screening, which lists them as "Required intake field not collected: ...". |
| OpenEMR down at registration | The form submit fails and the error is shown under **Could not save your details**. |
| OpenEMR down at a returning visit | `identity_from_profile` falls back to the form. |
| Streaming failure | The SSE stream ends with an `error` frame; the patient's message is kept and **Try again** resends it. A 401 sends the patient to sign in again. |
| Stop requested when no longer allowed | 409 "The questions cannot be stopped right now."; the bar is hidden. |

### How intake ends (`ended_by`)

| Value | Label stored for the doctor |
|---|---|
| `interviewer_done` | The AI interviewer judged the history enough for the doctor |
| `question_cap` | The question limit was reached |
| `patient_stopped` | The patient stopped the questions |
| `assistant_down` | The assistant was unavailable, so intake closed with what it had |
| `emergency` | A red-flag rule matched and intake stopped with emergency advice |
| `fields_complete` | The clinic's required questions were answered |

---

## Technical reference

### Components

| Layer | File | Responsibility |
|---|---|---|
| API | [intake.py](../../backend/app/api/v1/intake.py) | Session, consent, identity, profile, turns (JSON and SSE), stop-questions. Fires pre-screening on close. |
| Service | [intake_service.py](../../backend/app/services/intake_service.py) | Session lifecycle, `identity_from_profile`, `submit_identity_form`, the turn loop, `stop_questions`, red-flag check. |
| Service | [intake_completion.py](../../backend/app/services/intake_completion.py) | `ended_by` labels, `stop_available`, `record`, `context_text` for clinician agents. |
| Service | [assistant_tools.py](../../backend/app/services/assistant_tools.py) | Scope-selected reference for patient questions. |
| Service | [case_repo.py](../../backend/app/services/case_repo.py) | Missing identity/clinical fields, `captured_for_display`, completeness gate `ready_for_prescreen`. |
| Service | [prescreen_trigger.py](../../backend/app/services/prescreen_trigger.py) | Claims the case (`ANALYZING`) and enqueues pre-screening when the gate holds. |
| Domain | [intake_fields.py](../../backend/app/domain/intake_fields.py) | Sentinels, `display()`, `missing_fields`, `FIELD_PROMPTS`, `FOCUSED_FIELD = "clinical_detail"`. |
| Agent | [fact_extractor.py](../../backend/app/agents/fact_extractor.py) | Facts, allergy/medication entries, `normalized`, field response, patient question and scope. |
| Agent | [question_planner.py](../../backend/app/agents/question_planner.py) | Streams the wording of the next required-field question; `fallback_question`. |
| Agent | [clinical_interviewer.py](../../backend/app/agents/clinical_interviewer.py) | `next_question` (focused history) and `assess_sufficiency` (stop check). |
| Agent | [patient_assistant.py](../../backend/app/agents/patient_assistant.py) | Answers a patient question from the scoped reference. |
| Agent | [answer_guard.py](../../backend/app/agents/answer_guard.py) | Allows or blocks the answer before delivery. |
| Frontend | [patient-portal.tsx](../../frontend/src/features/intake/patient-portal.tsx) | Tabs, chat layout, stop bar, results panel. |
| Frontend | [use-intake-session.ts](../../frontend/src/features/intake/use-intake-session.ts) | Start, consent, identity, streaming, stop, polling (`followCase`). |
| Frontend | [visit-start.tsx](../../frontend/src/features/intake/visit-start.tsx), [intake-form.tsx](../../frontend/src/features/intake/intake-form.tsx), [profile-panel.tsx](../../frontend/src/features/intake/profile-panel.tsx), [stop-questions.tsx](../../frontend/src/features/intake/stop-questions.tsx), [intake-progress.tsx](../../frontend/src/features/intake/intake-progress.tsx), [message-list.tsx](../../frontend/src/features/intake/message-list.tsx) | Screens described above. |
| Frontend | [intake-history-card.tsx](../../frontend/src/features/case/intake-history-card.tsx) | Doctor's "How the history was taken" card. |

### Scope-selected references for patient questions

| `question_scope` | Reference given to `patient_assistant` |
|---|---|
| `personal_record` | Up to 4 most recent documents (this and past visits, text cut to 3000 chars), clinical facts (no sentinels), allergies and medicines. Never external search. |
| `clinic` | Clinic name, department names, appointment type labels. |
| `general_health` | Tavily search on the identifier-free `health_topic` when `TAVILY_API_KEY` is set; otherwise the topic with no results. |
| `restricted_healthcare`, `urgent_safety`, `out_of_scope` | No model call: fixed reply plus the next question. |

### Endpoints

All paths are under the API prefix `/api/v1/healthcare`. Full list: [API.md](../API.md).

| Method | Path | Caller | Purpose |
|---|---|---|---|
| POST | `/api/v1/healthcare/intake-sessions` | Patient | Start (or resume) a session; body `visit_type`, `follow_up_of`. |
| GET | `/api/v1/healthcare/intake-sessions/active` | Patient | Resume an unfinished session (204 when none). |
| GET | `/api/v1/healthcare/intake-sessions/greeting` | Patient | The clinic greeting. |
| GET | `/api/v1/healthcare/intake-sessions/linked-record` | Patient | Own OpenEMR record by MRN, for prefill and Profile. |
| PUT | `/api/v1/healthcare/intake-sessions/profile` | Patient | Edit own OpenEMR record (409 before first registration). |
| GET | `/api/v1/healthcare/intake-sessions/follow-up-options` | Patient | Own completed visits. |
| GET | `/api/v1/healthcare/intake-sessions/past-attachments` | Patient | Documents from own past visits. |
| GET | `/api/v1/healthcare/intake-sessions/{session_id}` | Patient | Session state. |
| POST | `/api/v1/healthcare/intake-sessions/{session_id}/consent` | Patient | Record consent (409 if already recorded). |
| POST | `/api/v1/healthcare/intake-sessions/{session_id}/identity` | Patient | Registration form; creates the OpenEMR patient. 422 if a required identity field is missing. |
| POST | `/api/v1/healthcare/intake-sessions/{session_id}/messages/stream` | Patient | One turn as SSE: `token` frames, then `done` (the stored turn) or `error`. |
| POST | `/api/v1/healthcare/intake-sessions/{session_id}/messages` | Patient | Same turn, non-streamed. |
| POST | `/api/v1/healthcare/intake-sessions/{session_id}/stop-questions` | Patient | Stop the focused history; body `confirm`. Returns `outcome` `stopped` or `warning`. |
| GET | `/api/v1/healthcare/hospital/intake-config` | Patient | Required fields and kinds, `llm_configured`. |
| GET | `/api/v1/healthcare/cases/{case_id}/patient-view` | Patient | Patient-safe case projection polled after close. |

### Data

| Item | Notes |
|---|---|
| `IntakeSession` | `status` (`CREATED`, `INGESTING`, then `ANALYZING` via `prescreen_trigger`), `consent_status` (`PENDING`, `GRANTED`, `DECLINED`). |
| `IntakeMessage` | Transcript rows; assistant rows carry `asks_field` (a required field or `clinical_detail`). |
| `PatientFact` | `kind`, `value` (patient's words, max 220 chars), `normalized`, `confidence`, `source` (`patient` / `hms`), `source_turn`. Kinds include `negative`. |
| `AllergyMedication` | `allergy` / `medication` entries with `reaction_or_dose`. |
| `PatientCase` | `hms_patient_id` (MRN), `visit_type`, `follow_up_of`, `emergency_flagged_at`. |
| `ClinicalSummary(kind="intake_completion")` | `ended_by`, `label`, counts, caps, `assessment`, `warned`, `bypassed`; `missing_information` = doctor topics. |
| `ClinicalSummary(kind="intake_stop_check")` | The latest stop check with its `turn_index`, reused for a confirm at the same point. |

Sentinels (`intake_fields.py`):

| Constant | Stored value | `display()` |
|---|---|---|
| `NONE_REPORTED` | None reported by patient | "No known allergies (NKA)", "No current medicines", otherwise "None reported" |
| `DECLINED` | Declined to answer | "Declined to answer" |
| `NOT_CAPTURED` | Answered - see the intake transcript | "Answered, see the intake conversation" |
| `NOT_ASKED` | Not asked - intake ended first | "Not asked" |

Audit actions: `intake.session_started`, `consent.recorded`, `status.changed`, `intake.identity_submitted` (payload `from_profile: true` when filled from the record), `patient.created_or_updated`, `intake.turn_processed` (extraction mode, scope, planner mode, `asks_field`, `closed_unasked`), `intake.emergency_flagged`, `intake.stop_assessed`, `intake.stopped_early`, `session.expired`.

### Flow

```mermaid
flowchart TD
    A[Patient message] --> B[fact_extractor]
    B -- unavailable --> F{3 failures in a row?}
    F -- no --> F1[Try again reply, field stays open]
    F -- yes --> Z[Close: assistant_down]
    B --> C[Store facts and entries, settle last field]
    C --> R{Red-flag rule matches?}
    R -- yes --> E[Code-written ambulance message, close: emergency]
    R -- no --> Q{Patient asked a question?}
    Q -- yes --> P[Scope reference, patient_assistant, answer_guard, then next field]
    Q -- no --> O{Required fields open?}
    O -- yes --> PL[question_planner asks next field]
    O -- no --> I{Focused cap reached?}
    I -- no --> CI[clinical_interviewer asks or says done]
    I -- yes --> Z2[Close: question_cap]
    CI -- done --> Z3[Close: interviewer_done]
    Z & E & Z2 & Z3 --> G[intake_completion record, fire_if_ready]
```

### Tests

| File | Proves |
|---|---|
| [test_intake_identity.py](../../backend/tests/test_intake_identity.py) | Registration happy path, 422 on a missing field, consent required, future birth date refused, no double submit, chat requires identity. |
| [test_follow_up_visits.py](../../backend/tests/test_follow_up_visits.py) | A registered patient skips the form on the next visit; the profile edit writes the patient's own record. |
| [test_intake_chat.py](../../backend/tests/test_intake_chat.py) | One field at a time, the 18-question backstop, `NOT_ASKED` closing, model-down close after repeated failures, out-of-scope refusal, mixed answer plus question, guard blocking, extractor outage stores nothing, only configured clinic terms survive as `normalized`, focused history then close, interviewer outage closes intake. |
| [test_intake_fields.py](../../backend/tests/test_intake_fields.py) | Entry fields, `condition` satisfies `history`, each response settles differently, sentinel display labels. |
| [test_intake_stop.py](../../backend/tests/test_intake_stop.py) | Stop offered only after the configured count, enough closes without warning, insufficient warns then confirm, answering means a fresh check, model down never guesses, every close records `ended_by`. |
| [test_intake_completion.py](../../backend/tests/test_intake_completion.py) | Topic trimming and caps, patient response carries only plain topics, doctor context text. |
| [test_intake_resume.py](../../backend/tests/test_intake_resume.py) | Concurrent starts return one active intake. |
| [test_assistant_tools.py](../../backend/tests/test_assistant_tools.py) | External search gets only the generalized topic; personal-record questions never search. |

### Related

- [02-documents-and-ai-file-reads.md](./02-documents-and-ai-file-reads.md): uploads during intake and the prescription medicine question.
- [03-triage-and-emergencies.md](./03-triage-and-emergencies.md): the red-flag check that can end intake.
- [04-department-routing.md](./04-department-routing.md) and [05-appointments-and-booking.md](./05-appointments-and-booking.md): what happens after "Finding the right doctor".
- [10-follow-up-visits.md](./10-follow-up-visits.md): follow-up visit start and context.
- [ARCHITECTURE.md](../ARCHITECTURE.md)
