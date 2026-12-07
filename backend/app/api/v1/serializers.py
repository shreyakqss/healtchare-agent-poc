"""ORM rows -> response models. One place, so every endpoint agrees on shape."""

from __future__ import annotations

import dataclasses
import logging
import uuid
from collections import defaultdict

import httpx
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.domain import intake_fields, scheduling
from app.integrations.hms import get_hms
from app.models import (
    AllergyMedication,
    AuditEvent,
    CareTask,
    ClinicalReview,
    ClinicalSummary,
    ConsultationNote,
    IntakeSession,
    MedicalAttachment,
    PatientCase,
    PatientFact,
    Referral,
    RoutingRecommendation,
    TriageResult,
    TriageRule,
)
from app.schemas.responses import (
    ActiveIntakeResponse,
    AssistantMessageResponse,
    AttachmentResponse,
    AuditEventResponse,
    CareTaskResponse,
    CaseDetailResponse,
    CaseListItem,
    ConsultationNoteResponse,
    DiscrepancyResponse,
    EmergencyAdviceResponse,
    EntryResponse,
    FactResponse,
    PatientCaseResponse,
    PatientRoutingResponse,
    PatientVisitItem,
    PreviousVisitResponse,
    ReferralResponse,
    ReviewResponse,
    RoutingResponse,
    SessionResponse,
    SlotResponse,
    SummaryResponse,
    TranscriptMessage,
    TriageResponse,
    WeeklyHoursResponse,
)
from app.services import (
    appointment_service,
    case_repo,
    doctor_assistant_service,
    hospital_config,
    intake_completion,
    letterhead,
    referral_service,
    slot_hold_service,
    visit_history,
)

logger = logging.getLogger(__name__)


def session_out(db: Session, session: IntakeSession, case: PatientCase) -> SessionResponse:
    return SessionResponse(
        session_id=str(session.id), case_id=str(case.id), status=session.status,
        consent_status=session.consent_status, demographics=case_repo.demographics(db, case.id),
        hms_linked=bool(case.hms_patient_id),
        # Fields closed as "Not asked" stay unticked on the patient's checklist.
        missing_fields=case_repo.missing_fields(db, case.id) + case_repo.unasked_fields(db, case.id),
        captured_fields=case_repo.captured_for_display(db, case.id),
        required_attachment_kinds=hospital_config.required_attachment_kinds(),
        pending_attachment_kinds=case_repo.pending_attachment_kinds(db, case.id),
        past_attachments=[attachment_out(a) for a in case_repo.past_attachments(db, case.id)],
        identity_complete=_identity_done(db, case),
        visit_type=case.visit_type,
        previous_visit=previous_visit_out(visit_history.previous_visit(db, case)),
        can_stop_questions=intake_completion.stop_available(db, session, case),
    )


def _intake_completion(db: Session, case: PatientCase) -> ClinicalSummary | None:
    """A referred visit has no intake of its own: it is the referring visit's."""
    if (row := intake_completion.latest(db, case.id)) is not None:
        return row
    referral = referral_service.incoming(db, case.id)
    return intake_completion.latest(db, referral.source_case_id) if referral else None


def _identity_done(db: Session, case: PatientCase) -> bool:
    return db.query(AuditEvent.id).filter(
        AuditEvent.case_id == case.id, AuditEvent.action == "intake.identity_submitted"
    ).first() is not None and not case_repo.missing_identity_fields(db, case.id)


def attachment_out(a: MedicalAttachment) -> AttachmentResponse:
    return AttachmentResponse(
        id=str(a.id), case_id=str(a.case_id), kind=a.kind, filename=a.filename, mime_type=a.mime_type, size_bytes=a.size_bytes,
        has_text=bool(a.extracted_text), extracted_text=a.extracted_text,
        extracted_medications=list(a.extracted_medications or []), uploaded_by=a.uploaded_by, created_at=a.created_at,
    )


