# CareFlow documentation

CareFlow is an AI-assisted outpatient platform running on OpenEMR: patient intake, rule-based triage, department
routing, instant booking, clinician pre-screening, AI decision support, signed consultation records and release. This
folder is the full documentation set. Start with the guide that matches what you need.

| Guide | Audience | What it covers |
|---|---|---|
| [Features](#features) | product, clinic staff, developers | one page per feature: how it works, who sees what, rules, limits, plus a technical reference |
| [API reference](API.md) | developers, integrators | every endpoint, who may call it, request/response, lifecycle gates |
| [Architecture](ARCHITECTURE.md) | developers | code layout, layering, where the LLM is and is not, HMS boundary, security baseline |
| [Operator guide](OPERATOR_GUIDE.md) | operators, admins | running the stack, logins and roles, doctor setup, configuration, troubleshooting |
| [Manual end-to-end testing](MANUAL_E2E_TESTING.md) | testers | walking the whole flow by hand as each role |
| [CLAUDE.md](../CLAUDE.md) | contributors, coding agents | the non-negotiable rules the code enforces |

## The visit, end to end

```mermaid
flowchart LR
    A[Register once] --> B[Intake chat<br/>+ documents]
    B -->|red flag| E[Call an ambulance<br/>no booking]
    B --> C[Pre-screening<br/>triage, routing, file reads,<br/>briefing, AI differential]
    C --> D[Patient books<br/>a doctor's slot]
    D --> F[Doctor reviews<br/>and consults]
    F --> G[Signed report]
    G --> H[Release: visit summary,<br/>PDF, chart sync]
    G -.-> R[Referral to<br/>another department]
    H -.-> FU[Follow-up visit]
```

The principle throughout: **AI drafts and suggests, code decides, the doctor signs.** Priority comes only from
deterministic rules. AI output is decision support, labelled as such and shown only to clinicians. Nothing clinical
reaches the patient or the hospital chart until a doctor has signed it.

## Features

| # | Feature | Summary |
|---|---|---|
| 01 | [Registration and intake](features/01-registration-and-intake.md) | one-time registration in OpenEMR, the streamed AI interview, focused history, early stop with completeness check |
| 02 | [Documents and AI file reads](features/02-documents-and-ai-file-reads.md) | multi-file upload with labels, required documents, prescription reading, AI reads of images and scans |
| 03 | [Triage and emergencies](features/03-triage-and-emergencies.md) | deterministic priority rules with evidence; red-flag emergency stop |
| 04 | [Department routing](features/04-department-routing.md) | AI router checked against clinic policy, keyword fallback, roster mapping |
| 05 | [Appointments and booking](features/05-appointments-and-booking.md) | slots from office hours, holds, instant booking, rescheduling |
| 06 | [Pre-screening and clinician briefing](features/06-prescreening-and-clinician-briefing.md) | the durable background workflow, briefing, discrepancies, worklist |
| 07 | [AI differential and doctor assistant](features/07-ai-differential-and-doctor-assistant.md) | suggested diagnoses to accept/edit/reject; case-aware assistant chat |
| 08 | [Consultation report and signing](features/08-consultation-report-and-signing.md) | the OPD record, AI drafts as proposals, step-up signing, versions |
| 09 | [Visit release and report PDF](features/09-visit-release-and-report-pdf.md) | finalisation, chart sync, visit summary, patient and clinician PDFs |
| 10 | [Follow-up visits](features/10-follow-up-visits.md) | revisiting a completed visit; same department, previous doctor first; past patients |
| 11 | [Referrals](features/11-referrals.md) | doctor-to-doctor referral opening a linked, booked visit |
| 12 | [Administration](features/12-administration.md) | clinic setup, doctor onboarding and hours, letterhead, patient directory |
| 13 | [Identity, security and audit](features/13-identity-security-and-audit.md) | Keycloak, BFF, deny-by-default access, step-up signing, audit, tracing |

## Features by role

**Patient** (`/patient`): register ([01](features/01-registration-and-intake.md)) · intake chat and early stop
([01](features/01-registration-and-intake.md)) · upload documents ([02](features/02-documents-and-ai-file-reads.md)) ·
emergency advice ([03](features/03-triage-and-emergencies.md)) · choose a doctor and time
([05](features/05-appointments-and-booking.md)) · My visits, follow-ups ([10](features/10-follow-up-visits.md)) ·
referred visits ([11](features/11-referrals.md)) · visit summary and PDF
([09](features/09-visit-release-and-report-pdf.md)) · Profile ([01](features/01-registration-and-intake.md)).

**Doctor** (`/doctor`, `/cases/[id]`): worklist and briefing ([06](features/06-prescreening-and-clinician-briefing.md))
· AI differential, how the history was taken, assistant ([07](features/07-ai-differential-and-doctor-assistant.md)) ·
attached documents and AI reads ([02](features/02-documents-and-ai-file-reads.md)) · consultation report
([08](features/08-consultation-report-and-signing.md)) · referrals ([11](features/11-referrals.md)) · release and PDFs
([09](features/09-visit-release-and-report-pdf.md)) · past patients ([10](features/10-follow-up-visits.md)).

**Administrator** (`/admin`): clinic setup, triage rules, doctors and hours, letterhead, patient directory
([12](features/12-administration.md)). The admin role gives no access to clinical records.

## Glossary

| Term | Meaning |
|---|---|
| HMS | Hospital management system. Here, OpenEMR: the source of truth for patients, doctors, documents and the calendar. |
| MRN | The patient's record number in OpenEMR. A patient registers once; every visit reuses it. |
| Case / visit | One episode of care in CareFlow, from intake to release. |
| Pre-screening | The background workflow that runs once intake and required documents are complete. |
| Briefing | The clinician-facing summary produced at pre-screening. |
| Differential | The AI's suggested diagnoses for the doctor to accept, edit or reject. Never shown to the patient as such. |
| Step-up signing | Re-entering the doctor's OpenEMR password to sign, decline, refer or release. |
| Release | Finalising a visit: the summary goes to the patient and signed content to the chart. The visit is then final. |
| Patient-safe projection | The reduced view of a case the patient API returns: no priority, evidence, notes or AI output. |
| Sentinel | A stored marker for an intake field the patient denied, declined, or was not asked ("Not asked"). |
