"""Pure parts of the early-stop feature: topic cleaning, the patient/doctor split, the doctor context."""

from types import SimpleNamespace as NS

from app.services import intake_completion
from app.services import intake_service as svc

ASSESSMENT = {
    "verdict": "insufficient", "mode": "llm",
    "missing_for_doctor": ["Fever height", "Neck stiffness"], "missing_for_patient": ["how high the fever has been"],
    "red_flags_unscreened": True, "rationale": "Fever not characterised.",
}


def test_topics_are_short_distinct_capped_and_never_use_an_em_dash():
    topics = svc._topics(["how high the fever has been.", "How high the fever has been", "pain — where", "x" * 200,
                          "  ", "a", "b", "c"], 3, 90)
    assert topics == ["how high the fever has been", "pain , where", "a"]


def test_patient_response_carries_only_the_plain_language_topics(monkeypatch):
    monkeypatch.setattr(svc.hospital_config, "emergency_number", lambda: "112")
    r = svc._stop_response("warning", ASSESSMENT)
    assert r.missing_topics == ["how high the fever has been"]
    assert r.emergency_number == "112"
    assert "Neck stiffness" not in r.model_dump_json()
    calm = svc._stop_response("warning", {**ASSESSMENT, "red_flags_unscreened": False})
    assert calm.emergency_number is None


def test_context_text_tells_the_doctor_agents_what_is_missing_and_why():
    row = NS(sections={
        "ended_by": "patient_stopped", "label": intake_completion.ENDED_BY_LABELS["patient_stopped"],
        "questions_asked": 8, "focused_questions": 3, "assessment": ASSESSMENT, "warned": True, "bypassed": True,
    })
    text = intake_completion.context_text(row)
    assert "The patient stopped the questions after 8 questions (3 focused history)." in text
    assert "history insufficient. Fever not characterised." in text
    assert "Not yet asked, to cover at the consultation: Fever height; Neck stiffness." in text
    assert "Warning signs for this complaint were not screened" in text
    assert "chose to continue to booking" in text


def test_context_text_for_an_ordinary_close_is_one_line():
    row = NS(sections={
        "ended_by": "interviewer_done", "label": intake_completion.ENDED_BY_LABELS["interviewer_done"],
        "questions_asked": 9, "focused_questions": 4, "assessment": None, "warned": False, "bypassed": False,
    })
    assert intake_completion.context_text(row).count("\n") == 0
    assert intake_completion.context_text(None) is None
