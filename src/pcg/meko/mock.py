"""Offline, in-memory stand-in for the Meko MCP server.

It accepts the same tool names and argument names as the hosted Meko MCP
server and returns results of the same general shape, so agents and tests run
without network or credentials. Retrieval is a small BM25 over the stored text
(the real Meko uses hybrid semantic + keyword + entity search).

State is persisted to a JSON file so separate CLI runs and the web UI share
one "datapack", just as they would with the real Meko.

TODO(meko-live): nothing to change here. Set MEKO_MODE=live and MEKO_API_KEY
to use the real Meko; see README "Switching to real Meko".
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import threading
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from .transport import MekoError

_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "is", "are", "at",
    "by", "be", "this", "that", "as", "it", "from", "was", "were", "has", "have", "not",
}


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]


def bm25_rank(query: str, docs: list[tuple[str, str]], limit: int) -> list[tuple[str, float]]:
    """Rank (doc_id, text) pairs against a query with BM25. Returns (doc_id, score)."""
    q = tokenize(query)
    if not q or not docs:
        return []
    toks = {doc_id: tokenize(text) for doc_id, text in docs}
    n = len(docs)
    avgdl = sum(len(t) for t in toks.values()) / n or 1.0
    df: Counter[str] = Counter()
    for t in toks.values():
        df.update(set(t))
    k1, b = 1.4, 0.75
    scored: list[tuple[str, float]] = []
    for doc_id, t in toks.items():
        tf = Counter(t)
        dl = len(t) or 1
        s = 0.0
        for term in q:
            if term not in tf:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            s += idf * tf[term] * (k1 + 1) / (tf[term] + k1 * (1 - b + b * dl / avgdl))
        if s > 0:
            scored.append((doc_id, s))
    scored.sort(key=lambda x: -x[1])
    return scored[:limit]


class MockTransport:
    """In-memory Meko. Thread-safe; persisted to ``state_file`` after each write."""

    mode = "mock"

    def __init__(self, state_file: Path | None = None) -> None:
        self._lock = threading.RLock()
        self._file = state_file
        self.state: dict[str, Any] = {
            "datapacks": {}, "memories": {}, "kb": {}, "conversations": {}, "artifacts": {},
            "pending_uploads": {},
        }
        if state_file and state_file.exists():
            self.state.update(json.loads(state_file.read_text()))

    # -- plumbing ---------------------------------------------------------
    def _save(self) -> None:
        if self._file:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state))
            tmp.replace(self._file)

    def close(self) -> None:
        with self._lock:
            self._save()

    def reset(self) -> None:
        with self._lock:
            for k in self.state:
                self.state[k] = {}
            self._save()

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        handler = getattr(self, f"_t_{tool}", None)
        if handler is None:
            raise MekoError(f"mock Meko: unknown tool {tool!r}")
        with self._lock:
            result = handler(**{k: v for k, v in arguments.items() if v is not None})
            if not tool.endswith(("_search", "_get", "_list", "_get_all", "_describe", "_status")):
                self._save()
            return result

    def upload(self, url: str, fields: dict[str, str], filename: str, data: bytes) -> None:
        with self._lock:
            key = url.removeprefix("mock://upload/")
            pending = self.state["pending_uploads"].pop(key, None)
            if pending is None:
                raise MekoError("mock Meko: unknown upload URL")
            text = data.decode("utf-8", errors="replace")
            self.state["kb"][key] = {
                "document_id": key, "filename": filename, "datapack_id": pending["datapack_id"],
                "chunks": _chunk(text), "state": "completed", "created": time.time(),
            }
            self._save()

    @staticmethod
    def _dp(datapack_id: str | None) -> str:
        if not datapack_id:
            raise MekoError("datapack_id is required")
        return datapack_id

    # -- datapacks --------------------------------------------------------
    def _t_datapack_list(self, query: str | None = None, limit: int = 50, **_: Any) -> dict[str, Any]:
        dps = list(self.state["datapacks"].values())
        if query:
            dps = [d for d in dps if query.lower() in d["name"].lower()]
        return {"datapacks": dps[:limit]}

    def _t_datapack_create(self, name: str, **_: Any) -> dict[str, Any]:
        dp_id = "dp_" + uuid.uuid5(uuid.NAMESPACE_URL, name).hex[:16]
        self.state["datapacks"].setdefault(dp_id, {"datapack_id": dp_id, "name": name})
        return {"datapack_id": dp_id, "name": name}

    def _t_datapack_describe(self, datapack_id: str, **_: Any) -> dict[str, Any]:
        dp = self.state["datapacks"].get(datapack_id)
        if not dp:
            raise MekoError("datapack not found")
        mems = [m for m in self.state["memories"].values() if m["datapack_id"] == datapack_id]
        docs = [d for d in self.state["kb"].values() if d["datapack_id"] == datapack_id]
        return {**dp, "memory_count": len(mems), "knowledge_count": len(docs)}

    # -- memory -----------------------------------------------------------
    def _t_memory_add(self, text: str | None = None, datapack_id: str | None = None,
                      agent_id: str | None = None, run_id: str | None = None,
                      metadata: dict[str, Any] | None = None, conversation_id: str | None = None,
                      messages: list[Any] | None = None, **_: Any) -> dict[str, Any]:
        dp = self._dp(datapack_id)
        body = text or "\n".join(str(m.get("content", m)) for m in (messages or []))
        mem_id = "mem_" + uuid.uuid4().hex[:12]
        self.state["memories"][mem_id] = {
            "id": mem_id, "memory": body, "datapack_id": dp, "agent_id": agent_id,
            "run_id": run_id, "metadata": metadata or {}, "conversation_id": conversation_id,
            "promoted": False, "created_at": time.time(), "updated_at": time.time(),
        }
        return {"results": [{"id": mem_id, "memory": body, "event": "ADD"}]}

    def _scope(self, datapack_id: str, agent_id: str | None, run_id: str | None,
               promoted: bool | None = None) -> list[dict[str, Any]]:
        out = []
        for m in self.state["memories"].values():
            if m["datapack_id"] != datapack_id:
                continue
            if run_id and m.get("run_id") != run_id:
                continue
            if agent_id and m.get("agent_id") != agent_id:
                continue
            # Like the real server, promotion moves a memory out of the private store: searches and
            # plain listings stop returning it; memory_get_all(promoted=True) lists it.
            if bool(m.get("promoted")) != bool(promoted):
                continue
            out.append(m)
        return out

    def _t_memory_search(self, query: str, datapack_id: str | None = None, agent_id: str | None = None,
                         run_id: str | None = None, limit: int = 10, **_: Any) -> dict[str, Any]:
        pool = self._scope(self._dp(datapack_id), agent_id, run_id)
        by_id = {m["id"]: m for m in pool}
        docs = [(m["id"], m["memory"] + " " + " ".join(str(v) for v in m["metadata"].values())) for m in pool]
        ranked = bm25_rank(query, docs, limit)
        return {"results": [{**_public(by_id[i]), "score": round(s, 4)} for i, s in ranked]}

    def _t_memory_get_all(self, datapack_id: str | None = None, agent_id: str | None = None,
                          run_id: str | None = None, promoted: bool | None = None,
                          page: int = 1, page_size: int = 20, **_: Any) -> dict[str, Any]:
        # Promoted listing is datapack-wide (the owner sees every agent's learnings).
        pool = sorted(self._scope(self._dp(datapack_id), None if promoted else agent_id, run_id, promoted),
                      key=lambda m: m["created_at"])
        page_size = max(1, min(int(page_size), 100))
        total_pages = max(1, math.ceil(len(pool) / page_size))
        chunk = pool[(page - 1) * page_size: page * page_size]
        if promoted:  # same shape as the live server
            return {"promoted_memories": [{"id": m["id"], "data": m["memory"], "agent_id": m["agent_id"],
                                           "conversation_id": m.get("conversation_id"),
                                           "created_at": m["created_at"]} for m in chunk],
                    "total": len(pool), "page": page, "total_pages": total_pages}
        return {"memories": [{**_public(m), "data": m["memory"]} for m in chunk], "total": len(pool),
                "page": page, "total_pages": total_pages}

    def _t_memory_get_by_id(self, memory_id: str, **_: Any) -> dict[str, Any]:
        m = self.state["memories"].get(memory_id)
        if not m:
            raise MekoError("memory not found")
        return _public(m)

    def _t_memory_update(self, memory_id: str, text: str, **_: Any) -> dict[str, Any]:
        m = self.state["memories"].get(memory_id)
        if not m:
            raise MekoError("memory not found")
        m["memory"], m["updated_at"] = text, time.time()
        return {"id": memory_id, "memory": text, "event": "UPDATE"}

    def _t_memory_delete_by_id(self, memory_id: str, **_: Any) -> dict[str, Any]:
        self.state["memories"].pop(memory_id, None)
        return {"deleted": memory_id}

    def _t_memory_delete_all(self, datapack_id: str | None = None, agent_id: str | None = None,
                             run_id: str | None = None, **_: Any) -> dict[str, Any]:
        dp = self._dp(datapack_id)
        doomed = [k for k, m in self.state["memories"].items() if m["datapack_id"] == dp
                  and not m.get("promoted")
                  and (not agent_id or m.get("agent_id") == agent_id)
                  and (not run_id or m.get("run_id") == run_id)]
        for k in doomed:
            del self.state["memories"][k]
        return {"deleted": len(doomed), "complete": True}

    def _t_memory_promote(self, memory_ids: list[str], datapack_id: str | None = None, **_: Any) -> dict[str, Any]:
        done = []
        for mid in memory_ids:
            m = self.state["memories"].get(mid)
            if m and m["datapack_id"] == datapack_id:
                m["promoted"] = True
                done.append(mid)
        return {"inserted_ids": done, "updated_ids": [], "not_found_ids": [i for i in memory_ids if i not in done]}

    # -- knowledge base ---------------------------------------------------
    def _t_knowledgebase_upload_document(self, filename: str, size: int, content_hash: str,
                                         datapack_id: str | None = None, **_: Any) -> dict[str, Any]:
        dp = self._dp(datapack_id)
        key = f"{dp}/{content_hash}"
        if key in self.state["kb"]:
            return {"already_uploaded": True, "key": key}
        self.state["pending_uploads"][key] = {"datapack_id": dp, "filename": filename, "size": size}
        return {"upload_url": f"mock://upload/{key}", "fields": {}, "key": key, "already_uploaded": False}

    def _t_knowledgebase_document_status(self, document_key: str, **_: Any) -> dict[str, Any]:
        doc = self.state["kb"].get(document_key)
        if doc:
            return {"state": doc["state"], "message": "indexed"}
        if document_key in self.state["pending_uploads"]:
            return {"state": "awaiting_upload", "message": "waiting for file"}
        return {"state": "failed", "message": "unknown document"}

    def _t_knowledgebase_search(self, query: str, datapack_id: str | None = None, limit: int = 5,
                                **_: Any) -> dict[str, Any]:
        return {"results": self._kb_search(self._dp(datapack_id), query, limit)}

    def _kb_search(self, dp: str, query: str, limit: int) -> list[dict[str, Any]]:
        chunks: dict[str, tuple[dict[str, Any], int, str]] = {}
        for doc in self.state["kb"].values():
            if doc["datapack_id"] != dp:
                continue
            for i, text in enumerate(doc["chunks"]):
                chunks[f"{doc['document_id']}#{i}"] = (doc, i, text)
        ranked = bm25_rank(query, [(k, v[2]) for k, v in chunks.items()], limit)
        return [{"content": chunks[k][2], "score": round(s, 4), "filename": chunks[k][0]["filename"],
                 "document_id": chunks[k][0]["document_id"], "chunk_index": chunks[k][1]}
                for k, s in ranked]

    def _t_context_search(self, query: str, datapack_id: str | None = None, agent_id: str | None = None,
                          limit: int = 10, force_source: str = "auto", run_id: str | None = None,
                          **_: Any) -> dict[str, Any]:
        dp = self._dp(datapack_id)
        out: dict[str, Any] = {"memory": [], "knowledge_base": [], "conversation": []}
        if force_source in ("auto", "memory"):
            out["memory"] = self._t_memory_search(query, dp, agent_id, run_id, limit)["results"]
        if force_source in ("auto", "knowledge_base"):
            out["knowledge_base"] = self._kb_search(dp, query, limit)
        if force_source in ("auto", "conversation"):
            msgs = [(f"{c['conversation_id']}#{i}", f"{m.get('input', '')} {m.get('output', '')}")
                    for c in self.state["conversations"].values() if c["datapack_id"] == dp
                    for i, m in enumerate(c["messages"])]
            out["conversation"] = [{"ref": k, "score": round(s, 4)} for k, s in bm25_rank(query, msgs, limit)]
        best = max([r["score"] for b in ("memory", "knowledge_base") for r in out[b]] or [0])
        out["match_quality"] = "strong" if best > 3 else "weak" if best > 0 else "none"
        return out

    # -- conversations & traces ------------------------------------------
    def _t_conversation_create(self, datapack_id: str | None = None, agent_id: str | None = None,
                               session_id: str | None = None, title: str | None = None,
                               metadata: dict[str, Any] | None = None, **_: Any) -> dict[str, Any]:
        dp = self._dp(datapack_id)
        for c in self.state["conversations"].values():
            if session_id and c.get("session_id") == session_id and c["datapack_id"] == dp:
                return {"conversation_id": c["conversation_id"], "reused": True}
        cid = "conv_" + uuid.uuid4().hex[:12]
        self.state["conversations"][cid] = {
            "conversation_id": cid, "datapack_id": dp, "agent_id": agent_id, "session_id": session_id,
            "title": title, "metadata": metadata or {}, "messages": [], "token_usage": [],
        }
        return {"conversation_id": cid}

    def _t_conversation_add_message(self, conversation_id: str, input: str | None = None,
                                    output: str | None = None, agent_id: str | None = None,
                                    reasoning: str | None = None, plan: list[str] | None = None,
                                    metadata: dict[str, Any] | None = None, seed: str | None = None,
                                    **_: Any) -> dict[str, Any]:
        conv = self.state["conversations"].get(conversation_id)
        if not conv:
            raise MekoError("conversation not found")
        if agent_id and conv.get("agent_id") and agent_id != conv["agent_id"]:
            raise MekoError("agent_id_mismatch")  # same rule as the live server
        if seed and any(m.get("seed") == seed for m in conv["messages"]):
            return {"message_id": seed, "duplicate": True}
        mid = "msg_" + uuid.uuid4().hex[:12]
        conv["messages"].append({"message_id": mid, "input": input, "output": output, "agent_id": agent_id,
                                 "reasoning": reasoning, "plan": plan, "metadata": metadata or {},
                                 "seed": seed, "ts": time.time()})
        return {"message_id": mid}

    def _t_conversation_get(self, conversation_id: str, **_: Any) -> dict[str, Any]:
        conv = self.state["conversations"].get(conversation_id)
        if not conv:
            raise MekoError("conversation not found")
        return conv

    def _t_conversation_list(self, datapack_id: str | None = None, **_: Any) -> dict[str, Any]:
        dp = self._dp(datapack_id)
        return {"conversations": [{k: c[k] for k in ("conversation_id", "title", "agent_id")}
                                  for c in self.state["conversations"].values() if c["datapack_id"] == dp]}

    def _t_track_token_usage(self, conversation_id: str, name: str | None = None, input_tokens: int = 0,
                             output_tokens: int = 0, total_tokens: int | None = None,
                             model: str | None = None, **_: Any) -> dict[str, Any]:
        conv = self.state["conversations"].get(conversation_id)
        if not conv:
            raise MekoError("conversation not found")
        conv["token_usage"].append({"name": name, "input_tokens": input_tokens, "output_tokens": output_tokens,
                                    "total_tokens": total_tokens or input_tokens + output_tokens, "model": model})
        return {"ok": True}

    # -- artifacts --------------------------------------------------------
    def _t_artifact_put(self, filename: str, content_base64: str, content_type: str = "application/json",
                        datapack_id: str | None = None, agent_id: str | None = None, **_: Any) -> dict[str, Any]:
        dp = self._dp(datapack_id)
        raw = base64.b64decode(content_base64)
        if len(raw) > 5 * 1024 * 1024:
            raise MekoError("artifact exceeds 5 MB")
        h = hashlib.sha256(raw).hexdigest()
        self.state["artifacts"][f"{dp}/{h}"] = {"filename": filename, "content_base64": content_base64,
                                                 "content_type": content_type, "agent_id": agent_id}
        return {"content_hash": h, "filename": filename}

    def _t_artifact_get(self, content_hash: str, datapack_id: str | None = None, **_: Any) -> dict[str, Any]:
        art = self.state["artifacts"].get(f"{self._dp(datapack_id)}/{content_hash}")
        if not art:
            raise MekoError("artifact not found")
        return {"content_hash": content_hash, **art}


def _public(m: dict[str, Any]) -> dict[str, Any]:
    return {k: m[k] for k in ("id", "memory", "agent_id", "run_id", "metadata", "promoted",
                              "created_at", "updated_at")}


def _chunk(text: str, max_chars: int = 900) -> list[str]:
    """Split a document on blank lines into chunks of at most ~max_chars."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    cur = ""
    for p in paras:
        if cur and len(cur) + len(p) > max_chars:
            chunks.append(cur)
            cur = p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        chunks.append(cur)
    return chunks
