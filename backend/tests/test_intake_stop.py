"""The patient stops the focused history early (POST /intake-sessions/{id}/stop-questions), and every
intake records how it ended (services/intake_completion). Needs Postgres and OpenEMR from .env.

The interviewer and the sufficiency check are fakes: these tests cover the mechanics - when the stop
is offered, warn vs close, the patient's bypass, the cached check, what reaches the doctor and what
never reaches the patient - not the model's judgement.
"""

from __future__ import annotations

import time
import uuid

import pytest
from fastapi.testclient import TestClient

import app.services.intake_service as intake_service_module
from app.agents import AgentUnavailable
from app.agents.schemas import FocusedQuestion, HistorySufficiency
from app.core.config import settings
from app.db import db_session
from app.main import app
from app.services import doctor_assistant_service, intake_completion
from tests.helpers import BASE, new_identified_session, patch_intake_agents

pytestmark = pytest.mark.integration

INSUFFICIENT = HistorySufficiency(
    verdict="insufficient",
    missing_for_doctor=["Fever height and pattern", "Ability to swallow fluids", "Neck stiffness"],
    missing_for_patient=["how high the fever has been", "whether you can swallow liquids"],
    red_flags_unscreened=True, rationale="Throat findings and fever severity are not characterised.",
)
ENOUGH = HistorySufficiency(verdict="enough", red_flags_unscreened=False, rationale="Centor items covered.")


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    patch_intake_agents(monkeypatch)

    async def never_done(transcript, on_file, n, limit, previous_visit=None):
        return FocusedQuestion(done=False, question=f"Follow-up question {n + 1}?", topic="detail")

    monkeypatch.setattr(intake_service_module.clinical_interviewer, "next_question", never_done)
    monkeypatch.setattr(settings, "INTAKE_MAX_FOCUSED_QUESTIONS", 6)
    # Opening + 5 required fields: the first focused question is the 6th question asked.
    monkeypatch.setattr(settings, "INTAKE_STOP_OFFER_AFTER", 6)


def _assessor(monkeypatch, result):
    calls: list[int] = []

    async def assess(transcript, on_file, previous_visit=None):
        calls.append(len(transcript))
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(intake_service_module.clinical_interviewer, "assess_sufficiency", assess)
    return calls


def _prescreen_spy(monkeypatch) -> list[str]:
    fired: list[str] = []

    async def fake_run_prescreen(case_id, **_) -> None:
        fired.append(str(case_id))

    monkeypatch.setattr("app.services.workflow_jobs.run_prescreen", fake_run_prescreen)
    return fired


def _to_focused_history(client) -> tuple[str, str, dict]:
    sid, cid = new_identified_session(client)
    r = client.post(f"{BASE}/intake-sessions/{sid}/messages", json={"content": "fever and throat pain"}).json()
    for _ in range(5):
        r = client.post(f"{BASE}/intake-sessions/{sid}/messages", json={"content": "no"}).json()
    assert r["asks_field"] == "clinical_detail", r
    return sid, cid, r


def _stop(client, sid: str, confirm: bool = False):
    return client.post(f"{BASE}/intake-sessions/{sid}/stop-questions", json={"confirm": confirm})


def _wait(fired: list[str]) -> None:
    for _ in range(30):
        if fired:
            return
        time.sleep(0.1)


def test_stop_is_offered_only_after_the_configured_number_of_questions(client, monkeypatch):
    monkeypatch.setattr(settings, "INTAKE_STOP_OFFER_AFTER", 7)
    _assessor(monkeypatch, ENOUGH)
    sid, _, first_focused = _to_focused_history(client)
    assert first_focused["can_stop_questions"] is False
    assert _stop(client, sid).status_code == 409

    second = client.post(f"{BASE}/intake-sessions/{sid}/messages", json={"content": "since yesterday"}).json()
    assert second["can_stop_questions"] is True
    assert client.get(f"{BASE}/intake-sessions/{sid}").json()["can_stop_questions"] is True


def test_enough_history_closes_intake_without_a_warning(client, monkeypatch):
    calls = _assessor(monkeypatch, ENOUGH)
    fired = _prescreen_spy(monkeypatch)
    sid, cid, _ = _to_focused_history(client)

    res = _stop(client, sid)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["outcome"] == "stopped" and body["assessment"] == "enough"
    assert body["message"]["intake_complete"] is True
    assert body["message"]["reply"] == intake_service_module.CLOSING_STOPPED
    assert len(calls) == 1
    _wait(fired)
    assert fired == [cid]

    with db_session() as db:
        row = intake_completion.latest(db, uuid.UUID(cid))
        assert row.sections["ended_by"] == "patient_stopped"
        assert row.sections["warned"] is False and row.sections["bypassed"] is False
    assert _stop(client, sid).status_code == 409  # already closed


