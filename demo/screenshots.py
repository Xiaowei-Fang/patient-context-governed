"""Retake the README screenshots from the running web UI (headless Chrome, 1440 px wide).

Usage: start `pcg serve` (in the Meko mode you want, usually MEKO_MODE=live), then
    python demo/screenshots.py [--base http://127.0.0.1:8000]
Writes docs/screenshots/{handoff,audit,learning,metrics}.png.
"""

from __future__ import annotations

import argparse
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "screenshots"


def main() -> int:
    from playwright.sync_api import sync_playwright

    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    base = ap.parse_args().base
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        launch: dict = {"headless": True}
        chrome = os.environ.get("PCG_CHROME") or shutil.which("google-chrome")
        if chrome:
            launch["executable_path"] = chrome
        browser = p.chromium.launch(**launch)
        page = browser.new_page(viewport={"width": 1440, "height": 1000}, device_scale_factor=1)
        page.set_default_timeout(180_000)

        # start from a handoff with no clinician learnings applied
        page.request.post(f"{base}/case/SYN-P001/learning/reset", timeout=180_000)
        page.goto(f"{base}/case/SYN-P001")
        page.wait_for_load_state("networkidle")
        page.screenshot(path=str(OUT / "handoff.png"))

        page.goto(f"{base}/case/SYN-P002/audit")
        page.fill("#ask", "Why can't the specialist see the HIV diagnosis?")
        page.click("#ask-btn")
        page.wait_for_load_state("networkidle")
        page.screenshot(path=str(OUT / "audit.png"))

        page.goto(f"{base}/case/SYN-P001/learning")
        page.click("#corr-submit")
        page.wait_for_load_state("networkidle")
        page.click("#pref-submit")
        page.wait_for_load_state("networkidle")
        page.set_viewport_size({"width": 1440, "height": 1300})
        page.locator("#changes").scroll_into_view_if_needed()
        page.screenshot(path=str(OUT / "learning.png"))

        page.set_viewport_size({"width": 1440, "height": 1100})
        page.goto(f"{base}/metrics")
        page.wait_for_load_state("networkidle")
        page.screenshot(path=str(OUT / "metrics.png"))
        browser.close()
    print("Wrote", ", ".join(sorted(x.name for x in OUT.glob("*.png"))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
