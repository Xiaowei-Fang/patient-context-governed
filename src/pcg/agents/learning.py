"""Learning loop.

A clinician corrects a field (e.g. confirms the real metformin dose) or states
a preference (e.g. "as a specialist, always show me the eGFR trend"). The
Learning agent stores it in Meko as a memory and promotes it to shared
datapack knowledge (Meko "Learnings": ``memory_add`` + ``memory_promote``).
On the next run every agent loads it from Meko and applies it, so no agent
repeats the mistake and no clinician repeats the correction.

Promotion moves a memory out of the private store into the datapack's shared
knowledge, so learnings are read back with ``memory_get_all(promoted=True)``
(plus ``memory_search`` for any learning whose promotion failed). Meko has no
"un-promote", so resetting the demo records a reset time locally and older
learnings are ignored; they stay in the datapack as history.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..meko import MekoClient, memory_text
from ..meko.client import _as_list
from ..models import Learning, Role
from ..trace import TraceRecorder

AGENT = "learning-agent"
#: Meko namespace for clinician feedback (promoted memories are visible to all agents).
FEEDBACK_AGENT = "clinician-feedback"
GLOBAL_RUN = "global-preferences"
_JSON = re.compile(r"\{.*\}", re.S)


class LearningAgent:
    def __init__(self, meko: MekoClient, state_dir: Path | None = None) -> None:
        self.meko = meko
        self.state_dir = state_dir

    def record(self, learning: Learning, trace: TraceRecorder | None = None) -> Learning:
        if not learning.created:
            learning.created = time.strftime("%Y-%m-%d %H:%M")
        what = (f"set {learning.target} to '{learning.value}'" if learning.kind == "field_correction"
                else f"preference {learning.preference} for {learning.target}")
        text = (f"[learning:{learning.id}] Clinician {learning.author} {what} for roles {','.join(learning.roles)}. "
                f"Reason: {learning.reason} :: {learning.model_dump_json(exclude={'memory_id'})}")
        run = learning.patient_id or GLOBAL_RUN
        ids = self.meko.memory_add(text, agent_id=FEEDBACK_AGENT, run_id=run,
                                   metadata={"learning": learning.model_dump(exclude={"memory_id"})})
        if ids:
            self.meko.memory_promote(ids, agent_id=FEEDBACK_AGENT)
            learning.memory_id = ids[0]
        if trace:
            trace.add(AGENT, "correction", fact_id=None, meko_tool="memory_add+memory_promote",
                      reason=f"{learning.author}: {what}. {learning.reason}",
                      data={"learning_id": learning.id, "memory_id": learning.memory_id})
            trace.step(AGENT, input=f"Clinician feedback from {learning.author}", output=f"Stored learning {learning.id}",
                       reasoning="Stored as a Meko memory and promoted to shared datapack knowledge so every agent "
                                 "reuses it on the next run.", plan=["memory_add", "memory_promote"], events=[])
            trace.send_steps()
        return learning

    def load(self, patient_id: str, trace: TraceRecorder | None = None) -> list[Learning]:
        """Fetch learnings that apply to this patient (plus global preferences) from Meko."""
        found: dict[str, Learning] = {}
        resets = self._resets()
        # 1. Promoted learnings: shared datapack knowledge, readable by every agent.
        hits = [h for h in self.meko.memory_get_promoted() if h.get("agent_id") in (None, FEEDBACK_AGENT)]
        # 2. Learnings whose promotion did not happen (still private to the feedback namespace).
        q = "learning clinician correction preference"
        for resp in self.meko.call_many("memory_search", [{"query": q, "run_id": run, "limit": 50}
                                                          for run in (patient_id, GLOBAL_RUN)],
                                        agent_id=FEEDBACK_AGENT):
            hits += _as_list(resp)
        for h in hits:
            lr = _parse(h)
            if not lr or lr.patient_id not in (None, patient_id):
                continue
            if _ts(h.get("created_at")) < resets.get(lr.patient_id or GLOBAL_RUN, 0.0):
                continue  # recorded before the last demo reset
            lr.memory_id = lr.memory_id or str(h.get("id") or "")
            found[lr.id] = lr
        out = sorted(found.values(), key=lambda x: x.created)
        if trace and out:
            trace.add(AGENT, "retrieve", meko_tool="memory_get_all(promoted)+memory_search",
                      reason="Loaded clinician learnings from Meko",
                      data={"query": "learnings", "hits": len(out), "fact_ids": [], "learning_ids": [x.id for x in out]})
        return out

    # -- demo reset -------------------------------------------------------
    def _reset_path(self) -> Path | None:
        return self.state_dir / "learning_resets.json" if self.state_dir else None

    def _resets(self) -> dict[str, float]:
        p = self._reset_path()
        data = json.loads(p.read_text()) if p and p.exists() else {}
        return dict(data.get(f"{self.meko.mode}:{self.meko.datapack_name}", {}))

    def clear(self, patient_id: str | None = None) -> None:
        """Reset the demo: drop unpromoted learnings and ignore promoted ones recorded before now."""
        now = time.time()
        p = self._reset_path()
        data = json.loads(p.read_text()) if p and p.exists() else {}
        scope = data.setdefault(f"{self.meko.mode}:{self.meko.datapack_name}", {})
        for run in ([patient_id] if patient_id else []) + [GLOBAL_RUN]:
            scope[run] = now
            for _ in range(10):
                resp = self.meko.call("memory_delete_all", agent_id=FEEDBACK_AGENT, run_id=run)
                if resp.get("complete", True):
                    break
        if p:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(data, indent=1))


def demo_learnings(patient_id: str) -> list[Learning]:
    """The two scripted corrections used in the demo (SYN-P001)."""
    return [
        new_learning("field_correction", "Metformin", patient_id=patient_id, value="500 mg twice daily",
                     reason="Dose reduced on 2026-11-10 because eGFR fell to 41; the pharmacy record is correct."),
        new_learning("preference", "eGFR", patient_id=None, preference="show_trend", roles=["specialist"],
                     author="Dr Nephrologist (synthetic)",
                     reason="Renal referrals need the eGFR trend, not a single value."),
    ]


def _ts(value: Any) -> float:
    """Created-at as epoch seconds (mock stores floats, the live server ISO strings)."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value:
        from datetime import datetime

        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return 0.0
    return 0.0


