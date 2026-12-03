"""Cases: read, attachments, pre-screening, consultation notes, finalisation.

Routers stay thin: gates and side effects live in `app/services`, the two agno
workflows in `app/workflows`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.agents import AgentUnavailable
from app.api.deps import get_db
from app.api.v1 import serializers
from app.core.config import settings
from app.core.errors import Conflict, Forbidden, NotFound, ServiceUnavailable, Unprocessable
from app.domain.lifecycle import CaseStatus
from app.models import MedicalAttachment
from app.schemas.requests import (
    AIDiagnosisAddRequest,
    AIDiagnosisDecisionRequest,
    AIDiagnosisExtractRequest,
    AppointmentSlotRequest,
    AttachmentSkipRequest,
    ConsultationNoteRequest,
    DoctorAssistantRequest,
    FinalizeRequest,
    ReferralRequest,
    ReportAssistantRequest,
)
from app.schemas.responses import (
    AttachmentResponse,
    AttachmentSkipResponse,
    CaseDetailResponse,
    CaseListItem,
    ConsultationNoteResponse,
    DoctorAssistantResponse,
    PastPatientItem,
    PatientCaseResponse,
    PatientVisitItem,
    SummaryResponse,
)
from app.security import (
    CurrentPrincipal,
    case_for_principal,
    cases_for_principal,
    rate_limits,
    require_hms_identity,
    require_roles,
)
from app.services import (
    ai_diagnosis_service,
    appointment_service,
    attachment_service,
    attachments,
    case_repo,
    consultation_service,
    doctor_assistant_service,
    letterhead,
    past_patients,
    prescreen_trigger,
    referral_service,
    report_pdf,
    report_service,
    workflow_jobs,
)
from app.services.clinician_identity import verify_clinician, verify_clinician_async

router = APIRouter(prefix="/cases", tags=["cases"])
PatientPrincipal = Annotated[CurrentPrincipal, Depends(require_roles("patient"))]
ClinicianPrincipal = Annotated[CurrentPrincipal, Depends(require_roles("clinician"))]

PRESCREENABLE = {CaseStatus.INGESTING, CaseStatus.ANALYZING, CaseStatus.FAILED}


@router.get("", response_model=list[CaseListItem])
def list_cases(
    principal: ClinicianPrincipal,
    response: Response,
    # Up to 1000 so the doctor workspace (worklist + calendar) sees the whole clinic in one call.
    limit: int = Query(50, ge=1, le=1000),
    cursor: str | None = Query(None, max_length=256),
    db: Session = Depends(get_db),
):
    page = cases_for_principal(db, principal, "clinician", limit=limit, cursor=cursor)
    if page.next_cursor:
        response.headers["X-Next-Cursor"] = page.next_cursor
    return serializers.listed(serializers.case_list(db, page.items))


@router.get("/past-patients", response_model=list[PastPatientItem])
def list_past_patients(
    principal: ClinicianPrincipal,
    q: str | None = Query(None, max_length=100),
    days: int | None = Query(None, ge=1, le=3650),
    db: Session = Depends(get_db),
):
    """The signed-in doctor's own past patients only, grouped per patient - never the whole
    clinic's. A clinician not linked to a rostered practitioner gets an empty list."""
    me = past_patients.practitioner_id_for(principal.hms_username)
    if me is None:
        return []
    page = cases_for_principal(db, principal, "clinician", limit=past_patients.MAX_CASES_SCANNED)
    return past_patients.group(serializers.listed(serializers.case_list(db, page.items)), doctor_id=me, query=q, days=days)


@router.get("/my-visits", response_model=list[PatientVisitItem])
def list_patient_visits(
    principal: PatientPrincipal,
    response: Response,
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = Query(None, max_length=256),
    db: Session = Depends(get_db),
):
    page = cases_for_principal(db, principal, "patient", limit=limit, cursor=cursor)
    if page.next_cursor:
        response.headers["X-Next-Cursor"] = page.next_cursor
    return serializers.listed(serializers.patient_case_list(db, page.items))


@router.get("/{case_id}/patient-view", response_model=PatientCaseResponse)
def get_patient_case(case_id: uuid.UUID, principal: PatientPrincipal, db: Session = Depends(get_db)):
    case = case_for_principal(db, case_id, principal, allow_clinician=False)
    return serializers.patient_case_detail(db, case)


@router.get("/{case_id}/letterhead")
def get_case_letterhead(case_id: uuid.UUID, principal: PatientPrincipal, db: Session = Depends(get_db)):
    """The letterhead of the clinic that owns this case, for the patient's visit summary.
    Scoped to the case owner, unlike the staff-only /hospital letterhead route."""
    case = case_for_principal(db, case_id, principal, allow_clinician=False)
    try:
        path = letterhead.path_for(case.hospital_id)
    except FileNotFoundError:
        raise NotFound("No letterhead uploaded for this clinic.") from None
    return FileResponse(path, content_disposition_type="inline")


