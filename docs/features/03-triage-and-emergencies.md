# Triage and emergencies

> A deterministic rule engine, written by the clinic in YAML, sets every case's administrative priority with traceable evidence, and red-flag rules stop intake at once and tell the patient to call an ambulance.

| | |
|---|---|
| **Used by** | Patient (emergency advice), Doctor (priority and evidence), Admin (edits the rules) |
| **Where in the app** | Patient portal: emergency notice in the chat and results panel. Doctor: worklist **Emergency** section, case header badge, **Overview** tab **Administrative priority** card. Admin: hospital configuration editor |
| **Status** | Implemented (POC) |

## Overview

A clinic needs to know which patients to see first, and it needs to be able to explain why. In CareFlow, priority (`high`, `medium`, `low`) is decided only by `domain/triage_engine.py`: a pure function with no model, no database and no I/O. It reads the patient's recorded statements and the clinic's rules and returns the priority, the rule that fired and the exact words that matched.

The rules are clinic policy, kept in `backend/data/hospitals/<clinic>.yaml` and synced into the `triage_rules` table. The AI never sets or adjusts a priority. Its only influence is indirect and bounded: the fact extractor may label a patient's paraphrase with a term the clinic already uses (`normalized`), which lets a rule written for "shortness of breath" see "I can't catch my breath".

Some rules are red flags (`emergency: true`). They are checked on every intake turn. When one matches, intake stops on that turn with a code-written message telling the patient to call an ambulance, and the case is never offered a booking. CareFlow has no emergency department; the advice is to call the ambulance or emergency number configured for the clinic.

## How it works

### Patient

1. During intake, after each message is understood and stored, the clinic's rules are run over everything said so far.
2. If a red-flag rule matches, the assistant replies at once (written by code, not a model): "**This may be a medical emergency. Call an ambulance now on {ambulance number}** (or {emergency number})", followed by "Do not wait for an appointment and do not drive yourself", "If you can, have someone stay with you until help arrives" and "I have stopped the questions and passed everything you told me to the care team."
3. The chat closes. In place of the doctor and time picker, the patient sees a red **Emergency** notice: **Call an ambulance now**, a large **Call ambulance {number}** button (a `tel:` link), "Can't get through? Call {emergency number}." and short guidance. No appointment is offered.
4. For every other case the patient never sees a priority, a rule or evidence.

### Doctor

1. **Worklist.** Emergency cases appear in their own section, **Emergency: patient told to call an ambulance (N)**, with a banner at the top. They are excluded from the "to review" and "unscheduled" lists.
2. **Case header.** A danger badge **Emergency advice given**.
3. **Overview > Administrative priority.** The priority badge, any **Needs clinician attention** warnings (allergy and medication name overlaps), the rule code with its version, explanation and action, and an **Evidence** table (**Matched on**, **Detail**). The card ends: "Set by the clinic's approved rules. No AI model decides a priority."

### Admin

Rules are edited in the hospital configuration (YAML or JSON). Every save, create or activation is validated, the rules are re-synced into the database, and a clinic audit row (`hospital_config.saved`, `hospital_config.created`, `hospital_config.activated`) is written. `python scripts/seed.py --reset` also syncs the rules.

## Who sees what

| Information | Patient | Doctor | Admin |
|---|---|---|---|
| Priority, rule codes, evidence, warnings | Never | Yes (Overview) | Rules only (config editor), not case results |
| Emergency flag | Only the advice: ambulance number, emergency number, time flagged (`EmergencyAdviceResponse`) | Yes (worklist, header badge) | No |
| Which rule caused the emergency | Never | Yes (rule code and evidence) | No |
| Emergency chart note in OpenEMR | No | Via OpenEMR | No |

## Rules and safeguards

