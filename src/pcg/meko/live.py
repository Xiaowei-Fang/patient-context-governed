"""Transport for the real, hosted Meko MCP server.

Connection facts, from the Meko docs (checked 2026-12):

* Endpoint: ``https://mcp.mekodata.ai/mcp`` (one URL for every account; the
  datapack is chosen by ``datapack_id`` in each tool call).
* Auth: ``Authorization: Bearer mko_tkn_...`` (Meko Cloud > Settings > API Keys).
  Only the ``Authorization`` header is read.
* A ``User-Agent`` header is required; requests without one are rejected.

The MCP session is opened once on a background event loop and reused for every
call, so synchronous agent code can call ``call()`` directly.
"""

from __future__ import annotations

import asyncio
import json
import threading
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
        self._stack: AsyncExitStack | None = None
        self._session: Any = None
        self._run(self._connect())

    # -- event-loop plumbing ---------------------------------------------
    def _run(self, coro: Any) -> Any:
        fut: Future[Any] = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=self._timeout + 15)

    async def _connect(self) -> None:
        from mcp import ClientSession
        from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

        stack = AsyncExitStack()
        http_client = create_mcp_http_client(headers=self._headers)
        await stack.enter_async_context(http_client)
        streams = await stack.enter_async_context(streamable_http_client(self._url, http_client=http_client))
        read, write = streams[0], streams[1]
        session = await stack.enter_async_context(ClientSession(read, write))
        await session.initialize()
        self._stack, self._session = stack, session

    async def _call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = await self._session.call_tool(tool, arguments, read_timeout_seconds=self._timeout)
        return _decode(tool, result)

    async def _list_tools(self) -> list[str]:
        res = await self._session.list_tools()
        return [t.name for t in res.tools]

    # -- public API -------------------------------------------------------
    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        args = {k: v for k, v in arguments.items() if v is not None}
        return self._run(self._call(tool, args))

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
        if self._stack is not None:
            try:
                self._run(self._stack.aclose())
            except Exception:  # noqa: BLE001 - best effort on shutdown
                pass
        self._loop.call_soon_threadsafe(self._loop.stop)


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
    if isinstance(payload, dict) and payload.get("error") and payload.get("data") is None:
        raise MekoError(f"Meko tool {tool} error: {payload['error']}")
    return payload
