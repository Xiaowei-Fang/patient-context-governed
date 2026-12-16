from __future__ import annotations

import pytest

from pcg.meko import MekoClient, MekoError
from pcg.meko.mock import MockTransport


def test_datapack_created_once(meko: MekoClient, tmp_path) -> None:
    first = meko.datapack_id
    again = MekoClient(MockTransport(tmp_path / "mock.json"), "pcg-test").datapack_id
    assert first == again


def test_memory_add_search_scoped_by_run_and_agent(meko: MekoClient) -> None:
    meko.memory_add("eGFR 41 in November", agent_id="intake", run_id="P1")
    meko.memory_add("eGFR 90 normal", agent_id="intake", run_id="P2")
    meko.memory_add("private scratch about eGFR", agent_id="other", run_id="P1")
    hits = meko.memory_search("eGFR", agent_id="intake", run_id="P1")
    assert [h["memory"] for h in hits] == ["eGFR 41 in November"]


def test_promoted_memory_is_shared_across_agents(meko: MekoClient) -> None:
    # Same behaviour as the live server: promotion moves the memory out of the private store
    # into the datapack-wide promoted listing that every agent can read.
    [mid] = meko.memory_add("Clinician correction: metformin 500 mg", agent_id="clinician", run_id="P1")
    assert meko.memory_search("metformin", agent_id="governor", run_id="P1") == []
    meko.memory_promote([mid], agent_id="clinician")
    assert meko.memory_search("metformin", agent_id="clinician", run_id="P1") == []
    promoted = meko.memory_get_promoted()
    assert [p["id"] for p in promoted] == [mid]
    assert promoted[0]["data"] == "Clinician correction: metformin 500 mg"


def test_knowledge_base_upload_and_search(meko: MekoClient) -> None:
    key = meko.kb_upload("g.md", b"# Guide\n\nMetformin and kidney function.\n\nUnrelated paragraph.")
    assert key
    hits = meko.kb_search("metformin kidney")
    assert hits and "Metformin" in hits[0]["content"]
    assert meko.kb_upload("g.md", b"# Guide\n\nMetformin and kidney function.\n\nUnrelated paragraph.") == key


def test_conversation_trace_and_tokens(meko: MekoClient) -> None:
    cid = meko.conversation_create(agent_id="audit", title="t", session_id="s1")
    assert meko.conversation_create(agent_id="audit", title="t", session_id="s1") == cid
    meko.conversation_add_message(cid, agent_id="audit", input="q", output="a", seed="x")
    meko.conversation_add_message(cid, agent_id="audit", input="q", output="a", seed="x")
    meko.track_token_usage(cid, name="handoff", input_tokens=10)
    conv = meko.call("conversation_get", conversation_id=cid)
    assert len(conv["messages"]) == 1 and conv["token_usage"][0]["total_tokens"] == 10


def test_artifact_roundtrip(meko: MekoClient) -> None:
    h = meko.artifact_put_json("x.json", {"a": 1}, agent_id="intake")
    assert meko.artifact_get_json(h) == {"a": 1}


def test_unknown_tool_raises(meko: MekoClient) -> None:
    with pytest.raises(MekoError):
        meko.call("no_such_tool")
    assert meko.calls[-1].ok is False


def test_call_log_records_tools(meko: MekoClient) -> None:
    meko.memory_add("x", agent_id="a")
    assert [c.tool for c in meko.calls][-1] == "memory_add"
