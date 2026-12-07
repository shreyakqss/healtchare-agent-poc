# Administration

> The admin-only area where a clinic is set up: its policy file (departments, routing keywords, appointment types, triage rules, intake checklist, letterhead), its doctors in OpenEMR and Keycloak, and a non-clinical directory of its patients.

| | |
|---|---|
| **Used by** | Admin |
| **Where in the app** | Sidebar **Configuration** (`/admin`), **Doctors** (`/admin/doctors`), **Patients** (`/admin/patients`) |
| **Status** | Implemented (POC) |

## Overview

A clinic has two kinds of setup. Clinic policy (which departments exist, which words route a complaint where, which rules set urgency, what intake must collect) is CareFlow's own and lives in one YAML file per clinic. People and records (doctors, their consulting hours, patients) live in OpenEMR, the hospital system, with logins in Keycloak.

The admin area covers both. **Configuration** edits the clinic's YAML through a form-based editor or as raw YAML, and every save is validated so that every case can still get a priority and a department. **Doctors** onboards a doctor in one step: an OpenEMR practitioner with login, role and "In Office" hours, plus a CareFlow (Keycloak) login, all or nothing. **Patients** is an administrative directory of who is registered at the clinic.

The key principle: administration is not clinical access. The admin role opens none of a patient's case, and the patient directory deliberately carries no clinical field.

## How it works

### Configuration (`/admin`)

1. The **Clinics** rail ("One configuration file per clinic. Exactly one is active.") lists every clinic file with **Active**, **Activate** and **Delete** (the active clinic cannot be deleted). It also shows the **Hospital management system** connection (**Connected** or **Offline**).
2. **New** opens **New clinic**: a **Clinic id** (lowercase letters, digits, hyphens; it becomes the file name and cannot be changed). The new file "Starts as a copy of the active clinic, so it is valid on arrival."
3. Selecting a clinic opens the editor ("Departments, doctors, routing keywords, triage rules and the intake checklist. Changes apply to new cases only.") with these tabs:

   | Tab | What it edits |
   |---|---|
   | **General** | **Clinic details** (**Display name**, **Timezone**, read-only **Identifier**), **At a glance**, **Letterhead** upload |
   | **Departments & doctors** | **Departments** (id, name, **Default**); **Doctors (static overrides)** for departments OpenEMR has no live practitioner for |
   | **Appointments** | **Appointment types** (id, label, minutes); **Priority to appointment** (one type per priority) |
   | **Routing** | **Specialty keywords** per department (`specialty_map`) |
   | **Triage rules** | **Rule set version**; per rule **Code**, **Priority**, **Explanation**, **Action**, **Specialty hint**, **Any of these symptoms**, **All of these symptoms**, **Any of these history items**, **Minimum duration (days)** |
   | **Intake fields** | **Required intake fields**, in asking order |
   | **Advanced** | **Raw configuration**: the YAML file as on disk |