def active_intake_out(db: Session, session: IntakeSession, case: PatientCase) -> ActiveIntakeResponse:
    messages = case_repo.messages(db, session.id)
    identity_complete = not case_repo.missing_identity_fields(db, case.id)
    if identity_complete and messages:
        messages = messages[1:]
    completed_turn = (
        db.query(AuditEvent)
        .filter(AuditEvent.case_id == case.id, AuditEvent.action == "intake.turn_processed")
        .order_by(AuditEvent.created_at.desc())
        .first()
    )
    base = session_out(db, session, case)
    return ActiveIntakeResponse(
        **{**base.model_dump(), "identity_complete": identity_complete},
        # Every close since intake_completion existed leaves a record (a patient stop has no turn event).
        intake_complete=intake_completion.latest(db, case.id) is not None
        or bool(completed_turn and completed_turn.payload.get("intake_complete")),
        transcript=[
            TranscriptMessage(role=message.role, content=message.content, turn_index=message.turn_index)
            for message in messages
        ],
        attachments=[attachment_out(attachment) for attachment in case_repo.attachments(db, case.id)],
        skipped_attachment_kinds=sorted(case_repo.skipped_attachment_kinds(db, case.id)),
    )


def previous_visit_out(visit: visit_history.PreviousVisit | None) -> PreviousVisitResponse | None:
    return PreviousVisitResponse(**dataclasses.asdict(visit)) if visit else None


def triage_out(db: Session, t: TriageResult | None) -> TriageResponse | None:
    if t is None:
        return None
    rule_ids = []
    for value in t.rule_ids or []:
        try:
            rule_ids.append(uuid.UUID(str(value)))
        except (TypeError, ValueError):
            continue
    rows = db.query(TriageRule).filter(TriageRule.id.in_(rule_ids)).all() if rule_ids else []
    by_id = {row.id: row for row in rows}
    rules = [by_id[rule_id] for rule_id in rule_ids if rule_id in by_id]
    return TriageResponse(
        priority=t.priority, rule_codes=list(t.rule_codes or []),
        rules=[{"code": r.code, "priority": r.priority, "action": r.action, "explanation": r.explanation, "version": r.version} for r in rules],
        warnings=list(t.warnings or []), evidence=list(t.evidence or []), created_at=t.created_at,
    )


def routing_out(r: RoutingRecommendation | None) -> RoutingResponse | None:
    if r is None:
        return None
    return RoutingResponse(
        department_id=r.department_id, department_name=r.department_name, doctor_id=r.doctor_id, doctor_name=r.doctor_name,
        appointment_type_id=r.appointment_type_id, appointment_type_label=r.appointment_type_label, rationale=r.rationale,
        matched_keywords=list(r.matched_keywords or []),
        suggested_slot=SlotResponse(**r.suggested_slot) if r.suggested_slot else None,
        slot_options=[SlotResponse(**s) for s in (r.slot_options or [])],
        selected_slot_id=r.selected_slot_id,
    )


def patient_routing_out(db: Session, case: PatientCase, r: RoutingRecommendation | None) -> PatientRoutingResponse | None:
    """Times are the live list across the department's doctors (appointment_service.patient_options),
    times other patients hold included but flagged `taken` so the picker greys them out, and the
    selection is whichever time the case actually holds - the default included - so the picker
    never highlights another. `doctor_choice` says whether the patient may pick the doctor; why
    not (urgency, or an approved case) is not said, as the priority stays off the patient view."""
    if r is None:
        return None
    slots, doctor_choice = appointment_service.patient_options(db, case, r)
    passed = appointment_service.passed_booking(case, r) is not None
    # A routing-time default that has gone by is never offered (slot_hold_service.live_options).
    suggested = r.suggested_slot if r.suggested_slot and not slot_hold_service.has_passed(r.suggested_slot) else None
    return PatientRoutingResponse(
        department_id=r.department_id, department_name=r.department_name, doctor_id=r.doctor_id, doctor_name=r.doctor_name,
        appointment_type_id=r.appointment_type_id, appointment_type_label=r.appointment_type_label,
        suggested_slot=SlotResponse(**suggested) if suggested else None,
        slot_options=[SlotResponse(**s) for s in slots],
        selected_slot_id=slot_hold_service.current_slot_id(r),
        doctor_choice=doctor_choice,
        slot_confirmed=case.hms_appointment_id is not None,
        slot_passed=passed,
        doctor_hours=[WeeklyHoursResponse(**h.model_dump()) for h in _doctor_hours(r.doctor_id)],
        hours_by_doctor={
            pid: [WeeklyHoursResponse(**h.model_dump()) for h in _doctor_hours(pid)]
            for pid in dict.fromkeys(s["practitioner_id"] for s in slots if s.get("practitioner_id"))
        },
    )


