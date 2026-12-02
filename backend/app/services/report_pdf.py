"""The released consultation record as a downloadable PDF, on the clinic's letterhead.

Built only from what the doctor signed - the last `ConsultationNote` of a COMPLETED case - never
from the AI differential, the visit reporter's narrative or anything unsigned. Two copies:

- `patient`: the prescription & advice sheet the patient receives (diagnosis, investigations,
  Rx, advice, follow-up, with the signed allergies called out). This is the only copy a patient
  can download, and it carries nothing the patient's visit summary does not already show.
- `full`: the OPD consultation record (adds complaints, HPI, past history, medications,
  examination) for clinicians. "Notes for other doctors" (`referral_notes`) is never printed.

Core PDF fonts are Latin-1 only, so text is folded to Latin-1 (`_latin1`) before it is drawn.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fpdf import FPDF
from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.domain.lifecycle import CaseStatus
from app.models import ConsultationNote, PatientCase
from app.services import case_repo, hospital_config, letterhead
from app.services.hms import effective_hospital

logger = logging.getLogger(__name__)

Copy = Literal["patient", "full"]

# Same headings the consultation form writes into `ConsultationNote.notes` (consultation-form.tsx).
NOTE_HEADINGS: list[tuple[str, str]] = [
    ("complaints", "Presenting complaints:"),
    ("history", "History of presenting illness:"),
    ("past_history", "Past history:"),
    ("allergies", "Allergies:"),
    ("medications", "Current medications:"),
    ("examination", "Examination:"),
]
LEGACY_HISTORY = "Complaint and history:"
FOLLOW_UP_PREFIX = "Follow-up: "

CLINICAL_SECTIONS = [
    ("complaints", "Presenting complaints"),
    ("history", "History of presenting illness"),
    ("past_history", "Past history"),
    ("allergies", "Allergies"),
    ("medications", "Current medications"),
    ("examination", "Examination"),
]
PATIENT_SECTIONS = [
    ("diagnosis", "Diagnosis"),
    ("investigations", "Investigations"),
    ("prescription", "Rx"),
    ("advice", "Advice"),
    ("follow_up", "Follow-up"),
]

_LATIN1_FOLDS = {
    "–": "-", "—": "-", "−": "-", "‘": "'", "’": "'", "“": '"', "”": '"',
    "•": "-", "…": "...", "≥": ">=", "≤": "<=", "℞": "Rx", " ": " ", "→": "->",
}


def _latin1(text: str) -> str:
    for src, dst in _LATIN1_FOLDS.items():
        text = text.replace(src, dst)
    return text.encode("latin-1", "replace").decode("latin-1")


def sections_of(note: ConsultationNote) -> dict[str, str]:
    """The signed note split back into the report's sections (mirrors the form's `fromNote`)."""
    text = note.notes or ""
    found = sorted(
        ((text.find(h), key, h) for key, h in [*NOTE_HEADINGS, ("history", LEGACY_HISTORY)] if h in text),
    )
    sections = {key: "" for key, _ in CLINICAL_SECTIONS + PATIENT_SECTIONS}
    if found:
        for i, (at, key, heading) in enumerate(found):
            end = found[i + 1][0] if i + 1 < len(found) else len(text)
            sections[key] = text[at + len(heading):end].strip()
    else:
        sections["history"] = text.strip()
    lines = (note.follow_up_instructions or "").split("\n")
    follow_up = next((ln for ln in lines if ln.startswith(FOLLOW_UP_PREFIX)), None)
    sections.update(
        diagnosis=(note.diagnosis or "").strip(),
        investigations=(note.tests_ordered or "").strip(),
        prescription=(note.prescription or "").strip(),
        advice="\n".join(ln for ln in lines if ln != follow_up).strip(),
        follow_up=follow_up[len(FOLLOW_UP_PREFIX):].strip() if follow_up else "",
    )
    return sections


@dataclass
class ReportPDF:
    filename: str
    content: bytes


def render(db: Session, case: PatientCase, copy: Copy) -> ReportPDF:
    """The PDF of a released visit. 409 until the visit summary is released: before then the
    report can still change and nothing has been given to the patient."""
    session = case_repo.session_for(db, case)
    notes = case_repo.notes(db, case.id)
    if session.status != CaseStatus.COMPLETED or not notes:
        raise Conflict("The prescription can be downloaded once the visit summary is released.")
    note = notes[-1]
    routing = case_repo.latest_routing(db, case.id)
    demographics = case_repo.demographics(db, case.id)
    doctor_name = note.doctor_name or (hospital_config.doctor_by_id(note.doctor_id) or {}).get("name") or "Doctor"

    pdf = _Sheet(case.hospital_id)
    pdf.add_page()
    pdf.title_line("OPD CONSULTATION RECORD" if copy == "full" else "PRESCRIPTION & ADVICE")
    age_sex = " / ".join(x for x in [
        f"{demographics['age']} y" if demographics.get("age") else "",
        demographics.get("sex", "").title(),
    ] if x)
    pdf.meta([
        ("Patient", demographics.get("name") or "-"), ("Age / Sex", age_sex or "-"),
        ("MRN", case.hms_patient_id or "-"), ("Date", _when(note.created_at, with_time=False)),
        ("Doctor", doctor_name), ("Department", routing.department_name if routing and routing.department_name else "-"),
        ("Consultation", "Video consultation" if note.consultation_mode == "virtual" else "In person"), ("", ""),
    ])

    sections = sections_of(note)
    if copy == "patient" and sections["allergies"]:
        pdf.allergy_banner(sections["allergies"])
    shown = [(k, label) for k, label in (CLINICAL_SECTIONS if copy == "full" else []) + PATIENT_SECTIONS if sections[k]]
    for key, label in shown:
        pdf.section(label, sections[key], numbered=key == "prescription")
    if not shown:
        pdf.body("Nothing was recorded on this report.")
    pdf.signature(doctor_name, f"Signed {_when(note.created_at)}")

    stamp = _when(note.created_at, with_time=False, fmt="%Y-%m-%d")
    name = "consultation-record" if copy == "full" else "prescription"
    return ReportPDF(filename=f"{name}-{case.hms_patient_id or str(case.id)[:8]}-{stamp}.pdf", content=bytes(pdf.output()))


def _when(at: datetime, *, with_time: bool = True, fmt: str | None = None) -> str:
    """In the clinic's timezone when the clinic config names one, else UTC."""
    tz_name = hospital_config.hospital().get("timezone")
    try:
        tz = ZoneInfo(tz_name) if tz_name else UTC
    except ZoneInfoNotFoundError:
        tz = UTC
    local = (at if at.tzinfo else at.replace(tzinfo=UTC)).astimezone(tz)
    if fmt:
        return local.strftime(fmt)
    return local.strftime("%d %b %Y, %H:%M %Z" if with_time else "%d %b %Y")