@router.post("/{case_id}/appointment-slot", response_model=PatientCaseResponse)
def select_appointment_slot(
    case_id: uuid.UUID,
    payload: AppointmentSlotRequest,
    principal: PatientPrincipal,
    db: Session = Depends(get_db),
):
    """Patient's pick among the advisory slots offered at routing time. Never a booking - the
    same request goes to the HMS at finalize time regardless of which option was picked."""
    case = case_for_principal(db, case_id, principal, allow_clinician=False)
    appointment_service.select_slot(db, case, payload.slot_id)
    return serializers.patient_case_detail(db, case_repo.case_or_404(db, case_id))


@router.get("/{case_id}", response_model=CaseDetailResponse)
def get_case(case_id: uuid.UUID, principal: ClinicianPrincipal, db: Session = Depends(get_db)):
    case = case_for_principal(db, case_id, principal, allow_patient=False)
    return serializers.case_detail(db, case)


@router.get("/{case_id}/report.pdf")
def download_report_pdf(
    case_id: uuid.UUID,
    principal: ClinicianPrincipal,
    copy: Literal["full", "patient"] = Query("full"),
    db: Session = Depends(get_db),
):
    """The released consultation record as a PDF: `full` (OPD record) or `patient` (the
    prescription & advice sheet the patient gets). 409 until the visit summary is released."""
    case = case_for_principal(db, case_id, principal, allow_patient=False)
    return _pdf_response(report_pdf.render(db, case, copy))


@router.get("/{case_id}/patient-report.pdf")
def download_patient_report_pdf(case_id: uuid.UUID, principal: PatientPrincipal, db: Session = Depends(get_db)):
    """The patient's own prescription & advice sheet. Only ever the patient copy."""
    case = case_for_principal(db, case_id, principal, allow_clinician=False)
    return _pdf_response(report_pdf.render(db, case, "patient"))


def _pdf_response(pdf: report_pdf.ReportPDF) -> Response:
    return Response(
        content=pdf.content, media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{pdf.filename}"', "Cache-Control": "no-store"},
    )


@router.post("/{case_id}/attachments", response_model=AttachmentResponse, status_code=201)
async def upload_attachment(
    case_id: uuid.UUID,
    principal: PatientPrincipal,
    file: UploadFile = File(...),
    kind: str = Form("other"),
    uploaded_by: Literal["patient"] = Form("patient"),
    db: Session = Depends(get_db),
):
    """Stored and displayed only. Nothing uploaded here can influence a priority. If this was
    the last thing intake was waiting on, pre-screening starts in the background."""
    rate_limits.enforce("attachment.upload", principal.user_id)
    case = case_for_principal(db, case_id, principal, allow_clinician=False)
    content = await file.read(settings.MAX_UPLOAD_MB * 1024 * 1024 + 1)
    row = await attachment_service.upload(db, case, file.filename or "upload", content, kind, uploaded_by)
    prescreen_trigger.fire_if_ready(db, case.id)
    return serializers.attachment_out(row)


@router.post("/{case_id}/attachments/batch", response_model=list[AttachmentResponse], status_code=201)
async def upload_attachments(
    case_id: uuid.UUID,
    principal: PatientPrincipal,
    files: list[UploadFile] = File(...),
    kinds: list[str] = Form(...),
    uploaded_by: Literal["patient"] = Form("patient"),
    db: Session = Depends(get_db),
):
    """Several files, each with its own kind (`kinds[i]` labels `files[i]`). Stored like single
    uploads; pre-screening is considered once, after the whole batch is in."""
    # Each file counts against the same per-user budget as a single upload, so a batch cannot bypass it.
    for _ in files:
        rate_limits.enforce("attachment.upload", principal.user_id)
    case = case_for_principal(db, case_id, principal, allow_clinician=False)
    if len(files) != len(kinds):
        raise Unprocessable("Every file needs a document type.")
    limit = settings.MAX_UPLOAD_MB * 1024 * 1024 + 1
    items = [(f.filename or "upload", await f.read(limit), kind) for f, kind in zip(files, kinds, strict=True)]
    rows = await attachment_service.upload_many(db, case, items, uploaded_by)
    prescreen_trigger.fire_if_ready(db, case.id)
    return [serializers.attachment_out(row) for row in rows]


@router.post("/{case_id}/attachments/skip", response_model=AttachmentSkipResponse)
async def skip_attachment(
    case_id: uuid.UUID,
    payload: AttachmentSkipRequest,
    principal: PatientPrincipal,
    db: Session = Depends(get_db),
):
    """Log that the patient chose not to upload a required document (satisfies the gate)."""
    case = case_for_principal(db, case_id, principal, allow_clinician=False)
    attachment_service.skip(db, case, payload.kind, payload.reason)
    prescreen_trigger.fire_if_ready(db, case.id)
    return AttachmentSkipResponse(ok=True)


