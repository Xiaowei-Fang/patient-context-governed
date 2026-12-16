"""The live wire format verified against the real Meko server (2026-12-16), checked without network.

A fake transport in "live" mode records each call so we can assert what the client sends:
conversation ids on every tool, logical run ids mapped to Meko conversations, and the
datapack lookup that the real server accepts.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pcg.meko.client import MekoClient, memory_text


class FakeLive:
    mode = "live"

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.n = 0

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        args = {k: v for k, v in arguments.items() if v is not None}
        self.sent.append((tool, args))
        if tool == "conversation_create":
            self.n += 1
            return {"id": f"conv{self.n:030d}"}
        if tool == "datapack_search":
            return {"datapacks": [{"datapack_id": "dp-1", "datapack_name": "demo"}], "has_more": False}
        if tool == "memory_add":
            return {"results": [{"id": "m1", "memory": args["text"], "event": "ADD"}]}
        if tool == "memory_get_all":
            return {"promoted_memories": [{"id": "m1", "data": "x", "agent_id": "clinician-feedback"}],
                    "total": 1, "total_pages": 1}
        return {"results": []}

    def close(self) -> None:
        pass


def test_live_client_sends_conversation_and_maps_run_ids(tmp_path: Path) -> None:
    t = FakeLive()
    c = MekoClient(t, "demo", tmp_path)  # type: ignore[arg-type]
    c.memory_add("[fact:F1] allergy", agent_id="patient-context", run_id="SYN-P001", metadata={"fact_id": "F1"})
    c.memory_search("allergy", agent_id="patient-context", run_id="SYN-P001")
    tools = [x[0] for x in t.sent]
    # datapack lookup goes through a bootstrap conversation, never the datapack-scoped call path
    assert tools[:2] == ["conversation_create", "datapack_search"]
    assert "datapack_id" not in t.sent[0][1]
    add = next(a for tool, a in t.sent if tool == "memory_add")
    search = next(a for tool, a in t.sent if tool == "memory_search")
    # the patient id never reaches Meko as run_id: the run's own conversation does
    assert "run_id" not in add and add["conversation_id"] == search["run_id"]
    assert search["conversation_id"] != search["run_id"]  # searches run in the session conversation
    assert add["datapack_id"] == search["datapack_id"] == "dp-1"
    # the mapping survives a restart
    c2 = MekoClient(FakeLive(), "demo", tmp_path)  # type: ignore[arg-type]
    c2._datapack_id = "dp-1"
    assert c2.run_conversation("SYN-P001") == add["conversation_id"]


def test_promoted_listing_and_text_keys() -> None:
    c = MekoClient(FakeLive(), "demo")  # type: ignore[arg-type]
    assert c.memory_get_promoted()[0]["id"] == "m1"
    assert memory_text({"data": "a"}) == "a" and memory_text({"chunk_text": "b"}) == "b"


def test_live_transport_serialises_metadata() -> None:
    from pcg.meko.live import prepare_args

    args = prepare_args({"text": "x", "metadata": {"fact_id": "F1"}, "run_id": None})
    assert args == {"text": "x", "metadata": '{"fact_id": "F1"}'}


def test_decode_raises_on_error_text() -> None:
    import pytest

    from pcg.meko.live import _decode
    from pcg.meko.transport import MekoError

    class R:
        structuredContent = None
        isError = False
        content = [type("C", (), {"text": "Error searching memories: invalid input syntax for type uuid"})()]

    with pytest.raises(MekoError):
        _decode("memory_search", R())