4. Changes are held locally with an **Unsaved changes** bar (**Discard**, **Save configuration**). The browser checks the form first ("Fix these before saving"); the server then validates and either saves ("Configuration saved. Triage rules re-synced.") or shows "The server rejected the configuration" with the reason.
5. Keys the visual tabs do not edit (for example `specialty_codes`, `specialty_names`, `required_attachment_kinds`, `infection_routing`, `ai_routing`, a rule's `emergency` flag, `hospital.hms_facility_id`) are edited on **Advanced**. Saving from the visual editor round-trips through a parser and drops YAML comments; **Advanced** keeps them.

### Doctors (`/admin/doctors`)

1. The page lists the admin's own clinic's doctors from OpenEMR: name, department, **Consulting hours**, **Login** (**Active**, **No CareFlow login**, **Unknown** when Keycloak cannot be asked, **Deactivated**) and actions. **Filter by department** narrows it; **Refresh** reloads.
2. **Add doctor** collects **Personal** (title, names, email, phone), **Login** (**Username**, **Password**, **Confirm password**), **Professional** (**Department**, **Specialty** from that department's codes that OpenEMR knows, **Licence number**) and **Consulting hours** (**Working days**, up to three **Time ranges** per day, start date, **Publish for** a number of weeks).
3. **Review** runs a dry check against both systems and shows **What patients will see** for the first two weeks, with the NPI "Generated when the doctor is created". **Create doctor** writes everything; "If any step fails, nothing is kept."
4. Row actions: **Edit** (contact, specialty within the same department, licence; name, NPI, username and department are "Fixed at onboarding"), hours panel (**Extend hours** repeats the last published week for **Extend by** weeks; **Change hours** replaces hours from a date), **Remove**, and **Reactivate** for a deactivated doctor.
5. **Remove** first checks what it would do: a doctor never used anywhere is **Delete doctor** (erased from OpenEMR and Keycloak); one with history is **Deactivate doctor** (OpenEMR inactive, Keycloak login disabled, hours kept). Open cases block both ("Can't remove yet"), and the dialog warns when it is the **Last doctor in this department**.

### Patients (`/admin/patients`)

1. **Patients**: "Everyone registered at your clinic, with their department, doctor and appointments. Clinical details stay with the treating doctor."
2. One row per hospital record (MRN): name, age, sex, visit count, and per visit the status, department, doctor, appointment time and whether it is booked. **Search patients** and a **Department** filter (**All departments**) narrow the list.
3. No row opens a case.

## Who sees what

| Information | Patient | Doctor | Admin |
|---|---|---|---|
| Clinic YAML (departments, rules, keywords, fields) | No (intake gets only the clinic name, timezone, required fields and attachment kinds) | Read-only via `/hospital/config` for the active clinic | Read and write |
| Doctors list, hours, logins | No (patients see bookable times) | Own weekly hours, read-only | Own clinic only |
| Patient directory: name, age, sex, MRN, status, department, doctor, appointment | Own visits only | Own clinic's cases (clinical view) | Own clinic, administrative fields only |
| Complaint, symptoms, history, priority, notes, AI text, audit | Patient-safe projection only | Yes, clinic scope | Never |
| Letterhead image | On their own case's summary | Yes | Yes (upload) |

## Rules and safeguards

- Every admin route requires the `admin` role. The admin role alone never opens a case: case routes need a `CaseOwner` row (patient) or the `clinician` role in the case's clinic.
- `hospital_config.validate()` refuses a file that breaks routing or triage: a `hospital` id and name, a non-empty rule `version`, unique rule codes, valid priorities and conditions, an `emergency` rule must be `high`, at least one fallback rule (empty `condition`), at least one department with unique ids and at most one default, keyword maps, hints and doctors that name known departments, valid `infection_routing` and `ai_routing`, unique appointment types with positive durations, a `priority_appointment_map` covering `high`, `medium` and `low`, known and unique `required_intake_fields` (at least one), and known `required_attachment_kinds`.
- The file name is the clinic id; a save whose `hospital.id` does not match is refused. Writes are atomic (temporary file, then replace).
- Every save, create and activate re-syncs the triage rules into the database for that clinic, so the engine always evaluates the saved rules. A hand edit on disk needs `python scripts/seed.py` to sync.
- Doctors and Patients are scoped by the admin's `clinic_id` login claim, never by a request field. An admin without `clinic_id`, or with one CareFlow does not know, gets 403. Doctors also need the clinic's `hospital.hms_facility_id` (422 without it), and a doctor outside that facility is "No such doctor at your hospital."
- Onboarding writes OpenEMR first (one MariaDB transaction in `provisioning.py`, the only code that writes OpenEMR's database directly) and Keycloak second. A Keycloak failure deletes the OpenEMR practitioner again and records `doctor.create_failed`.
- The NPI is generated (a valid check digit, unused in OpenEMR), never typed. Passwords must pass OpenEMR's rule (at least 9 characters, three of lower, upper, digit, symbol, not containing the username); they are passed through, never stored, logged or audited.
- Changing hours is refused while a patient holds a time the new hours would not cover. CareFlow never moves a patient's time by itself.
- Removal is blocked while the doctor has open cases. A doctor with any history is deactivated rather than erased, so past records keep their author.
- The patient directory copies no complaint, symptom, history, priority, note or AI text; abandoned intakes without an MRN and rejected cases are not listed.

### Multi-hospital

Each clinic is its own YAML file, and each clinic's admins carry that clinic's `clinic_id`. Doctors and Patients only ever show the admin's own clinic. However, exactly one clinic is active at a time (`active.txt`, falling back to `DEFAULT_HOSPITAL_ID`): new cases take the active clinic's id, and clinicians must belong to the active clinic to read its configuration and roster. The code calls this "a demo switch, not multi-tenancy". The **Configuration** routes are admin-only but are not filtered by `clinic_id`: any admin can list, edit, activate or delete any clinic's file.

## Limits and configuration

| Setting | Default | Effect |
|---|---|---|
| `HOSPITALS_DIR` | `backend/data/hospitals` | Where clinic YAML files and `active.txt` live |
| `DEFAULT_HOSPITAL_ID` | `qss-demo-clinic` | Active clinic when `active.txt` is missing or names no file |
| `UPLOAD_DIR` | `backend/data/uploads` | Letterheads are stored under `hospital-letterheads/<clinic id>.<ext>` |
| `OPENEMR_MYSQL_HOST` / `_PORT` / `_DB` / `_USER` / `_PASSWORD` | `localhost` / `3307` / `openemr` / unset / unset | Direct database access used by doctor onboarding and hours |
| `KEYCLOAK_ADMIN_URL`, `KEYCLOAK_REALM`, `KEYCLOAK_ADMIN_CLIENT_ID` / `_SECRET` | `http://localhost:8500`, `careflow`, unset | Creating, disabling and deleting doctor logins |
| `hospital.hms_facility_id` (YAML) | per clinic | The OpenEMR facility whose doctors the clinic's admins manage |
| `hospital.timezone` (YAML) | `UTC` if absent (for doctor hours) | The clinic's "today" and the time zone of published hours |
| `departments[].specialty_codes` (YAML) | per department | NUCC codes that map a practitioner to the department and limit the specialties offered on **Add doctor** |

Fixed in code: letterheads are PNG or JPEG under 2 MB; hours allow at most 3 ranges per day and 1 to 26 weeks; usernames are 3 to 32 characters starting with a letter.

## When something goes wrong

- **Invalid configuration.** The server returns the first validation error and nothing is written; the editor shows it under "The server rejected the configuration".
- **OpenEMR database unreachable or not configured.** Doctors cannot be listed or created; the page shows "Doctors are unavailable" with the reason.
- **Keycloak unreachable.** Listing still works but the **Login** column shows **Unknown**; creating a doctor fails and the OpenEMR rows are removed again.
- **Admin login without `clinic_id`.** Doctors: "Your admin account is not linked to a hospital." Patients: "This admin login is not linked to a hospital." Both 403.
- **Clinic not linked to a facility.** Doctors: 422 naming `hospital.hms_facility_id`.
- **Deleting the active clinic.** Refused: "Cannot delete the active hospital - activate another first."
- **Email change rejected by Keycloak.** The OpenEMR details are restored and the error is shown.

---

## Technical reference

### Components

| Layer | File | Responsibility |
|---|---|---|
| Service | [hospital_config.py](../../backend/app/services/hospital_config.py) | Read, validate, write, create, activate, delete clinic YAML |
| Service | [triage_rules.py](../../backend/app/services/triage_rules.py) | `sync()`: YAML rules into `TriageRule` rows |
| Service | [letterhead.py](../../backend/app/services/letterhead.py) | Letterhead storage and lookup |
| Service | [doctor_onboarding_service.py](../../backend/app/services/doctor_onboarding_service.py) | Admin > Doctors: checks, create, edit, hours, removal, reactivation |
| Domain | [provider.py](../../backend/app/domain/provider.py) | Username and password rules, NPI check digit, hours expansion, role code |
| Integration | [provisioning.py](../../backend/app/integrations/hms/openemr/provisioning.py) | Direct OpenEMR writes: practitioner, login, group, role, "In Office" blocks |
| Integration | [admin_client.py](../../backend/app/integrations/keycloak/admin_client.py) | Keycloak users: create clinician, enable/disable, delete, email |
| Service | [patient_directory.py](../../backend/app/services/patient_directory.py) | Admin > Patients rows from the clinic's case list |
| API | [hospital.py](../../backend/app/api/v1/hospital.py), [admin_doctors.py](../../backend/app/api/v1/admin_doctors.py), [admin_patients.py](../../backend/app/api/v1/admin_patients.py) | Routes |
| Frontend | [admin-console.tsx](../../frontend/src/features/admin/admin-console.tsx), [hospitals-rail.tsx](../../frontend/src/features/admin/hospitals-rail.tsx), [editor/](../../frontend/src/features/admin/editor/), [validate.ts](../../frontend/src/features/admin/validate.ts) | Configuration editor |
| Frontend | [doctors/](../../frontend/src/features/admin/doctors/) | Doctors console, add and edit dialogs, hours panel |
| Frontend | [patients-directory.tsx](../../frontend/src/features/admin/patients/patients-directory.tsx) | Patients directory |

### Endpoints

Full list: [API.md](../API.md). All require the `admin` role unless noted.

| Method | Path | Caller | Purpose |
|---|---|---|---|
| GET | `/api/v1/healthcare/hospital/hospitals` | Admin | Clinic summaries |
| GET / PUT | `/api/v1/healthcare/hospital/hospitals/{id}/json` | Admin | Read / save the config as JSON |
| GET / PUT | `/api/v1/healthcare/hospital/hospitals/{id}/yaml` | Admin | Read / save the raw YAML |
| POST | `/api/v1/healthcare/hospital/hospitals` | Admin | Create a clinic (copy of the active one, or given YAML) |
| POST | `/api/v1/healthcare/hospital/hospitals/{id}/activate` | Admin | Make a clinic active |
| DELETE | `/api/v1/healthcare/hospital/hospitals/{id}` | Admin | Delete an inactive clinic file |
| POST | `/api/v1/healthcare/hospital/hospitals/{id}/letterhead` | Admin | Upload the letterhead |
| GET | `/api/v1/healthcare/hospital/hospitals/{id}/letterhead/file` | Clinician or admin | View the letterhead |
| GET | `/api/v1/healthcare/hospital/config` | Clinician (active clinic) or admin | Active clinic config |
| GET | `/api/v1/healthcare/hms/status` | Clinician or admin | OpenEMR connection status |
| GET | `/api/v1/healthcare/admin/doctors` | Admin | Clinic, doctors, specialty options |
| POST | `/api/v1/healthcare/admin/doctors/preview` | Admin | Dry-run check of a new doctor |
| POST | `/api/v1/healthcare/admin/doctors` | Admin | Create a doctor in both systems |
| GET / PUT | `/api/v1/healthcare/admin/doctors/{provider_id}` | Admin | Edit details |
| POST | `/api/v1/healthcare/admin/doctors/{provider_id}/extend-hours` | Admin | Repeat the last week |
| POST / PUT | `/api/v1/healthcare/admin/doctors/{provider_id}/hours/preview`, `.../hours` | Admin | Preview / replace hours from a date |
| GET / DELETE | `/api/v1/healthcare/admin/doctors/{provider_id}/removal`, `/admin/doctors/{provider_id}` | Admin | Removal check / remove |
| POST | `/api/v1/healthcare/admin/doctors/{provider_id}/reactivate` | Admin | Undo a deactivation |
| GET | `/api/v1/healthcare/admin/patients` | Admin | Patient directory |
| POST | `/api/v1/healthcare/auth/users/{user_id}/revoke-sessions` | Admin | Revoke a user's CareFlow sessions (see [13](./13-identity-security-and-audit.md)) |

### Data

| Item | Detail |
|---|---|
| `data/hospitals/<id>.yaml`, `active.txt` | Clinic policy files and active pointer |
| `TriageRule` | Synced copy of the active rules, per `hospital_id` |
| `AdminAuditEvent` | `clinic_id`, `actor` (`admin:<username>`), `action`, `payload`; never a password. No API reads it. |

Admin audit actions: `hospital_config.saved`, `hospital_config.created`, `hospital_config.activated`, `hospital_config.deleted`, `hospital_config.letterhead_uploaded`, `doctor.created`, `doctor.create_failed`, `doctor.updated`, `doctor.hours_extended`, `doctor.hours_changed`, `doctor.deleted`, `doctor.deactivated`, `doctor.reactivated`.

### Flow

```mermaid
flowchart TD
    A[Add doctor form] --> B[POST /admin/doctors/preview: checks both systems, writes nothing]
    B --> C[POST /admin/doctors]
    C --> D{clinic_for: admin clinic_id + hms_facility_id}
    D -- missing --> E[403 / 422]
    D -- ok --> F[problems: username, password, specialty in department, hours, clashes]
    F -- any --> G[422, nothing written]
    F -- none --> H[OpenEMR: practitioner, login, group, role, In Office blocks in one transaction]
    H --> I[Keycloak: clinician login with clinic_id + hms_username]
    I -- fails --> J[delete OpenEMR practitioner, audit doctor.create_failed]
    I -- ok --> K[audit doctor.created]
```

### Tests

| File | What it proves |
|---|---|
| [test_hospital_config.py](../../backend/tests/test_hospital_config.py) | The active config validates; duplicate rule codes, broken priority map and malformed nested config are refused; a new clinic clone rewrites its id; clinic vocabulary covers rule and routing terms |
| [test_doctor_onboarding.py](../../backend/tests/test_doctor_onboarding.py) | NPI generation and check digit; password rule; hours expansion and extension; admin-only access and clinic scoping; a new doctor can log in, is routed and bookable; failed Keycloak step leaves nothing; erase vs deactivate/reactivate; open cases block removal; hours changes keep earlier days and refuse stranded holds; name, NPI, username and department are fixed |
| [test_patient_directory.py](../../backend/tests/test_patient_directory.py) | One row per patient, newest first, no clinical fields |
| [test_authorization.py](../../backend/tests/test_authorization.py) | An admin-only principal cannot list clinical cases |

### Related

- [03 Triage and emergencies](./03-triage-and-emergencies.md)
- [04 Department routing](./04-department-routing.md)
- [05 Appointments and booking](./05-appointments-and-booking.md)
- [09 Visit release and report PDF](./09-visit-release-and-report-pdf.md)
- [13 Identity, security and audit](./13-identity-security-and-audit.md)
