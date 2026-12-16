"""Unit tests for the live transport's result decoding and for configuration (no network)."""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from pcg.config import load_settings
from pcg.meko import MekoError
from pcg.meko.live import _decode


def _result(text: str = "", structured=None, is_error: bool = False):
    return SimpleNamespace(content=[SimpleNamespace(text=text)] if text else [], structuredContent=structured,
                           isError=is_error)


def test_decode_structured_and_text_json() -> None:
    assert _decode("t", _result(structured={"results": [1]})) == {"results": [1]}
    assert _decode("t", _result('{"datapack_id": "dp1"}')) == {"datapack_id": "dp1"}
    assert _decode("t", _result('[{"id": "m1"}]')) == {"results": [{"id": "m1"}]}
    assert _decode("t", _result("plain text")) == {"text": "plain text"}


def test_decode_errors_raise() -> None:
    with pytest.raises(MekoError):
        _decode("memory_add", _result("quota exceeded", is_error=True))
    with pytest.raises(MekoError):
        _decode("memory_add", _result('{"data": null, "error": {"code": "FORBIDDEN"}}'))


def test_live_mode_requires_key(monkeypatch) -> None:
    monkeypatch.setenv("MEKO_MODE", "live")
    monkeypatch.delenv("MEKO_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="MEKO_API_KEY"):
        load_settings()


def test_invalid_mode_rejected(monkeypatch) -> None:
    monkeypatch.setenv("MEKO_MODE", "prod")
    with pytest.raises(ValueError):
        load_settings()


def test_no_secrets_in_repo() -> None:
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    files = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True).stdout.split()
    for f in files:
        p = root / f
        if p.suffix in {".png", ".mp4", ".jpg"} or not p.is_file():
            continue
        assert not re.search(r"mko_tkn_[A-Za-z0-9]{16,}", p.read_text(errors="ignore")), f
