"""Audit agent.

Answers "why did this role see this, and not that?" from the decision trace.
For every fact in the canonical context it reports, per role, one of:

* shown / shown with detail withheld / summarised / masked (with rule id, reason, consents), or
* not retrieved (Meko search judged it irrelevant to the handoff task),

plus which Meko query found it and which clinician learning changed it.
The trace is read back from Meko (``artifact_get``); the local JSONL is a cache.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..meko import MekoClient
from ..models import ROLES, PatientContext
from ..trace import TraceEvent

AGENT = "audit-agent"
DECISION_TYPES = {"disclose": "shown", "redact": "shown, detail withheld", "summarize": "summarised",
                  "mask": "masked"}


@dataclass
class Explanation:
    fact_id: str
    role: str
    outcome: str  # shown | shown, detail withheld | summarised | masked | not retrieved
    rule_id: str | None
    reason: str
    classes: list[str] = field(default_factory=list)
    consents: list[str] = field(default_factory=list)
    found_by: list[str] = field(default_factory=list)
    learning: list[str] = field(default_factory=list)
    evidence_blocked: bool = False

    def sentence(self, ctx: PatientContext) -> str:
        f = ctx.fact(self.fact_id)
        who = {"gp": "The GP", "specialist": "The specialist", "pharmacist": "The pharmacist"}[self.role]
        what = f"'{f.label}' ({f.kind}, from {f.source_system})"
        if self.outcome == "not retrieved":
            return (f"{who} did not receive {what}: Meko retrieval did not select it for this handoff task, so it "
                    "was never put in front of the access policy.")
        s = f"{who} {'saw' if self.outcome.startswith('shown') else 'did not see'} {what}: {self.outcome} by rule " \
            f"{self.rule_id}. {self.reason}"
        if self.consents:
            notes = [f"{c.id} ({c.scope}, {c.date}{': ' + c.note if c.note else ''})" for c in ctx.consents
                     if c.id in self.consents]
            s += " Consent: " + "; ".join(notes) + "."
        if self.found_by:
            q = self.found_by[0]
            s += (" Included from the complete safety lists (canonical context artifact in Meko)."
                  if q == "complete lists" else f" Retrieved by Meko query '{q}'.")
        if self.learning:
            s += f" Changed by clinician learning {', '.join(self.learning)}."
        if self.evidence_blocked:
            s += " It was also kept out of evidence searches."
        return s


class AuditAgent:
    def __init__(self, meko: MekoClient | None = None) -> None:
        self.meko = meko

    def load_run(self, events: list[TraceEvent], run_id: str | None = None) -> list[TraceEvent]:
        if not events:
            return []
        run_id = run_id or events[-1].run_id
        return [e for e in events if e.run_id == run_id]

    def load_from_meko(self, artifact_hash: str) -> list[TraceEvent]:
        assert self.meko is not None
        return [TraceEvent(**e) for e in self.meko.artifact_get_json(artifact_hash, agent_id=AGENT)]

    def explain_all(self, ctx: PatientContext, events: list[TraceEvent]) -> dict[str, dict[str, Explanation]]:
        """Return {fact_id: {role: Explanation}} for the run in ``events``."""
        found_by: dict[tuple[str, str], list[str]] = {}
        learned: dict[tuple[str, str], list[str]] = {}
        blocked: set[tuple[str, str]] = set()
        decided: dict[tuple[str, str], TraceEvent] = {}
        for e in events:
            if e.type == "retrieve" and e.role:
                for fid in e.data.get("fact_ids", []):
                    found_by.setdefault((fid, e.role), []).append(e.data.get("query", ""))
            elif e.type == "learning_applied" and e.role:
                for fid in e.data.get("facts", []):
                    learned.setdefault((fid, e.role), []).append(e.data.get("learning_id", ""))
            elif e.type == "query_blocked" and e.role and e.fact_id:
                blocked.add((e.fact_id, e.role))
            elif e.type in DECISION_TYPES and e.role and e.fact_id:
                decided[(e.fact_id, e.role)] = e
        out: dict[str, dict[str, Explanation]] = {}
        for f in ctx.facts:
            row: dict[str, Explanation] = {}
            for role in ROLES:
                k = (f.id, role)
                ev = decided.get(k)
                if ev is None:
                    row[role] = Explanation(f.id, role, "not retrieved", None,
                                            "Not selected by Meko retrieval for this task.", list(f.classes))
                else:
                    row[role] = Explanation(f.id, role, DECISION_TYPES[ev.type], ev.rule_id, ev.reason,
                                            list(ev.data.get("classes", [])), list(ev.data.get("consents", [])),
                                            found_by.get(k, []), learned.get(k, []), k in blocked)
            out[f.id] = row
        return out

    def ask(self, ctx: PatientContext, events: list[TraceEvent], question: str) -> list[str]:
        """Answer a plain-English 'why' question by matching facts and roles named in it."""
        q = question.lower()
        roles = [r for r in ROLES if r in q or (r == "gp" and "general practitioner" in q)] or list(ROLES)
        words = {w for w in re.findall(r"[a-z0-9]+", q) if len(w) > 2} - {
            "why", "did", "does", "the", "not", "see", "can", "cant", "can't", "this", "that", "what", "was",
            "were", "for", "and", "specialist", "pharmacist", "see", "saw", "get", "who", "how", "agent",
            "doesn", "didn", "show", "shown", "hidden", "masked", "visible", "patient", "she", "his", "her"}
        scored = []
        current_labels = {f.label for f in ctx.facts if f.status != "superseded"}
        for f in ctx.facts:
            if f.status == "superseded" and f.label in current_labels:
                continue  # explain the current entry, not an older duplicate
            hay = f" {f.label} {f.value} {f.detail or ''} {' '.join(f.classes)} {f.kind} ".lower()
            score = sum(1 for w in words if (w[:6] if len(w) > 6 else w) in hay)
            if score:
                scored.append((score, f))
        scored.sort(key=lambda x: -x[0])
        if not scored:
            return ["No fact in this patient's record matches that question. Try naming the item, e.g. "
                    "'Why can't the specialist see the HIV diagnosis?'"]
        top = scored[0][0]
        table = self.explain_all(ctx, events)
        answers = []
        for score, f in scored:
            if score < top:
                break
            for role in roles:
                answers.append(table[f.id][role].sentence(ctx))
        return answers[:8]

    @staticmethod
    def summary(table: dict[str, dict[str, Explanation]]) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {r: {} for r in ROLES}
        for row in table.values():
            for role, ex in row.items():
                out[role][ex.outcome] = out[role].get(ex.outcome, 0) + 1
        return out


def meko_calls_table(meko: MekoClient, limit: int = 200) -> list[dict[str, Any]]:
    return [{"tool": c.tool, "agent": c.agent_id, "ms": round(c.latency_ms, 1), "args": c.summary, "ok": c.ok}
            for c in meko.calls[-limit:]]
