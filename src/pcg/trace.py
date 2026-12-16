"""Decision traces.

Every agent step records structured events (retrieval, disclosure, masking,
correction, ...). Events are kept locally for the audit view and written to
Meko in two places:

* one ``conversation_add_message`` per agent step (Meko's own decision-trace
  store: input, output, reasoning, plan, metadata), and
* an ``artifact_put`` of the full JSONL so the trace is versioned in the datapack.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from .meko import MekoClient

EventType = Literal[
    "write", "retrieve", "stale", "conflict", "disclose", "redact", "summarize", "mask",
    "evidence", "query_blocked", "correction", "learning_applied", "token_usage",
]

#: Owner of the Meko conversation that stores each run's decision trace.
TRACE_AGENT = "audit-agent"

ACTION_TO_EVENT: dict[str, EventType] = {
    "show": "disclose", "show_redacted": "redact", "summarize": "summarize", "mask": "mask",
}


class TraceEvent(BaseModel):
    id: str = Field(default_factory=lambda: "ev_" + uuid.uuid4().hex[:10])
    ts: float = Field(default_factory=time.time)
    run_id: str
    patient_id: str
    agent: str
    type: EventType
    role: str | None = None
    fact_id: str | None = None
    rule_id: str | None = None
    reason: str = ""
    meko_tool: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class TraceRecorder:
    """Collects events for one patient run and persists them."""

    def __init__(self, meko: MekoClient, patient_id: str, state_dir: Path, run_id: str | None = None) -> None:
        self.meko = meko
        self.patient_id = patient_id
        self.run_id = run_id or f"run_{time.strftime('%Y%m%d-%H%M%S')}_{uuid.uuid4().hex[:4]}"
        self.events: list[TraceEvent] = []
        self._dir = state_dir / "traces"
        self._dir.mkdir(parents=True, exist_ok=True)
        self._conversation_id: str | None = None
        self._pending: list[dict[str, Any]] = []

    @property
    def conversation_id(self) -> str:
        if self._conversation_id is None:
            self._conversation_id = self.meko.conversation_create(
                agent_id=TRACE_AGENT, title=f"Decision trace {self.patient_id} {self.run_id}",
                session_id=f"trace-{self.patient_id}-{self.run_id}",
                metadata={"patient_id": self.patient_id, "run_id": self.run_id, "synthetic": True},
            )
        return self._conversation_id

    def add(self, agent: str, type: EventType, **kw: Any) -> TraceEvent:
        ev = TraceEvent(run_id=self.run_id, patient_id=self.patient_id, agent=agent, type=type, **kw)
        self.events.append(ev)
        return ev

    def step(self, agent: str, input: str, output: str, reasoning: str, plan: list[str],
             events: list[TraceEvent]) -> None:
        """Queue one agent step as a Meko conversation message (decision trace); sent by ``flush``."""
        counts: dict[str, int] = {}
        for e in events:
            counts[e.type] = counts.get(e.type, 0) + 1
        # Meko requires messages to carry the conversation's own agent_id, so the step's agent goes in
        # the text and metadata of a message on the audit agent's trace conversation.
        n = len(self._pending)
        self._pending.append({
            "input": f"[{n + 1:02d} {agent}] {input}", "output": output, "reasoning": reasoning, "plan": plan,
            "metadata": {"step": n + 1, "step_agent": agent, "run_id": self.run_id, "event_counts": counts,
                         "event_ids": [e.id for e in events][:200]},
            "seed": f"{self.run_id}-{agent}-{len(self.events)}",
        })

    def send_steps(self) -> None:
        """Write the queued steps concurrently (each carries its step number, so order is recoverable)."""
        if not self._pending:
            return
        cid = self.conversation_id
        self.meko.call_many("conversation_add_message",
                            [{"conversation_id": cid, **m} for m in self._pending], agent_id=TRACE_AGENT)
        self._pending.clear()

    @property
    def path(self) -> Path:
        return self._dir / f"{self.patient_id}.jsonl"

    def flush(self) -> str:
        """Send queued steps, append events to the local JSONL and store the run's trace as a Meko artifact."""
        self.send_steps()
        with self.path.open("a") as fh:
            for e in self.events:
                fh.write(e.model_dump_json() + "\n")
        return self.meko.artifact_put_json(
            f"trace-{self.patient_id}-{self.run_id}.json", [e.model_dump() for e in self.events],
            agent_id="audit-agent",
        )


def load_events(state_dir: Path, patient_id: str) -> list[TraceEvent]:
    p = state_dir / "traces" / f"{patient_id}.jsonl"
    if not p.exists():
        return []
    return [TraceEvent(**json.loads(line)) for line in p.read_text().splitlines() if line.strip()]
