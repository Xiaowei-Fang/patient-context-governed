"""Low-level Meko transports.

A transport sends one Meko MCP tool call and returns the decoded JSON result.
Tool names and argument names follow the Meko MCP Server reference
(https://docs.mekodata.ai/reference/mcp-server/). Two implementations exist:

* ``MockTransport`` (``pcg.meko.mock``): in-memory, offline, same tool names
  and argument names, used for tests and for running the demo without a key.
* ``LiveTransport`` (``pcg.meko.live``): the real hosted Meko MCP endpoint.

Everything above this layer (``MekoClient`` and the agents) is identical in
both modes, so switching is a configuration change (``MEKO_MODE=live``).
"""

from __future__ import annotations

from typing import Any, Protocol


class MekoError(RuntimeError):
    """A Meko tool call failed."""


class MekoTransport(Protocol):
    mode: str

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Call a Meko MCP tool and return its JSON result as a dict."""
        ...

    def upload(self, url: str, fields: dict[str, str], filename: str, data: bytes) -> None:
        """POST a file to a presigned knowledge-base upload URL."""
        ...

    def close(self) -> None: ...