def _parse(hit: dict) -> Learning | None:  # type: ignore[type-arg]
    meta = (hit.get("metadata") or {}).get("learning")
    if isinstance(meta, dict):
        try:
            return Learning(**meta)
        except Exception:  # noqa: BLE001
            pass
    text = memory_text(hit)
    if "::" in text:
        m = _JSON.search(text.split("::", 1)[1])
        if m:
            try:
                return Learning(**json.loads(m.group(0)))
            except Exception:  # noqa: BLE001
                return None
    return None


def new_learning(kind: str, target: str, *, patient_id: str | None, value: str | None = None,
                 preference: str | None = None, roles: list[Role] | None = None, author: str = "Dr GP (synthetic)",
                 reason: str = "") -> Learning:
    return Learning(id="LRN-" + uuid.uuid4().hex[:6].upper(), kind=kind, patient_id=patient_id, target=target,  # type: ignore[arg-type]
                    value=value, preference=preference, roles=roles or ["gp", "specialist", "pharmacist"],
                    author=author, reason=reason)


# -- before / after comparison ------------------------------------------------
@dataclass
class Change:
    role: str
    kind: str  # changed | added | issue_resolved
    before: str
    after: str


@dataclass
class Comparison:
    patient_id: str
    learnings: list[Learning]
    changes: list[Change] = field(default_factory=list)
    before_text: dict[str, str] = field(default_factory=dict)
    after_text: dict[str, str] = field(default_factory=dict)


def compare(before: Any, after: Any) -> Comparison:
    """Line-level diff of each role's handoff text before and after learnings were applied."""
    comp = Comparison(after.ctx.patient_id, list(after.learnings))
    for role, v_after in after.views.items():
        b_txt, a_txt = before.views[role].render_text(), v_after.render_text()
        comp.before_text[role], comp.after_text[role] = b_txt, a_txt
        b_lines, a_lines = b_txt.splitlines()[1:], a_txt.splitlines()[1:]
        removed = [x for x in b_lines if x not in a_lines]
        added = [x for x in a_lines if x not in b_lines]
        for x in removed:
            if x.startswith("!"):
                comp.changes.append(Change(role, "issue_resolved", x[2:], "(resolved by clinician learning)"))
        rem_facts = [x for x in removed if not x.startswith("!")]
        for i, x in enumerate(added):
            comp.changes.append(Change(role, "changed" if i < len(rem_facts) else "added",
                                       rem_facts[i] if i < len(rem_facts) else "(not shown before)", x))
    return comp
