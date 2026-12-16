"""Access governor.

Builds the role-specific view of one patient's context for one handoff task:

1. plans sub-queries from the task (with clinical query expansion),
2. retrieves only the relevant slices from Meko (``memory_search`` scoped to
   the patient), plus a fixed safety query (allergies, conflicts),
3. applies clinician learnings (corrections and preferences) found in Meko,
4. runs every retrieved fact through the access policy, and
5. writes a trace event for each retrieval and each disclose/redact/summarise/mask decision.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

import yaml

from ..config import DATA_DIR
from ..meko import MekoClient, memory_text
from ..models import Fact, Learning, PatientContext, Role
from ..policy import Decision, Policy, load_policy
from ..trace import ACTION_TO_EVENT, TraceRecorder
from .intake import SHARED_AGENT

AGENT = "access-governor"
_FACT_TAG = re.compile(r"\[fact:([^\]]+)\]")
SAFETY_QUERIES = ["allergy allergic reaction anaphylaxis", "issue conflict stale dose"]
IDENTITY_KINDS = {"identity"}
COMPLETE_KINDS = {"allergy", "medication", "problem"}
KIND_ORDER = ["identity", "contact", "allergy", "problem", "medication", "lab", "note", "social"]


@lru_cache(maxsize=1)
def _expansions() -> dict[str, list[str]]:
    return yaml.safe_load((DATA_DIR / "policy" / "query_expansion.yaml").read_text())


def plan_queries(task: str) -> list[str]:
    """Split a handoff task into topic queries and expand each with clinical synonyms."""
    parts = [p.strip(" .") for p in re.split(r"[,:;]| and ", task) if len(p.strip()) > 3]
    queries = []
    for p in parts:
        low = p.lower()
        extra = [w for key, words in _expansions().items() if key in low for w in words]
        queries.append(" ".join([p, *dict.fromkeys(extra)]))
    return queries


@dataclass
class ViewItem:
    fact: Fact
    decision: Decision
    learned: list[str] = field(default_factory=list)  # learning ids applied to this fact

    def as_dict(self) -> dict[str, Any]:
        d = self.decision
        return {"fact_id": d.fact_id, "kind": self.fact.kind, "status": self.fact.status, "flags": self.fact.flags,
                "date": self.fact.date, "source": self.fact.source_system, "action": d.action, "rule_id": d.rule_id,
                "reason": d.reason, "label": d.label, "value": d.value, "detail": d.detail,
                "note": self.fact.note if d.visible else None, "learned": self.learned}


@dataclass
class RoleView:
    patient_id: str
    role: Role
    task: str
    items: list[ViewItem]
    issues: list[str]
    retrieved_ids: list[str]
    queries: list[str]
    learnings_applied: list[str]

    @property
    def visible(self) -> list[ViewItem]:
        return [i for i in self.items if i.decision.visible]

    @property
    def withheld(self) -> list[ViewItem]:
        return [i for i in self.items if not i.decision.visible]

    @property
    def trends(self) -> dict[str, list[ViewItem]]:
        """Lab series the role asked to see as a trend (learned preference), oldest first."""
        out: dict[str, list[ViewItem]] = {}
        for i in self.items:
            if i.fact.kind == "lab" and i.decision.visible and any("show_trend" in x for x in i.learned):
                out.setdefault(i.fact.label, []).append(i)
        for k in out:
            out[k].sort(key=lambda i: i.fact.date or "")
        return out

    def render_text(self) -> str:
        """The context slice handed to the receiving clinician (or to an LLM)."""
        lines = [f"Handoff context for {self.patient_id} | role: {self.role} | task: {self.task}"]
        trends = self.trends
        in_trend = {i.fact.id for series in trends.values() for i in series}
        for kind in KIND_ORDER:
            if kind == "lab":
                for label, series in trends.items():
                    pts = " -> ".join(f"{i.decision.value} [{i.fact.date}]" for i in series)
                    lines.append(f"- lab: {label} trend (learned preference): {pts}")
            rows = [i for i in self.items if i.fact.kind == kind and i.fact.id not in in_trend
                    and i.fact.status != "superseded"]
            for i in rows:
                d = i.decision
                if d.action == "mask":
                    lines.append(f"- {kind}: {d.label} ({d.reason})")
                    continue
                s = f"- {kind}: {d.label}: {d.value}".rstrip(": ")
                if d.detail:
                    s += f" ({d.detail})"
                if i.fact.date and d.visible:
                    s += f" [{i.fact.date}]"
                if i.fact.status != "current" and d.visible:
                    s += f" <{i.fact.status}>"
                if d.visible and "conflict" in i.fact.flags:
                    s += " <conflict: unconfirmed>"
                if d.visible and "clinician_confirmed" in i.fact.flags:
                    s += " <clinician confirmed>"
                lines.append(s)
        lines += [f"! {msg}" for msg in self.issues]
        return "\n".join(lines)


class GovernorAgent:
    def __init__(self, meko: MekoClient, policy: Policy | None = None) -> None:
        self.meko = meko
        self.policy = policy or load_policy()
        #: one handoff asks the same sub-queries for every role; search Meko once per (patient, query)
        self._cache: dict[tuple[str, str, int], list[dict[str, Any]]] = {}

    # ------------------------------------------------------------------
    def retrieve(self, ctx: PatientContext, queries: list[str], trace: TraceRecorder,
                 role: Role, limit: int = 12) -> list[str]:
        """Run the sub-queries against Meko and map hits back to canonical fact ids (in rank order)."""
        found: list[str] = []
        all_q = list(dict.fromkeys([*queries, *SAFETY_QUERIES]))
        fresh = {(ctx.patient_id, q, limit) for q in all_q} - set(self._cache)
        todo = [q for q in all_q if (ctx.patient_id, q, limit) in fresh]
        # the sub-queries are independent, so they go to Meko concurrently
        for q, hits in zip(todo, self.meko.memory_search_many(todo, agent_id=SHARED_AGENT, run_id=ctx.patient_id,
                                                               limit=limit)):
            self._cache[(ctx.patient_id, q, limit)] = hits
        for q in all_q:
            key = (ctx.patient_id, q, limit)
            cached = key not in fresh
            hits = self._cache[key]
            ids = []
            for h in hits:
                for fid in self._map_hit(ctx, h):
                    ids.append(fid)
                    if fid not in found:
                        found.append(fid)
            trace.add(AGENT, "retrieve", role=role, meko_tool="memory_search",
                      reason=f"query: {q}" + (" (reused result from this handoff)" if cached else ""),
                      data={"query": q, "hits": len(hits), "fact_ids": ids, "cached": cached})
        # Complete lists that every handoff needs, taken from the canonical context artifact
        # (a top-k search must never silently drop a current medicine or allergy).
        added = []
        for f in ctx.facts:
            complete = f.kind in COMPLETE_KINDS and f.status in ("current", "disputed")
            if (f.kind in IDENTITY_KINDS or complete) and f.id not in found:
                found.append(f.id)
                added.append(f.id)
        trace.add(AGENT, "retrieve", role=role, meko_tool="artifact_get",
                  reason="Complete safety lists (identity, allergies, current medicines, active problems) "
                         "from the canonical context artifact",
                  data={"query": "complete lists", "hits": len(added), "fact_ids": added})
        return found

    @staticmethod
    def _map_hit(ctx: PatientContext, hit: dict[str, Any]) -> list[str]:
        meta = hit.get("metadata") or {}
        if meta.get("fact_id"):
            return [str(meta["fact_id"])]
        text = memory_text(hit)
        tags = _FACT_TAG.findall(text)
        if tags:
            return tags
        # Fallback when the store rewrote the text: best token overlap with a canonical fact.
        words = set(re.findall(r"[a-z0-9]+", text.lower()))
        best, score = None, 0.0
        for f in ctx.facts:
            fw = set(re.findall(r"[a-z0-9]+", f.as_text().lower()))
            s = len(words & fw) / (len(fw) or 1)
            if s > score:
                best, score = f.id, s
        return [best] if best and score >= 0.6 else []

    # ------------------------------------------------------------------
    def build_view(self, ctx: PatientContext, role: Role, trace: TraceRecorder,
                   learnings: list[Learning] | None = None, task: str | None = None) -> RoleView:
        task = task or ctx.handoff.task
        queries = plan_queries(task)
        retrieved = self.retrieve(ctx, queries, trace, role)
        facts = {f.id: f.model_copy(deep=True) for f in ctx.facts}
        applied: dict[str, list[str]] = {}
        learn_ids: list[str] = []
        for lr in learnings or []:
            if role not in lr.roles or (lr.patient_id and lr.patient_id != ctx.patient_id):
                continue
            touched = self._apply_learning(lr, facts, retrieved)
            if touched:
                learn_ids.append(lr.id)
                for fid in touched:
                    applied.setdefault(fid, []).append(f"{lr.id}:{lr.preference or 'correction'}")
                trace.add(AGENT, "learning_applied", role=role, fact_id=touched[0], meko_tool="memory_search",
                          reason=f"Applied {lr.kind} by {lr.author}: {lr.reason}",
                          data={"learning_id": lr.id, "facts": touched, "memory_id": lr.memory_id})

        items: list[ViewItem] = []
        events = []
        for fid in retrieved:
            f = facts.get(fid)
            if f is None:
                continue
            d = self.policy.decide(f, role, ctx.consents, ctx.demographic_flags)
            items.append(ViewItem(f, d, applied.get(fid, [])))
            events.append(trace.add(AGENT, ACTION_TO_EVENT[d.action], role=role, fact_id=fid, rule_id=d.rule_id,
                                    reason=d.reason, data={"classes": d.classes, "consents": d.consent_ids}))
        items.sort(key=lambda i: KIND_ORDER.index(i.fact.kind))
        issues = self._issues_for_role(ctx, items, facts)
        view = RoleView(ctx.patient_id, role, task, items, issues, retrieved, queries, learn_ids)
        trace.step(
            AGENT, input=f"{role} view of {ctx.patient_id}; task: {task}",
            output=f"{len(view.visible)} facts visible, {len(view.withheld)} withheld, "
                   f"{len(ctx.facts) - len(retrieved)} not retrieved (irrelevant to task)",
            reasoning="Retrieved task-relevant slices from Meko, applied clinician learnings, then applied the "
                      "ordered access policy; every decision cites a rule id.",
            plan=[f"memory_search: {q}" for q in queries] + ["policy.decide per fact"],
            events=events,
        )
        return view

    @staticmethod
    def _apply_learning(lr: Learning, facts: dict[str, Fact], retrieved: list[str]) -> list[str]:
        target = lr.target.lower()
        matches = [f for f in facts.values() if f.label.lower() == target]
        if not matches:
            return []
        if lr.kind == "field_correction" and lr.value:
            current = [f for f in matches if f.status == "current"] or matches
            keep = current[0]
            keep.value, keep.status = lr.value, "current"
            keep.flags = [x for x in keep.flags if x != "conflict"] + ["clinician_confirmed"]
            keep.note = f"Confirmed by {lr.author}: {lr.reason}"
            for other in matches:
                if other is not keep:
                    other.status = "superseded"
                    other.flags = [x for x in other.flags if x != "conflict"]
                    other.note = f"Resolved by clinician correction {lr.id}."
            if keep.id not in retrieved:
                retrieved.append(keep.id)
            return [f.id for f in matches]
        if lr.kind == "preference" and lr.preference == "show_trend":
            # Include every value of this test, oldest to newest, as a trend.
            hist = sorted(matches, key=lambda f: f.date or "")
            for f in hist:
                if f.id not in retrieved:
                    retrieved.append(f.id)
            return [f.id for f in hist]
        return []

    def _issues_for_role(self, ctx: PatientContext, items: list[ViewItem], facts: dict[str, Fact]) -> list[str]:
        visible = {i.fact.id for i in items if i.decision.visible}
        role_items = {i.fact.id for i in items}
        out = []
        for issue in ctx.issues:
            fids = issue["facts"]
            if any("clinician_confirmed" in facts[f].flags for f in fids):
                continue  # resolved by a clinician correction
            if not set(fids) & role_items:
                continue
            if set(fids) <= visible:
                out.append(issue["message"])
            else:
                out.append("A data-quality issue involves information withheld from this role; ask the GP.")
        return list(dict.fromkeys(out))