def _doctor_hours(doctor_id: str | None) -> list:
    """Display-only, so an HMS that cannot answer just means no hours shown."""
    if not doctor_id:
        return []
    try:
        return get_hms().office_hours(doctor_id)
    except httpx.HTTPError as exc:
        logger.warning("doctor hours unavailable (%s)", type(exc).__name__)
        return []


def summary_out(s: ClinicalSummary | None) -> SummaryResponse | None:
    if s is None:
        return None
    return SummaryResponse(
        id=str(s.id), kind=s.kind, sections=s.sections or {}, evidence=list(s.evidence or []),
        missing_information=list(s.missing_information or []), generated_by=s.generated_by, created_at=s.created_at,
    )


def review_out(r: ClinicalReview | None) -> ReviewResponse | None:
    if r is None:
        return None
    return ReviewResponse(
        id=str(r.id), decision=r.decision, reviewer_id=r.reviewer_id, reviewer_role=r.reviewer_role,
        edits=r.edits or {}, comment=r.comment, created_at=r.created_at,
    )


def note_out(n: ConsultationNote) -> ConsultationNoteResponse:
    # n.doctor_id is the verified hospital-system identity (an OpenEMR Practitioner UUID),
    # not a local hospital_config.yaml doctor id, so n.doctor_name (captured at write-time)
    # is the name to show; the YAML lookup is kept only as a fallback for a ConsultationNote
    # row written before doctor_name existed.
    doctor = hospital_config.doctor_by_id(n.doctor_id)
    display_name = n.doctor_name or (doctor["name"] if doctor else None)
    return ConsultationNoteResponse(
        id=str(n.id), doctor_id=n.doctor_id, doctor_name=display_name,
        consultation_mode=n.consultation_mode, notes=n.notes, prescription=n.prescription,
        follow_up_instructions=n.follow_up_instructions, tests_ordered=n.tests_ordered, referral_notes=n.referral_notes,
        patient_report=n.patient_report, diagnosis=n.diagnosis, created_at=n.created_at,
    )


def task_out(t: CareTask) -> CareTaskResponse:
    return CareTaskResponse(
        id=str(t.id), task_type=t.task_type, status=t.status, priority=t.priority, payload=t.payload or {},
        hms_reference=t.hms_reference, notes=t.notes, created_at=t.created_at,
    )


def discrepancy_out(d) -> DiscrepancyResponse:
    return DiscrepancyResponse(
        id=str(d.id), field_or_topic=d.field_or_topic, patient_stated=d.patient_stated, document_says=d.document_says,
        source_kind=d.source_kind, attachment_id=str(d.attachment_id) if d.attachment_id else None,
        severity=d.severity, requested_document_kind=d.requested_document_kind, generated_by=d.generated_by,
        created_at=d.created_at,
    )


def audit_out(e: AuditEvent) -> AuditEventResponse:
    return AuditEventResponse(id=str(e.id), actor=e.actor, action=e.action, payload=e.payload or {}, created_at=e.created_at)


def referral_out(db: Session, r: Referral | None, with_source: bool = False) -> ReferralResponse | None:
    if r is None:
        return None
    return ReferralResponse(
        source_report=referral_service.source_report(db, r) if with_source else None,
        id=str(r.id), source_case_id=str(r.source_case_id), case_id=str(r.case_id),
        from_doctor_name=r.from_doctor_name, from_department_name=r.from_department_name,
        to_department_id=r.to_department_id, to_department_name=r.to_department_name,
        to_doctor_name=r.to_doctor_name, reason=r.reason, question=r.question, urgency=r.urgency,
        hms_recorded=bool(r.hms_reference), created_at=r.created_at, **referral_service.state(db, r),
    )


