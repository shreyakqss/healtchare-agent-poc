# Department routing

> Decides which department sees a visit and which of its doctors are offered, using the clinic's own keyword rules with an AI router whose answer code must accept.

| | |
|---|---|
| **Used by** | Patient (sees the department and doctors), Doctor (sees the rationale), Admin (configures departments and doctors) |
| **Where in the app** | Patient: "Choose your appointment" panel after intake. Doctor: case page, **Overview** tab, "Proposed routing" card. Admin: Admin > Doctors, clinic YAML |
| **Status** | Implemented (POC) |

## Overview

Once intake closes, pre-screening has to answer two administrative questions: which outpatient department
should see this patient first, and which doctors in that department can take the visit. Getting the department
wrong costs the patient a wasted appointment, so CareFlow combines two methods. The clinic's keyword table
(`specialty_map`) is auditable and always available. An AI router reads the whole presentation the way a
triage nurse would, so "chest tightness with fever and stomach upset" is not sent to Cardiology on one word.

The key principle: **the AI only proposes a department; code decides whether to use it.** The AI router's
answer must name a configured department, cite facts the case really has, and must not take a heart case out
of a protected department (Cardiology) unless an infection sign is present. Anything else, including a slow or
unavailable model, leaves the keyword rules in charge. Urgency, emergencies and follow-ups never go to the
model, and the AI never chooses the doctor or the time.

Doctors come from OpenEMR. Each practitioner's NUCC specialty code maps them to a CareFlow department, and
the live roster replaces the YAML `doctors` list wherever OpenEMR has someone for that department.

## How it works

### Pre-screening (system)

Routing is the `navigate_care` step of the pre-screening workflow (see
[Pre-screening and clinician briefing](./06-prescreening-and-clinician-briefing.md)). It runs after the
priority is set by `triage_engine`.

1. **Load the roster.** `effective_doctors_config()` overlays live OpenEMR practitioners on the YAML
   `doctors` list, per department.
2. **Decide whether to ask the AI.** The AI router is asked only when `ai_routing.enabled` is true, no triage
   rule fired with a `specialty_hint`, and the visit is not a follow-up.
3. **Keyword routing** (`domain/routing.route`), always computed:
   - A triage rule's `specialty_hint`, when it names a configured department, decides outright (`basis = "rule_hint"`).
   - Otherwise each department in `specialty_map` is scored on the **current complaint only**: facts of kind
     `symptom` and `reason_for_visit` (their wording plus any `normalized` clinic term). History and denied
     symptoms (`negative`) never route.
   - Keywords match **whole words** ("heart" does not match "heartburn"; a plural with `s`/`es` counts).
   - Score = keyword hits in the complaint, plus one more for each hit that is also in the stated reason for
     visit (so the reason counts double). Ties are broken by keyword hits in past history (`history`,
     `condition`), and a tie that history does not break keeps `specialty_map` order.
   - **Infection routing:** if the winning department is listed in `infection_routing.departments` and the
     complaint mentions an `infection_routing.signs` word (fever, chills), the case goes to the default
     department instead (`basis = "infection"`).
   - No keyword match: the default department (`default: true`, or the first listed).
4. **AI router** (`agents/department_router`, if asked). It receives the departments, the clinic's
   `ai_routing.policy` lines and the case's clinical facts only (kinds `reason_for_visit`, `symptom`,
   `negative`, `duration`, `history`, `condition`, `age`, `gender`; never name or contact). It returns a
   department id, a short clinical reason and the facts it relied on. It has 25 seconds.
5. **Accept or reject the AI pick** (`routing.accept_ai_pick`):
   - `invalid` if the department id is not configured, or none of the cited facts appears in the case's facts.
   - `protected` if the keyword rules chose a department listed in `ai_routing.protected` by keywords, the AI
     picked a different one, and no infection sign is in the complaint.
   - `used` otherwise: the case is routed to the AI's department (`basis = "ai"`).