class _Sheet(FPDF):
    MARGIN = 15
    MUTED = (100, 100, 100)
    LINE = (200, 200, 200)

    def __init__(self, hospital_id: str) -> None:
        super().__init__(format="A4")
        self.set_margins(self.MARGIN, self.MARGIN, self.MARGIN)
        self.set_auto_page_break(auto=True, margin=18)
        self.hospital_id = hospital_id
        self.clinic = effective_hospital()

    # Letterhead on every page, so a multi-page prescription stays identifiable.
    def header(self) -> None:
        try:
            path = letterhead.path_for(self.hospital_id)
        except FileNotFoundError:
            path = None
        if path is not None:
            try:
                info = self.image(str(path), x=0, y=0, w=self.w)
                self.set_y(float(info.rendered_height) + 3)
                return
            except Exception as exc:  # noqa: BLE001 - a broken image falls back to the text header
                logger.warning("Letterhead image not drawable (%s)", type(exc).__name__)
        self.set_font("Helvetica", "B", 15)
        self.cell(0, 7, _latin1(self.clinic.get("name") or "Clinic"), new_x="LMARGIN", new_y="NEXT")
        self.set_font("Helvetica", "", 8.5)
        self.set_text_color(*self.MUTED)
        address = self.clinic.get("address") or {}
        line = ", ".join(str(address[k]) for k in ("line1", "city", "state", "postal_code") if address.get(k))
        contact = " - ".join(str(self.clinic[k]) for k in ("phone", "email") if self.clinic.get(k))
        for text in (line, contact):
            if text:
                self.cell(0, 4.2, _latin1(text), new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0, 0, 0)
        self.ln(1.5)
        self._rule(width=0.6)

    def footer(self) -> None:
        self.set_y(-12)
        self.set_font("Helvetica", "", 7.5)
        self.set_text_color(*self.MUTED)
        self.cell(0, 5, "Electronically signed record. Generated from the doctor's signed consultation report.", align="L")
        self.cell(0, 5, f"Page {self.page_no()}/{{nb}}", align="R")
        self.set_text_color(0, 0, 0)

    def _rule(self, width: float = 0.2) -> None:
        self.set_draw_color(*self.LINE)
        self.set_line_width(width)
        self.line(self.MARGIN, self.get_y(), self.w - self.MARGIN, self.get_y())
        self.ln(3)

    def title_line(self, text: str) -> None:
        self.ln(1)
        self.set_font("Helvetica", "B", 10)
        self.set_text_color(*self.MUTED)
        self.cell(0, 6, text, align="C", new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0, 0, 0)
        self.ln(2)

    def meta(self, items: list[tuple[str, str]]) -> None:
        """A bordered 4-column grid of label/value pairs."""
        col = (self.w - 2 * self.MARGIN) / 4
        top = self.get_y()
        for row_start in range(0, len(items), 4):
            y = self.get_y()
            for i, (label, value) in enumerate(items[row_start:row_start + 4]):
                self.set_xy(self.MARGIN + i * col + 2, y + 1.5)
                self.set_font("Helvetica", "", 7)
                self.set_text_color(*self.MUTED)
                self.cell(col - 4, 3.5, label)
                self.set_xy(self.MARGIN + i * col + 2, y + 5)
                self.set_font("Helvetica", "B", 9)
                self.set_text_color(0, 0, 0)
                self.cell(col - 4, 4.5, _latin1(_truncate(self, value, col - 4)))
            self.set_y(y + 11)
        self.set_draw_color(*self.LINE)
        self.set_line_width(0.2)
        self.rect(self.MARGIN, top, self.w - 2 * self.MARGIN, self.get_y() - top)
        self.ln(4)

    def allergy_banner(self, allergies: str) -> None:
        self.set_fill_color(253, 236, 236)
        self.set_text_color(160, 30, 30)
        self.set_font("Helvetica", "B", 9)
        self.multi_cell(0, 5.5, _latin1("Allergies: " + re.sub(r"\s*\n\s*", ", ", allergies)), fill=True,
                        padding=(1.5, 3), new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0, 0, 0)
        self.ln(3)

    def section(self, label: str, text: str, *, numbered: bool = False) -> None:
        if self.will_page_break(16):
            self.add_page()
        self.set_font("Helvetica", "B", 8.5)
        self.set_text_color(*self.MUTED)
        self.cell(0, 5, label.upper(), new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0, 0, 0)
        self._rule()
        if numbered:
            lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
            for i, line in enumerate(lines, 1):
                self.set_font("Helvetica", "B", 10)
                self.cell(7, 5.5, f"{i}.")
                self.set_font("Helvetica", "", 10)
                self.multi_cell(0, 5.5, _latin1(line), new_x="LMARGIN", new_y="NEXT")
        else:
            self.body(text)
        self.ln(3)

    def body(self, text: str) -> None:
        self.set_font("Helvetica", "", 10)
        self.multi_cell(0, 5.5, _latin1(text), new_x="LMARGIN", new_y="NEXT")

    def signature(self, doctor: str, signed: str) -> None:
        if self.will_page_break(22):
            self.add_page()
        self.ln(8)
        width = 70
        x = self.w - self.MARGIN - width
        self.set_draw_color(120, 120, 120)
        self.line(x, self.get_y(), self.w - self.MARGIN, self.get_y())
        self.ln(1)
        self.set_x(x)
        self.set_font("Helvetica", "B", 10)
        self.cell(width, 5, _latin1(doctor), align="R", new_x="LMARGIN", new_y="NEXT")
        self.set_x(x)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(*self.MUTED)
        self.cell(width, 4.5, _latin1(signed), align="R", new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0, 0, 0)


def _truncate(pdf: FPDF, text: str, width: float) -> str:
    text = _latin1(text)
    if pdf.get_string_width(text) <= width:
        return text
    while text and pdf.get_string_width(text + "...") > width:
        text = text[:-1]
    return text + "..."
