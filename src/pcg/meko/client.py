"""High-level Meko client used by every agent.

Wraps a transport (mock or live) with:
* datapack resolution by name (created on first use),
* typed helpers named after the Meko MCP tools,
* tolerant result normalisation (lists under ``results``/``memories``/...),
* a call log (tool, latency, argument summary) that the Audit agent shows as
  "which Meko calls produced this view".

Live-server adaptations (verified 2026-12-16):

* Meko requires a ``conversation_id`` on nearly every tool. The client opens
  one session conversation per process and injects it.
* Meko binds a memory's ``run_id`` to the conversation it was written in, and
  ``run_id`` filters must be UUIDs. Our agents use logical run ids (the patient
  id, ``global-preferences``), so in live mode each logical run gets its own
  Meko conversation: writes go into it and searches filter on its id. The
  mapping is cached in ``<state_dir>/meko_runs.json``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import Settings, load_settings
from .transport import MekoError, MekoTransport


@dataclass
class MekoCall:
    tool: str
    agent_id: str | None
    latency_ms: float
    summary: str
    ok: bool = True
    ts: float = field(default_factory=time.time)


def _as_list(resp: Any, *keys: str) -> list[dict[str, Any]]:
    if isinstance(resp, list):
        return resp
    if not isinstance(resp, dict):
        return []
    for k in keys + ("results", "data", "items", "memories", "promoted_memories", "datapacks", "conversations"):
        v = resp.get(k)
        if isinstance(v, list):
            return v
        if isinstance(v, dict):
            inner = _as_list(v, *keys)
            if inner:
                return inner
    return []


def memory_text(m: dict[str, Any]) -> str:
    """Text of a memory or knowledge hit, whichever key the endpoint uses."""
    return str(m.get("memory") or m.get("data") or m.get("text") or m.get("content") or m.get("chunk_text") or "")


#: Tools that take ``datapack_id`` from the client's datapack when the caller gives none.
_DATAPACK_TOOLS = ("memory_", "knowledgebase_", "context_", "conversation_", "artifact_", "track_")
#: Tools the live server accepts without ``conversation_id``.
_NO_CONVERSATION = ("conversation_create", "conversation_list", "datapack_create", "datapack_search",
                    "datapack_list", "datapack_describe")

class MekoClient:
    def __init__(self, transport: MekoTransport, datapack_name: str, state_dir: Path | None = None) -> None:
        self.t = transport
        self.mode = transport.mode
        self.datapack_name = datapack_name
        self.state_dir = state_dir
        self.calls: list[MekoCall] = []
        self._datapack_id: str | None = None
        self._session_conversation: str | None = None
        self._run_conversations: dict[str, str] | None = None
        #: live server needs conversation ids and UUID run ids; the mock accepts plain ids
        self.scoped_runs = transport.mode == "live"

    # -- core -------------------------------------------------------------
    def _prepare(self, tool: str, agent_id: str | None, args: dict[str, Any]) -> dict[str, Any]:
        if tool.startswith(_DATAPACK_TOOLS) and "datapack_id" not in args:
            args["datapack_id"] = self.datapack_id
        if agent_id is not None:
            args.setdefault("agent_id", agent_id)
        if self.scoped_runs:
            run = args.pop("run_id", None)
            if run is not None:
                conv = self.run_conversation(str(run))
                if tool == "memory_add":
                    args["conversation_id"] = conv  # the server sets run_id = this conversation
                else:
                    args["run_id"] = conv
            if tool not in _NO_CONVERSATION and not args.get("conversation_id"):
                args["conversation_id"] = self.session_conversation
        return args

    def call(self, tool: str, agent_id: str | None = None, **args: Any) -> dict[str, Any]:
        args = self._prepare(tool, agent_id, args)
        t0 = time.perf_counter()
        ok = True
        try:
            return self.t.call(tool, args)
        except MekoError:
            ok = False
            raise
        finally:
            self.calls.append(MekoCall(tool, agent_id, (time.perf_counter() - t0) * 1000, _summ(args), ok))

    def call_many(self, tool: str, arg_list: list[dict[str, Any]], agent_id: str | None = None) -> list[dict[str, Any]]:
        """Several independent calls of one tool; concurrent when the transport supports it."""
        many = getattr(self.t, "call_many", None)
        if many is None or len(arg_list) < 2:
            return [self.call(tool, agent_id=agent_id, **a) for a in arg_list]
        prepared = [self._prepare(tool, agent_id, dict(a)) for a in arg_list]
        t0 = time.perf_counter()
        try:
            out = many([(tool, a) for a in prepared])
        except MekoError:
            self.calls.append(MekoCall(tool, agent_id, (time.perf_counter() - t0) * 1000,
                                       f"{len(prepared)} concurrent calls", False))
            raise
        ms = (time.perf_counter() - t0) * 1000
        for a in prepared:
            self.calls.append(MekoCall(tool, agent_id, ms, "[concurrent] " + _summ(a)))
        return out

    @property
    def datapack_id(self) -> str:
        if self._datapack_id is None:
            self._datapack_id = self.ensure_datapack(self.datapack_name)
        return self._datapack_id

    def ensure_datapack(self, name: str) -> str:
        extra: dict[str, Any] = {}
        if self.scoped_runs:  # datapack lookups need a conversation too; open one outside any datapack
            boot = self.call("conversation_create", agent_id="pcg-session", title="pcg datapack lookup",
                             datapack_id=None)
            extra["conversation_id"] = str(boot.get("id") or boot.get("conversation_id"))
            found = _as_list(self.call("datapack_search", name=name, **extra), "datapacks")
        else:
            found = _as_list(self.call("datapack_list", query=name), "datapacks")
        for dp in found:
            if (dp.get("name") or dp.get("datapack_name")) == name:
                return str(dp.get("datapack_id") or dp.get("id"))
        created = self.call("datapack_create", name=name, description="Patient Context, Governed: synthetic demo "
                                                                       "data for ContextCon (not real patients)", **extra)
        dp_id = created.get("datapack_id") or created.get("id") or (created.get("datapack") or {}).get("datapack_id")
        if not dp_id:
            raise MekoError(f"datapack_create returned no id: {created}")
        return str(dp_id)

    # -- conversations used for scoping (live) ----------------------------
    @property
    def session_conversation(self) -> str:
        if self._session_conversation is None:
            self._session_conversation = self.conversation_create(
                agent_id="pcg-session", title=f"pcg session {time.strftime('%Y-%m-%d %H:%M:%S')}")
        return self._session_conversation

    def _runs_path(self) -> Path | None:
        return self.state_dir / "meko_runs.json" if self.state_dir else None

    def run_conversation(self, run_id: str) -> str:
        """The Meko conversation that holds memories of one logical run (patient id, global prefs)."""
        if self._run_conversations is None:
            p = self._runs_path()
            self._run_conversations = json.loads(p.read_text()) if p and p.exists() else {}
        key = f"{self.datapack_id}:{run_id}"
        if key not in self._run_conversations:
            self._run_conversations[key] = self.conversation_create(
                agent_id="pcg-runs", title=f"pcg run {run_id}", metadata={"logical_run_id": run_id})
            p = self._runs_path()
            if p:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(self._run_conversations, indent=1))
        return self._run_conversations[key]

    # -- memory -----------------------------------------------------------
    def memory_add(self, text: str, *, agent_id: str, run_id: str | None = None,
                   metadata: dict[str, Any] | None = None, conversation_id: str | None = None) -> list[str]:
        resp = self.call("memory_add", agent_id=agent_id, text=text, run_id=run_id, metadata=metadata,
                         conversation_id=conversation_id)
        ids = [str(r.get("id") or r.get("memory_id")) for r in _as_list(resp) if r.get("id") or r.get("memory_id")]
        if not ids and (resp.get("id") or resp.get("memory_id")):
            ids = [str(resp.get("id") or resp.get("memory_id"))]
        return ids

    def memory_search(self, query: str, *, agent_id: str | None = None, run_id: str | None = None,
                      limit: int = 10) -> list[dict[str, Any]]:
        return _as_list(self.call("memory_search", agent_id=agent_id, query=query, run_id=run_id, limit=limit))

    def memory_search_many(self, queries: list[str], *, agent_id: str | None = None, run_id: str | None = None,
                           limit: int = 10) -> list[list[dict[str, Any]]]:
        resps = self.call_many("memory_search", [{"query": q, "run_id": run_id, "limit": limit} for q in queries],
                               agent_id=agent_id)
        return [_as_list(r) for r in resps]

    def memory_get_all(self, *, agent_id: str | None = None, run_id: str | None = None,
                       promoted: bool | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        page = 1
        while True:
            resp = self.call("memory_get_all", agent_id=agent_id, run_id=run_id, promoted=promoted,
                             page=page, page_size=100)
            out.extend(_as_list(resp))
            if page >= int(resp.get("total_pages") or 1):
                return out
            page += 1

    def memory_update(self, memory_id: str, text: str, *, agent_id: str | None = None) -> dict[str, Any]:
        return self.call("memory_update", agent_id=agent_id, memory_id=memory_id, text=text)

    def memory_promote(self, memory_ids: list[str], *, agent_id: str | None = None) -> dict[str, Any]:
        return self.call("memory_promote", agent_id=agent_id, memory_ids=memory_ids)

    # -- knowledge base ---------------------------------------------------
    def kb_upload(self, filename: str, data: bytes, *, wait_s: float = 120.0) -> str:
        """Presigned-URL flow from the Meko docs: request URL, POST file, poll status."""
        sha = hashlib.sha256(data).hexdigest()
        resp = self.call("knowledgebase_upload_document", filename=filename, size=len(data), content_hash=sha,
                         content_head_base64=base64.b64encode(data[:3072]).decode())
        key = str(resp.get("key") or resp.get("document_key") or "")
        if resp.get("already_uploaded"):
            return key
        url = resp.get("upload_url") or resp.get("url") or resp.get("presigned_url")
        if not url:
            raise MekoError(f"no upload URL in response: {list(resp)}")
        self.t.upload(str(url), dict(resp.get("fields") or {}), filename, data)
        deadline = time.time() + wait_s
        while time.time() < deadline:
            st = self.call("knowledgebase_document_status", document_key=key)
            state = st.get("state")
            if state == "completed":
                return key
            if state in ("failed", "abandoned", "oversized"):
                raise MekoError(f"indexing {filename} ended in state {state}: {st.get('message')}")
            time.sleep(0.5 if self.mode == "mock" else 3)
        raise MekoError(f"indexing {filename} timed out")

    def kb_search(self, query: str, *, agent_id: str | None = None, limit: int = 5) -> list[dict[str, Any]]:
        return _as_list(self.call("knowledgebase_search", agent_id=agent_id, query=query, limit=limit))

    def kb_search_many(self, queries: list[str], *, agent_id: str | None = None,
                       limit: int = 5) -> list[list[dict[str, Any]]]:
        resps = self.call_many("knowledgebase_search", [{"query": q, "limit": limit} for q in queries],
                               agent_id=agent_id)
        return [_as_list(r) for r in resps]

    def memory_get_promoted(self) -> list[dict[str, Any]]:
        """Promoted memories ("Learnings") of the whole datapack. Promotion moves a memory out of the
        private store, so ``memory_search`` no longer returns it; this listing does."""
        return self.memory_get_all(promoted=True)

    def context_search(self, query: str, *, agent_id: str | None = None, limit: int = 10,
                       force_source: str | None = None) -> dict[str, Any]:
        return self.call("context_search", agent_id=agent_id, query=query, limit=limit, force_source=force_source)

    # -- conversations / traces ------------------------------------------
    def conversation_create(self, *, agent_id: str, title: str, session_id: str | None = None,
                            metadata: dict[str, Any] | None = None) -> str:
        resp = self.call("conversation_create", agent_id=agent_id, title=title, session_id=session_id,
                         metadata=metadata)
        cid = resp.get("conversation_id") or resp.get("id") or (resp.get("conversation") or {}).get("conversation_id")
        if not cid:
            raise MekoError(f"conversation_create returned no id: {resp}")
        return str(cid)

    def conversation_add_message(self, conversation_id: str, *, agent_id: str, input: str, output: str,
                                 reasoning: str | None = None, plan: list[str] | None = None,
                                 metadata: dict[str, Any] | None = None, seed: str | None = None) -> dict[str, Any]:
        return self.call("conversation_add_message", agent_id=agent_id, conversation_id=conversation_id,
                         input=input, output=output, reasoning=reasoning, plan=plan, metadata=metadata, seed=seed)

    def track_token_usage(self, conversation_id: str, *, name: str, input_tokens: int, output_tokens: int = 0,
                          model: str = "none (deterministic agent)") -> None:
        self.call("track_token_usage", conversation_id=conversation_id, name=name, input_tokens=input_tokens,
                  output_tokens=output_tokens, total_tokens=input_tokens + output_tokens, model=model)

    # -- artifacts --------------------------------------------------------
    def artifact_put_json(self, filename: str, obj: Any, *, agent_id: str) -> str:
        raw = json.dumps(obj, indent=1, default=str).encode()
        resp = self.call("artifact_put", agent_id=agent_id, filename=filename,
                         content_base64=base64.b64encode(raw).decode(), content_type="application/json")
        return str(resp.get("content_hash") or resp.get("hash"))

    def artifact_get_json(self, content_hash: str, *, agent_id: str | None = None) -> Any:
        resp = self.call("artifact_get", agent_id=agent_id, content_hash=content_hash)
        b64 = resp.get("content_base64") or resp.get("content")
        if not b64:
            raise MekoError(f"artifact {content_hash} came back without inline content")
        return json.loads(base64.b64decode(b64))

    def close(self) -> None:
        self.t.close()


def _summ(args: dict[str, Any]) -> str:
    parts = []
    for k, v in args.items():
        if k in ("datapack_id", "content_base64", "content_head_base64"):
            continue
        s = json.dumps(v, default=str) if not isinstance(v, str) else v
        parts.append(f"{k}={s[:60]}{'…' if len(s) > 60 else ''}")
    return ", ".join(parts)


def make_client(settings: Settings | None = None) -> MekoClient:
    """Build the client for the configured mode. This is the only switch between mock and live."""
    s = settings or load_settings()
    transport: MekoTransport
    if s.live:
        from .live import LiveTransport

        assert s.meko_api_key  # checked in load_settings
        transport = LiveTransport(s.meko_mcp_url, s.meko_api_key, s.meko_user_agent)
    else:
        from .mock import MockTransport

        transport = MockTransport(s.state_dir / "mock_meko.json")
    return MekoClient(transport, s.meko_datapack, s.state_dir)
