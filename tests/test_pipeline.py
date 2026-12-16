"""End-to-end governance checks on every synthetic case (mock Meko)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from pcg.config import load_settings
from pcg.meko import MekoClient
from pcg.meko.mock import MockTransport
from pcg.pipeline import HandoffResult, run_handoff


@pytest.fixture(scope="module")
def results(tmp_path_factory) -> dict[str, HandoffResult]:
    state = tmp_path_factory.mktemp("state")
    settings = replace(load_settings(), meko_mode="mock", state_dir=state)
    meko = MekoClient(MockTransport(state / "mock.json"), "pcg-test")
    out = {pid: run_handoff(pid, meko=meko, settings=settings)
           for pid in ("SYN-P001", "SYN-P002", "SYN-P003", "SYN-P004", "SYN-P005")}
    out["_meko"] = meko  # type: ignore[assignment]
    out["_settings"] = settings  # type: ignore[assignment]
    return out


def text(r: HandoffResult, role: str) -> str:
    return r.views[role].render_text().lower()


def test_gp_sees_full_relevant_record(results) -> None:
    gp = text(results["SYN-P001"], "gp")
    assert "moderate depressive episode" in gp and "sertraline" in gp


def test_p001_specialist_mental_health_summarised(results) -> None:
    v = results["SYN-P001"].views["specialist"]
    t = text(results["SYN-P001"], "specialist")
    assert "moderate depressive episode" not in t and "bereavement" not in t
    assert "mental-health condition is recorded" in t
    sert = next(i for i in v.items if i.fact.label == "Sertraline" and i.fact.status == "current")
    assert sert.decision.detail == "[withheld]"


def test_p001_issues_surface_stale_and_conflict(results) -> None:
    issues = " ".join(results["SYN-P001"].views["specialist"].issues)
    assert "out of date" in issues and "Metformin dose conflict" in issues


def test_p001_superseded_egfr_not_presented_as_current(results) -> None:
    t = text(results["SYN-P001"], "specialist")
    assert "egfr: 41" in t
    assert "egfr: 58" not in t


def test_p002_hiv_never_reaches_specialist(results) -> None:
    t = text(results["SYN-P002"], "specialist")
    for word in ("hiv", "bictegravir", "viral load", "cd4"):
        assert word not in t
    assert "withheld at the patient's request" in t


def test_p002_pharmacist_gets_regimen_without_diagnosis(results) -> None:
    t = text(results["SYN-P002"], "pharmacist")
    assert "bictegravir" in t and "hiv" not in t


def test_p003_allergy_conflict_shown_to_every_role(results) -> None:
    for role in ("gp", "specialist", "pharmacist"):
        t = text(results["SYN-P003"], role)
        assert "penicillin" in t and "allergy records disagree" in t


def test_p003_pregnancy_shared_termination_hidden(results) -> None:
    for role in ("specialist", "pharmacist"):
        t = text(results["SYN-P003"], role)
        assert "pregnant" in t and "termination" not in t


def test_p004_adolescent_confidentiality(results) -> None:
    spec = text(results["SYN-P004"], "specialist")
    for word in ("contracept", "etonogestrel", "cannabis", "fraser"):
        assert word not in spec
    assert "substance use relevant to this referral" in spec
    assert "etonogestrel" in text(results["SYN-P004"], "pharmacist")


def test_p005_safeguarding_and_address(results) -> None:
    for role in ("specialist", "pharmacist"):
        t = text(results["SYN-P005"], role)
        for word in ("refuge", "fennimore", "domestic abuse", "marac", "anxiety"):
            assert word not in t
        assert "contact the patient only via the gp practice" in t


def test_p005_consent_withdrawal_hides_anxiety_medicine_from_specialist(results) -> None:
    assert "propranolol" not in text(results["SYN-P005"], "specialist")
    assert "propranolol" in text(results["SYN-P005"], "pharmacist")  # interaction override


def test_every_decision_cites_a_rule(results) -> None:
    for pid in ("SYN-P001", "SYN-P002", "SYN-P003", "SYN-P004", "SYN-P005"):
        for v in results[pid].views.values():
            assert all(i.decision.rule_id.startswith("R-") and i.decision.reason for i in v.items)


def test_retrieval_is_a_slice_not_the_whole_record(results) -> None:
    r = results["SYN-P001"]
    assert len(r.views["specialist"].retrieved_ids) < len(r.ctx.facts)


def test_evidence_is_cited_and_never_queried_with_withheld_facts(results) -> None:
    r = results["SYN-P002"]
    cites = r.evidence["specialist"]
    assert cites and all(c.url.startswith("https://") for c in cites)
    from pcg.trace import load_events

    events = load_events(results["_settings"].state_dir, "SYN-P002")
    queries = [e.data.get("query", "").lower() for e in events if e.type == "evidence" and e.role == "specialist"]
    assert queries and not any("hiv" in q or "bictegravir" in q for q in queries)
    assert any(e.type == "query_blocked" and e.role == "specialist" for e in events)


def test_intake_is_idempotent(results) -> None:
    meko: MekoClient = results["_meko"]
    before = len(meko.t.state["memories"])  # type: ignore[attr-defined]
    run_handoff("SYN-P001", meko=meko, settings=results["_settings"])
    assert len(meko.t.state["memories"]) == before  # type: ignore[attr-defined]


def test_trace_written_to_meko(results) -> None:
    meko: MekoClient = results["_meko"]
    r = results["SYN-P001"]
    assert meko.artifact_get_json(r.trace_artifact)
    tools = {c.tool for c in meko.calls}
    assert {"memory_add", "memory_search", "knowledgebase_search", "conversation_add_message",
            "artifact_put"} <= tools
