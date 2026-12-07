# Documents and AI file reads

> Patients attach reports, prescriptions and images during intake; the doctor gets each file plus a clearly labelled AI read, and nothing uploaded can change a priority.

| | |
|---|---|
| **Used by** | Patient (uploads), Doctor (reads) |
| **Where in the app** | Patient portal: composer paperclip, **Documents that would help your clinician** prompt, **Documents** tab. Doctor case view: **Overview** tab (**Attached documents**), **Facts & records** tab (**Uploaded documents**) |
| **Status** | Implemented (POC) |

## Overview

Patients often arrive with lab results, old prescriptions or a photo of a rash. CareFlow lets them attach these inside the intake chat, labels each one by kind, extracts text where it can, and forwards the file to the patient's OpenEMR chart.

At pre-screening, after urgency and routing are already decided, an AI reads the files for the doctor: images and scanned PDFs are looked at by the model, typed documents are summarised from their text. Each read is labelled ("AI read, not a radiology report" or "AI summary of the document text") and is decision support for the doctor only.

An uploaded prescription is treated specially: its medicine names are read at upload, and the intake assistant asks the patient whether they take them. Only the patient's answer creates medication entries. Documents ground answers and inform the doctor; they never become patient facts and never reach triage.

## How it works

### Patient

1. **Attach from the chat.** The paperclip (**Attach a document**) next to Send opens a panel: "Attach reports, lab results or other documents. Up to 10 files, 5 MB each." **Choose files** allows multi-select.
2. **Label each file.** Under "What kind of document is each file?" every file gets its own **Select a document type...** dropdown: **Lab report**, **Radiology report**, **Prescription**, **Referral letter**, **Discharge summary**, **Other document**. Nothing is preselected. A file over 5 MB shows "Over the 5 MB limit. Remove it or choose a smaller copy." **Add more** adds files; **Attach** / **Attach N files** sends them in one request.
3. **Required documents.** If the clinic lists `required_attachment_kinds`, the card **Documents that would help your clinician** shows one row per pending kind with **Upload** (multi-select, all labelled with that kind) and **Skip**. Skip opens "Optional reason (e.g. don't have it with me)" and **Confirm skip**. **Hide** dismisses the card in the chat. If the chat closes first, the alert **One more step before the care team can start** repeats the prompt; pre-screening starts as soon as each kind is attached or skipped.
4. **Feedback.** Each upload drops a line into the conversation ("Attached Lab report: cbc.pdf"). The **Documents** tab (**Your documents**) lists **This visit** with a badge per file (**Text extracted**, **Couldn't read the text, your doctor will review it** for a text-less PDF, or **Your doctor will review it** for an image), skipped kinds with their reason, and **From past visits**.
5. **Prescription follow-up.** If a prescription yields medicine names, the next question about medicines is phrased around them ("Your uploaded prescription lists: ... Are you currently taking these? Anything else?"). This question is asked even when the clinic does not require the `medication` field, and once per prescription.

### Doctor

1. **Overview > Attached documents (N).** "What the patient uploaded, with an AI summary of each for you only. Open the file to review it yourself." Each file shows its kind, an **Open** link (inline in the browser), and either the AI read (label, what it is, impression, up to 5 findings) or a note: why the read was skipped (for example the per-visit cap), "The AI could not read this file." or "Not summarised yet (pre-screening reads uploads)."
2. **Medicines on this prescription.** For a prescription, each extracted medicine is a badge: "patient takes it" when the patient's stated medicines match, otherwise "not confirmed by patient".
3. **Facts & records > Uploaded documents.** "Nothing here can change a priority. Images and scanned files carry an AI read for you only." The full findings live here.
4. **Regenerating the AI diagnosis** first reads uploads the earlier reads do not cover (see [Rules and safeguards](#rules-and-safeguards)).

## Who sees what

| Information | Patient | Doctor | Admin |
|---|---|---|---|
| The file itself | Own files (Documents tab) | Yes (**Open**, inline) | No |
| Kind, filename, size, text-extracted flag | Yes | Yes | No |
| Extracted text, extracted medicine names | In the API response for own uploads (not displayed as such) | Yes | No |
| Skipped kinds and reason | Yes | Recorded in the case audit trail (`attachment.skipped`) | No |
| AI file reads (`file_reads`) | Never (not on the patient projection) | Yes, labelled | No |
| Kind-mismatch advisory | No | Yes (as a document discrepancy) | No |

## Rules and safeguards

- Allowed types: `.pdf`, `.txt`, `.md`, `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`. Allowed kinds: `lab_report`, `radiology`, `prescription`, `referral`, `discharge_summary`, `other`.
- 5 MB per file (`MAX_UPLOAD_MB`), checked in the browser and again on the server.
- A batch holds at most 10 files, each with its own kind. Every file is checked before any is stored, so one bad file refuses the whole batch with an error naming that file.
- Pre-screening is considered once per request, after the whole batch is stored, so a batch that resolves the last required document is read whole.
- A required kind is satisfied by an upload or by a logged skip (`attachment.skipped`); a skip never blocks intake.
- Uploads require granted consent and are refused once the case is in a terminal status.
- Text is extracted from PDFs (pypdf) and text files. Images get no text extraction.
- The kind check is advisory: if extracted text contains none of the kind's expected keywords, a `ClinicalDiscrepancy` (`attachment_kind_mismatch`, severity `info`) is written for the doctor. The upload is never blocked.
- Every upload is forwarded to the patient's OpenEMR chart under the kind's title (one retry), when the case has an MRN.
- Prescription medicine names are candidates only. They never become facts; the patient's answer in the chat creates the `AllergyMedication` rows.
- AI file reads run at pre-screening after `evaluate_urgency` and `navigate_care`, so they cannot influence priority or routing. They are never a `PatientFact`, never passed to `triage_engine.evaluate()`, never on the patient projection.
- Each file goes to the model whole (no chunking or retrieval). Limits are checked first; a file outside them is marked `skipped` with the reason and costs nothing.
- Each read is capped at 30 seconds. A failure or timeout marks the file `unavailable` and pre-screening carries on.
- Image and scan reads are added to the AI differential and doctor assistant context as labelled lines. Typed documents' summaries are not added to that context (their text already is), but every read reaches the briefing and the **Attached documents** card.
- Uploaded document text may ground patient answers (`personal_record` scope) but never becomes a fact.
- On regenerate (`read_case(only_new=True)`), earlier successful and skipped reads are kept; only files with no read or whose read was `unavailable` are read, within what is left of the caps.

## Limits and configuration

| Setting | Default | Effect |
|---|---|---|
| `MAX_UPLOAD_MB` | 5 | Per-file upload limit. |
| `UPLOAD_DIR` | `backend/data/uploads` | Where files are stored (plaintext on disk in this POC). |
| `FILE_READ_MAX_FILES` | 5 | Images and scanned PDFs read by the model per visit; the rest are `skipped` ("Not read: the AI reads at most 5 files per visit."). |
| `FILE_READ_MAX_IMAGE_MB` | 7.5 | Larger images are not sent. Note that the 5 MB upload limit is lower, so this cap is not reached by patient uploads today. |
| `FILE_READ_MAX_PDF_PAGES` | 10 | A longer scanned PDF is cut to its first pages; the doctor is told "Only the first 10 of N pages are attached." |
| `required_attachment_kinds` (YAML) | `[]` in the demo clinic | Kinds the patient must attach or skip before pre-screening. |

Code constants: 10 files per batch (`MAX_BATCH_FILES`), 30 s per read (`READ_TIMEOUT_SECONDS`), at most 8 typed documents summarised per visit (`MAX_TEXT_DOCS`) with text cut to 8000 characters, prescription text cut to 12,000 characters for medicine extraction, rate limit `attachment.upload` 20 per 5 minutes on the single-file endpoint.

## When something goes wrong

| Situation | What happens |
|---|---|
| Wrong type, too large, unknown kind | 400 naming the file; in a batch nothing is stored. |
| Text extraction fails | The file is still stored with no text; on the Documents tab a PDF shows "Couldn't read the text, your doctor will review it". |
| OpenEMR push fails | Retried once after 1 s; then `attachment.push_to_hms_failed` is audited. The upload still succeeds. |
| Medicine extraction fails, times out (30 s) or the file is outside the limits | No candidates; the upload still succeeds and no prescription-specific question is asked. |
| File read model down or slow | That file is `unavailable`; the card says "The AI could not read this file. Open it to review." It is retried on the next AI diagnosis regenerate. |
| Password-protected or unopenable PDF | `skipped`: "Password-protected PDF, not sent to the AI." / "The PDF could not be opened." |
| Stored file missing | Read `skipped` ("The stored file could not be found."); **Open** returns 404. |
| Upload and chat close race | Both the chat close and every upload/skip call `prescreen_trigger.fire_if_ready()`; it locks the session row, so whichever lands last starts pre-screening exactly once. |

---

## Technical reference

### Components

| Layer | File | Responsibility |
|---|---|---|
| API | [cases.py](../../backend/app/api/v1/cases.py) | Upload, batch upload, skip, inline download; fires pre-screening. |
| Service | [attachments.py](../../backend/app/services/attachments.py) | Validation, storage, text extraction, kind labels, advisory keyword check. |
| Service | [attachment_service.py](../../backend/app/services/attachment_service.py) | Upload use case: store, prescription medicines, kind mismatch, HMS push; `upload_many`; `skip`. |
| Service | [file_read_service.py](../../backend/app/services/file_read_service.py) | Limits (`prepare`), `read_case` (with `only_new`), `summary_lines`, `context_lines`. |
| Service | [hms/documents.py](../../backend/app/services/hms/documents.py) | `push_document_with_retry` (2 attempts). |
| Service | [case_repo.py](../../backend/app/services/case_repo.py) | `pending_medication_candidates`, `pending_attachment_kinds`, `skipped_attachment_kinds`. |
| Agent | [file_reader.py](../../backend/app/agents/file_reader.py) | `read` (image or PDF) and `read_text` (typed document) into `FileRead`. |
| Agent | [medication_extractor.py](../../backend/app/agents/medication_extractor.py) | Medicine names from prescription text or a photo/scan. |
| Workflow | [prescreen.py](../../backend/app/workflows/prescreen.py) | `read_files` step after urgency and routing. |
| Frontend | [composer.tsx](../../frontend/src/features/intake/composer.tsx) | Paperclip, multi-file select, per-file kind. |
| Frontend | [document-prompt.tsx](../../frontend/src/features/intake/document-prompt.tsx) | Required kinds with Upload / Skip. |
| Frontend | [documents-panel.tsx](../../frontend/src/features/intake/documents-panel.tsx) | Patient **Documents** tab. |
| Frontend | [attached-documents.tsx](../../frontend/src/features/case/attached-documents.tsx), [records-tab.tsx](../../frontend/src/features/case/records-tab.tsx) | Doctor's documents card and records list. |

### Endpoints

All paths are under `/api/v1/healthcare`. Full list: [API.md](../API.md).

| Method | Path | Caller | Purpose |
|---|---|---|---|
| POST | `/api/v1/healthcare/cases/{case_id}/attachments` | Patient | One file (`file`, `kind`). |
| POST | `/api/v1/healthcare/cases/{case_id}/attachments/batch` | Patient | Up to 10 files; `kinds[i]` labels `files[i]` (422 if the counts differ). |
| POST | `/api/v1/healthcare/cases/{case_id}/attachments/skip` | Patient | Skip a required kind with an optional reason. |
| GET | `/api/v1/healthcare/cases/{case_id}/attachments/{attachment_id}/file` | Patient, Doctor | The file, served inline. |
| GET | `/api/v1/healthcare/intake-sessions/past-attachments` | Patient | Own documents from past visits. |
| POST | `/api/v1/healthcare/cases/{case_id}/ai-diagnosis` | Doctor | Regenerate the differential; reads uncovered uploads first. |

### Data

| Item | Notes |
|---|---|
| `MedicalAttachment` | `kind`, `filename`, `mime_type`, `size_bytes`, `storage_uri`, `extracted_text`, `extracted_medications`, `medication_candidates_confirmed`, `hms_reference`, `uploaded_by`. |
| `ClinicalDiscrepancy` | `field_or_topic="attachment_kind_mismatch"`, `source_kind="document"`, `generated_by="heuristic"`. |
| `ClinicalSummary(kind="file_reads")` | `sections.reads[]`: `attachment_id`, `filename`, `kind`, `source` (`file` / `text`), `label`, `status` (`read` / `skipped` / `unavailable`), `note`, `pages_read`, `pages_total`, `what_it_is`, `findings`, `impression`, `limitations`. Each regenerate writes a new row with merged reads. |

Audit actions: `attachment.uploaded`, `attachment.medications_extracted` (`source` `text` or `image`), `attachment.kind_mismatch_suspected`, `attachment.pushed_to_hms`, `attachment.push_to_hms_failed`, `attachment.skipped`, `file_read.completed` (counts only: files, read, new, skipped, unavailable, `only_new`).

### Flow

```mermaid
flowchart TD
    U[Patient uploads 1 to 10 files] --> V{All files valid?}
    V -- no --> X[400, nothing stored]
    V -- yes --> S[Store, extract text]
    S --> P{Prescription?}
    P -- yes --> M[medication_extractor: names as candidates]
    P -- no --> K
    M --> K[Advisory kind check]
    K --> H[Push to OpenEMR chart, one retry]
    H --> T[fire_if_ready once for the batch]
    T --> PS[Pre-screening: urgency, routing]
    PS --> R[read_files: images and scans by model, typed docs summarised]
    R --> D[Doctor: Attached documents, AI differential context]
    M -.-> Q[Intake asks: are you taking these?]
```

### Tests

| File | Proves |
|---|---|
| [test_attachments.py](../../backend/tests/test_attachments.py) | Skip writes an audit event and rejects unknown kinds, pending required kinds hold pre-screening, a document resolved after the chat closed fires pre-screening, HMS push retries then audits failure, push to the linked record, prescription candidates create no entries, batch stores each kind, whole batch refused on one bad file, unknown kind and count mismatch rejected, pre-screening fired once per batch, upload plus skip mix. |
| [test_attachment_kind_check.py](../../backend/tests/test_attachment_kind_check.py) | Storage paths cannot escape the upload root; keyword mismatch is flagged only when text disagrees. |
| [test_file_reads.py](../../backend/tests/test_file_reads.py) | Model failure marks `unavailable`, slow read times out, oversized image never sent, long PDF cut to first pages, encrypted PDF skipped, typed documents summarised, context lines labelled, photographed prescription medicines read from the image, regenerate reads only late or failed uploads. |
| [test_e2e_live.py](../../backend/tests/test_e2e_live.py) | A late upload is read when the doctor regenerates. |
| [test_hms_documents.py](../../backend/tests/test_hms_documents.py) | Push succeeds first time without sleeping, retries once, and after the retry returns no reference plus the error type. |

### Related

- [01-registration-and-intake.md](./01-registration-and-intake.md): where uploads happen and how the medicine question is asked.
- [03-triage-and-emergencies.md](./03-triage-and-emergencies.md): why documents never affect priority.
- [ARCHITECTURE.md](../ARCHITECTURE.md)