6. **Unstaffed department.** If the chosen department has nobody rostered and the default department does,
   the default department sees the case, and the rationale says so.
7. **Assign a doctor.** Every rostered doctor in the department is a candidate. Their free times are
   collected, the earliest free time is held for the case, and its doctor is assigned (fewest open cases wins a
   tie at the same time). With no free time at all, the doctor with the fewest open cases is assigned. See
   [Appointments and booking](./05-appointments-and-booking.md).
8. **Record it.** A `RoutingRecommendation` row stores department, doctor, appointment type, rationale,
   matched keywords and the slot options; `routing.recommended` is audited.

The appointment type comes from `priority_appointment_map` (for example `high: urgent_slot`), falling back to
`routine_followup` when the priority is not mapped. It is a label on the routing; it does not change slot length.

### Follow-up visits

A follow-up passes its previous visit's department to `route()` as the hint, so it stays in that department
unless a triage rule names another. The AI router is not asked. The previous doctor's times are listed first
(`routing.doctor_first`) and that doctor is held by default; the patient may still pick any doctor in the
department. See [Follow-up visits](./10-follow-up-visits.md).

### Doctor

1. Open a case from the worklist; the **Overview** tab shows the **Proposed routing** card: Department,
   Appointment type, Doctor ("None rostered" when empty), Proposed slot, the rationale sentence and the matched
   keywords as badges.
2. The rationale names the reason. Examples of what code writes: "Routed to Pulmonology because the patient
   reported: wheezing." or, for an AI pick, "Routed to General Medicine by the AI router: fever with cough.
   Clinic keyword rules suggested Pulmonology." It ends with how the doctor was assigned, for example
   "(earliest free time among the department's 3 doctors)".

### Admin

Departments, `specialty_map`, `infection_routing`, `ai_routing` and each department's `specialty_codes` /
`specialty_names` live in the clinic YAML (`data/hospitals/*.yaml`). Doctors and their specialty code are
created in Admin > Doctors, which writes OpenEMR directly.

## Who sees what

| Information | Patient | Doctor | Admin |
|---|---|---|---|
| Department name | Yes | Yes | Yes (Admin > Patients directory) |
| Assigned doctor name | Yes | Yes | Yes (directory) |
| Other doctors in the department and their times | Yes, when doctor choice is allowed | No | No |
| Routing rationale, matched keywords | No | Yes | No |
| AI router reason, rules alternative | No | Yes (in the rationale) | No |
| Appointment type label | Yes | Yes | No |
| Priority that drove the appointment type | No | Yes | No |

The patient projection (`PatientRoutingResponse`) has no `rationale` or `matched_keywords` field.

## Rules and safeguards

- Only `triage_engine` sets a priority; routing reads it and never changes it.
- Only the current complaint routes. Past history can break a tie between departments the complaint already
  matched, never route on its own. Denied symptoms never match.
- Keyword matching is whole-word.
- A triage rule's `specialty_hint` overrides keywords and the AI.
- The AI router never sees urgency, emergencies, follow-ups or identifying details, and it never picks a doctor
  or a time.
- The AI's department is used only if it is configured and at least one cited fact is really on the case.
- A department in `ai_routing.protected` keeps a case its keywords sent there unless an infection sign is in
  the complaint.
- A model failure or a reply slower than 25 seconds leaves the keyword decision in place.
- The audit records both the AI's department and the keyword rules' department.
- A department with no doctor rostered hands the case to the default department, when that department has one.
- A deactivated practitioner (`active: false` in FHIR) is never routed to.
- `hospital_config.validate()` refuses a YAML whose `specialty_map`, `infection_routing` or `ai_routing`
  names an unknown department, or with more than one default department.

## Limits and configuration

