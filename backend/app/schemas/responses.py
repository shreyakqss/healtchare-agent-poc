from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class PreviousVisitResponse(BaseModel):
    """A completed visit as a follow-up carries it over: what the doctor signed and released."""

    case_id: str
    visit_at: datetime
    department_name: str | None = None
    doctor_id: str | None = None
    doctor_name: str | None = None
    complaint: str | None = None
    diagnosis: str | None = None
    prescription: str | None = None
    tests: str | None = None
    advice: str | None = None


class ReferralResponse(BaseModel):
    """A doctor-to-doctor referral (services/referral_service). Clinician-facing: the reason,
    question and outcome are clinical content and never on the patient projection."""

    id: str
    source_case_id: str
    case_id: str
    from_doctor_name: str
    from_department_name: str | None = None
    to_department_id: str
    to_department_name: str
    to_doctor_name: str | None = None
    reason: str
    question: str | None = None
    urgency: str
    # Read from the visit it opened: awaiting_time | booked | seen | completed | cancelled.
    status: str
    doctor_name: str | None = None  # who holds the booking now (the patient may have changed it)
    appointment_start: datetime | None = None
    # Closing the loop: the receiving doctor's signed answer, once they have signed.
    outcome_diagnosis: str | None = None
    outcome_advice: str | None = None
    outcome_by: str | None = None
    hms_recorded: bool = False
    # On the referred visit only: the referring doctor's latest signed consultation report.
    source_report: SourceReport | None = None
    created_at: datetime


class SourceReport(BaseModel):
    doctor_name: str | None = None
    signed_at: datetime
    notes: str
    diagnosis: str | None = None
    prescription: str | None = None
    tests_ordered: str | None = None
    advice: str | None = None
    notes_for_doctors: str | None = None


class SessionResponse(BaseModel):
    session_id: str
    case_id: str
    status: str
    consent_status: str
    demographics: dict[str, Any] = Field(default_factory=dict)
    hms_linked: bool = False
    missing_fields: list[str] = Field(default_factory=list)
    captured_fields: dict[str, list[str]] = Field(default_factory=dict)
    required_attachment_kinds: list[str] = Field(default_factory=list)
    pending_attachment_kinds: list[str] = Field(default_factory=list)
    past_attachments: list[AttachmentResponse] = Field(default_factory=list)
    # Step 1 done: by the form, or from a registered patient's profile when consent was given.
    identity_complete: bool = False
    visit_type: str = "new"
    previous_visit: PreviousVisitResponse | None = None
    can_stop_questions: bool = False


class TranscriptMessage(BaseModel):
    role: str
    content: str
    turn_index: int


class MessageResponse(BaseModel):
    session_id: str
    case_id: str
    turn_index: int
    reply: str
    asks_field: str | None
    missing_fields: list[str]
    intake_complete: bool
    transcript: list[TranscriptMessage]
    captured_fields: dict[str, list[str]] = Field(default_factory=dict)
    # The patient may stop the focused history now (services/intake_completion.stop_available).
    can_stop_questions: bool = False


class StopQuestionsResponse(BaseModel):
    """`stopped`: intake closed (`message` is the closing turn). `warning`: the AI judged the history
    not yet enough (or could not check) - intake is still open and the patient may confirm or go on.
    Carries only the plain-language topics; the doctor's list stays clinician-side."""

    outcome: Literal["stopped", "warning"]
    assessment: Literal["enough", "limited", "insufficient", "unavailable"]
    missing_topics: list[str] = Field(default_factory=list)
    red_flags_unscreened: bool = False
    emergency_number: str | None = None
    message: MessageResponse | None = None


class AttachmentSkipResponse(BaseModel):
    ok: bool


class TurnEvent(BaseModel):
    """One SSE frame. `token` is transport; `done` is the record."""

    type: Literal["token", "done", "error"]
    text: str | None = None
    response: MessageResponse | None = None
    status: int | None = None
    detail: str | None = None


class FactResponse(BaseModel):
    id: str
    kind: str
    value: str
    source: str
    source_turn: int
    confidence: float


class EntryResponse(BaseModel):
    id: str
    kind: str
    name: str
    reaction_or_dose: str | None
    source: str
    source_turn: int


class AttachmentResponse(BaseModel):
    id: str
    case_id: str
    kind: str
    filename: str
    mime_type: str
    size_bytes: int
    has_text: bool
    extracted_text: str | None
    # Medicine names read off an uploaded prescription (text or photo) - asked about at intake.
    extracted_medications: list[str] = Field(default_factory=list)
    uploaded_by: str
    created_at: datetime


class ActiveIntakeResponse(SessionResponse):
    intake_complete: bool
    transcript: list[TranscriptMessage] = Field(default_factory=list)
    attachments: list[AttachmentResponse] = Field(default_factory=list)
    skipped_attachment_kinds: list[str] = Field(default_factory=list)


