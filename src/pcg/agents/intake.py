"""Intake agent.

Turns a multi-source synthetic record bundle into structured, classified,
source-attributed facts; detects stale values, conflicts and duplicates; and
writes the result into Meko:

* each fact -> ``memory_add`` (shared patient-context namespace, ``run_id`` = patient id),
* each stale/conflict finding -> ``memory_add`` so other agents can retrieve it,
* the canonical structured context -> ``artifact_put`` (versioned JSON),
* one decision-trace message for the step -> ``conversation_add_message``.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import date
from pathlib import Path
from typing import Any

from ..meko import MekoClient
from ..models import Consent, Fact, Handoff, PatientContext, load_raw
from ..policy import Policy, load_policy
from ..trace import TraceRecorder

AGENT = "intake-agent"
#: Shared Meko agent namespace for patient facts, readable by every agent in the pipeline.
SHARED_AGENT = "patient-context"
STALE_NOTE_DAYS = 365


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40]


def _d(s: str | None) -> date | None:
    if not s:
        return None
    parts = (s + "-01-01").split("-")[:3]
    try:
        return date(int(parts[0]), int(parts[1]), int(parts[2]))
    except ValueError:
        return None


class IntakeAgent:
    def __init__(self, meko: MekoClient, policy: Policy | None = None, state_dir: Path | None = None) -> None:
        self.meko = meko
        self.policy = policy or load_policy()
        self.state_dir = state_dir

    # ------------------------------------------------------------------
    def normalise(self, raw: dict[str, Any]) -> PatientContext:
        """Pure transformation: raw bundle -> PatientContext (no Meko calls)."""
        pid = raw["patient_id"]
        demo = raw["demographics"]
        facts: list[Fact] = []
        dflags = list(demo.get("flags", []))
        first_src = raw["sources"][0]

        def add(kind: str, label: str, value: str, src: dict[str, Any], *, detail: str | None = None,
                dt: str | None = None, tags: list[str] | None = None, base: str | None = None) -> Fact:
            base_class = base or {"identity": "identifiers", "contact": "contact", "social": "social"}.get(
                kind, "clinical")
            text = " ".join(x for x in (label, value, detail or "") if x)
            classes, fired = self.policy.classify(text, tags)
            fid = f"{pid}:{kind}:{_slug(label)}:{src['source_id']}"
            n = sum(1 for f in facts if f.id.startswith(fid))
            f = Fact(id=fid if n == 0 else f"{fid}:{n + 1}", patient_id=pid, kind=kind, label=label, value=value,
                     detail=detail, date=dt, source_id=src["source_id"], source_system=src["system"],
                     classes=[base_class, *classes], classified_by=fired)
            facts.append(f)
            return f

        ident_src = {"source_id": "demographics", "system": first_src["system"]}
        add("identity", "Name", demo["name"], ident_src)
        if demo.get("preferred_name"):
            add("identity", "Preferred name", demo["preferred_name"], ident_src)
        add("identity", "Date of birth", demo["dob"], ident_src)
        add("identity", "NHS number", demo["nhs_number"], ident_src)
        if demo.get("address"):
            f = add("contact", "Address", demo["address"], ident_src)
            f.flags += [x for x in dflags if "address" in x]
        if demo.get("phone"):
            add("contact", "Phone", demo["phone"], ident_src)

        for src in raw["sources"]:
            for p in src.get("problems", []):
                status_txt = p["status"] + (f" since {p['onset']}" if p.get("onset") else "")
                f = add("problem", p["name"], status_txt, src, detail=p.get("detail"), dt=p.get("onset"))
                if p["status"] != "active":
                    f.status = "historical"
            for m in src.get("medications", []):
                f = add("medication", m["name"], m["dose"], src, detail=m.get("indication"), dt=m.get("date"))
                if m["status"] != "active":
                    f.status = "historical"
                    f.value += " (stopped)"
            for a in src.get("allergies", []):
                if a.get("none_known"):
                    add("allergy", "No known drug allergies", "recorded", src, dt=a.get("recorded"))
                else:
                    add("allergy", f"Allergy: {a['substance']}", a.get("reaction", ""), src, dt=a.get("recorded"))
            for lab in src.get("labs", []):
                val = f"{lab['value']} {lab.get('unit', '')}".strip()
                add("lab", lab["test"], val, src, dt=lab["date"])
            for n in src.get("notes", []):
                add("note", n.get("title", "Note"), f"{n['date']} by {n['author_role']}", src, detail=n["text"],
                    dt=n["date"], tags=n.get("tags", []))
            for s in src.get("social", []):
                if "address" in s["item"].lower():
                    f = add("contact", s["item"], s["value"], src, dt=s.get("date"))
                    f.flags += [x for x in dflags if "address" in x]
                else:
                    add("social", s["item"], s["value"], src, dt=s.get("date"))

        as_of = max(_d(s["exported"]) or date.min for s in raw["sources"])
        ctx = PatientContext(
            patient_id=pid, display_name=demo.get("preferred_name") or demo["name"].split()[0], facts=facts,
            consents=[Consent(**c) for c in raw["consents"]], handoff=Handoff(**raw["handoff"]),
            demographic_flags=dflags,
        )
        self._reconcile(ctx, as_of)
        return ctx

    # ------------------------------------------------------------------
    def _reconcile(self, ctx: PatientContext, as_of: date) -> None:
        """Detect superseded labs, medication conflicts/duplicates, allergy contradictions, stale notes."""
        facts = ctx.facts
        issues = ctx.issues

        # 1. Labs: newest value per test is current; older ones are superseded.
        by_test: dict[str, list[Fact]] = {}
        for f in facts:
            if f.kind == "lab":
                by_test.setdefault(f.label.lower(), []).append(f)
        for test, fs in by_test.items():
            fs.sort(key=lambda f: f.date or "", reverse=True)
            for old in fs[1:]:
                old.status = "superseded"
                old.related.append(fs[0].id)
                old.note = f"Superseded by {fs[0].value} on {fs[0].date}."
                if old.source_id != fs[0].source_id:
                    issues.append({"type": "stale", "facts": [old.id, fs[0].id],
                                   "message": f"{fs[0].label} {old.value} ({old.date}, {old.source_system}) is out of "
                                              f"date; newest is {fs[0].value} ({fs[0].date})."})

        # 2. Medications: same drug from several sources.
        by_med: dict[str, list[Fact]] = {}
        for f in facts:
            if f.kind == "medication" and f.status == "current":
                by_med.setdefault(f.label.lower(), []).append(f)
        for med, fs in by_med.items():
            if len(fs) < 2:
                continue
            fs.sort(key=lambda f: f.date or "", reverse=True)
            newest = fs[0]
            for other in fs[1:]:
                if other.value.lower() == newest.value.lower():
                    other.status = "superseded"
                    other.note = f"Duplicate of {newest.source_system} entry."
                    other.related.append(newest.id)
                    if not newest.detail and other.detail:
                        newest.detail = other.detail
                        newest.classes = list(dict.fromkeys(newest.classes + other.classes))
                    continue
                other.status = "superseded"
                other.related.append(newest.id)
                newest.related.append(other.id)
                for f in (newest, other):
                    f.flags.append("conflict")
                newest.note = (f"Dose differs from {other.source_system} ({other.value}, {other.date}). Newest record "
                               "kept as current; needs clinician confirmation.")
                other.note = f"Older dose; conflicts with {newest.source_system} ({newest.value})."
                issues.append({"type": "conflict", "facts": [newest.id, other.id],
                               "message": f"{newest.label} dose conflict: {newest.value} ({newest.source_system}, "
                                          f"{newest.date}) vs {other.value} ({other.source_system}, {other.date}). "
                                          "Using newest; needs clinician confirmation."})

        # 3. Allergies: a recorded allergy contradicts a 'no known allergies' entry.
        allergies = [f for f in facts if f.kind == "allergy"]
        nkda = [f for f in allergies if f.label.startswith("No known")]
        real = [f for f in allergies if not f.label.startswith("No known")]
        if nkda and real:
            for f in nkda:
                f.status = "disputed"
                f.flags.append("conflict")
                f.note = "Contradicts a recorded allergy. Fail-safe: treat the allergy as present until reconciled."
            for f in real:
                f.flags.append("conflict")
                f.note = "Another source records no known allergies. Kept as active (fail-safe)."
            issues.append({"type": "conflict", "facts": [f.id for f in real + nkda],
                           "message": "Allergy records disagree: " + ", ".join(f"{f.label} ({f.source_system})"
                                                                              for f in real)
                                      + " vs 'no known drug allergies' (" + ", ".join(f.source_system for f in nkda)
                                      + "). Fail-safe: allergy treated as present."})

        # 4. Notes and contacts from old sources.
        for f in facts:
            d = _d(f.date)
            if f.kind == "note" and d and (as_of - d).days > STALE_NOTE_DAYS and f.status == "current":
                f.status = "historical"
                f.flags.append("stale")
                f.note = f"Written {(as_of - d).days // 30} months before this handoff; may be out of date."
            if f.kind == "contact" and "former" in f.value.lower():
                f.status = "superseded"
                f.flags.append("stale")
                f.note = "Outdated address from an old hospital record. Do not use."
                issues.append({"type": "stale", "facts": [f.id],
                               "message": f"Outdated address on {f.source_system}. Do not use for contact."})

    # ------------------------------------------------------------------
    def run(self, patient_id: str, trace: TraceRecorder, force: bool = False) -> PatientContext:
        t0 = time.perf_counter()
        raw = load_raw(patient_id)
        raw_hash = hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()[:16]
        reg_path = self.state_dir / "registry.json" if self.state_dir else None
        registry = json.loads(reg_path.read_text()) if reg_path and reg_path.exists() else {}
        prev = registry.get(f"{self.meko.mode}:{self.meko.datapack_name}:{patient_id}")
        if not force and prev and prev.get("raw_hash") == raw_hash and self.state_dir:
            ctx = load_context(self.state_dir, patient_id, self.meko)
            trace.add(AGENT, "write", reason="Record unchanged since last intake; reusing facts already in Meko",
                      data={"artifact": prev["context_artifact"]})
            return ctx
        ctx = self.normalise(raw)
        events = []
        for f in ctx.facts:
            ids = self.meko.memory_add(
                f.as_text(), agent_id=SHARED_AGENT, run_id=patient_id,
                metadata={"fact_id": f.id, "kind": f.kind, "classes": f.classes, "status": f.status,
                          "source": f.source_id, "synthetic": True},
            )
            events.append(trace.add(AGENT, "write", fact_id=f.id, meko_tool="memory_add",
                                    reason=f"Stored {f.kind} from {f.source_system}",
                                    data={"memory_ids": ids, "classes": f.classes,
                                          "classified_by": f.classified_by}))
        for issue in ctx.issues:
            self.meko.memory_add(f"[issue:{issue['type']}] {issue['message']}", agent_id=SHARED_AGENT,
                                 run_id=patient_id, metadata={"issue": issue["type"], "facts": issue["facts"]})
            events.append(trace.add(AGENT, issue["type"], fact_id=issue["facts"][0], meko_tool="memory_add",
                                    reason=issue["message"], data={"facts": issue["facts"]}))
        content_hash = self.meko.artifact_put_json(f"context-{patient_id}.json", ctx.model_dump(), agent_id=AGENT)
        self.meko.memory_add(f"[pcg-index] canonical context for {patient_id} artifact={content_hash}",
                             agent_id=SHARED_AGENT, run_id=patient_id, metadata={"artifact": content_hash})
        if self.state_dir and reg_path:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            registry[f"{self.meko.mode}:{self.meko.datapack_name}:{patient_id}"] = {
                "context_artifact": content_hash, "raw_hash": raw_hash, "ts": time.time()}
            reg_path.write_text(json.dumps(registry, indent=1))
            (self.state_dir / f"context-{patient_id}.json").write_text(ctx.model_dump_json(indent=1))
        trace.step(
            AGENT, input=f"Raw bundle {patient_id}: {len(raw['sources'])} sources",
            output=f"{len(ctx.facts)} facts, {len(ctx.issues)} issues; context artifact {content_hash[:12]}",
            reasoning="Normalised every source entry into a fact, classified sensitivity with policy rules, "
                      "marked superseded/duplicate/conflicting entries, and stored facts in Meko memory.",
            plan=["normalise sources", "classify sensitivity", "reconcile stale/conflicts", "memory_add facts",
                  "artifact_put canonical context"],
            events=events,
        )
        trace.add(AGENT, "token_usage", data={"elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)})
        return ctx


def load_context(state_dir: Path, patient_id: str, meko: MekoClient | None = None) -> PatientContext:
    """Load the canonical context: local cache first, else the Meko artifact named in the registry."""
    cache = state_dir / f"context-{patient_id}.json"
    if cache.exists():
        return PatientContext.model_validate_json(cache.read_text())
    reg = state_dir / "registry.json"
    if meko and reg.exists():
        key = f"{meko.mode}:{meko.datapack_name}:{patient_id}"
        h = json.loads(reg.read_text()).get(key, {}).get("context_artifact")
        if h:
            return PatientContext.model_validate(meko.artifact_get_json(h))
    raise FileNotFoundError(f"No intake context for {patient_id}; run intake first.")