def _referred_by(db: Session, case_ids: list[uuid.UUID]) -> dict[uuid.UUID, str | None]:
    """"Dr X, General Medicine" per referred visit - who referred, never why."""
    if not case_ids:
        return {}
    rows = db.query(Referral).filter(Referral.case_id.in_(case_ids)).all()
    return {r.case_id: referral_service.referred_by(r) for r in rows}


def case_detail(db: Session, case: PatientCase) -> CaseDetailResponse:
    session = case_repo.session_for(db, case)
    return CaseDetailResponse(
        case_id=str(case.id), session_id=str(case.session_id), status=session.status,
        consent_status=session.consent_status, channel=session.channel, hospital_id=case.hospital_id,
        demographics=case_repo.demographics(db, case.id), hms_patient_id=case.hms_patient_id,
        emergency_flagged_at=case.emergency_flagged_at,
        transcript=[TranscriptMessage(role=m.role, content=m.content, turn_index=m.turn_index) for m in case_repo.messages(db, session.id)],
        facts=[FactResponse(id=str(f.id), kind=f.kind, value=f.value, source=f.source, source_turn=f.source_turn, confidence=f.confidence)
               for f in case_repo.facts(db, case.id)],
        allergies_medications=[EntryResponse(id=str(e.id), kind=e.kind, name=e.name, reaction_or_dose=e.reaction_or_dose, source=e.source, source_turn=e.source_turn)
                               for e in case_repo.entries(db, case.id)],
        attachments=[attachment_out(a) for a in case_repo.attachments(db, case.id)],
        missing_fields=case_repo.missing_fields(db, case.id) + case_repo.unasked_fields(db, case.id),
        required_attachment_kinds=hospital_config.required_attachment_kinds(),
        pending_attachment_kinds=case_repo.pending_attachment_kinds(db, case.id),
        triage=triage_out(db, case_repo.latest_triage(db, case.id)),
        routing=routing_out(case_repo.latest_routing(db, case.id)),
        discrepancies=[discrepancy_out(d) for d in case_repo.discrepancies(db, case.id)],
        prescreening_summary=summary_out(case_repo.summary(db, case.id, "prescreening")),
        ai_diagnosis=summary_out(case_repo.summary(db, case.id, "ai_diagnosis")),
        file_reads=summary_out(case_repo.summary(db, case.id, "file_reads")),
        intake_completion=summary_out(_intake_completion(db, case)),
        report_draft=summary_out(case_repo.summary(db, case.id, "report_draft")),
        assistant_messages=[AssistantMessageResponse(role=m.role, content=m.content, author_id=m.author_id, created_at=m.created_at)
                            for m in doctor_assistant_service.history(db, case.id)],
        visit_type=case.visit_type,
        previous_visit=previous_visit_out(visit_history.previous_visit(db, case)),
        referral=referral_out(db, referral_service.incoming(db, case.id), with_source=True),
        referrals_made=[referral_out(db, r) for r in referral_service.outgoing(db, case.id)],
        review=review_out(case_repo.latest_review(db, case.id)),
        consultation_notes=[note_out(n) for n in case_repo.notes(db, case.id)],
        final_summary=summary_out(case_repo.summary(db, case.id, "final_visit")),
        care_tasks=[task_out(t) for t in case_repo.tasks(db, case.id)],
        created_at=case.created_at,
    )


def patient_case_detail(db: Session, case: PatientCase) -> PatientCaseResponse:
    session = case_repo.session_for(db, case)
    review = case_repo.latest_review(db, case.id)
    final_summary = case_repo.summary(db, case.id, "final_visit") if session.status == "COMPLETED" else None
    notes = case_repo.notes(db, case.id) if final_summary else []
    tasks = case_repo.tasks(db, case.id) if final_summary else []
    return PatientCaseResponse(
        case_id=str(case.id),
        status=session.status,
        review_decision=review.decision if review else None,
        emergency=emergency_advice(case),
        # Shown as soon as it exists (not gated on approval) so the patient can pick a
        # slot from the advisory routing while a clinician still reviews the case.
        # Uses the trimmed patient projection - rationale/matched_keywords are rule evidence.
        routing=patient_routing_out(db, case, case_repo.latest_routing(db, case.id)),
        final_summary=final_summary.sections if final_summary else None,
        consultation_mode=notes[-1].consultation_mode if notes else None,
        appointment_reference=tasks[0].hms_reference if tasks else None,
        has_letterhead=letterhead.exists(case.hospital_id),
        referred_by=referral_service.referred_by(referral_service.incoming(db, case.id)),
        created_at=case.created_at,
    )