@router.get("/{case_id}/attachments/{attachment_id}/file")
def download_attachment(
    case_id: uuid.UUID,
    attachment_id: uuid.UUID,
    principal: Annotated[CurrentPrincipal, Depends(require_roles("patient", "clinician"))],
    db: Session = Depends(get_db),
):
    case_for_principal(db, case_id, principal)
    row = db.get(MedicalAttachment, attachment_id)
    if row is None or row.case_id != case_id:
        raise NotFound("Attachment not found.")
    try:
        path = attachments.absolute_path(row.storage_uri)
    except FileNotFoundError:
        raise NotFound("Stored file is missing.") from None
    if not path.exists():
        raise NotFound("Stored file is missing.")
    # Inline, never a download: the clinician views it in the browser's own viewer.
    return FileResponse(path, media_type=row.mime_type, filename=row.filename, content_disposition_type="inline")


@router.post("/{case_id}/prescreen", response_model=PatientCaseResponse)
async def prescreen(case_id: uuid.UUID, principal: PatientPrincipal, db: Session = Depends(get_db)):
    """Rules -> routing -> briefing. Ends at NEEDS_REVIEW."""
    rate_limits.enforce("case.prescreen", principal.user_id)
    case = case_for_principal(db, case_id, principal, allow_clinician=False)
    session = case_repo.session_for(db, case)
    if session.consent_status != "GRANTED":
        raise Forbidden("Consent must be granted before pre-screening.")
    if session.status not in PRESCREENABLE:
        raise Conflict(f"Pre-screening cannot run while the case is {session.status}.")
    db.close()  # workflow steps open their own sessions
    await workflow_jobs.run_now("prescreen", case_id)
    return serializers.patient_case_detail(db, case_repo.case_or_404(db, case_id))


@router.post("/{case_id}/consultation-notes", response_model=ConsultationNoteResponse, status_code=201)
def add_consultation_note(
    case_id: uuid.UUID,
    payload: ConsultationNoteRequest,
    principal: ClinicianPrincipal,
    db: Session = Depends(get_db),
):
    rate_limits.enforce("clinician.verify", principal.user_id)
    require_hms_identity(principal, payload.doctor_username)
    note = consultation_service.record_note(
        db,
        case_for_principal(db, case_id, principal, allow_patient=False),
        payload,
    )
    return serializers.note_out(note)


@router.post("/{case_id}/referrals", response_model=CaseDetailResponse, status_code=201)
def refer_patient(
    case_id: uuid.UUID,
    payload: ReferralRequest,
    principal: ClinicianPrincipal,
    db: Session = Depends(get_db),
):
    """Refer the patient on to another department: opens a linked visit there, booked with the
    asked-for (or earliest free) doctor. Signed with the referring doctor's HMS login."""
    rate_limits.enforce("clinician.verify", principal.user_id)
    require_hms_identity(principal, payload.doctor_username)
    case = case_for_principal(db, case_id, principal, allow_patient=False)
    identity = verify_clinician(payload.doctor_username, payload.doctor_password)
    referral_service.create(db, case, referral_service.ReferralInput(
        to_department_id=payload.to_department_id, to_doctor_id=payload.to_doctor_id,
        reason=payload.reason, question=payload.question, urgency=payload.urgency,
    ), identity)
    return serializers.case_detail(db, case_repo.case_or_404(db, case_id))


@router.post("/{case_id}/finalize", response_model=CaseDetailResponse)
async def finalize(
    case_id: uuid.UUID,
    payload: FinalizeRequest,
    principal: ClinicianPrincipal,
    db: Session = Depends(get_db),
):
    """Hard gate: clinician approval + recorded notes + a verified clinician identity
    (this endpoint triggers HMS writes)."""
    rate_limits.enforce("clinician.verify", principal.user_id)
    require_hms_identity(principal, payload.finalizer_username)
    case = case_for_principal(db, case_id, principal, allow_patient=False)
    consultation_service.assert_finalizable(db, case)
    identity = await verify_clinician_async(payload.finalizer_username, payload.finalizer_password)
    db.close()
    await workflow_jobs.run_now(
        "finalize",
        case_id,
        payload={"finalizer_id": identity.id, "finalizer_name": identity.name},
    )
    return serializers.case_detail(db, case_repo.case_or_404(db, case_id))


