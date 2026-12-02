from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StartSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # "follow_up" needs `follow_up_of`: one of the patient's own completed visits.
    visit_type: Literal["new", "follow_up"] = "new"
    follow_up_of: uuid.UUID | None = None

    @model_validator(mode="after")
    def follow_up_needs_visit(self) -> StartSessionRequest:
        if (self.visit_type == "follow_up") != (self.follow_up_of is not None):
            raise ValueError("A follow-up names the visit it follows up; a new visit names none.")
        return self


class ConsentRequest(BaseModel):
    granted: bool


class IdentityFormRequest(BaseModel):
    """Step 1 of intake: who the patient is. Submitted at once, before the clinical
    conversation starts. Field names match app/domain/intake_fields.py::FIELD_SATISFIED_BY."""

    # Every required field carries min_length=1 so a blank one is a 422 from the request
    # schema, before the hospital system is asked to store it.
    name: str = Field(min_length=1, max_length=200)
    birth_date: date
    gender: str = Field(min_length=1, max_length=40)
    phone: str | None = None
    email: str | None = None
    address_line1: str = Field(min_length=1, max_length=200)
    address_line2: str | None = None
    city: str = Field(min_length=1, max_length=100)
    state: str = Field(min_length=1, max_length=100)
    postal_code: str = Field(min_length=1, max_length=20)
    country: str = Field(min_length=1, max_length=100)
    contact_preference: str = Field(min_length=1, max_length=40)

    @field_validator("birth_date")
    @classmethod
    def birth_date_must_not_be_future(cls, value: date) -> date:
        if value > datetime.now(UTC).date():
            raise ValueError("Date of birth cannot be in the future.")
        return value


class ProfileRequest(IdentityFormRequest):
    """The patient's own profile edit: the same fields as the first-visit registration,
    written to their existing hospital record."""


class StopQuestionsRequest(BaseModel):
    """Stop the focused history. `confirm` = go on after the AI's warning (the patient's choice)."""

    confirm: bool = False


class MessageRequest(BaseModel):
    """Step 2 of intake: one turn of the clinical conversation (reason for visit,
    symptoms, duration, history, medications, allergies)."""

    content: str = Field(min_length=1, max_length=4000)


class AttachmentSkipRequest(BaseModel):
    kind: str
    reason: str | None = None


class ReviewRequest(BaseModel):
    decision: Literal["approve", "edit", "reject"]
    reviewer_username: str = Field(min_length=1, max_length=64)
    reviewer_password: str = Field(min_length=1)
    edits: dict[str, Any] = Field(default_factory=dict)
    comment: str | None = None


class ConsultationNoteRequest(BaseModel):
    doctor_username: str = Field(min_length=1, max_length=64)
    doctor_password: str = Field(min_length=1)
    consultation_mode: Literal["in_person", "virtual"] = "in_person"
    notes: str = Field(min_length=1)
    prescription: str | None = None
    follow_up_instructions: str | None = None
    tests_ordered: str | None = None
    referral_notes: str | None = None
    diagnosis: str | None = None
    # Report sections still exactly as the AI wrote them when the doctor signed - audit only.
    ai_drafted_sections: list[str] = Field(default_factory=list, max_length=16)
    # The doctor's own final-draft report to the patient. Optional: when blank, the model
    # drafts the patient-facing summary from these notes at finalize time, same as before.
    patient_report: str | None = None


class ReferralRequest(BaseModel):
    """Signed like a consultation note: the referring doctor's HMS login."""

    doctor_username: str = Field(min_length=1, max_length=64)
    doctor_password: str = Field(min_length=1)
    to_department_id: str = Field(min_length=1, max_length=64)
    to_doctor_id: str | None = Field(default=None, max_length=64)
    reason: str = Field(min_length=3, max_length=2000)
    question: str | None = Field(default=None, max_length=2000)
    urgency: Literal["routine", "soon", "urgent"] = "routine"


class AppointmentSlotRequest(BaseModel):
    slot_id: str = Field(min_length=1, max_length=64)


class DoctorAssistantTurn(BaseModel):
    role: Literal["doctor", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class DoctorAssistantRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    doctor_context: str = Field(min_length=1, max_length=300)
    # Ignored: the chat is now kept server-side per case. Accepted so older clients still work.
    transcript: list[DoctorAssistantTurn] = Field(default_factory=list, max_length=20)


class ReportAssistantRequest(BaseModel):
    instruction: str = Field(min_length=1, max_length=2000)
    sections: dict[str, str] = Field(default_factory=dict)


class AIDiagnosisAddRequest(BaseModel):
    condition: str = Field(min_length=1, max_length=300)
    likelihood: Literal["high", "medium", "low"] = "medium"
    supporting: list[str] = Field(default_factory=list, max_length=10)


class AIDiagnosisExtractRequest(BaseModel):
    reply: str = Field(min_length=1, max_length=20000)


class AIDiagnosisDecisionRequest(BaseModel):
    index: int = Field(ge=0, le=20)
    decision: Literal["accept", "edit", "dismiss"]
    text: str | None = Field(default=None, max_length=300)
    # The condition the doctor saw at `index`: a stale tab or a regenerated differential is refused.
    condition: str | None = Field(default=None, max_length=300)


class FinalizeRequest(BaseModel):
    """Same clinician-credential-verification pattern as ReviewRequest/ConsultationNoteRequest -
    finalize triggers HMS writes (request_appointment, push_document) and previously ran with
    zero identity check."""

    finalizer_username: str = Field(min_length=1, max_length=64)
    finalizer_password: str = Field(min_length=1)


class NewHospitalRequest(BaseModel):
    hospital_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    yaml: str | None = None


class HospitalYamlRequest(BaseModel):
    yaml: str


class NewDoctorRequest(BaseModel):
    """Admin > Doctors > Add doctor. The hospital is never a field: it is the admin's own, and the
    NPI is generated (synthetic test data only; a real NPI is issued by CMS)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(default="Dr.", max_length=30)
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254)
    phone: str = Field(default="", max_length=30)
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=128)
    department_id: str = Field(min_length=1, max_length=100)
    specialty_code: str = Field(min_length=1, max_length=20)
    licence: str = Field(default="", max_length=60)
    days: list[str] = Field(default_factory=list)
    ranges: list[tuple[str, str]] = Field(default_factory=list)
    start_date: date
    weeks: int = Field(ge=1, le=26)

    @field_validator("username")
    @classmethod
    def username_lowercase(cls, value: str) -> str:
        return value.lower()


class ExtendHoursRequest(BaseModel):
    weeks: int = Field(ge=1, le=26)


class UpdateDoctorRequest(BaseModel):
    """Admin > Doctors > Edit. Name, NPI, username and department are fixed at onboarding, so they
    are not fields here (extra="forbid" refuses them); the specialty may change within the
    department. The password is not edited here; hours have their own requests."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(default="Dr.", max_length=30)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254)
    phone: str = Field(default="", max_length=30)
    specialty_code: str = Field(min_length=1, max_length=20)
    licence: str = Field(default="", max_length=60)


class ChangeHoursRequest(BaseModel):
    """Admin > Doctors > Edit hours: from `start_date` on, these hours replace what was published."""

    model_config = ConfigDict(extra="forbid")

    days: list[str] = Field(default_factory=list)
    ranges: list[tuple[str, str]] = Field(default_factory=list)
    start_date: date
    weeks: int = Field(ge=1, le=26)
