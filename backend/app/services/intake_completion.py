"""How a visit's intake ended, and when the patient may stop the focused history themselves.

Every intake that closes writes one `ClinicalSummary(kind="intake_completion")`: what ended it
(interviewer satisfied, question cap, patient stop, assistant down, emergency), how many questions
were asked, and - for a patient stop - the AI's check of whether the history was enough, whether
the patient was warned and whether they chose to go on anyway. It is clinician-facing decision
support: shown on the AI Diagnosis tab and fed to the clinician agents as labelled context, never
read by `triage_engine` or routing, never a `PatientFact`, never on the patient projection.

The stop is offered only during the focused history (the clinic's required fields are already in),
once `INTAKE_STOP_OFFER_AFTER` questions have been asked in the chat. The check itself and the
closing turn live in `intake_service.stop_questions`.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.core.config import settings
from app.domain import intake_fields
from app.domain.lifecycle import CaseStatus
from app.models import ClinicalSummary, IntakeSession, PatientCase
from app.services import case_repo

KIND = "intake_completion"
# The latest stop check, kept so a confirmed stop reuses it instead of asking the model again.
CHECK_KIND = "intake_stop_check"

EndedBy = Literal["interviewer_done", "question_cap", "patient_stopped", "assistant_down", "emergency", "fields_complete"]
ENDED_BY_LABELS: dict[str, str] = {
    "interviewer_done": "The AI interviewer judged the history enough for the doctor",
    "question_cap": "The question limit was reached",
    "patient_stopped": "The patient stopped the questions",
    "assistant_down": "The assistant was unavailable, so intake closed with what it had",
    "emergency": "A red-flag rule matched and intake stopped with emergency advice",
    "fields_complete": "The clinic's required questions were answered",
}
UNAVAILABLE: dict[str, Any] = {
    "verdict": "unavailable", "mode": "unavailable", "missing_for_doctor": [], "missing_for_patient": [],
    "red_flags_unscreened": False, "rationale": "",
}


def question_counts(db: Session, session_id: uuid.UUID) -> tuple[int, int]:
    """(questions asked in the chat, of which focused-history questions)."""
    asked = [m for m in case_repo.messages(db, session_id) if m.role == "assistant" and m.asks_field is not None]
    return len(asked), sum(1 for m in asked if m.asks_field == intake_fields.FOCUSED_FIELD)


def latest(db: Session, case_id: uuid.UUID) -> ClinicalSummary | None:
    return case_repo.summary(db, case_id, KIND)


def stop_available(db: Session, session: IntakeSession, case: PatientCase) -> bool:
    """The patient is being asked a focused-history question and enough questions have been asked."""
    if case.emergency_flagged_at is not None or session.status not in {CaseStatus.CREATED, CaseStatus.INGESTING}:
        return False
    if latest(db, case.id) is not None:
        return False
    last = next((m for m in reversed(case_repo.messages(db, session.id)) if m.role == "assistant"), None)
    if last is None or last.asks_field != intake_fields.FOCUSED_FIELD:
        return False
    return question_counts(db, session.id)[0] >= settings.INTAKE_STOP_OFFER_AFTER


def record(
    db: Session, case: PatientCase, *, ended_by: EndedBy, asked: int, focused: int,
    assessment: dict[str, Any] | None = None, warned: bool = False, bypassed: bool = False,
) -> ClinicalSummary:
    row = ClinicalSummary(
        case_id=case.id, kind=KIND,
        sections={
            "ended_by": ended_by, "label": ENDED_BY_LABELS[ended_by],
            "questions_asked": asked, "focused_questions": focused,
            "max_focused_questions": settings.INTAKE_MAX_FOCUSED_QUESTIONS,
            "stop_offer_after": settings.INTAKE_STOP_OFFER_AFTER,
            "assessment": assessment, "warned": warned, "bypassed": bypassed,
        },
        missing_information=list((assessment or {}).get("missing_for_doctor") or []),
        generated_by="llm" if assessment and assessment.get("mode") == "llm" else "code",
    )
    db.add(row)
    return row


def context_text(row: ClinicalSummary | None) -> str | None:
    """One labelled block for the clinician agents (case_context) - how complete the history is."""
    if row is None:
        return None
    s = row.sections
    lines = [f"How the history was taken: {s['label']} after {s['questions_asked']} questions "
             f"({s['focused_questions']} focused history)."]
    a = s.get("assessment")
    if s["ended_by"] == "patient_stopped" and a:
        if a.get("verdict") == "unavailable":
            lines.append("The AI could not check whether the history was enough when the patient stopped.")
        else:
            lines.append(f"AI check when the patient stopped: history {a['verdict']}. {a.get('rationale', '')}".strip())
        if a.get("missing_for_doctor"):
            lines.append("Not yet asked, to cover at the consultation: " + "; ".join(a["missing_for_doctor"]) + ".")
        if a.get("red_flags_unscreened"):
            lines.append("Warning signs for this complaint were not screened during intake.")
        if s.get("bypassed"):
            lines.append("The patient was told more information may be needed and chose to continue to booking.")
    return "\n".join(lines)