- `triage_engine.evaluate()` is the only code that produces a priority. It is used at three points: each intake turn (only the emergency flag is used there), the pre-screening `evaluate_urgency` step (stores a `TriageResult`), and a new referral visit (re-run on the copied statements; the referring doctor's "how soon" is never a priority).
- Rules are tried high, then medium, then low; within a priority, emergency rules first, then by code. The first match wins.
- Every result carries the rule id, rule code and evidence. A fallback with no evidence still records `matched_on: default` with the rule's explanation.
- A config must contain a fallback rule (empty `condition`). `hospital_config.validate()` refuses to write or activate one without it, and the engine raises if no rule matches.
- Conditions inside one rule are combined with AND. Symptom and history keywords match as case-insensitive substrings of the patient's words plus the `normalized` term. Severity words match as whole words only, so "sever" never matches "several".
- Only `symptom` and `reason_for_visit` facts are searched for symptoms, `history` and `condition` for history, `duration` for duration; severity words are searched in symptom, reason and duration facts. Pertinent negatives (`negative` facts) are never matched.
- `normalized` only widens matching. It survives only when it is a term from `clinic_vocabulary()` (the rules' `any_symptom`, `all_symptoms`, `any_history` terms plus routing keywords), and `PatientFact.value` keeps the patient's words, which are what the evidence shows.
- Allergy conflicts are name overlaps between reported allergies and medicines. They are a flag for a human, not a pharmacological check, and they are always returned as warnings whichever rule wins.
- Uploaded documents, AI file reads, the AI differential, discrepancy flags and the intake stop check never reach the engine.
- An emergency rule must be `priority: high`; `validate()` refuses anything else.
- An emergency stops intake on the turn it matches. The message is written by code and names no priority, rule or diagnosis.
- An emergency case is never offered a time: `appointment_service` shows no slots and `select_slot` returns 409. Pre-screening still routes it to a department and assigns the least loaded doctor, but offers and holds no slot.
- An emergency case skips the completeness gate (`ready_for_prescreen`) so staff see it at once, gaps and all. The stop-questions option is never offered after a flag.
- `emergency_service.record_in_hms` writes a chart note to OpenEMR titled "CareFlow EMERGENCY - patient advised to call an ambulance" containing the patient's own statements and the chat, labelled "NOT reviewed by a clinician". It is written after the patient has the advice on screen, once (idempotent), and retried at pre-screening if it failed.

## Limits and configuration

| Setting | Default | Effect |
|---|---|---|
| `triage_rules.version` (YAML) | Demo clinic: `2026.08.1` | Required non-empty string; stored on each rule row and shown next to the rule code. |
| `triage_rules.rules[]` (YAML) | Demo clinic: 7 rules | `code` (unique), `priority`, optional `emergency`, `condition`, `action`, `explanation`, optional `specialty_hint`. |
| `hospital.ambulance_number` (YAML) | `108` when unset | Number in the emergency message and the **Call ambulance** button. |
| `hospital.emergency_number` (YAML) | `112` when unset | Secondary number; also used in the stop-questions red-flag warning. |
| `priority_appointment_map` (YAML) | Demo: high `urgent_slot`, medium `in_person_consult`, low `routine_followup` | Appointment type per priority; must map all three priorities to known types. |

Condition keys (anything else is refused by `validate()`):

| Key | Type | Matches when |
|---|---|---|
| `any_symptom` | list of strings | Any keyword appears in a symptom or reason-for-visit fact. |
| `all_symptoms` | list of strings | Every keyword appears. |
| `any_severity` | list of strings | Any word appears as a whole word in a symptom, reason or duration fact. |
| `any_history` | list of strings | Any keyword appears in a history or condition fact. |
| `min_duration_days` | integer, 0 or more | A parsed duration ("3 weeks", "a couple of days") is at least this many days. Unparseable text never fires. |
| `allergy_conflict` | boolean | A reported allergy name overlaps a reported medicine name. |
| (empty) | `{}` | Always matches: the fallback. |

A real red-flag rule and the fallback from [qss-demo-clinic.yaml](../../backend/data/hospitals/qss-demo-clinic.yaml):

```yaml
triage_rules:
  version: 2026.08.1
  rules:
  - code: TR-EMERG-001
    priority: high
    emergency: true
    condition:
      any_symptom:
      - chest pain
      - chest tightness
      - shortness of breath
      - breathlessness
      any_severity:
      - severe
      - sever
      - immense
      - intense
      - extreme
      - crushing
      - unbearable
      - excruciating
      - worst
      - radiating
      - sweating
    action: Tell the patient to call an ambulance now; no appointment is offered.
    explanation: The patient reported chest or breathing symptoms described as severe,
      which the clinic treats as a red flag for emergency care.
  # ...
  - code: TR-LOW-000
    priority: low
    condition: {}
    action: Offer a routine consultation at the next available slot.
    explanation: No rule for elevated administrative urgency matched, so the case
      follows the standard routine pathway.
```

With these rules, "severe chest pain since morning" matches `TR-EMERG-001`, while "chest pain" alone matches `TR-HIGH-001` (high priority, not an emergency).

A `specialty_hint` on a rule overrides department routing, so give one only to a rule whose symptoms belong to a single specialty.

## When something goes wrong

| Situation | What happens |
|---|---|
| Model down during intake | The red-flag check is pure code and still runs on whatever facts were stored. If the extractor failed on a turn, nothing new was stored, so that turn cannot trigger a flag. |
| A rule matches only at pre-screening (for example after a rule change) | `evaluate_urgency` flags the case and writes the chart note then. |
| OpenEMR down when the emergency note is written | `emergency.hms_record_failed` is audited; the patient's advice is not affected; pre-screening retries. |
| Case has no MRN | No chart note is written. |
| Config without a fallback, bad priority, unknown condition key, non-high emergency rule | `validate()` raises `InvalidConfig` and nothing is written or activated. |
| Patient tries to book an emergency case | 409 "This visit needs emergency care, so no appointment time is booked..." |

---

## Technical reference

### Components

| Layer | File | Responsibility |
|---|---|---|
| Domain | [triage_engine.py](../../backend/app/domain/triage_engine.py) | `evaluate`, `parse_duration_days`, `find_allergy_conflicts`. Pure. |
| Service | [triage_rules.py](../../backend/app/services/triage_rules.py) | `sync` YAML rules into `triage_rules` (upsert by code, retire removed ones), `active_rules`. |
| Service | [hospital_config.py](../../backend/app/services/hospital_config.py) | `validate`, `clinic_vocabulary`, `ambulance_number`, `emergency_number`. |
| Service | [emergency_service.py](../../backend/app/services/emergency_service.py) | `flag` (stamps `emergency_flagged_at` once), `render_note`, `record_in_hms`. |
| Service | [intake_service.py](../../backend/app/services/intake_service.py) | `_red_flag` on every turn, `emergency_stop()` message. |
| Service | [referral_service.py](../../backend/app/services/referral_service.py) | `_triage` for a referred visit. |
| Service | [appointment_service.py](../../backend/app/services/appointment_service.py) | No slots and 409 for a flagged case. |
| Workflow | [prescreen.py](../../backend/app/workflows/prescreen.py) | `evaluate_urgency` (stores `TriageResult`), `navigate_care` (no slot for an emergency). |
| Config | [qss-demo-clinic.yaml](../../backend/data/hospitals/qss-demo-clinic.yaml) | The demo clinic's rules and numbers. |
| Frontend | [patient-results.tsx](../../frontend/src/features/intake/patient-results.tsx) | `EmergencyNotice`. |
| Frontend | [overview-tab.tsx](../../frontend/src/features/case/overview-tab.tsx), [case-header.tsx](../../frontend/src/features/case/case-header.tsx), [doctor-workspace.tsx](../../frontend/src/features/doctor/doctor-workspace.tsx) | Priority card, badge, worklist section. |

### Endpoints

All paths are under `/api/v1/healthcare`. Full list: [API.md](../API.md).

| Method | Path | Caller | Purpose |
|---|---|---|---|
| POST | `/api/v1/healthcare/intake-sessions/{session_id}/messages/stream` | Patient | Intake turn; may end with the emergency message. |
| GET | `/api/v1/healthcare/cases/{case_id}/patient-view` | Patient | Patient projection; `emergency` holds only the advice. |
| GET | `/api/v1/healthcare/cases/{case_id}` | Doctor | Case detail with `triage` and `emergency_flagged_at`. |
| GET / PUT | `/api/v1/healthcare/hospital/hospitals/{hospital_id}/yaml` | Admin | Read or save the clinic YAML (validated, rules re-synced). |
| GET / PUT | `/api/v1/healthcare/hospital/hospitals/{hospital_id}/json` | Admin | Same as JSON. |
| POST | `/api/v1/healthcare/hospital/hospitals` | Admin | Create a clinic config. |
| POST | `/api/v1/healthcare/hospital/hospitals/{hospital_id}/activate` | Admin | Activate a clinic (validated, rules re-synced). |

### Data

| Item | Notes |
|---|---|
| `TriageRule` | `hospital_id`, `code`, `version`, `priority`, `condition`, `action`, `explanation`, `specialty_hint`, `emergency`, `retired`. |
| `TriageResult` | `priority`, `rule_ids`, `rule_codes`, `warnings`, `evidence`, `emergency`. |
| Evidence item | `rule_code`, `matched_on` (`symptom`, `severity`, `history`, `duration`, `allergy_conflict`, `default`), `keyword`, `text`, `fact_kind`; duration items add `days` and `threshold_days`. |
| `PatientCase.emergency_flagged_at` | Set once by `emergency_service.flag`. |
| `ClinicalSummary(kind="intake_completion")` | `ended_by = "emergency"` when a red flag closed intake. |

Audit actions: `intake.emergency_flagged` (turn index, rule codes), `emergency.flagged`, `emergency.recorded_in_hms`, `emergency.hms_record_failed`, `triage.evaluated` (priority, rule codes, emergency; payload `basis: "referral"` for referrals), and clinic-level `hospital_config.saved` / `.created` / `.activated`.

### Flow

```mermaid
sequenceDiagram
    participant P as Patient
    participant I as intake_service
    participant T as triage_engine
    participant E as emergency_service
    participant H as OpenEMR
    P->>I: message
    I->>I: extract and store facts
    I->>T: evaluate(facts, entries, active rules)
    T-->>I: outcome (emergency = true, rule codes)
    I->>E: flag (emergency_flagged_at)
    I-->>P: code-written "Call an ambulance now on 108"
    I->>E: record_in_hms
    E->>H: EMERGENCY chart note (best effort)
    I->>I: intake_completion ended_by=emergency, fire_if_ready
    Note over I: Pre-screening re-evaluates, routes with no slot
```

### Tests

| File | Proves |
|---|---|
| [test_triage_engine.py](../../backend/tests/test_triage_engine.py) | High symptom wins and carries its hint, duration threshold, symptom plus history, allergy conflict escalates with a warning, fallback always has evidence, no fallback raises, duration parsing, paraphrase matches through the clinic term (and stays routine without one), severe chest pain is a red flag, chest pain alone is urgent but not an emergency. |
| [test_emergency.py](../../backend/tests/test_emergency.py) | Severe chest pain stops intake with the ambulance message, flags the case, writes the OpenEMR note and offers no booking. |
| [test_hospital_config.py](../../backend/tests/test_hospital_config.py) | The active config validates, vocabulary covers rule and routing terms, duplicate codes and bad references are refused. |
| [test_routing.py](../../backend/tests/test_routing.py) | A rule hint beats keywords; a red-flag case gets no doctor choice; denied symptoms never route. |
| [test_prescreen_discrepancies.py](../../backend/tests/test_prescreen_discrepancies.py) | The triage outcome is identical whether or not discrepancies exist. |
| [test_intake_chat.py](../../backend/tests/test_intake_chat.py) | Only a configured clinic term is stored as `normalized`. |

### Related

- [01-registration-and-intake.md](./01-registration-and-intake.md): the turn loop that runs the red-flag check.
- [02-documents-and-ai-file-reads.md](./02-documents-and-ai-file-reads.md): why uploads cannot change a priority.
- [04-department-routing.md](./04-department-routing.md): how `specialty_hint` and keywords pick the department.
- [05-appointments-and-booking.md](./05-appointments-and-booking.md): booking, which an emergency case never reaches.
- [ARCHITECTURE.md](../ARCHITECTURE.md)
