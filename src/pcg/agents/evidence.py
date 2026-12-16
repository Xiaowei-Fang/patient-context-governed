"""Evidence agent.

Searches the Meko knowledge base (paraphrased public guidance, uploaded from
``data/guidelines``) for material relevant to what the receiving role is
allowed to see, and returns cited snippets.

Two governance properties:
* it builds search queries only from facts visible to the role, so withheld
  information never leaks through an evidence lookup (logged as ``query_blocked``);
* it returns reference material with its source, never a recommendation for
  the patient. This is not an AI doctor.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import DATA_DIR
from ..meko import MekoClient
from ..trace import TraceRecorder
from .governor import RoleView

AGENT = "evidence-agent"
DISCLAIMER = ("Reference material from public guidance, paraphrased for this demo. Not a recommendation for "
              "this patient; check the source and use clinical judgement.")


@dataclass
class Citation:
    title: str
    source: str
    url: str
    snippet: str
    query: str
    score: float

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def _front_matter(text: str) -> tuple[dict[str, str], str]:
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    if not m:
        return {}, text
    meta = dict(line.split(":", 1) for line in m.group(1).splitlines() if ":" in line)
    return {k.strip(): v.strip() for k, v in meta.items()}, m.group(2)


def corpus_files() -> list[Path]:
    return sorted(p for p in (DATA_DIR / "guidelines").glob("*.md") if p.name != "README.md")


def ensure_corpus(meko: MekoClient, state_dir: Path) -> dict[str, str]:
    """Upload the guidance corpus to the Meko knowledge base once (idempotent)."""
    reg_path = state_dir / "kb_registry.json"
    reg: dict[str, str] = json.loads(reg_path.read_text()) if reg_path.exists() else {}
    key_prefix = f"{meko.mode}:{meko.datapack_name}:"
    for p in corpus_files():
        k = key_prefix + p.name
        if k in reg:
            continue
        reg[k] = meko.kb_upload(p.name, p.read_bytes())
    state_dir.mkdir(parents=True, exist_ok=True)
    reg_path.write_text(json.dumps(reg, indent=1))
    return reg


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def hit_text(hit: dict[str, Any]) -> str:
    """Passage text of a knowledge-base hit (live: ``chunk_text``; mock: ``content``)."""
    return str(hit.get("chunk_text") or hit.get("content") or hit.get("text") or "")


def hit_score(hit: dict[str, Any]) -> float:
    return float(hit.get("score") or hit.get("rerank_score") or hit.get("relevance") or 0)


class EvidenceAgent:
    def __init__(self, meko: MekoClient) -> None:
        self.meko = meko
        self._meta = {p.name: _front_matter(p.read_text()) for p in corpus_files()}
        self._norm_body = {name: _norm(body) for name, (_, body) in self._meta.items()}
        self._cache: dict[str, list[dict[str, Any]]] = {}
        self._used: set[str] = set()

    def _source_for(self, hit: dict[str, Any]) -> tuple[str, dict[str, str]]:
        """Map a hit to its guidance file. Live hits carry only a document id, so match on the text."""
        name = str(hit.get("filename") or (hit.get("document") or {}).get("filename") or "")
        if name in self._meta:
            return name, self._meta[name][0]
        # The live chunker prefixes passages with "Section: <heading>"; drop such lines and front matter.
        _, body = _front_matter(hit_text(hit))
        body = "\n".join(line for line in body.splitlines() if not line.startswith("Section:"))
        probe = _norm(body)
        if probe:
            for size in (80, 40):
                window = probe[len(probe) // 3: len(probe) // 3 + size]
                for fname, nb in self._norm_body.items():
                    if len(window) >= 20 and window in nb:
                        return fname, self._meta[fname][0]
            words = set(probe.split())
            best, score = None, 0.0
            for fname, nb in self._norm_body.items():
                s = len(words & set(nb.split())) / (len(words) or 1)
                if s > score:
                    best, score = fname, s
            if best and score >= 0.7:
                return best, self._meta[best][0]
        return name or "unknown", {}

    def _search(self, q: str) -> list[dict[str, Any]]:
        """knowledgebase_search, once per distinct query in a handoff. Promoted clinician learnings also live
        in the knowledge base on the real server; they are not guidance, so they are skipped here."""
        if q not in self._cache:
            hits = self.meko.kb_search(q, agent_id=AGENT, limit=3)
            self._cache[q] = [h for h in hits if (h.get("metadata_filters") or {}).get("source") != "memory"]
        return self._cache[q]

    def prefetch(self, queries: list[str]) -> list[str]:
        """Search every not-yet-seen query concurrently; returns the queries that were sent."""
        todo = [q for q in dict.fromkeys(queries) if q not in self._cache]
        for q, hits in zip(todo, self.meko.kb_search_many(todo, agent_id=AGENT, limit=3)):
            self._cache[q] = [h for h in hits if (h.get("metadata_filters") or {}).get("source") != "memory"]
        return todo

    def queries_for(self, view: RoleView, reason: str) -> list[str]:
        qs = [reason]
        for i in view.visible:
            if i.fact.status != "current":
                continue
            if i.fact.kind in ("problem", "medication"):
                qs.append(i.decision.label)
        return list(dict.fromkeys(qs))[:8]

    def run(self, view: RoleView, reason: str, trace: TraceRecorder, top_k: int = 4) -> list[Citation]:
        blocked = [i for i in view.withheld if i.fact.kind in ("problem", "medication", "note")]
        for i in blocked:
            trace.add(AGENT, "query_blocked", role=view.role, fact_id=i.fact.id, rule_id=i.decision.rule_id,
                      reason="Withheld from this role, so it is not used as an evidence search query "
                             "(prevents leaking through retrieval).")
        best: dict[str, Citation] = {}
        events = []
        queries = self.queries_for(view, reason)
        self.prefetch(queries)
        for q in queries:
            cached = q in self._used  # an earlier role in this handoff already used this result
            self._used.add(q)
            hits = self._search(q)
            for h in hits:
                fname, meta = self._source_for(h)
                if fname == "unknown":
                    continue
                score = hit_score(h)
                _, body = _front_matter(hit_text(h))
                body = "\n".join(line for line in body.splitlines() if not line.startswith("Section:"))
                snippet = " ".join(body.split())[:420]
                if fname not in best or score > best[fname].score:
                    best[fname] = Citation(meta.get("title", fname), meta.get("source", ""), meta.get("url", ""),
                                           snippet, q, score)
            events.append(trace.add(AGENT, "evidence", role=view.role, meko_tool="knowledgebase_search",
                                    reason=f"query: {q}" + (" (reused result from this handoff)" if cached else ""),
                                    data={"query": q, "hits": len(hits), "cached": cached}))
        ranked = sorted(best.values(), key=lambda c: -c.score)
        floor = ranked[0].score * 0.35 if ranked else 0.0
        cites = [c for c in ranked if c.score >= floor][:top_k]
        trace.step(
            AGENT, input=f"Evidence for {view.role} view of {view.patient_id}",
            output="; ".join(f"{c.source}" for c in cites) or "no matching guidance",
            reasoning="Queried the Meko knowledge base only with facts visible to this role; returned cited, "
                      "paraphrased public guidance without patient-specific advice.",
            plan=[f"knowledgebase_search: {q}" for q in queries], events=[e for e in events if e is not None],
        )
        return cites
