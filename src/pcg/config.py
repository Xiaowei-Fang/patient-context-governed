"""Runtime configuration. Credentials come only from environment variables (or a local .env)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data"

try:  # optional convenience: load .env if python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv(REPO_ROOT / ".env", override=False)
except ImportError:  # pragma: no cover
    pass


@dataclass(frozen=True)
class Settings:
    meko_mode: str
    meko_api_key: str | None
    meko_mcp_url: str
    meko_datapack: str
    meko_user_agent: str
    state_dir: Path

    @property
    def live(self) -> bool:
        return self.meko_mode == "live"


def load_settings() -> Settings:
    mode = os.environ.get("MEKO_MODE", "mock").strip().lower()
    if mode not in {"mock", "live"}:
        raise ValueError(f"MEKO_MODE must be 'mock' or 'live', got {mode!r}")
    key = os.environ.get("MEKO_API_KEY") or None
    if mode == "live" and not key:
        raise RuntimeError(
            "MEKO_MODE=live needs MEKO_API_KEY (Meko Cloud > Settings > API Keys). "
            "Set it in your environment or .env, never in code."
        )
    return Settings(
        meko_mode=mode,
        meko_api_key=key,
        meko_mcp_url=os.environ.get("MEKO_MCP_URL", "https://mcp.mekodata.ai/mcp"),
        meko_datapack=os.environ.get("MEKO_DATAPACK", "pcg-contextcon-demo"),
        meko_user_agent=os.environ.get("MEKO_USER_AGENT", "patient-context-governed/0.1"),
        state_dir=Path(os.environ.get("PCG_STATE_DIR", REPO_ROOT / ".pcg_state")),
    )
