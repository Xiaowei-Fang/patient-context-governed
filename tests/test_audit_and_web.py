from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from pcg.agents.audit import AuditAgent
from pcg.config import load_settings
from pcg.meko import MekoClient
from pcg.meko.mock import MockTransport
from pcg.pipeline import run_handoff
from pcg.web.app import create_app


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    state = tmp_path_factory.mktemp("state")
    settings = replace(load_settings(), meko_mode="mock", state_dir=state)
    meko = MekoClient(MockTransport(state / "mock.json"), "pcg-test")
    return settings, meko


def test_audit_explains_every_fact_for_every_role(env) -> None:
    settings, meko = env
    res = run_handoff("SYN-P001", meko=meko, settings=settings)
    agent = AuditAgent(meko)
    events = agent.load_from_meko(res.trace_artifact)  # read back from Meko, not the local file
    table = agent.explain_all(res.ctx, events)
    assert set(table) == {f.id for f in res.ctx.facts}
    assert all(set(row) == {"gp", "specialist", "pharmacist"} for row in table.values())
    therapy = next(f for f in res.ctx.facts if f.label == "Talking therapy session 6")
    assert table[therapy.id]["specialist"].outcome == "not retrieved"
    dep = next(f for f in res.ctx.facts if f.label == "Moderate depressive episode")
    assert table[dep.id]["specialist"].outcome == "summarised"
    assert table[dep.id]["specialist"].rule_id == "R-11-SPECIALIST-SENSITIVE-SUMMARY"


def test_audit_answers_why_question_with_consent(env) -> None:
    settings, meko = env
    res = run_handoff("SYN-P002", meko=meko, settings=settings)
    agent = AuditAgent(meko)
    answers = agent.ask(res.ctx, agent.load_from_meko(res.trace_artifact),
                        "Why can't the specialist see the HIV diagnosis?")
    first = answers[0]
    assert "specialist" in first.lower() and "R-06-CONSENT-REFUSED" in first and "C-002-2" in first


def test_web_pages_render(env) -> None:
    settings, meko = env
    client = TestClient(create_app(settings, meko))
    assert "Open handoff" in client.get("/").text
    page = client.get("/case/SYN-P005").text
    assert "Contact the patient ONLY via the GP practice" in page
    assert "Fennimore" not in page.split('id="view-specialist"')[1].split('id="view-pharmacist"')[0]
    audit = client.get("/case/SYN-P005/audit", params={"q": "Why can't the pharmacist see the address?"}).text
    assert "R-03-ADDRESS-DND" in audit
    assert client.get("/case/SYN-P999").status_code == 404
    data = client.get("/api/case/SYN-P001").json()
    assert set(data["views"]) == {"gp", "specialist", "pharmacist"}
