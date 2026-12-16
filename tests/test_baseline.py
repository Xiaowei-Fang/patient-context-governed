from __future__ import annotations

from dataclasses import replace

from pcg import baseline
from pcg.config import load_settings
from pcg.meko import MekoClient
from pcg.meko.mock import MockTransport


def test_baseline_meko_slices_beat_full_prompt(tmp_path) -> None:
    settings = replace(load_settings(), meko_mode="mock", state_dir=tmp_path)
    meko = MekoClient(MockTransport(tmp_path / "mock.json"), "pcg-test")
    r = baseline.run(settings, repeats=1, meko=meko)
    full, mk = r["totals"]["full_prompt"], r["totals"]["meko_slices"]
    assert mk["tokens"] < 0.5 * full["tokens"]
    assert mk["completeness"] >= full["completeness"] - 0.05
    assert mk["leaks"] == 0 and full["leaks"] > 0
    assert mk["stale_unflagged"] <= full["stale_unflagged"]
    paths = baseline.write_outputs(r, tmp_path / "results")
    assert all(p.exists() and p.stat().st_size > 0 for p in paths)
    assert "Token reduction" in (tmp_path / "results" / "baseline.md").read_text()
