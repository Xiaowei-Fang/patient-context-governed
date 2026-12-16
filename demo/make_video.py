"""Generate the demo video automatically: no human recording, face or voice.

Pipeline (all driven by demo/scenes.yaml):
1. Synthesize each scene's narration with neural TTS (edge-tts), keeping word timings.
2. Start the web UI on a fresh state and drive it with Playwright, recording the
   screen. Each scene lasts exactly as long as its narration, so voice and picture stay in sync.
3. Build subtitles (SRT) from the TTS word timings, offset to each scene's start.
4. ffmpeg: place each narration clip at its scene's start, normalise loudness,
   burn in subtitles, encode H.264/AAC MP4 at 1280x720.
5. Self-check with ffprobe: duration < 5 min, resolution, audio stream, loudness.

Usage:
    python demo/make_video.py                # real TTS (needs network for edge-tts)
    python demo/make_video.py --dry-tts      # silent placeholder audio, to test the pipeline offline
Outputs demo/demo.mp4, demo/demo.srt, demo/video_check.json.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "demo"))
from make_script import load_scenes  # noqa: E402

W, H = 1280, 720
PAD_S = 0.8  # silence after each scene's narration
WORK = ROOT / "demo" / "_work"


# ---------------------------------------------------------------- TTS ----
def _use_env_ca() -> None:
    """edge-tts pins certifi's CA bundle; behind a TLS-inspecting proxy, trust the CA file the
    environment names instead (SSL_CERT_FILE). Verification stays on."""
    cafile = os.environ.get("SSL_CERT_FILE")
    if not cafile or not Path(cafile).exists():
        return
    import ssl

    import edge_tts.communicate as comm_mod

    comm_mod.SSL_CTX = ssl.create_default_context(cafile=cafile)


async def _tts_edge(text: str, voice: str, mp3: Path) -> list[tuple[float, float, str]]:
    import edge_tts

    _use_env_ca()
    comm = edge_tts.Communicate(text, voice, rate="+4%", boundary="WordBoundary")
    words: list[tuple[float, float, str]] = []
    with mp3.open("wb") as fh:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                fh.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 1e7
                words.append((start, start + chunk["duration"] / 1e7, chunk["text"]))
    return words


def _tts_dry(text: str, mp3: Path) -> list[tuple[float, float, str]]:
    toks = text.split()
    dur = len(toks) / 2.6
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                    "-t", f"{dur:.2f}", "-q:a", "9", str(mp3)], check=True)
    step = dur / max(len(toks), 1)
    return [(i * step, (i + 1) * step, t) for i, t in enumerate(toks)]


def audio_duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


# ----------------------------------------------------------- subtitles ---
def restore_punctuation(words: list[tuple[float, float, str]], text: str) -> list[tuple[float, float, str]]:
    """TTS word boundaries drop punctuation; give each narration token (with its punctuation) the timing of
    the boundary words that fall inside it, so cues can split on sentence ends and read naturally."""
    import re

    tokens = text.split()
    norm, owner = "", []  # normalised narration characters and the token each one belongs to
    for i, tok in enumerate(tokens):
        for ch in re.sub(r"[^a-z0-9]", "", tok.lower()):
            norm += ch
            owner.append(i)
    times: dict[int, list[float]] = {}
    cursor = 0
    for a, b, w in words:
        nw = re.sub(r"[^a-z0-9]", "", w.lower())
        pos = norm.find(nw, cursor) if nw else -1
        if pos < 0:
            continue
        cursor = pos + len(nw)
        for idx in {owner[pos], owner[cursor - 1]}:
            t = times.setdefault(idx, [a, b])
            t[0], t[1] = min(t[0], a), max(t[1], b)
    if len(times) < len(tokens) * 0.8:  # alignment failed: keep the raw words
        return words
    out, last = [], 0.0
    for i, tok in enumerate(tokens):
        a, b = times.get(i, [last, last + 0.2])
        out.append((a, b, tok))
        last = b
    return out


def cues(words: list[tuple[float, float, str]], offset: float, max_chars: int = 84) -> list[tuple[float, float, str]]:
    """Group words into readable subtitle cues (<= max_chars, split after sentence ends)."""
    out: list[tuple[float, float, str]] = []
    cur: list[tuple[float, float, str]] = []
    for w in words:
        line = " ".join(x[2] for x in cur + [w])
        if cur and len(line) > max_chars:
            out.append((cur[0][0] + offset, cur[-1][1] + offset, " ".join(x[2] for x in cur)))
            cur = []
        cur.append(w)
        cur_len = len(" ".join(x[2] for x in cur))
        if (w[2].endswith((".", "?", "!")) and cur_len > 30) or (w[2].endswith((",", ":")) and cur_len > 55):
            out.append((cur[0][0] + offset, cur[-1][1] + offset, " ".join(x[2] for x in cur)))
            cur = []
    if cur:
        out.append((cur[0][0] + offset, cur[-1][1] + offset, " ".join(x[2] for x in cur)))
    return out


def _ts(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def write_srt(all_cues: list[tuple[float, float, str]], path: Path) -> None:
    lines = []
    for i, (a, b, text) in enumerate(all_cues, 1):
        lines += [str(i), f"{_ts(a)} --> {_ts(max(b, a + 0.8))}", text, ""]
    path.write_text("\n".join(lines))


# ------------------------------------------------------------- browser ---
HIGHLIGHT_JS = """
(sel) => {
  document.querySelectorAll('.pcg-hl').forEach(e => { e.classList.remove('pcg-hl'); });
  if (!document.getElementById('pcg-hl-style')) {
    const s = document.createElement('style'); s.id = 'pcg-hl-style';
    s.textContent = '.pcg-hl{outline:4px solid #4a3aff !important; outline-offset:3px; border-radius:8px;' +
                    'box-shadow:0 0 0 9999px rgba(20,20,40,.10); transition:outline .2s}';
    document.head.appendChild(s);
  }
  const els = document.querySelectorAll(sel);
  els.forEach(e => e.classList.add('pcg-hl'));
  if (els[0]) els[0].scrollIntoView({behavior:'smooth', block:'center'});
  return els.length;
}
"""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def record(spec: dict, durations: list[float], base_url: str, video_dir: Path) -> tuple[Path, list[float]]:
    from playwright.sync_api import sync_playwright

    starts: list[float] = []
    with sync_playwright() as p:
        launch: dict = {"headless": True}
        chrome = os.environ.get("PCG_CHROME") or shutil.which("google-chrome")
        if chrome:
            launch["executable_path"] = chrome
        browser = p.chromium.launch(**launch)
        ctx = browser.new_context(viewport={"width": W, "height": H}, device_scale_factor=1)
        page = ctx.new_page()
        page.goto(base_url + "/")
        page.wait_for_load_state("networkidle")
        # Screen capture via the Chrome DevTools screencast (frames + timestamps); system ffmpeg
        # assembles them later, so no extra Playwright download is needed.
        video_dir.mkdir(parents=True, exist_ok=True)
        frames: list[tuple[float, Path]] = []
        cdp = ctx.new_cdp_session(page)

        def on_frame(ev: dict) -> None:
            path = video_dir / f"f{len(frames):06d}.jpg"
            path.write_bytes(base64.b64decode(ev["data"]))
            frames.append((time.monotonic(), path))
            try:
                cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})
            except Exception:  # noqa: BLE001
                pass

        cdp.on("Page.screencastFrame", on_frame)
        cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 88, "maxWidth": W, "maxHeight": H,
                                          "everyNthFrame": 1})
        page.wait_for_timeout(300)
        t0 = time.monotonic()
        for scene, dur in zip(spec["scenes"], durations):
            starts.append(time.monotonic() - t0)
            end = starts[-1] + dur
            acts = scene["actions"]
            for i, act in enumerate(acts):
                (kind, arg), = act.items()
                if kind == "goto":
                    page.goto(base_url + arg)
                    page.wait_for_load_state("networkidle")
                elif kind == "click":
                    page.click(arg)
                    page.wait_for_load_state("networkidle")
                elif kind == "type":
                    page.fill(arg[0], "")
                    page.type(arg[0], arg[1], delay=35)
                elif kind == "scroll_to":
                    page.evaluate("(s)=>{const e=document.querySelector(s); if(e) e.scrollIntoView({behavior:'smooth',"
                                  "block:'center'})}", arg)
                elif kind == "highlight":
                    page.evaluate(HIGHLIGHT_JS, arg)
                elif kind == "wait":
                    page.wait_for_timeout(int(float(arg) * 1000))
                # spread the remaining scene time evenly over the remaining actions
                remaining = end - (time.monotonic() - t0)
                left = len(acts) - i
                page.wait_for_timeout(max(0, int(1000 * remaining / left * (0.6 if left > 1 else 1.0))))
            remaining = end - (time.monotonic() - t0)
            if remaining > 0:
                page.wait_for_timeout(int(remaining * 1000))
        total = time.monotonic() - t0
        page.wait_for_timeout(200)
        cdp.send("Page.stopScreencast")
        ctx.close()
        browser.close()
    starts.append(total)
    return frames_to_video(frames, t0, total, video_dir), starts


def frames_to_video(frames: list[tuple[float, Path]], t0: float, total: float, video_dir: Path) -> Path:
    """Turn timestamped screencast frames into a constant-rate video covering [t0, t0 + total]."""
    if not frames:
        raise RuntimeError("no screencast frames captured")
    lst = video_dir / "frames.txt"
    lines = []
    # frame shown at t0 is the last one captured at or before t0
    first = max((i for i, (t, _) in enumerate(frames) if t <= t0), default=0)
    seq = frames[first:]
    for i, (t, path) in enumerate(seq):
        start = max(t, t0) - t0
        nxt = (seq[i + 1][0] - t0) if i + 1 < len(seq) else total
        dur = max(nxt - start, 0.001)
        lines += [f"file '{path.name}'", f"duration {dur:.4f}"]
    lines.append(f"file '{seq[-1][1].name}'")
    lst.write_text("\n".join(lines) + "\n")
    out = video_dir / "screen.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-vf", f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:white,"
                    "fps=30", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "18", str(out)], check=True)
    return out


# --------------------------------------------------------------- ffmpeg ---
def mux(video: Path, clips: list[Path], starts: list[float], srt: Path, out: Path) -> None:
    inputs = ["-i", str(video)]
    filters = []
    for i, (clip, st) in enumerate(zip(clips, starts)):
        inputs += ["-i", str(clip)]
        ms = int(st * 1000)
        filters.append(f"[{i + 1}:a]aresample=48000,adelay={ms}|{ms}[a{i}]")
    mix = "".join(f"[a{i}]" for i in range(len(clips)))
    filters.append(f"{mix}amix=inputs={len(clips)}:normalize=0,loudnorm=I=-16:TP=-1.5:LRA=11[aout]")
    style = ("FontName=DejaVu Sans,FontSize=13,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
             "BackColour=&H99000000,BorderStyle=4,Outline=1,Shadow=0,MarginV=24")
    srt_esc = str(srt).replace(":", r"\:").replace("'", r"\'")
    filters.append(f"[0:v]scale={W}:{H},fps=30,subtitles='{srt_esc}':force_style='{style}'[vout]")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", ";".join(filters),
           "-map", "[vout]", "-map", "[aout]", "-c:v", "libx264", "-preset", "medium", "-crf", "22",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-shortest",
           "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)


def self_check(out: Path, dry: bool) -> dict:
    probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams",
                                       "-show_format", str(out)], capture_output=True, text=True, check=True).stdout)
    v = next(s for s in probe["streams"] if s["codec_type"] == "video")
    a = [s for s in probe["streams"] if s["codec_type"] == "audio"]
    vol = subprocess.run(["ffmpeg", "-i", str(out), "-af", "volumedetect", "-vn", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    mean = next((float(x.split("mean_volume:")[1].split("dB")[0]) for x in vol.splitlines() if "mean_volume" in x),
                None)
    dur = float(probe["format"]["duration"])
    report = {"file": out.name, "duration_s": round(dur, 1), "width": v["width"],
              "height": v["height"], "video_codec": v["codec_name"], "audio_streams": len(a),
              "audio_codec": a[0]["codec_name"] if a else None, "mean_volume_db": mean,
              "size_mb": round(out.stat().st_size / 1e6, 1), "tts": "placeholder (dry run)" if dry else "edge-tts"}
    checks = {"under_5_min": dur < 300, "is_720p": (v["width"], v["height"]) == (W, H), "has_audio": bool(a),
              "volume_ok": dry or (mean is not None and -30 < mean < -10)}
    report["checks"] = checks
    report["ok"] = all(checks.values())
    return report


def remux(spec: dict, out: Path, dry: bool) -> int:
    """Rebuild narration, subtitles and the final MP4 over the last screen recording (no new Meko calls)."""
    video = WORK / "video" / "screen.mp4"
    prev = json.loads((ROOT / "demo" / "video_check.json").read_text())
    starts = {x["id"]: x["start_s"] for x in prev["scenes"]}
    budget = {x["id"]: x["narration_s"] for x in prev["scenes"]}
    clips, all_cues = [], []
    (WORK / "audio").mkdir(parents=True, exist_ok=True)
    for s in spec["scenes"]:
        mp3 = WORK / "audio" / f"{s['id']}.mp3"
        w = _tts_dry(s["narration"], mp3) if dry else asyncio.run(_tts_edge(s["narration"], spec["voice"], mp3))
        w = restore_punctuation(w, s["narration"])
        if audio_duration(mp3) > budget[s["id"]] + 0.3:
            raise RuntimeError(f"narration for {s['id']} no longer fits its recorded scene; run a full render")
        clips.append(mp3)
        all_cues += cues(w, starts[s["id"]])
    srt = ROOT / "demo" / "demo.srt"
    write_srt(all_cues, srt)
    mux(video, clips, [starts[s["id"]] for s in spec["scenes"]], srt, out)
    report = self_check(out, dry)
    report["scenes"] = prev["scenes"]
    (ROOT / "demo" / "video_check.json").write_text(json.dumps(report, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k != "scenes"}, indent=1))
    return 0 if report["ok"] else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-tts", action="store_true", help="silent placeholder audio (offline pipeline test)")
    ap.add_argument("--out", default=str(ROOT / "demo" / "demo.mp4"))
    ap.add_argument("--remux", action="store_true",
                    help="reuse the last screen recording and scene starts; redo narration, subtitles and mux")
    args = ap.parse_args()
    spec = load_scenes()
    if args.remux:
        return remux(spec, Path(args.out), args.dry_tts)
    if WORK.exists():
        shutil.rmtree(WORK)
    (WORK / "audio").mkdir(parents=True)

    # 1. narration
    clips, words, durations = [], [], []
    for s in spec["scenes"]:
        mp3 = WORK / "audio" / f"{s['id']}.mp3"
        w = _tts_dry(s["narration"], mp3) if args.dry_tts else asyncio.run(_tts_edge(s["narration"], spec["voice"], mp3))
        w = restore_punctuation(w, s["narration"])
        (WORK / "audio" / f"{s['id']}.words.json").write_text(json.dumps(w))
        clips.append(mp3)
        words.append(w)
        durations.append(audio_duration(mp3) + PAD_S)
        print(f"  narration {s['id']:9s} {durations[-1]:5.1f}s")
    print(f"Narration total {sum(durations):.1f}s")

    # 2. app on fresh state + screen recording
    state = Path(tempfile.mkdtemp(prefix="pcg-demo-"))
    port = _free_port()
    env = {**os.environ, "PCG_STATE_DIR": str(state)}
    log = (WORK / "server.log").open("w")
    server = subprocess.Popen([sys.executable, "-m", "pcg.cli", "serve", "--port", str(port)], env=env,
                              stdout=log, stderr=subprocess.STDOUT)
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(60):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    break
            except OSError:
                time.sleep(0.5)
        import urllib.request

        def fetch(req: "str | urllib.request.Request") -> None:
            for attempt in range(3):  # live Meko can fail transiently; the server log has details
                try:
                    urllib.request.urlopen(req, timeout=300).read()
                    return
                except Exception as e:  # noqa: BLE001
                    print(f"  warm-up retry {attempt + 1}: {e}")
                    time.sleep(5)
            raise RuntimeError(f"warm-up failed, see {WORK / 'server.log'}")

        for pid in ("SYN-P001", "SYN-P002", "SYN-P005"):  # warm up so the recording never waits on intake
            fetch(f"{base}/case/{pid}")
            fetch(f"{base}/case/{pid}/audit")
        fetch(urllib.request.Request(f"{base}/case/SYN-P001/learning/reset", method="POST"))
        video, starts = record(spec, durations, base, WORK / "video")
    finally:
        server.terminate()
        log.close()

    # 3. subtitles
    all_cues = [c for w, st in zip(words, starts) for c in cues(w, st)]
    srt = ROOT / "demo" / "demo.srt"
    write_srt(all_cues, srt)

    # 4. mux
    out = Path(args.out)
    mux(video, clips, starts[:-1], srt, out)

    # 5. self-check
    report = self_check(out, args.dry_tts)
    report["scenes"] = [{"id": s["id"], "start_s": round(st, 1), "narration_s": round(d, 1)}
                        for s, st, d in zip(spec["scenes"], starts, durations)]
    (ROOT / "demo" / "video_check.json").write_text(json.dumps(report, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k != "scenes"}, indent=1))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