@router.post("/{case_id}/assistant", response_model=DoctorAssistantResponse)
async def doctor_assistant_chat(
    case_id: uuid.UUID,
    payload: DoctorAssistantRequest,
    principal: ClinicianPrincipal,
    db: Session = Depends(get_db),
):
    """A clinical assistant for the doctor working this case - discussion only, never a write
    to the record. Not gated behind review/approval: available at any point in the case."""
    rate_limits.enforce("doctor.assistant", principal.user_id)
    case = case_for_principal(db, case_id, principal, allow_patient=False)
    try:
        reply = await doctor_assistant_service.chat(
            db, case.id, _clinician_actor(principal), payload.doctor_context, payload.message,
        )
    except AgentUnavailable as exc:
        raise ServiceUnavailable("The assistant is unavailable right now.") from exc
    return DoctorAssistantResponse(reply=reply)


def _clinician_actor(principal: CurrentPrincipal) -> str:
    return f"clinician:{principal.hms_username or principal.user_id}"


@router.post("/{case_id}/ai-diagnosis", response_model=SummaryResponse)
async def regenerate_ai_diagnosis(case_id: uuid.UUID, principal: ClinicianPrincipal, db: Session = Depends(get_db)):
    """Draft a fresh AI differential from everything on the case now (new notes, reports).
    Decision support only: it never changes priority, routing or anything the patient sees."""
    rate_limits.enforce("doctor.ai_diagnosis", principal.user_id)
    case = case_for_principal(db, case_id, principal, allow_patient=False)
    try:
        summary = await ai_diagnosis_service.generate(db, case.id, _clinician_actor(principal))
    except AgentUnavailable as exc:
        raise ServiceUnavailable("The AI diagnosis is unavailable right now.") from exc
    return serializers.summary_out(summary)


@router.post("/{case_id}/report/draft")
async def draft_report(case_id: uuid.UUID, principal: ClinicianPrincipal, db: Session = Depends(get_db)) -> dict[str, str]:
    """An AI first draft of the consultation report template, returned to the doctor's form.
    Nothing is saved until the doctor signs the consultation."""
    rate_limits.enforce("doctor.ai_diagnosis", principal.user_id)
    case = case_for_principal(db, case_id, principal, allow_patient=False)
    try:
        return await report_service.draft(db, case.id, _clinician_actor(principal))
    except AgentUnavailable as exc:
        raise ServiceUnavailable("The report draft is unavailable right now.") from exc


@router.post("/{case_id}/report/assistant")
async def report_assistant(
    case_id: uuid.UUID, payload: ReportAssistantRequest, principal: ClinicianPrincipal, db: Session = Depends(get_db),
) -> dict:
    """Proposed edits to the report the doctor is writing; the doctor applies or discards each."""
    rate_limits.enforce("doctor.assistant", principal.user_id)
    case = case_for_principal(db, case_id, principal, allow_patient=False)
    try:
        return await report_service.propose_edit(db, case.id, payload.sections, payload.instruction, _clinician_actor(principal))
    except AgentUnavailable as exc:
        raise ServiceUnavailable("The report assistant is unavailable right now.") from exc


@router.post("/{case_id}/ai-diagnosis/differentials", response_model=SummaryResponse)
def add_ai_diagnosis(
    case_id: uuid.UUID, payload: AIDiagnosisAddRequest, principal: ClinicianPrincipal, db: Session = Depends(get_db),
):
    """The doctor adds a diagnosis they picked from an assistant reply to the differential."""
    case = case_for_principal(db, case_id, principal, allow_patient=False)
    summary = ai_diagnosis_service.add(
        db, case.id, payload.condition, payload.likelihood, payload.supporting, _clinician_actor(principal),
    )
    return serializers.summary_out(summary)


@router.post("/{case_id}/ai-diagnosis/proposed")
async def proposed_diagnoses(
    case_id: uuid.UUID, payload: AIDiagnosisExtractRequest, principal: ClinicianPrincipal, db: Session = Depends(get_db),
) -> list[dict]:
    """The diagnoses an assistant reply puts forward, so the doctor picks real conditions rather
    than copying advice into the differential. Nothing is saved here."""
    rate_limits.enforce("doctor.assistant", principal.user_id)
    case_for_principal(db, case_id, principal, allow_patient=False)
    try:
        return await ai_diagnosis_service.proposed_in(payload.reply)
    except AgentUnavailable as exc:
        raise ServiceUnavailable("Could not read diagnoses from that reply right now.") from exc


@router.post("/{case_id}/ai-diagnosis/decisions", response_model=SummaryResponse)
def decide_ai_diagnosis(
    case_id: uuid.UUID, payload: AIDiagnosisDecisionRequest, principal: ClinicianPrincipal, db: Session = Depends(get_db),
):
    """The doctor accepts, rewords or dismisses one suggestion. Audited; only accepted or
    edited ones are offered for the consultation form."""
    case = case_for_principal(db, case_id, principal, allow_patient=False)
    summary = ai_diagnosis_service.decide(
        db, case.id, payload.index, payload.decision, payload.text, _clinician_actor(principal),
        expected_condition=payload.condition,
    )
    return serializers.summary_out(summary)
