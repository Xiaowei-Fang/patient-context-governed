"""Render demo/scenes.yaml into demo/SCRIPT.md (verbatim narration + recording checklist)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
        "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def words(n: int) -> str:
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + ("" if n % 10 == 0 else "-" + ONES[n % 10])
    return str(n)


def placeholders() -> dict[str, str]:
    r = json.loads((ROOT / "results" / "baseline.json").read_text())
    t = r["totals"]
    return {"token_reduction_words": f"{words(round(r['token_reduction'] * 100))} percent",
            "meko_leaks_words": words(t["meko_slices"]["leaks"]),
            "full_leaks_words": words(t["full_prompt"]["leaks"])}


def load_scenes() -> dict:
    spec = yaml.safe_load((ROOT / "demo" / "scenes.yaml").read_text())
    ph = placeholders()
    for s in spec["scenes"]:
        s["narration"] = " ".join(s["narration"].format(**ph).split())
    return spec


def main() -> int:
    spec = load_scenes()
    total_words = sum(len(s["narration"].split()) for s in spec["scenes"])
    out = [f"# Demo script: {spec['title']}", "",
           "Verbatim English narration for the < 5 minute demo video. The video is generated automatically "
           "(`python demo/make_video.py`): screen recording of the web UI, synthetic voice (TTS), burned-in "
           "subtitles. Nobody records, appears or speaks. All patients are synthetic.", "",
           f"Total: {total_words} words (about {total_words / 150:.1f} minutes at 150 words per minute).", ""]
    for s in spec["scenes"]:
        out += [f"## {s['section']}", "", "**On screen:** " + "; ".join(
            f"{k} `{v if not isinstance(v, list) else ' -> '.join(map(str, v))}`" for a in s["actions"]
            for k, v in a.items()), "", f"> {s['narration']}", ""]
    (ROOT / "demo" / "SCRIPT.md").write_text("\n".join(out))
    print(f"Wrote demo/SCRIPT.md ({total_words} words)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
