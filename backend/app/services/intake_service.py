"""Patient intake: session lifecycle, the one-shot identity form, and the adaptive
clinical question loop.

Two steps, in order:
1. `submit_identity_form` - name/age/gender/contact_preference, submitted at once (plain
   form UX, nothing to ask one at a time about).
2. `process_turn` - the clinical fields (reason_for_visit, symptom, duration, history,
   medications, allergies), asked one at a time by the LLM. It is an async generator so
   the reply can be streamed; the `done` frame is the record, the `token` frames are
   transport.

Both steps write through the same session/case rows and the same fact/entry tables; only
the *required field subset* each one is scored against differs (see
app/services/case_repo.py::missing_identity_fields / missing_clinical_fields).
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents import (
    AgentUnavailable,
    answer_guard,
    clinical_interviewer,
    fact_extractor,
    patient_assistant,
    question_planner,
)
from app.agents.question_planner import PlannerContext
from app.agents.schemas import ExtractedFact, ExtractionResult, QuestionResponse
from app.core.config import settings
from app.core.errors import Conflict, Forbidden
from app.core.tracing import case_trace
from app.db import utcnow
from app.domain import intake_fields, triage_engine
from app.domain.demographics import age_from_birth_date
from app.domain.lifecycle import TERMINAL, CaseStatus
from app.integrations.hms import get_hms
from app.integrations.hms.schemas import PatientRegistration
from app.models import (
    AllergyMedication,
    ApplicationUser,
    AuditEvent,
    CaseOwner,
    ClinicalSummary,
    IntakeMessage,
    IntakeSession,
    PatientCase,
    PatientFact,
)
from app.models.facts import SOURCE_HMS
from app.schemas.requests import IdentityFormRequest
from app.schemas.responses import MessageResponse, StopQuestionsResponse, TranscriptMessage, TurnEvent
from app.services import (
    assistant_tools,
    audit,
    case_repo,
    emergency_service,
    hospital_config,
    intake_completion,
    lifecycle,
    triage_rules,
    visit_history,
)

logger = logging.getLogger(__name__)

MAX_ASSISTANT_QUESTIONS = 18
# The focused history after the required fields (clinical_interviewer) is capped by
# settings.INTAKE_MAX_FOCUSED_QUESTIONS: enough for a doctor's differential without turning intake
# into an interrogation. The patient may stop it earlier (stop_questions, services/intake_completion).
MAX_FACT_CHARS = 220

CLOSING = (
    "Thank you - that is everything I need. I am passing your answers to the care team now, "
    "and a clinician will review them before anything else happens."
)
CLOSING_STOPPED = (
    "Thank you, I have stopped the questions here and passed your answers to the care team. "
    "Your doctor will ask anything else they need at your visit."
)
CLOSING_WITH_GAPS = (
    "Thank you - I will pass on what you have told me. Anything still missing will be picked up "
    "by the clinician who reviews your case."
)
# Consecutive turns the model could not understand before intake closes with what it has, so a
# patient is never stuck on "try again" while the model is down.
MAX_FAILED_TURNS = 3
CLOSING_ASSISTANT_DOWN = (
    "Sorry, the assistant is having trouble right now, so I will stop the questions here and pass on "
    "what you have told me. The clinician who reviews your case will ask about anything still missing."
)
GREETING = (
    "Hello, I am the clinic's intake assistant. Tell me what brings you in today, in your own words. "
    "I will ask a few short questions and a clinician will review everything before any decision is made."
)
OUT_OF_SCOPE = "I cannot help with that request because it is outside healthcare, your intake, and this clinic."
RESTRICTED_HEALTHCARE = (
    "I can explain health information and your uploaded reports, but I cannot diagnose you, prescribe or change "
    "treatment or dosage, decide urgency, make bookings or routing decisions, or change your medical record. "
    "I can still explain possible causes in general or help you prepare questions for your clinician."
)
EMERGENCY_GUIDANCE = (
    "I cannot safely assess an emergency in chat. If you may be experiencing a life-threatening emergency, "
    "contact local emergency services now."
)
def emergency_stop() -> str:
    """Written by code, never by a model: what a patient whose answers matched a red-flag rule is
    told, the moment it matches. No priority, rule or diagnosis is named."""
    ambulance = hospital_config.ambulance_number()
    emergency = hospital_config.emergency_number()
    return (
        f"**This may be a medical emergency. Call an ambulance now on {ambulance}** "
        f"(or {emergency}).\n\n"
        "- Do not wait for an appointment and do not drive yourself.\n"
        "- If you can, have someone stay with you until help arrives.\n\n"
        "I have stopped the questions and passed everything you told me to the care team."
    )


REFERENCE_UNAVAILABLE = (
    "I cannot answer that reliably because the supporting report or clinic information is not available right now."
)
ASSISTANT_UNAVAILABLE = (
    "I cannot answer that reliably because the healthcare assistant is unavailable right now. Please try again."
)
SAFE_ANSWER_UNAVAILABLE = (
    "I could not provide a safe, reliable answer to that question. Please rephrase it or ask your clinician."
)
UNDERSTANDING_UNAVAILABLE = (
    "I could not process that message because the healthcare assistant is unavailable right now. Please try again."
)


@dataclass(frozen=True)
class TurnExtraction:
    result: ExtractionResult | None
    facts_added: int = 0
    entries_added: int = 0


# --- session ---------------------------------------------------------------

def active_session(db: Session, owner_user_id: uuid.UUID) -> tuple[IntakeSession, PatientCase] | None:
    cutoff = utcnow() - timedelta(minutes=settings.SESSION_TIMEOUT_MINUTES)
    last_message_at = (
        select(func.max(IntakeMessage.created_at))
        .where(IntakeMessage.session_id == IntakeSession.id)
        .correlate(IntakeSession)
        .scalar_subquery()
    )
    last_activity_at = func.coalesce(last_message_at, IntakeSession.started_at, IntakeSession.created_at)
    return (
        db.query(IntakeSession, PatientCase)
        .join(PatientCase, PatientCase.session_id == IntakeSession.id)
        .join(CaseOwner, CaseOwner.case_id == PatientCase.id)
        .filter(
            CaseOwner.user_id == owner_user_id,
            PatientCase.hospital_id == hospital_config.active_id(),
            IntakeSession.status.in_([CaseStatus.CREATED, CaseStatus.INGESTING]),
            last_activity_at >= cutoff,
        )
        .order_by(IntakeSession.created_at.desc())
        .first()
    )


def start_session(
    db: Session, owner_user_id: uuid.UUID, visit_type: str = "new", follow_up_of: uuid.UUID | None = None,
) -> tuple[IntakeSession, PatientCase]:
    owner = db.query(ApplicationUser).filter(ApplicationUser.id == owner_user_id).with_for_update().one()
    active = active_session(db, owner_user_id)
    if active is not None:
        return active
    parent = visit_history.parent_for(db, owner_user_id, follow_up_of) if follow_up_of else None
    session = IntakeSession(status=CaseStatus.CREATED, started_at=utcnow(), channel="web")
    db.add(session)
    db.flush()

    # A returning patient keeps the hospital record their first visit registered; without it a
    # self-registered account (no Keycloak claim) would create a duplicate record every visit.
    mrn = owner.hms_patient_id or case_repo.last_linked_hms_patient_id(db, owner_user_id)
    case = PatientCase(
        session_id=session.id,
        hms_patient_id=mrn,
        hospital_id=hospital_config.active_id(),
        visit_type="follow_up" if parent else "new",
        follow_up_of=parent.id if parent else None,
    )
    db.add(case)
    db.flush()
    db.add(CaseOwner(case_id=case.id, user_id=owner_user_id))

    audit.record(db, case.id, "patient", "intake.session_started",
                 {"channel": "web", "hms_linked": bool(mrn), "visit_type": case.visit_type,
                  "follow_up_of": str(parent.id) if parent else None})
    db.commit()
    return session, case

def record_consent(db: Session, session: IntakeSession, case: PatientCase, granted: bool) -> IntakeSession:
    if session.consent_status != "PENDING":
        raise Conflict(f"Consent has already been recorded as {session.consent_status}.")
    session.consent_status = "GRANTED" if granted else "DECLINED"
    audit.record(db, case.id, "patient", "consent.recorded", {"granted": granted})
    if granted:
        lifecycle.transition(db, session, CaseStatus.INGESTING, "patient", case.id)
    else:
        lifecycle.transition(db, session, CaseStatus.REJECTED, "patient", case.id)
    db.commit()
    if granted:
        identity_from_profile(db, session, case)
    return session


def _identity_submitted(db: Session, case: PatientCase) -> bool:
    return db.query(AuditEvent.id).filter(
        AuditEvent.case_id == case.id, AuditEvent.action == "intake.identity_submitted"
    ).first() is not None


def _write_identity(
    db: Session, session: IntakeSession, case: PatientCase, transcript_text: str,
    name: str, birth_date: date, gender: str, contact_preference: str,
) -> int:
    turn_index = case_repo.next_turn_index(db, session.id)
    db.add(IntakeMessage(session_id=session.id, role="patient", content=transcript_text, turn_index=turn_index))
    for kind, value in (
        ("name", name),
        ("age", str(age_from_birth_date(birth_date, utcnow().date()))),
        ("gender", gender),
        ("contact_preference", contact_preference),
    ):
        value = value.strip()[:MAX_FACT_CHARS]
        if value:
            db.add(PatientFact(case_id=case.id, kind=kind, value=value, source_turn=turn_index))
    return turn_index


def identity_from_profile(db: Session, session: IntakeSession, case: PatientCase) -> bool:
    """A registered patient is not asked who they are again: the identity step is filled from
    their hospital record (their profile, which they edit on the Profile tab). Falls back to the
    form - returns False - when there is no record, the HMS is unreachable, or the record lacks
    a required identity field."""
    if not case.hms_patient_id or _identity_submitted(db, case):
        return False
    try:
        patient = get_hms().get_patient(case.hms_patient_id)
    except Exception as exc:  # noqa: BLE001 - any HMS failure just means the form is shown
        logger.warning("Profile lookup failed (%s); identity form shown", type(exc).__name__)
        return False
    if patient is None or not patient.name or not patient.birth_date or not patient.sex:
        return False
    preference = patient.contact_preference or ("email" if patient.email and not patient.phone else "phone")
    detail = patient.email if preference == "email" else patient.phone
    contact = f"{preference} ({detail.strip()})" if detail else preference
    transcript_text = (
        f"Name: {patient.name}\nDate of birth: {patient.birth_date.isoformat()}\nGender: {patient.sex}\n"
        f"Contact preference: {contact}\n(From the patient's profile.)"
    )
    turn_index = _write_identity(db, session, case, transcript_text, patient.name, patient.birth_date, patient.sex, contact)
    audit.record(db, case.id, "system:intake", "intake.identity_submitted", {"turn_index": turn_index, "from_profile": True})
    db.commit()
    if case_repo.missing_identity_fields(db, case.id):
        logger.info("Profile lacks a required identity field for case %s; form still needed", case.id)
    return True


def _guard_open(db: Session, session: IntakeSession, case: PatientCase) -> None:
    """Consent granted, session not terminal/closed/expired. Shared by the identity form and the chat turn loop."""
    if session.consent_status != "GRANTED":
        raise Forbidden("Consent must be granted before intake can proceed.")
    if session.status in TERMINAL:
        raise Conflict(f"This session is {session.status.lower()}.")
    if session.status not in {CaseStatus.INGESTING, CaseStatus.CREATED}:
        raise Conflict("Intake is closed for this case - it is already being reviewed.")
    latest_message_at = (
        db.query(IntakeMessage.created_at)
        .filter(IntakeMessage.session_id == session.id)
        .order_by(IntakeMessage.created_at.desc())
        .limit(1)
        .scalar()
    )
    last_activity_at = latest_message_at or session.started_at
    if last_activity_at is not None and utcnow() - last_activity_at > timedelta(minutes=settings.SESSION_TIMEOUT_MINUTES):
        already_audited = (
            db.query(AuditEvent.id)
            .filter(AuditEvent.case_id == case.id, AuditEvent.action == "session.expired")
            .first()
        )
        if not already_audited:
            audit.record(
                db, case.id, "system:session_timeout", "session.expired",
                {"status": session.status, "timeout_minutes": settings.SESSION_TIMEOUT_MINUTES},
            )
            db.commit()
        raise Conflict(
            f"This intake session has been inactive for more than {settings.SESSION_TIMEOUT_MINUTES} minutes "
            "and can no longer accept answers. Please start a new session."
        )


# --- step 1: identity form ---------------------------------------------------------------

def _identity_transcript_text(payload: IdentityFormRequest) -> str:
    return (
        f"Name: {payload.name}\n"
        f"Date of birth: {payload.birth_date.isoformat()}\n"
        f"Gender: {payload.gender}\n"
        f"Phone: {payload.phone or 'Not provided'}\n"
        f"Email: {payload.email or 'Not provided'}\n"
        f"Address: {payload.address_line1}, {payload.city}, {payload.state}, {payload.postal_code}, {payload.country}\n"
        f"Contact preference: {payload.contact_preference}"
    )


def submit_identity_form(db: Session, session: IntakeSession, case: PatientCase, payload: IdentityFormRequest) -> None:
    """Writes the identity fields as facts. Does not raise on an empty required value - the
    caller (api layer) checks case_repo.missing_identity_fields() afterward and 422s the same
    way the old one-shot form did."""
    _guard_open(db, session, case)
    if _identity_submitted(db, case):
        raise Conflict("Identity details have already been submitted for this intake.")

    # Patient matching happens before this point in the UI. An explicit linked MRN updates
    # that record; otherwise OpenEMR creates one and returns its identifier for this case.
    registered = get_hms().register_patient(
        case.hms_patient_id,
        PatientRegistration(
            name=payload.name.strip(), birth_date=payload.birth_date, gender=payload.gender.strip(),
            phone=payload.phone.strip() if payload.phone else None, email=payload.email.strip() if payload.email else None,
            address_line1=payload.address_line1.strip(), address_line2=payload.address_line2.strip() if payload.address_line2 else None,
            city=payload.city.strip(), state=payload.state.strip(), postal_code=payload.postal_code.strip(),
            country=payload.country.strip(), contact_preference=payload.contact_preference.strip(),
        ),
    )
    case.hms_patient_id = registered.mrn

    contact_detail = payload.email if payload.contact_preference == "email" else payload.phone
    contact_preference_value = (
        f"{payload.contact_preference} ({contact_detail.strip()})" if contact_detail else payload.contact_preference
    )
    turn_index = _write_identity(
        db, session, case, _identity_transcript_text(payload),
        payload.name, payload.birth_date, payload.gender, contact_preference_value,
    )

    db.commit()

    audit.record(db, case.id, "system:intake", "intake.identity_submitted", {"turn_index": turn_index})
    audit.record(db, case.id, "system:hms_sync", "patient.created_or_updated", {"mrn": registered.mrn})
    db.commit()


# --- step 2: the clinical turn loop -----------------------------------------------------

def _last_asked_question(db: Session, session: IntakeSession) -> IntakeMessage | None:
    return (
        db.query(IntakeMessage)
        .filter(
            IntakeMessage.session_id == session.id,
            IntakeMessage.role == "assistant",
            IntakeMessage.asks_field.isnot(None),
        )
        .order_by(IntakeMessage.turn_index.desc())
        .first()
    )


def _settle_last_question(
    db: Session,
    case: PatientCase,
    asked: IntakeMessage | None,
    response: QuestionResponse | None,
    turn_index: int,
) -> None:
    """Close the previous field only when the turn-understanding result says it was answered."""
    if asked is None or asked.asks_field not in case_repo.missing_clinical_fields(db, case.id):
        return
    value = intake_fields.sentinel_for(response)
    if value is None:
        return
    field = asked.asks_field
    if field in intake_fields.ENTRY_FIELDS:
        db.add(AllergyMedication(case_id=case.id, kind=field, name=value, source_turn=turn_index))
    else:
        db.add(PatientFact(case_id=case.id, kind=field, value=value, source_turn=turn_index))
    db.commit()


def _close_unasked(db: Session, case: PatientCase, turn_index: int) -> list[str]:
    """Intake is ending with required fields still open: close each with NOT_ASKED so the case
    passes the completeness gate and reaches a clinician (pre-screening still lists them as not
    collected). Returns the fields closed."""
    open_fields = case_repo.missing_clinical_fields(db, case.id)
    for field in open_fields:
        if field in intake_fields.ENTRY_FIELDS:
            db.add(AllergyMedication(case_id=case.id, kind=field, name=intake_fields.NOT_ASKED, source_turn=turn_index))
        else:
            db.add(PatientFact(case_id=case.id, kind=field, value=intake_fields.NOT_ASKED, source_turn=turn_index))
    return open_fields


def _failed_streak(db: Session, session: IntakeSession) -> int:
    """How many of the latest assistant turns in a row were 'could not process that message'."""
    streak = 0
    for m in reversed([m for m in case_repo.messages(db, session.id) if m.role == "assistant"]):
        if m.content != UNDERSTANDING_UNAVAILABLE:
            break
        streak += 1
    return streak


def _clinic_term(proposed: str, vocabulary: list[str]) -> str:
    """Keep the label only when it is a term the clinic actually configured.

    A term the model invented would fire a triage rule nobody wrote, so an unrecognised
    one is dropped rather than stored.
    """
    term = proposed.strip().lower()
    return next((known for known in vocabulary if known.lower() == term), "")


async def _extract_and_store(
    db: Session,
    case: PatientCase,
    message: str,
    turn_index: int,
    is_opening: bool,
    asked: IntakeMessage | None,
    transcript: list[dict[str, str]],
) -> TurnExtraction:
    """`is_opening` is true for the patient's first CLINICAL statement - not necessarily
    turn_index 0, since the identity form now takes turn_index 0. It is computed from
    whether any assistant question has been asked yet, not from the raw index."""
    vocabulary = hospital_config.clinic_vocabulary()
    try:
        result = await fact_extractor.extract(
            message,
            asked.asks_field if asked else None,
            asked.content if asked else None,
            transcript,
            vocabulary,
        )
    except AgentUnavailable as exc:
        logger.warning("Extraction unavailable on turn %s (%s)", turn_index, type(exc).__name__)
        return TurnExtraction(result=None)

    existing = {(f.kind, f.value.strip().lower()) for f in case_repo.facts(db, case.id)}
    existing_entries = {(e.kind, e.name.strip().lower()) for e in case_repo.entries(db, case.id)}
    facts = list(result.facts)

    # A reported opening symptom is also the reason for seeking care; unrelated text is never promoted.
    if (
        is_opening
        and not any(f.kind == "reason_for_visit" for f in facts)
        and not any(k == "reason_for_visit" for k, _ in existing)
    ):
        symptom = next((fact for fact in facts if fact.kind == "symptom"), None)
        if symptom:
            facts.insert(0, ExtractedFact(
                kind="reason_for_visit", value=symptom.value, normalized=symptom.normalized, confidence=symptom.confidence,
            ))
    # reason_for_visit is not capped to one entry: a later, distinct statement is treated as a
    # correction - PatientFact rows stay append-only, but callers show the latest one per kind
    # (see case_repo.captured_fields), so a correction is what the patient and the record see.
    added = 0
    for fact in facts:
        value = fact.value.strip()[:MAX_FACT_CHARS]
        if not value or (fact.kind, value.lower()) in existing:
            continue
        db.add(PatientFact(
            case_id=case.id, kind=fact.kind, value=value, normalized=_clinic_term(fact.normalized, vocabulary),
            source_turn=turn_index, confidence=fact.confidence,
        ))
        existing.add((fact.kind, value.lower()))
        added += 1

    added_entries = 0
    for entry in result.allergies_medications:
        name = entry.name.strip()
        if not name or (entry.kind, name.lower()) in existing_entries:
            continue
        db.add(AllergyMedication(case_id=case.id, kind=entry.kind, name=name, reaction_or_dose=entry.reaction_or_dose.strip() or None, source_turn=turn_index))
        existing_entries.add((entry.kind, name.lower()))
        added_entries += 1

    db.commit()
    return TurnExtraction(result=result, facts_added=added, entries_added=added_entries)


def _on_file(db: Session, case_id: uuid.UUID) -> list[str]:
    lines = [f"{f.kind}: {f.value}" + (" (hospital record)" if f.source == SOURCE_HMS else "") for f in case_repo.facts(db, case_id)]
    lines += [f"{e.kind}: {e.name}" + (" (hospital record)" if e.source == SOURCE_HMS else "") for e in case_repo.entries(db, case_id)]
    return lines


def _transcript(db: Session, session_id: uuid.UUID) -> list[TranscriptMessage]:
    return [TranscriptMessage(role=m.role, content=m.content, turn_index=m.turn_index) for m in case_repo.messages(db, session_id)]


async def _streamed(run: Callable[[Callable[[str], None]], Awaitable[str]]) -> AsyncIterator[tuple[str, str]]:
    """Forward agent tokens, then yield its complete text."""
    tokens: asyncio.Queue[str | None] = asyncio.Queue()
    task = asyncio.create_task(run(tokens.put_nowait))
    task.add_done_callback(lambda _: tokens.put_nowait(None))
    try:
        while (chunk := await tokens.get()) is not None:
            yield "token", chunk
        yield "text", await task
    except BaseException:
        task.cancel()
        raise


def _clinical_transcript(db: Session, session_id: uuid.UUID) -> list[dict[str, str]]:
    return [
        {"role": message.role, "content": message.content}
        for message in case_repo.messages(db, session_id)
        if message.turn_index > 0
    ]


def _bounded_reply(text: str, asks_field: str | None, outstanding: list[str]) -> str:
    if asks_field:
        ctx = PlannerContext(field=asks_field, outstanding=outstanding, transcript=[])
        return f"{text} {question_planner.fallback_question(ctx)}"
    closing = CLOSING if not outstanding else CLOSING_WITH_GAPS
    return f"{text} {closing}"


async def _answer_patient_question(
    db: Session,
    session: IntakeSession,
    case: PatientCase,
    extraction: ExtractionResult,
    asks_field: str | None,
    outstanding: list[str],
    complete: bool,
) -> tuple[str, str]:
    scope = extraction.question_scope
    if scope == "out_of_scope":
        return _bounded_reply(OUT_OF_SCOPE, asks_field, outstanding), "scope"
    if scope == "restricted_healthcare":
        return _bounded_reply(RESTRICTED_HEALTHCARE, asks_field, outstanding), "scope"
    if scope == "urgent_safety":
        return _bounded_reply(EMERGENCY_GUIDANCE, asks_field, outstanding), "safety"
    if scope not in {"personal_record", "clinic", "general_health"}:
        return _bounded_reply(UNDERSTANDING_UNAVAILABLE, asks_field, outstanding), "scope"

    reference = await assistant_tools.resolve(db, case.id, scope, extraction.health_topic)
    if reference is None:
        return _bounded_reply(REFERENCE_UNAVAILABLE, asks_field, outstanding), "unavailable"

    question = extraction.patient_question or ""
    asks_for = intake_fields.FIELD_PROMPTS.get(asks_field, asks_field) if asks_field else None
    transcript = _clinical_transcript(db, session.id)
    try:
        reply = await patient_assistant.answer(question, reference, transcript, asks_for)
        review = await answer_guard.check(scope, question, reference, reply)
    except AgentUnavailable as exc:
        logger.warning("Patient answer unavailable (%s)", type(exc).__name__)
        return _bounded_reply(ASSISTANT_UNAVAILABLE, asks_field, outstanding), "fallback"

    if review.decision == "block":
        return _bounded_reply(SAFE_ANSWER_UNAVAILABLE, asks_field, outstanding), "guard"
    if complete:
        closing = CLOSING if not outstanding else CLOSING_WITH_GAPS
        reply = f"{reply} {closing}"
    return reply, f"assistant:{scope}"


def _red_flag(db: Session, case: PatientCase, turn_index: int) -> list[str] | None:
    """Run the clinic's rules over what the patient has said so far; a red-flag (emergency) rule
    stops the interview. The rules decide, not the model, and only the flag is kept here -
    pre-screening still records the priority and evidence as for any case."""
    if case.emergency_flagged_at is not None:
        return None
    outcome = triage_engine.evaluate(
        case_repo.facts(db, case.id), case_repo.clinical_entries(db, case.id),
        triage_rules.active_rules(db, case.hospital_id),
    )
    if not outcome.emergency:
        return None
    emergency_service.flag(db, case, "system:intake", outcome.rule_codes)
    audit.record(db, case.id, "system:intake", "intake.emergency_flagged",
                 {"turn_index": turn_index, "rule_codes": outcome.rule_codes})
    db.commit()
    return outcome.rule_codes


async def process_turn(db: Session, session: IntakeSession, case: PatientCase, content: str) -> AsyncIterator[TurnEvent]:
    """Every agent run of one turn under a single trace; the turn itself is `_process_turn`."""
    with case_trace("intake.turn", case.id):
        async for event in _process_turn(db, session, case, content):
            yield event


async def _process_turn(db: Session, session: IntakeSession, case: PatientCase, content: str) -> AsyncIterator[TurnEvent]:
    """One turn of the clinical conversation. Requires the identity form to already be
    submitted - not enforced here (that would need an extra query on every turn); the caller
    only opens the chat UI once the identity step reports nothing missing."""
    _guard_open(db, session, case)
    missing_identity = case_repo.missing_identity_fields(db, case.id)
    if missing_identity:
        raise Conflict(f"Complete the identity form before clinical intake ({', '.join(missing_identity)} missing).")

    started = time.perf_counter()
    asked = _last_asked_question(db, session)
    is_opening = asked is None
    turn_index = case_repo.next_turn_index(db, session.id)
    transcript = _clinical_transcript(db, session.id)
    db.add(IntakeMessage(session_id=session.id, role="patient", content=content, turn_index=turn_index))
    db.commit()

    turn = await _extract_and_store(db, case, content, turn_index, is_opening, asked, transcript)
    extraction = turn.result
    question = extraction.patient_question if extraction else None
    _settle_last_question(
        db,
        case,
        asked,
        extraction.current_question_response if extraction else None,
        turn_index,
    )

    emergency = _red_flag(db, case, turn_index)
    outstanding = case_repo.missing_clinical_fields(db, case.id)
    assistant_turns = [m for m in case_repo.messages(db, session.id) if m.role == "assistant" and m.asks_field is not None]
    asked_so_far = len(assistant_turns)
    focused_asked = sum(1 for m in assistant_turns if m.asks_field == intake_fields.FOCUSED_FIELD)
    # Required fields first; then the focused history, until the interviewer says the doctor
    # has enough or the cap is reached.
    max_focused = settings.INTAKE_MAX_FOCUSED_QUESTIONS
    focused_open = not outstanding and focused_asked < max_focused and asked_so_far < MAX_ASSISTANT_QUESTIONS
    asks_field: str | None = None
    ended_by: intake_completion.EndedBy | None = None  # what closed intake, when this turn does
    planner_mode = "code"
    reply_streamed = False

    if emergency is not None:
        reply, complete, planner_mode, ended_by = emergency_stop(), True, "emergency", "emergency"
    elif extraction is None and _failed_streak(db, session) + 1 >= MAX_FAILED_TURNS:
        reply, complete, planner_mode, ended_by = CLOSING_ASSISTANT_DOWN, True, "fallback", "assistant_down"
    elif extraction is None:
        reply, complete, planner_mode = UNDERSTANDING_UNAVAILABLE, False, "fallback"
        yield TurnEvent(type="token", text=reply)
        reply_streamed = True
    elif question:
        complete = (not outstanding and not focused_open) or asked_so_far >= MAX_ASSISTANT_QUESTIONS
        ended_by = "question_cap" if complete else None
        asks_field = None if complete else (outstanding[0] if outstanding else intake_fields.FOCUSED_FIELD)
        reply, planner_mode = await _answer_patient_question(
            db, session, case, extraction, asks_field, outstanding, complete
        )
        yield TurnEvent(type="token", text=reply)
        reply_streamed = True
    else:
        # A pending prescription's candidates are asked about once, even for a hospital config
        # that does not require the `medication` field and even after an earlier prescription's
        # candidates were already answered - independent of the required-field loop below.
        pending_meds = case_repo.pending_medication_candidates(db, case.id)
        force_medication = bool(pending_meds) and "medication" not in outstanding
        if not outstanding and not force_medication and focused_open:
            try:
                nxt = await clinical_interviewer.next_question(
                    case_repo.transcript(db, session.id), _on_file(db, case.id), focused_asked, max_focused,
                    visit_history.context_text(prev) if (prev := visit_history.previous_visit(db, case)) else None,
                )
            except AgentUnavailable as exc:
                logger.warning("Clinical interviewer unavailable (%s); closing intake", type(exc).__name__)
                nxt = None
            if nxt is not None and not nxt.done and nxt.question.strip():
                reply, complete, planner_mode = nxt.question.strip(), False, "interviewer"
                asks_field = intake_fields.FOCUSED_FIELD
                yield TurnEvent(type="token", text=reply)
                reply_streamed = True
            else:
                reply, complete = CLOSING, True
                ended_by = "assistant_down" if nxt is None else "interviewer_done"
        elif not outstanding and not force_medication:
            # The focused history already used its cap (or the chat its backstop).
            reply, complete, ended_by = CLOSING, True, "question_cap"
        elif asked_so_far >= MAX_ASSISTANT_QUESTIONS:
            reply, complete, ended_by = CLOSING_WITH_GAPS, True, "question_cap"
        else:
            asks_field = "medication" if force_medication else outstanding[0]
            complete = False
            if asks_field == "medication" and pending_meds:
                # Mark every attachment's candidates as surfaced now that the confirm
                # question is actually about to be asked, so it isn't asked again.
                for a in case_repo.attachments(db, case.id):
                    if a.extracted_medications and not a.medication_candidates_confirmed:
                        a.medication_candidates_confirmed = True
            ctx = PlannerContext(
                field=asks_field,
                outstanding=outstanding,
                transcript=case_repo.transcript(db, session.id),
                on_file=_on_file(db, case.id),
                patient_name=case_repo.demographics(db, case.id).get("name"),
                medication_candidates=pending_meds if asks_field == "medication" else [],
                previous_visit=(visit_history.context_text(prev) if (prev := visit_history.previous_visit(db, case)) else None),
            )
            try:
                async for kind, text in _streamed(lambda emit: question_planner.plan(ctx, emit)):
                    if kind == "token":
                        reply_streamed = True
                        yield TurnEvent(type="token", text=text)
                    else:
                        reply, planner_mode = text, "llm"
            except AgentUnavailable as exc:
                # Whatever was streamed is replaced client-side by the `done` frame.
                logger.warning("Planner unavailable (%s)", type(exc).__name__)
                reply = question_planner.fallback_question(ctx)
                planner_mode = "fallback"
                yield TurnEvent(type="token", text=reply)
                reply_streamed = True

    # Whatever ended intake (question cap, model down), a case that closes with fields open must
    # still reach a clinician: the completeness gate would otherwise hold it forever.
    # `outstanding` stays as it was: the patient's checklist still shows those fields as not collected.
    unasked = _close_unasked(db, case, turn_index) if complete and emergency is None else []
    if complete:
        intake_completion.record(db, case, ended_by=ended_by or "fields_complete", asked=asked_so_far, focused=focused_asked)
    if complete and not reply_streamed:
        yield TurnEvent(type="token", text=reply)
    if emergency is not None:
        # After the patient has the ambulance advice on screen, never before it.
        await asyncio.to_thread(emergency_service.record_in_hms, db, case, "system:intake", emergency)

    db.add(IntakeMessage(session_id=session.id, role="assistant", content=reply, turn_index=turn_index + 1, asks_field=asks_field))
    audit.record(
        db, case.id, "system:intake", "intake.turn_processed",
        {
            "turn_index": turn_index,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            "extraction": {
                "facts": turn.facts_added,
                "entries": turn.entries_added,
                "mode": "llm" if extraction else "fallback",
                "response": extraction.current_question_response if extraction else None,
                "has_question": bool(question),
                "question_scope": extraction.question_scope if extraction else None,
            },
            "planner": planner_mode,
            "asks_field": asks_field,
            "intake_complete": complete,
            "closed_unasked": unasked,
        },
    )
    db.commit()

    yield TurnEvent(
        type="done",
        response=MessageResponse(
            session_id=str(session.id),
            case_id=str(case.id),
            turn_index=turn_index,
            reply=reply,
            asks_field=asks_field,
            missing_fields=outstanding,
            intake_complete=complete,
            transcript=_transcript(db, session.id),
            captured_fields=case_repo.captured_for_display(db, case.id),
            # The reply just written counts as a question asked.
            can_stop_questions=(
                not complete and asks_field == intake_fields.FOCUSED_FIELD
                and asked_so_far + 1 >= settings.INTAKE_STOP_OFFER_AFTER
            ),
        ),
    )


MAX_PATIENT_TOPICS = 3
MAX_DOCTOR_TOPICS = 6


async def stop_questions(db: Session, session: IntakeSession, case: PatientCase, confirm: bool) -> StopQuestionsResponse:
    """The patient asks to stop the focused history. The AI first checks whether what was gathered is
    enough for the doctor: if so (or once the patient confirms after a warning) intake closes like any
    other close and pre-screening can start; otherwise the warning is returned and intake stays open.
    The patient can always go on - the warning never blocks. Never touches triage or routing."""
    _guard_open(db, session, case)
    if not intake_completion.stop_available(db, session, case):
        raise Conflict("The questions cannot be stopped right now.")
    turn_index = case_repo.next_turn_index(db, session.id)
    assessment = _cached_stop_check(db, case.id, turn_index)
    if assessment is None:
        with case_trace("intake.stop_check", case.id):
            assessment = await _check_history(db, session, case)
        db.add(ClinicalSummary(case_id=case.id, kind=intake_completion.CHECK_KIND,
                               sections={**assessment, "turn_index": turn_index}, generated_by=assessment["mode"]))
        audit.record(db, case.id, "system:intake", "intake.stop_assessed", {
            "turn_index": turn_index, "verdict": assessment["verdict"], "mode": assessment["mode"],
            "missing_count": len(assessment["missing_for_doctor"]), "red_flags_unscreened": assessment["red_flags_unscreened"],
        })
        db.commit()

    warn = assessment["verdict"] != "enough"
    if warn and not confirm:
        return _stop_response("warning", assessment)

    asked, focused = intake_completion.question_counts(db, session.id)
    db.add(IntakeMessage(session_id=session.id, role="assistant", content=CLOSING_STOPPED, turn_index=turn_index, asks_field=None))
    intake_completion.record(db, case, ended_by="patient_stopped", asked=asked, focused=focused,
                             assessment=assessment, warned=warn, bypassed=warn and confirm)
    audit.record(db, case.id, "patient", "intake.stopped_early", {
        "turn_index": turn_index, "questions_asked": asked, "focused_questions": focused,
        "verdict": assessment["verdict"], "warned": warn, "bypassed": warn and confirm,
    })
    db.commit()
    return _stop_response("stopped", assessment, MessageResponse(
        session_id=str(session.id), case_id=str(case.id), turn_index=turn_index, reply=CLOSING_STOPPED,
        asks_field=None, missing_fields=case_repo.missing_clinical_fields(db, case.id), intake_complete=True,
        transcript=_transcript(db, session.id), captured_fields=case_repo.captured_for_display(db, case.id),
    ))


def _cached_stop_check(db: Session, case_id: uuid.UUID, turn_index: int) -> dict | None:
    """The check made for this same point in the conversation (nothing answered since), if any."""
    row = case_repo.summary(db, case_id, intake_completion.CHECK_KIND)
    if row is None or row.sections.get("turn_index") != turn_index:
        return None
    return {k: v for k, v in row.sections.items() if k != "turn_index"}


async def _check_history(db: Session, session: IntakeSession, case: PatientCase) -> dict:
    """The sufficiency check, inside the timeout. Model down or slow = 'unavailable', never a guess."""
    prev = visit_history.previous_visit(db, case)
    try:
        result = await asyncio.wait_for(
            clinical_interviewer.assess_sufficiency(
                case_repo.transcript(db, session.id), _on_file(db, case.id),
                visit_history.context_text(prev) if prev else None,
            ),
            settings.INTAKE_STOP_ASSESS_TIMEOUT_S,
        )
    except (AgentUnavailable, TimeoutError) as exc:
        logger.warning("History sufficiency check unavailable (%s)", type(exc).__name__)
        return dict(intake_completion.UNAVAILABLE)
    return {
        "verdict": result.verdict, "mode": "llm",
        "missing_for_doctor": _topics(result.missing_for_doctor, MAX_DOCTOR_TOPICS, 160),
        "missing_for_patient": _topics(result.missing_for_patient, MAX_PATIENT_TOPICS, 90),
        "red_flags_unscreened": result.red_flags_unscreened,
        "rationale": result.rationale.strip()[:400],
    }


def _topics(items: list[str], limit: int, max_chars: int) -> list[str]:
    """Short, distinct, no em dashes; anything long enough to be prose rather than a topic is dropped."""
    out: list[str] = []
    for item in items:
        text = " ".join(item.replace("—", ", ").split()).strip(" .")
        if text and len(text) <= max_chars and text.lower() not in {t.lower() for t in out}:
            out.append(text)
    return out[:limit]


def _stop_response(outcome: str, assessment: dict, message: MessageResponse | None = None) -> StopQuestionsResponse:
    """What the patient may see: the verdict and the plain-language topics, never the doctor's list."""
    return StopQuestionsResponse(
        outcome=outcome, assessment=assessment["verdict"],
        missing_topics=assessment["missing_for_patient"],
        red_flags_unscreened=assessment["red_flags_unscreened"],
        emergency_number=hospital_config.emergency_number() if assessment["red_flags_unscreened"] else None,
        message=message,
    )
