"""The released consultation record as a PDF: what each copy carries, and who may download it."""

import io
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.core.config import settings
from app.core.errors import Conflict
from app.main import app
from app.security import authenticate
from app.services import report_pdf
from tests.helpers import BASE
from tests.test_authorization import _principal, _user

NOTE = NS(
    notes=(
        "Presenting complaints:\nFever x 3 days\n\nHistory of presenting illness:\nHigh grade fever, dry cough\n\n"
        "Past history:\nType 2 DM\n\nAllergies:\nPenicillin - rash\n\nCurrent medications:\nTab. Metformin 500 mg BD\n\n"
        "Examination:\nTemp 101.2 F – chest clear"
    ),
    prescription="Tab. Paracetamol 650 mg, 1-1-1 x 3 days\nSyp. Ambroxol 10 ml, 1-0-1 x 5 days",
    follow_up_instructions="Drink plenty of fluids\nFollow-up: Review after 5 days",
    tests_ordered="CBC", diagnosis="Acute viral fever", consultation_mode="in_person",
    doctor_name="Dr. Asha Rao", doctor_id="practitioner-1", referral_notes="Consider chest X-ray if persists",
    created_at=datetime(2026, 12, 2, 6, 0, tzinfo=UTC),
)


def test_sections_of_splits_the_signed_note_like_the_form():
    s = report_pdf.sections_of(NOTE)
    assert s["complaints"] == "Fever x 3 days"
    assert s["examination"] == "Temp 101.2 F – chest clear"
    assert s["advice"] == "Drink plenty of fluids"
    assert s["follow_up"] == "Review after 5 days"
    assert s["prescription"].count("\n") == 1


def _stub(monkeypatch, status: str = "COMPLETED", notes=(NOTE,)) -> NS:
    monkeypatch.setattr(report_pdf, "case_repo", NS(
        session_for=lambda db, c: NS(status=status), notes=lambda db, i: list(notes),
        latest_routing=lambda db, i: NS(department_name="General Medicine"),
        demographics=lambda db, i: {"name": "Test Patient", "age": "42", "sex": "male"},
    ))
    monkeypatch.setattr(report_pdf, "hospital_config", NS(doctor_by_id=lambda i: None, hospital=lambda: {}))
    monkeypatch.setattr(report_pdf, "effective_hospital", lambda: {"name": "Test Clinic"})
    monkeypatch.setattr(report_pdf, "letterhead", NS(path_for=lambda h: (_ for _ in ()).throw(FileNotFoundError())))
    return NS(id=uuid.uuid4(), hospital_id="demo", hms_patient_id="MRN1")


def _text(pdf: report_pdf.ReportPDF) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages)


def test_patient_copy_carries_only_the_prescription_and_advice(monkeypatch):
    case = _stub(monkeypatch)
    pdf = report_pdf.render(None, case, "patient")
    text = _text(pdf)
    assert pdf.content.startswith(b"%PDF") and pdf.filename.startswith("prescription-MRN1-")
    for expected in ("PRESCRIPTION & ADVICE", "Test Clinic", "Dr. Asha Rao", "Acute viral fever", "Paracetamol",
                     "Review after 5 days", "Allergies: Penicillin - rash"):
        assert expected in text
    for clinical in ("Fever x 3 days", "Metformin", "Temp 101.2", "Consider chest X-ray"):
        assert clinical not in text


def test_full_copy_adds_the_clinical_record_but_never_notes_for_other_doctors(monkeypatch):
    case = _stub(monkeypatch)
    text = _text(report_pdf.render(None, case, "full"))
    for expected in ("OPD CONSULTATION RECORD", "Fever x 3 days", "Metformin", "Temp 101.2 F - chest clear", "Paracetamol"):
        assert expected in text
    assert "Consider chest X-ray" not in text


@pytest.mark.parametrize("status", ["NEEDS_REVIEW", "REVIEWED"])
def test_unreleased_visit_has_no_pdf(monkeypatch, status):
    case = _stub(monkeypatch, status=status)
    with pytest.raises(Conflict):
        report_pdf.render(None, case, "patient")


def test_pdf_routes_are_role_scoped_and_wait_for_release():
    owner_id, stranger_id = uuid.uuid4(), uuid.uuid4()
    _user(owner_id)
    _user(stranger_id)
    client = TestClient(app)
    try:
        app.dependency_overrides[authenticate] = lambda: _principal(owner_id, "patient")
        case_id = client.post(f"{BASE}/intake-sessions", json={}).json()["case_id"]
        assert client.get(f"{BASE}/cases/{case_id}/patient-report.pdf").status_code == 409
        # A patient never reaches the clinician route, so never the full record.
        assert client.get(f"{BASE}/cases/{case_id}/report.pdf?copy=full").status_code == 403

        app.dependency_overrides[authenticate] = lambda: _principal(stranger_id, "patient")
        assert client.get(f"{BASE}/cases/{case_id}/patient-report.pdf").status_code == 404

        app.dependency_overrides[authenticate] = lambda: _principal(uuid.uuid4(), "clinician", clinic_id="other-clinic")
        assert client.get(f"{BASE}/cases/{case_id}/report.pdf").status_code == 404

        app.dependency_overrides[authenticate] = lambda: _principal(
            uuid.uuid4(), "clinician", clinic_id=settings.DEFAULT_HOSPITAL_ID
        )
        assert client.get(f"{BASE}/cases/{case_id}/report.pdf").status_code == 409
        assert client.get(f"{BASE}/cases/{case_id}/patient-report.pdf").status_code == 403
    finally:
        app.dependency_overrides.pop(authenticate, None)
        client.close()