def test_insufficient_history_warns_then_the_patient_may_go_on(client, monkeypatch):
    calls = _assessor(monkeypatch, INSUFFICIENT)
    fired = _prescreen_spy(monkeypatch)
    sid, cid, _ = _to_focused_history(client)

    warning = _stop(client, sid).json()
    assert warning["outcome"] == "warning" and warning["assessment"] == "insufficient"
    assert warning["missing_topics"] == INSUFFICIENT.missing_for_patient
    assert warning["red_flags_unscreened"] is True and warning["emergency_number"]
    assert warning["message"] is None
    assert "Neck stiffness" not in str(warning)  # the doctor's list stays clinician-side
    time.sleep(0.2)
    assert fired == []  # intake still open
    assert client.get(f"{BASE}/intake-sessions/{sid}").json()["can_stop_questions"] is True

    stopped = _stop(client, sid, confirm=True).json()
    assert stopped["outcome"] == "stopped"
    assert len(calls) == 1  # nothing answered since the warning: the check is reused
    _wait(fired)
    assert fired == [cid]

    detail = client.get(f"{BASE}/cases/{cid}").json()
    sections = detail["intake_completion"]["sections"]
    assert sections["ended_by"] == "patient_stopped"
    assert sections["warned"] is True and sections["bypassed"] is True
    assert sections["assessment"]["missing_for_doctor"] == INSUFFICIENT.missing_for_doctor
    assert detail["intake_completion"]["missing_information"] == INSUFFICIENT.missing_for_doctor

    patient_view = client.get(f"{BASE}/cases/{cid}/patient-view").json()
    assert "intake_completion" not in patient_view and "Neck stiffness" not in str(patient_view)

    with db_session() as db:
        context = doctor_assistant_service.case_context(db, uuid.UUID(cid))
    assert "The patient stopped the questions" in context
    assert "Not yet asked, to cover at the consultation: Fever height and pattern" in context
    assert "chose to continue to booking" in context

    audit = [e["action"] for e in client.get(f"{BASE}/cases/{cid}/audit").json()]
    assert audit.count("intake.stop_assessed") == 1 and "intake.stopped_early" in audit


def test_answering_after_a_warning_means_a_fresh_check(client, monkeypatch):
    calls = _assessor(monkeypatch, INSUFFICIENT)
    sid, _, _ = _to_focused_history(client)
    assert _stop(client, sid).json()["outcome"] == "warning"
    client.post(f"{BASE}/intake-sessions/{sid}/messages", json={"content": "about 102 F"})
    assert _stop(client, sid).json()["outcome"] == "warning"
    assert len(calls) == 2


def test_model_down_never_guesses_and_the_patient_can_still_stop(client, monkeypatch):
    _assessor(monkeypatch, AgentUnavailable("down"))
    sid, cid, _ = _to_focused_history(client)
    warning = _stop(client, sid).json()
    assert warning["outcome"] == "warning" and warning["assessment"] == "unavailable"
    assert warning["missing_topics"] == [] and warning["emergency_number"] is None

    assert _stop(client, sid, confirm=True).json()["outcome"] == "stopped"
    with db_session() as db:
        row = intake_completion.latest(db, uuid.UUID(cid))
        assert row.sections["assessment"]["verdict"] == "unavailable" and row.generated_by == "code"


def test_every_close_records_how_intake_ended(client, monkeypatch):
    async def done_after_one(transcript, on_file, n, limit, previous_visit=None):
        return FocusedQuestion(done=n >= 1, question="Any cough?", topic="cough")

    monkeypatch.setattr(intake_service_module.clinical_interviewer, "next_question", done_after_one)
    sid, cid, _ = _to_focused_history(client)
    last = client.post(f"{BASE}/intake-sessions/{sid}/messages", json={"content": "no cough"}).json()
    assert last["intake_complete"] is True and last["can_stop_questions"] is False

    with db_session() as db:
        row = intake_completion.latest(db, uuid.UUID(cid))
        assert row.sections["ended_by"] == "interviewer_done"
        assert row.sections["questions_asked"] == 6 and row.sections["focused_questions"] == 1