def emergency_advice(case: PatientCase) -> EmergencyAdviceResponse | None:
    if case.emergency_flagged_at is None:
        return None
    return EmergencyAdviceResponse(
        ambulance_number=hospital_config.ambulance_number(),
        emergency_number=hospital_config.emergency_number(),
        flagged_at=case.emergency_flagged_at,
    )


HIDDEN_STATUSES = {"REJECTED"}


def listed[T: (CaseListItem, PatientVisitItem)](items: list[T]) -> list[T]:
    """What the lists (worklist, calendar, past patients, admin directory, My visits) show:
    rejected cases are closed and kept only for the record and audit, never listed. The case
    itself stays readable by its id."""
    return [i for i in items if i.status not in HIDDEN_STATUSES]


def _follow_up_fields(db: Session, case: PatientCase, cache: dict) -> dict:
    if case.visit_type != "follow_up" or case.follow_up_of is None:
        return {}
    if case.follow_up_of not in cache:
        parent = db.get(PatientCase, case.follow_up_of)
        cache[case.follow_up_of] = visit_history.summarize(db, parent) if parent else None
    prev = cache[case.follow_up_of]
    if prev is None:
        return {}
    first = next((x.strip() for x in (prev.diagnosis or "").splitlines() if x.strip()), None)
    return {"follow_up_of": prev.case_id, "follow_up_title": first or prev.complaint, "follow_up_at": prev.visit_at}


def patient_case_list(db: Session, cases: list[PatientCase]) -> list[PatientVisitItem]:
    if not cases:
        return []
    case_ids = [case.id for case in cases]
    sessions = {
        row.id: row
        for row in db.query(IntakeSession).filter(IntakeSession.id.in_([case.session_id for case in cases])).all()
    }
    routing = {
        row.case_id: row
        for row in (
            db.query(RoutingRecommendation)
            .filter(RoutingRecommendation.case_id.in_(case_ids))
            .order_by(RoutingRecommendation.case_id, RoutingRecommendation.created_at.desc())
            .distinct(RoutingRecommendation.case_id)
            .all()
        )
    }
    reviews = {
        row.case_id: row
        for row in (
            db.query(ClinicalReview)
            .filter(ClinicalReview.case_id.in_(case_ids))
            .order_by(ClinicalReview.case_id, ClinicalReview.created_at.desc())
            .distinct(ClinicalReview.case_id)
            .all()
        )
    }
    updated = dict(
        db.query(AuditEvent.case_id, func.max(AuditEvent.created_at))
        .filter(AuditEvent.case_id.in_(case_ids))
        .group_by(AuditEvent.case_id)
        .all()
    )
    parents: dict[uuid.UUID, visit_history.PreviousVisit] = {}
    referred = _referred_by(db, case_ids)
    items = []
    for case in cases:
        session = sessions[case.session_id]
        case_routing = routing.get(case.id)
        review = reviews.get(case.id)
        # Shown as soon as the case is routed: the patient booked this doctor themselves, so
        # nothing about it waits for the clinician's review.
        items.append(
            PatientVisitItem(
                case_id=str(case.id),
                status=session.status,
                review_decision=review.decision if review else None,
                visit_type=case.visit_type,
                complaint=visit_history.complaint(db, case.id),
                **_follow_up_fields(db, case, parents),
                department_name=case_routing.department_name if case_routing else None,
                doctor_name=case_routing.doctor_name if case_routing else None,
                referred_by=referred.get(case.id),
                created_at=case.created_at,
                updated_at=updated.get(case.id),
            )
        )
    return items


