from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from pcg.agents.learning import LearningAgent, compare, demo_learnings
from pcg.config import load_settings
from pcg.meko import MekoClient
from pcg.meko.mock import MockTransport
from pcg.pipeline import run_handoff
from pcg.web.app import create_app


@pytest.fixture()
def env(tmp_path):
    settings = replace(load_settings(), meko_mode="mock", state_dir=tmp_path)
    return settings, MekoClient(MockTransport(tmp_path / "mock.json"), "pcg-test")


def test_correction_is_stored_promoted_and_reused_by_every_role(env) -> None:
    settings, meko = env
    before = run_handoff("SYN-P001", meko=meko, settings=settings)
    agent = LearningAgent(meko, settings.state_dir)
    for lr in demo_learnings("SYN-P001"):
        agent.record(lr)
        assert lr.memory_id
        assert meko.t.state["memories"][lr.memory_id]["promoted"] is True  # type: ignore[attr-defined]
    after = run_handoff("SYN-P001", meko=meko, settings=settings)  # learnings loaded from Meko, not passed in
    assert {lr.target for lr in after.learnings} == {"Metformin", "eGFR"}
    for role in ("gp", "specialist", "pharmacist"):
        assert any("Metformin dose conflict" in i for i in before.views[role].issues)
        assert not any("Metformin dose conflict" in i for i in after.views[role].issues)
        assert "clinician confirmed" in after.views[role].render_text()
    assert "eGFR trend" in after.views["specialist"].render_text()
    assert "eGFR trend" not in after.views["gp"].render_text()  # preference was for specialists only


def test_preference_carries_over_to_other_patients(env) -> None:
    settings, meko = env
    LearningAgent(meko, settings.state_dir).record(demo_learnings("SYN-P001")[1])
    res = run_handoff("SYN-P002", meko=meko, settings=settings)
    assert any(lr.preference == "show_trend" for lr in res.learnings)
    assert res.learnings[0].patient_id is None


def test_patient_correction_does_not_leak_to_other_patients(env) -> None:
    settings, meko = env
    LearningAgent(meko, settings.state_dir).record(demo_learnings("SYN-P001")[0])
    res = run_handoff("SYN-P003", meko=meko, settings=settings)
    assert res.learnings == []


def test_comparison_lists_changes(env) -> None:
    settings, meko = env
    before = run_handoff("SYN-P001", meko=meko, settings=settings)
    agent = LearningAgent(meko, settings.state_dir)
    for lr in demo_learnings("SYN-P001"):
        agent.record(lr)
    comp = compare(before, run_handoff("SYN-P001", meko=meko, settings=settings))
    kinds = {(c.role, c.kind) for c in comp.changes}
    assert ("specialist", "issue_resolved") in kinds and ("pharmacist", "changed") in kinds


def test_clear_removes_learnings(env) -> None:
    settings, meko = env
    agent = LearningAgent(meko, settings.state_dir)
    for lr in demo_learnings("SYN-P001"):
        agent.record(lr)
    agent.clear("SYN-P001")
    assert agent.load("SYN-P001") == []


def test_learning_web_flow(env) -> None:
    settings, meko = env
    c = TestClient(create_app(settings, meko))
    assert "Correct a field" in c.get("/case/SYN-P001/learning").text
    r = c.post("/case/SYN-P001/learning", data={"kind": "field_correction", "target": "Metformin",
                                                "value": "500 mg twice daily", "reason": "confirmed"})
    assert r.status_code == 200 and "Before vs after" in r.text
    assert c.get("/api/case/SYN-P001/learning").json()["changes"]
    assert "clinician confirmed" in c.get("/case/SYN-P001").text
    c.post("/case/SYN-P001/learning/reset")
    assert c.get("/api/case/SYN-P001/learning").json()["learnings"] == []