| Setting | Default | Effect |
|---|---|---|
| `departments[].default` (YAML) | first department if none set | Fallback department for unmatched, infection and unstaffed cases. At most one. |
| `departments[].specialty_codes` (YAML) | none | NUCC taxonomy codes that place an OpenEMR practitioner in this department. |
| `departments[].specialty_names` (YAML) | none | Exact (case-insensitive) specialty names, used when no code matches. |
| `specialty_map` (YAML) | none | Department id to keyword list for keyword routing. |
| `infection_routing.signs` / `.departments` (YAML) | none | Signs (fever, chills) that send those departments' symptoms to the default department. |
| `ai_routing.enabled` (YAML) | off when absent | Turns the AI router on for new visits. |
| `ai_routing.protected` (YAML) | none | Departments whose keyword-routed cases the AI cannot take without an infection sign. |
| `ai_routing.policy` (YAML) | none | Plain-language routing policy lines given to the AI router. |
| `priority_appointment_map` (YAML) | `routine_followup` | Priority to appointment type id. |
| `doctors` (YAML) | `[]` | Fallback roster for departments with no live practitioner. |
| `LLM_PROVIDER`, `LLM_MODEL` (env) | `anthropic`, see `core/config.py` | Model used by the AI router. |

The 25 second AI router budget is a code constant (`AI_ROUTER_TIMEOUT_SECONDS` in `workflows/prescreen.py`).

## When something goes wrong

| Situation | What happens |
|---|---|
| Model down, or no answer within 25 s | Keyword rules decide; `ai_status = "unavailable"`; rationale adds "The AI router was unavailable, so the keyword rules decided." |
| AI names an unknown department or invents facts | Keyword rules decide; `ai_status = "invalid"`. |
| AI tries to move a protected case | Keyword rules decide; `ai_status = "protected"`. |
| OpenEMR unreachable when loading the roster | The YAML `doctors` list is used unchanged (the demo YAML has none, so "None rostered"). |
| Practitioner's specialty matches no department | That practitioner is left off the roster. |
| Department has no doctor rostered | Default department takes the case, if it has a doctor; otherwise the case has no doctor. |
| No free time for any doctor | Doctor with the fewest open cases is assigned; nothing is held. |

---

## Technical reference

### Components

| Layer | File | Responsibility |
|---|---|---|
| Domain | [routing.py](../../backend/app/domain/routing.py) | `route()`, `accept_ai_pick()`, `doctor_first()`, `by_earliest()`, `least_loaded()`, `RoutingDecision.rationale` |
| Agent | [department_router.py](../../backend/app/agents/department_router.py) | AI department pick (`DepartmentPick`: `department_id`, `reason`, `facts_used`) |
| Workflow | [prescreen.py](../../backend/app/workflows/prescreen.py) | `navigate_care` step: ask AI, apply checks, assign doctor, hold slot, write `RoutingRecommendation` |
| Service | [roster.py](../../backend/app/services/hms/roster.py) | Live practitioners overlaid on YAML doctors; soft-fails to YAML |
| Service | [doctor_load.py](../../backend/app/services/doctor_load.py) | Open cases per doctor (tie-break; blocks removing a doctor in Admin > Doctors) |
| Service | [hospital_config.py](../../backend/app/services/hospital_config.py) | Loads and validates the clinic YAML |
| Integration | [fhir.py](../../backend/app/integrations/hms/openemr/fhir.py) | `match_department()`: NUCC code, then specialty name, then department name substring; a non-default match wins |
| Integration | [client.py](../../backend/app/integrations/hms/openemr/client.py) | `list_practitioners()`: FHIR Practitioner and PractitionerRole, skips inactive |
| Config | [qss-demo-clinic.yaml](../../backend/data/hospitals/qss-demo-clinic.yaml) | Departments, `specialty_map`, `infection_routing`, `ai_routing` |
| UI | [overview-tab.tsx](../../frontend/src/features/case/overview-tab.tsx) | "Proposed routing" card |

### Endpoints