class LinkedPatientRecord(BaseModel):
    """Prefill for the identity form when this account is linked to an existing OpenEMR
    patient (Keycloak `hms_patient_id`). The patient still confirms every field before it is
    written back - this never submits on their behalf."""

    name: str
    birth_date: date | None = None
    gender: str
    phone: str | None = None
    email: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: str | None = None
    contact_preference: str | None = None


class TriageResponse(BaseModel):
    priority: str
    rule_codes: list[str]
    rules: list[dict[str, Any]]
    warnings: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    created_at: datetime


class SlotResponse(BaseModel):
    id: str
    practitioner_id: str
    department_id: str
    start: datetime
    end: datetime
    # Another patient holds this time: shown greyed out in the patient's picker, not pickable.
    taken: bool = False
    # Whose time this is: slots span every doctor in the department. None on older routings.
    doctor_name: str | None = None
    # On a follow-up: the doctor who saw the patient at the visit it follows up (listed first).
    previous_doctor: bool = False


class DoctorAssistantResponse(BaseModel):
    reply: str


class AssistantMessageResponse(BaseModel):
    role: Literal["doctor", "assistant"]
    content: str
    author_id: str
    created_at: datetime


class RoutingResponse(BaseModel):
    department_id: str
    department_name: str
    doctor_id: str | None
    doctor_name: str | None
    appointment_type_id: str
    appointment_type_label: str
    rationale: str
    matched_keywords: list[str]
    suggested_slot: SlotResponse | None
    slot_options: list[SlotResponse]
    selected_slot_id: str | None


class WeeklyHoursResponse(BaseModel):
    days: list[str]  # mon, tue, ... sharing the hours below
    times: list[list[str]]  # [["10:00", "13:00"], ...] clinic-local


class PatientRoutingResponse(BaseModel):
    department_id: str
    department_name: str
    doctor_id: str | None
    doctor_name: str | None
    appointment_type_id: str
    appointment_type_label: str
    suggested_slot: SlotResponse | None
    slot_options: list[SlotResponse]
    selected_slot_id: str | None
    # The patient may pick which of the department's doctors to see; false for urgent or approved cases.
    doctor_choice: bool = False
    # The patient confirmed a doctor and time, so it is booked on the doctor's HMS calendar. Until
    # then the earliest one is only suggested (and held).
    slot_confirmed: bool = False
    # The booked time is in the past: shown as the visit's time, no longer changeable.
    slot_passed: bool = False
    # The doctor's weekly consulting hours from the HMS calendar; empty when it publishes none.
    doctor_hours: list[WeeklyHoursResponse] = []
    # Weekly hours of every doctor whose times are offered, by practitioner id.
    hours_by_doctor: dict[str, list[WeeklyHoursResponse]] = {}


class SummaryResponse(BaseModel):
    id: str
    kind: str
    sections: dict[str, Any]
    evidence: list[dict[str, Any]]
    missing_information: list[str]
    generated_by: str
    created_at: datetime


class ReviewResponse(BaseModel):
    id: str
    decision: str
    reviewer_id: str
    reviewer_role: str
    edits: dict[str, Any]
    comment: str | None
    created_at: datetime


class ConsultationNoteResponse(BaseModel):
    id: str
    doctor_id: str
    doctor_name: str | None
    consultation_mode: str
    notes: str
    prescription: str | None
    follow_up_instructions: str | None
    tests_ordered: str | None
    referral_notes: str | None
    patient_report: str | None
    diagnosis: str | None = None
    created_at: datetime


class CareTaskResponse(BaseModel):
    id: str
    task_type: str
    status: str
    priority: str
    payload: dict[str, Any]
    hms_reference: str | None
    notes: str | None
    created_at: datetime


class AuditEventResponse(BaseModel):
    id: str
    actor: str
    action: str
    payload: dict[str, Any]
    created_at: datetime


class DiscrepancyResponse(BaseModel):
    id: str
    field_or_topic: str
    patient_stated: str
    document_says: str
    source_kind: str
    attachment_id: str | None
    severity: str
    requested_document_kind: str | None
    generated_by: str
    created_at: datetime


class RosterDoctor(BaseModel):
    id: str
    name: str
    department_id: str
    specialty: str | None = None
    working_days: list[str] = Field(default_factory=list)
    # The clinician's hospital-system login, for pre-filling the credential prompt. `id` is a
    # practitioner record id, which the hospital system never accepts as a username.
    username: str | None = None


class RosterResponse(BaseModel):
    """Doctors a case can be routed to. `source` says whether at least one department is
    served by live HMS practitioners ("hms") or the whole list came from the YAML ("config")."""

    source: Literal["hms", "config"]
    doctors: list[RosterDoctor]


