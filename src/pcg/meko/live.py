"""Transport for the real, hosted Meko MCP server.

Connection facts, from the Meko docs (checked 2026-12):

* Endpoint: ``https://mcp.mekodata.ai/mcp`` (one URL for every account; the
  datapack is chosen by ``datapack_id`` in each tool call).
* Auth: ``Authorization: Bearer mko_tkn_...`` (Meko Cloud > Settings > API Keys).
  Only the ``Authorization`` header is read.
* A ``User-Agent`` header is required; requests without one are rejected.

Live wire format, verified against the server on 2026-12-16 (``pcg meko-check``):

* almost every tool requires ``conversation_id`` (the client opens one per
  session and one per logical run, see ``MekoClient``);
* ``metadata`` must be a JSON *string*; it comes back as an object in search hits;
* ``run_id`` is a UUID that the server binds to the conversation of the write.

The MCP session is opened once on a background event loop and reused for every
call, so synchronous agent code can call ``call()`` directly.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from concurrent.futures import Future
from contextlib import AsyncExitStack
from typing import Any

from .transport import MekoError


class LiveTransport:
    mode = "live"

    def __init__(self, url: str, api_key: str, user_agent: str, timeout_s: float = 60.0) -> None:
        if not api_key:
            raise MekoError("MEKO_API_KEY is empty")
        self._url = url
        self._headers = {"Authorization": f"Bearer {api_key}", "User-Agent": user_agent}
        self._timeout = timeout_s
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="meko-mcp", daemon=True)
        self._thread.start()
        self._session: Any = None
        self._closing: asyncio.Event | None = None
        self._owner: Future[Any] | None = None
        self._connect()

    # -- event-loop plumbing ---------------------------------------------
    def _run(self, coro: Any) -> Any:
        fut: Future[Any] = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=self._timeout + 15)

    def _connect(self) -> None:
        """Open the MCP session inside one long-lived task, which also closes it (anyio needs the
        same task to enter and exit the transport's cancel scopes)."""
        ready: Future[None] = Future()
        self._owner = asyncio.run_coroutine_threadsafe(self._lifecycle(ready), self._loop)
        try:
            ready.result(timeout=self._timeout + 15)
        except BaseException:
            self._loop.call_soon_threadsafe(self._loop.stop)
            raise

    async def _lifecycle(self, ready: Future[None]) -> None:
        from mcp import ClientSession
        from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

        self._closing = asyncio.Event()
        self._limit = asyncio.Semaphore(10)
        try:
            async with AsyncExitStack() as stack:
                http_client = create_mcp_http_client(headers=self._headers)
                await stack.enter_async_context(http_client)
                streams = await stack.enter_async_context(
                    streamable_http_client(self._url, http_client=http_client))
                session = await stack.enter_async_context(ClientSession(streams[0], streams[1]))
                await session.initialize()
                self._session = session
                ready.set_result(None)
                await self._closing.wait()
        except BaseException as e:  # noqa: BLE001 - surface connection errors to the caller
            if not ready.done():
                ready.set_exception(MekoError(f"could not connect to Meko MCP at {self._url}: {e!r}"))

    async def _call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = await self._session.call_tool(tool, arguments, read_timeout_seconds=self._timeout)
        return _decode(tool, result)

    async def _list_tools(self) -> list[str]:
        res = await self._session.list_tools()
        return [t.name for t in res.tools]

    # -- public API -------------------------------------------------------
    async def _call_retry(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        args = prepare_args(arguments)
        delay = 2.0
        for attempt in range(4):
            try:
                async with self._limit:
                    return await self._call(tool, args)
            except MekoError as e:
                msg = str(e).lower()
                transient = any(k in msg for k in ("rate", "429", "too many", "timeout", "unavailable", "502", "503",
                                                   "lookup_failed"))
                if not transient or attempt == 3:
                    raise
            await asyncio.sleep(delay)
            delay *= 2
        raise MekoError(f"Meko tool {tool} kept failing")  # pragma: no cover

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._run(self._call_retry(tool, arguments))

    def call_many(self, calls: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
        """Send independent tool calls concurrently over the one MCP session (at most 10 in flight)."""
        async def gather() -> list[dict[str, Any]]:
            return list(await asyncio.gather(*(self._call_retry(t, a) for t, a in calls)))

        return self._run(gather()) if calls else []

    def list_tools(self) -> list[str]:
        return self._run(self._list_tools())

    def upload(self, url: str, fields: dict[str, str], filename: str, data: bytes) -> None:
        """POST the file to the presigned URL Meko returned (no API key on this request)."""
        import httpx

        files = {"file": (filename, data)}
        resp = httpx.post(url, data=fields or {}, files=files, timeout=self._timeout)
        if resp.status_code >= 300:
            raise MekoError(f"knowledge-base upload failed: HTTP {resp.status_code} {resp.text[:200]}")

    def close(self) -> None:
        if self._closing is not None and self._owner is not None:
            self._loop.call_soon_threadsafe(self._closing.set)
            try:
                self._owner.result(timeout=15)
            except Exception:  # noqa: BLE001 - best effort on shutdown
                pass
        self._loop.call_soon_threadsafe(self._loop.stop)


def prepare_args(arguments: dict[str, Any]) -> dict[str, Any]:
    """Drop unset arguments; the live server wants ``metadata`` as a JSON string."""
    args = {k: v for k, v in arguments.items() if v is not None}
    if isinstance(args.get("metadata"), (dict, list)):
        args["metadata"] = json.dumps(args["metadata"], default=str)
    return args


def _decode(tool: str, result: Any) -> dict[str, Any]:
    """Turn an MCP CallToolResult into a dict, raising MekoError on tool errors."""
    structured = getattr(result, "structuredContent", None) or getattr(result, "structured_content", None)
    texts = [getattr(c, "text", "") for c in (getattr(result, "content", None) or []) if getattr(c, "text", None)]
    if getattr(result, "isError", False) or getattr(result, "is_error", False):
        raise MekoError(f"Meko tool {tool} failed: {' '.join(texts)[:500]}")
    if isinstance(structured, dict):
        payload: Any = structured
    else:
        joined = "\n".join(texts)
        try:
            payload = json.loads(joined) if joined else {}
        except json.JSONDecodeError:
            payload = {"text": joined}
    if isinstance(payload, list):
        payload = {"results": payload}
    if isinstance(payload, dict) and set(payload) == {"text"} and str(payload["text"]).startswith("Error"):
        raise MekoError(f"Meko tool {tool} error: {payload['text'][:300]}")
    if isinstance(payload, dict) and payload.get("error") and payload.get("data") is None:
        raise MekoError(f"Meko tool {tool} error: {payload['error']}")
    return payload