All paths are under the API prefix `/api/v1/healthcare` (`API_PREFIX`). See [API reference](../API.md).

| Method | Path | Caller | Purpose |
|---|---|---|---|
| GET | `/api/v1/healthcare/hospital/roster` | Clinician | Effective roster (`source`: `hms` or `config`) |
| GET | `/api/v1/healthcare/hms/practitioners` | Clinician | Live practitioners from OpenEMR |
| GET | `/api/v1/healthcare/cases/{case_id}` | Clinician | Case detail including `routing` (with rationale) |
| GET | `/api/v1/healthcare/cases/{case_id}/patient-view` | Patient | Safe projection: department, doctor, times; no rationale |

Routing itself has no endpoint; it runs inside the pre-screening workflow (and inside a referral, which routes
to the department the referring doctor named).

### Data

- `RoutingRecommendation`: `department_id/name`, `doctor_id/name`, `appointment_type_id/label`, `rationale`,
  `matched_keywords`, `suggested_slot`, `slot_options`, `selected_slot_id`. The latest row is the case's routing.
- `PatientCase.specialty_hint` is set to the routed department id.
- `RoutingDecision.basis`: `follow_up`, `rule_hint`, `keywords`, `infection`, `default`, `ai`.
- `RoutingDecision.assigned_by`: `previous_doctor`, `earliest`, `fewest_open`, `first`.
- Audit `routing.recommended` (actor `system:care_navigator`): `department_id`, `doctor_id`,
  `appointment_type`, `basis`, `assigned_by`, `hms_slot`, `ai_status`, `ai_department_id`, `rules_department`.
- Audit `routing.doctor_changed` (actor `patient`) when the patient picks another doctor's time.

### Flow

```mermaid
flowchart TD
    A[Priority from triage_engine] --> B{Rule specialty_hint<br/>or follow-up?}
    B -- yes --> H[Hinted / previous department]
    B -- no --> K[Keyword routing on current complaint]
    K --> E{ai_routing.enabled?}
    E -- no --> S
    E -- yes --> R[AI router, 25 s]
    R -- down / timeout --> S[Keyword decision stands]
    R -- pick --> C{accept_ai_pick}
    C -- invalid / protected --> S
    C -- used --> AI[AI department]
    H --> U{Department staffed?}
    S --> U
    AI --> U
    U -- no --> D[Default department]
    U -- yes --> P[Earliest free doctor held]
    D --> P
    P --> W[RoutingRecommendation + routing.recommended]
```

### Tests

| File | Proves |
|---|---|
| [test_routing.py](../../backend/tests/test_routing.py) | Rule hint beats keywords; whole words only; history only breaks ties; negatives never route; infection routing (fever with cough to General Medicine, fever with sore throat stays ENT); AI pick used when grounded, rejected for unknown department or invented facts; heart symptoms without fever stay in Cardiology; rationale shows AI reason and rules alternative; unstaffed department falls back to default; earliest time and fewest open cases assign the doctor |
| [test_hms_roster.py](../../backend/tests/test_hms_roster.py) | Live practitioners replace only their department's YAML doctors; unknown department never merges; lookup failure returns the YAML roster |
| [test_openemr_fhir.py](../../backend/tests/test_openemr_fhir.py) | Specialty read from `code` when `specialty` is null; match by taxonomy code, then name, then substring; specific specialty beats the generic default; unmatched is unknown |
| [test_follow_up_visits.py](../../backend/tests/test_follow_up_visits.py) | `doctor_first` puts the previous doctor on top and flags it |
| [test_slot_holds.py](../../backend/tests/test_slot_holds.py) | Open case counts only include unfinished cases routed to the doctor |

### Related

- [Appointments and booking](./05-appointments-and-booking.md)
- [Pre-screening and clinician briefing](./06-prescreening-and-clinician-briefing.md)
- [Follow-up visits](./10-follow-up-visits.md)
- [Architecture](../ARCHITECTURE.md)