class CaseListItem(BaseModel):
    case_id: str
    session_id: str
    status: str
    visit_type: str = "new"
    priority: str | None
    department_id: str | None
    department_name: str | None
    doctor_id: str | None
    doctor_name: str | None
    chief_complaint: str | None
    demographics: dict[str, Any]
    hms_patient_id: str | None
    review_decision: str | None
    missing_count: int
    # A red-flag rule matched: the patient was told to seek emergency care now.
    emergency: bool = False
    appointment_start: datetime | None
    # The time is on the doctor's HMS calendar (the patient confirmed it), not just a default.
    appointment_booked: bool = False
    # A referred visit: "Dr X, General Medicine".
    referred_by: str | None = None
    created_at: datetime
    updated_at: datetime | None


class PastVisitItem(BaseModel):
    case_id: str
    visit_at: datetime
    status: str
    review_decision: str | None
    chief_complaint: str | None
    department_name: str | None
    doctor_id: str | None
    doctor_name: str | None


class PastPatientItem(BaseModel):
    """One patient on the doctor's "Past patients" list (services/past_patients)."""
    patient_key: str
    hms_patient_id: str | None
    name: str | None
    age: str | None
    sex: str | None
    last_visit_at: datetime
    visit_count: int
    visits: list[PastVisitItem]


class AdminPatientVisit(BaseModel):
    """Administrative facts of one visit - deliberately no clinical field."""
    status: str
    department_name: str | None
    doctor_name: str | None
    appointment_start: datetime | None
    appointment_booked: bool
    created_at: datetime


class AdminPatientItem(BaseModel):
    """One row of Admin > Patients (services/patient_directory)."""
    hms_patient_id: str
    name: str | None
    age: str | None
    sex: str | None
    visit_count: int
    visits: list[AdminPatientVisit]


class PatientVisitItem(BaseModel):
    case_id: str
    status: str
    visit_type: str = "new"
    review_decision: str | None
    department_name: str | None
    doctor_name: str | None
    created_at: datetime
    updated_at: datetime | None
    # What the patient came in with, in their words - the card's title.
    complaint: str | None = None
    # A follow-up: the visit it follows up, by its signed diagnosis (else complaint) and date.
    follow_up_of: str | None = None
    follow_up_title: str | None = None
    follow_up_at: datetime | None = None
    # A referred visit: who referred the patient ("Dr X, General Medicine") - never why.
    referred_by: str | None = None


class EmergencyAdviceResponse(BaseModel):
    """Shown to a patient whose answers matched a red-flag rule: call an ambulance now.
    Never the priority or the rule - only that this is an emergency."""
    ambulance_number: str
    emergency_number: str
    flagged_at: datetime


class PatientCaseResponse(BaseModel):
    case_id: str
    status: str
    review_decision: str | None
    emergency: EmergencyAdviceResponse | None = None
    routing: PatientRoutingResponse | None
    final_summary: dict[str, Any] | None
    consultation_mode: str | None
    appointment_reference: str | None
    has_letterhead: bool = False
    referred_by: str | None = None
    created_at: datetime


class CaseDetailResponse(BaseModel):
    case_id: str
    session_id: str
    status: str
    consent_status: str
    channel: str
    hospital_id: str
    demographics: dict[str, Any]
    hms_patient_id: str | None
    emergency_flagged_at: datetime | None = None
    transcript: list[TranscriptMessage]
    facts: list[FactResponse]
    allergies_medications: list[EntryResponse]
    attachments: list[AttachmentResponse]
    missing_fields: list[str]
    required_attachment_kinds: list[str] = Field(default_factory=list)
    pending_attachment_kinds: list[str] = Field(default_factory=list)
    triage: TriageResponse | None
    routing: RoutingResponse | None
    discrepancies: list[DiscrepancyResponse] = Field(default_factory=list)
    prescreening_summary: SummaryResponse | None
    # Clinician-facing decision support; never on the patient projection.
    ai_diagnosis: SummaryResponse | None = None
    # AI reads of uploaded images / scanned PDFs (clinician only; never on the patient projection).
    file_reads: SummaryResponse | None = None
    # How intake ended and, for a patient stop, the AI's sufficiency check (clinician only).
    intake_completion: SummaryResponse | None = None
    # AI first draft of the consultation report; the doctor's form starts from it.
    report_draft: SummaryResponse | None = None
    assistant_messages: list[AssistantMessageResponse] = Field(default_factory=list)
    visit_type: str = "new"
    # The visit a follow-up is about, with its signed diagnosis, prescription and advice.
    previous_visit: PreviousVisitResponse | None = None
    # A referred visit: the referral that opened it. The referring visit itself is readable by id.
    referral: ReferralResponse | None = None
    # Referrals this visit's doctor made to other departments, with where each one stands.
    referrals_made: list[ReferralResponse] = Field(default_factory=list)
    review: ReviewResponse | None
    consultation_notes: list[ConsultationNoteResponse]
    final_summary: SummaryResponse | None
    care_tasks: list[CareTaskResponse]
    created_at: datetime