def case_list(db: Session, cases: list[PatientCase] | None = None) -> list[CaseListItem]:
    items = []
    rows = cases if cases is not None else db.query(PatientCase).order_by(PatientCase.created_at.desc()).all()
    if not rows:
        return items
    case_ids = [case.id for case in rows]
    sessions = {
        row.id: row
        for row in db.query(IntakeSession).filter(IntakeSession.id.in_([case.session_id for case in rows])).all()
    }

    def latest(model):
        return {
            row.case_id: row
            for row in (
                db.query(model)
                .filter(model.case_id.in_(case_ids))
                .order_by(model.case_id, model.created_at.desc())
                .distinct(model.case_id)
                .all()
            )
        }

    triage = latest(TriageResult)
    routing = latest(RoutingRecommendation)
    reviews = latest(ClinicalReview)
    tasks = latest(CareTask)
    facts_by_case = defaultdict(list)
    for fact in (
        db.query(PatientFact)
        .filter(PatientFact.case_id.in_(case_ids))
        .order_by(PatientFact.case_id, PatientFact.source_turn, PatientFact.created_at)
        .all()
    ):
        facts_by_case[fact.case_id].append(fact)
    entries_by_case = defaultdict(list)
    for entry in (
        db.query(AllergyMedication)
        .filter(AllergyMedication.case_id.in_(case_ids))
        .order_by(AllergyMedication.case_id, AllergyMedication.source_turn, AllergyMedication.created_at)
        .all()
    ):
        entries_by_case[entry.case_id].append(entry)
    updated = dict(
        db.query(AuditEvent.case_id, func.max(AuditEvent.created_at))
        .filter(AuditEvent.case_id.in_(case_ids))
        .group_by(AuditEvent.case_id)
        .all()
    )
    required_fields = hospital_config.required_intake_fields()
    referred = _referred_by(db, case_ids)
    for case in rows:
        session = sessions.get(case.session_id)
        case_triage = triage.get(case.id)
        case_routing = routing.get(case.id)
        review = reviews.get(case.id)
        task = tasks.get(case.id)
        facts = facts_by_case[case.id]
        entries = entries_by_case[case.id]
        # Joined, not just the last one: a single turn can name several problems at once
        # ("fever and body ache") as separate reason_for_visit facts - a doctor needs all of them.
        reasons = [fact.value for fact in facts if fact.kind == "reason_for_visit"]
        reason = ", ".join(dict.fromkeys(reasons)) or None
        items.append(CaseListItem(
            case_id=str(case.id), session_id=str(case.session_id), status=session.status if session else "UNKNOWN",
            visit_type=case.visit_type,
            priority=case_triage.priority if case_triage else None,
            department_id=case_routing.department_id if case_routing else None,
            department_name=case_routing.department_name if case_routing else None,
            doctor_id=case_routing.doctor_id if case_routing else None,
            doctor_name=case_routing.doctor_name if case_routing else None,
            chief_complaint=reason, demographics=case_repo.demographics_from_facts(facts), hms_patient_id=case.hms_patient_id,
            review_decision=review.decision if review else None,
            missing_count=len(intake_fields.missing_fields(required_fields, facts, entries)),
            emergency=case.emergency_flagged_at is not None,
            appointment_start=_appointment_start(case_routing, task),
            appointment_booked=case.hms_appointment_id is not None,
            referred_by=referred.get(case.id),
            created_at=case.created_at, updated_at=updated.get(case.id),
        ))
    return items


def _appointment_start(routing: RoutingRecommendation | None, task: CareTask | None) -> str | None:
    """The doctor's calendar wants one time per case: the finalized slot once a CareTask exists
    (payload["slot"], set by finalize.py from the HMS request result), else whichever slot -
    patient-picked or sequential-default - stands on the routing recommendation."""
    if task and task.payload and task.payload.get("slot"):
        start = task.payload["slot"].get("start")
        if start:
            return start
    if routing:
        chosen = scheduling.chosen_slot(routing.slot_options or [], routing.selected_slot_id, routing.suggested_slot)
        if chosen:
            return chosen.get("start")
    return None
