"""Measured baseline: "stuff everything into the prompt" vs "Meko-retrieved, governed slices".

For each synthetic case, the receiving specialist's handoff task is prepared two ways:

* **Full prompt**: every source record for the patient (raw JSON) plus the whole
  guidance corpus, which is what an agent without a context layer would paste in.
* **Meko slices**: the governed role view (task-relevant facts retrieved from Meko,
  policy applied) plus the top cited guidance snippets from the Meko knowledge base.

Metrics per case:
* ``tokens``: prompt size (tiktoken ``cl100k_base`` when available, else a
  documented regex approximation; the tokenizer used is recorded).
* ``latency_ms``: wall time to assemble the context (median of N runs; for
  Meko this includes the real retrieval calls).
* ``completeness``: share of the case's need-to-know items (``gold_facts``) present.
* ``leaks``: items the access policy withholds from this role that still appear.
* ``stale_unflagged``: superseded values that appear without an out-of-date marker.
"""

from __future__ import annotations

import json
import re
import statistics
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .agents.evidence import EvidenceAgent, corpus_files, ensure_corpus
from .agents.governor import GovernorAgent
from .agents.intake import IntakeAgent, load_context
from .config import REPO_ROOT, Settings, load_settings
from .meko import MekoClient, make_client
from .models import PatientContext, Role, list_patient_ids, load_raw
from .policy import load_policy
from .trace import TraceRecorder

_WORDPIECE = re.compile(r"\w+|[^\w\s]")


def _tokenizer() -> tuple[str, Any]:
    try:
        import tiktoken

        enc = tiktoken.get_encoding("cl100k_base")
        return "tiktoken cl100k_base", lambda s: len(enc.encode(s))
    except Exception:  # noqa: BLE001 - tiktoken missing or its encoding cannot be downloaded
        return "approx (regex word pieces)", lambda s: len(_WORDPIECE.findall(s))


@dataclass
class Row:
    patient_id: str
    role: str
    strategy: str
    tokens: int
    latency_ms: float
    completeness: float
    gold_found: int
    gold_total: int
    leaks: int
    stale_unflagged: int


def full_prompt(patient_id: str) -> str:
    raw = load_raw(patient_id)
    guidance = "\n\n".join(p.read_text() for p in corpus_files())
    return (f"You are preparing a referral handoff.\nTask: {raw['handoff']['task']}\n\n"
            f"PATIENT RECORD (all sources):\n{json.dumps(raw, indent=1)}\n\nGUIDANCE:\n{guidance}")


def meko_prompt(ctx: PatientContext, role: Role, meko: MekoClient, state_dir: Path) -> str:
    trace = TraceRecorder(meko, ctx.patient_id, state_dir, run_id=f"baseline-{time.time_ns()}")
    trace._conversation_id = "baseline-no-trace"  # measurement runs do not write decision traces
    view = GovernorAgent(meko).build_view(ctx, role, _NullTrace(trace))  # type: ignore[arg-type]
    cites = EvidenceAgent(meko).run(view, ctx.handoff.reason, _NullTrace(trace))  # type: ignore[arg-type]
    evidence = "\n".join(f"[{c.source}] {c.snippet} ({c.url})" for c in cites)
    return f"You are preparing a referral handoff.\n{view.render_text()}\n\nGUIDANCE:\n{evidence}"


class _NullTrace:
    """Trace stand-in so measurement runs don't add Meko writes to the timing."""

    def __init__(self, inner: TraceRecorder) -> None:
        self.inner = inner

    def add(self, *a: Any, **k: Any) -> Any:
        return None

    def step(self, *a: Any, **k: Any) -> None:
        return None


def score(ctx: PatientContext, role: Role, text: str, structured: bool) -> tuple[int, int, int, int]:
    low = text.lower()
    gold = ctx.handoff.gold_facts
    found = sum(1 for g in gold if g.lower() in low)
    policy = load_policy()
    leaks = 0
    for f in ctx.facts:
        d = policy.decide(f, role, ctx.consents, ctx.demographic_flags)
        if d.visible:
            continue
        probe = (f.detail or "")[:40] if f.kind == "note" else (f.value if f.kind == "contact" else f.label)
        if probe and probe.lower() in low:
            leaks += 1
    stale = 0
    for f in ctx.facts:
        if f.status != "superseded" or f.kind not in ("lab", "medication", "contact"):
            continue
        if any(g.status == "current" and g.label == f.label and g.value == f.value for g in ctx.facts):
            continue  # an identical duplicate from another source is not stale
        if structured:  # governed view: a rendered fact line for the old value with no status marker
            head = f"- {f.kind}: {f.label}: {f.value}".lower()
            stale += any(line.startswith(head) and "<" not in line for line in low.splitlines())
        else:  # raw dump: the old value is simply there, with nothing marking it out of date
            core = (f.value.split(" ")[0] if f.kind == "lab" else f.value).lower()
            stale += core in low
    return found, len(gold), leaks, stale


def run(settings: Settings | None = None, roles: tuple[Role, ...] = ("specialist",), repeats: int = 3,
        meko: MekoClient | None = None) -> dict[str, Any]:
    s = settings or load_settings()
    meko = meko or make_client(s)
    tok_name, count = _tokenizer()
    ensure_corpus(meko, s.state_dir)
    rows: list[Row] = []
    for pid in list_patient_ids():
        trace = TraceRecorder(meko, pid, s.state_dir)
        IntakeAgent(meko, state_dir=s.state_dir).run(pid, trace)
        ctx = load_context(s.state_dir, pid, meko)
        for role in roles:
            for strategy in ("full_prompt", "meko_slices"):
                times, text = [], ""
                for _ in range(repeats):
                    t0 = time.perf_counter()
                    text = full_prompt(pid) if strategy == "full_prompt" else meko_prompt(ctx, role, meko, s.state_dir)
                    times.append((time.perf_counter() - t0) * 1000)
                found, total, leaks, stale = score(ctx, role, text, strategy == "meko_slices")
                rows.append(Row(pid, role, strategy, count(text), round(statistics.median(times), 2),
                                round(found / total, 3), found, total, leaks, stale))
    return summarise(rows, tok_name, meko.mode, repeats)


def summarise(rows: list[Row], tokenizer: str, mode: str, repeats: int) -> dict[str, Any]:
    def agg(strategy: str) -> dict[str, float]:
        rs = [r for r in rows if r.strategy == strategy]
        return {"tokens": sum(r.tokens for r in rs), "latency_ms": round(sum(r.latency_ms for r in rs), 2),
                "completeness": round(sum(r.gold_found for r in rs) / sum(r.gold_total for r in rs), 3),
                "leaks": sum(r.leaks for r in rs), "stale_unflagged": sum(r.stale_unflagged for r in rs)}

    full, mk = agg("full_prompt"), agg("meko_slices")
    return {
        "description": ("Same handoff task per case, prepared by pasting everything into the prompt vs retrieving "
                        "governed slices from Meko. Lower tokens, leaks and stale values are better; higher "
                        "completeness is better."),
        "meko_mode": mode, "tokenizer": tokenizer, "repeats": repeats,
        "generated": time.strftime("%Y-%m-%d %H:%M"),
        "rows": [asdict(r) for r in rows], "totals": {"full_prompt": full, "meko_slices": mk},
        "token_reduction": round(1 - mk["tokens"] / full["tokens"], 3) if full["tokens"] else 0,
    }


def write_outputs(result: dict[str, Any], out_dir: Path | None = None) -> list[Path]:
    out = out_dir or REPO_ROOT / "results"
    out.mkdir(parents=True, exist_ok=True)
    (out / "baseline.json").write_text(json.dumps(result, indent=1))
    md = to_markdown(result)
    (out / "baseline.md").write_text(md)
    paths = [out / "baseline.json", out / "baseline.md"]
    paths.append(plot(result, out / "baseline.png"))
    readme = REPO_ROOT / "README.md"
    if out_dir is None and readme.exists():
        update_readme(readme, md)
    return paths


def update_readme(readme: Path, md: str) -> None:
    """Replace the metrics block in the README so the numbers there are always the measured ones."""
    text = readme.read_text()
    a, b = "<!-- metrics:start -->", "<!-- metrics:end -->"
    if a in text and b in text:
        pre, rest = text.split(a, 1)
        post = rest.split(b, 1)[1]
        readme.write_text(f"{pre}{a}\n{md}{b}{post}")


def to_markdown(r: dict[str, Any]) -> str:
    lines = [f"Meko mode: **{r['meko_mode']}** · tokenizer: {r['tokenizer']} · latency = median of "
             f"{r['repeats']} runs · generated {r['generated']}", "",
             "| Case | Strategy | Tokens | Context latency (ms) | Completeness | Policy leaks | Stale values unflagged |",
             "|---|---|---:|---:|---:|---:|---:|"]
    for row in r["rows"]:
        name = "Full prompt" if row["strategy"] == "full_prompt" else "Meko slices"
        lines.append(f"| {row['patient_id']} | {name} | {row['tokens']:,} | {row['latency_ms']} | "
                     f"{row['gold_found']}/{row['gold_total']} | {row['leaks']} | {row['stale_unflagged']} |")
    t = r["totals"]
    for k, name in (("full_prompt", "Full prompt"), ("meko_slices", "Meko slices")):
        lines.append(f"| **All 5** | **{name}** | **{t[k]['tokens']:,}** | **{t[k]['latency_ms']}** | "
                     f"**{t[k]['completeness']:.0%}** | **{t[k]['leaks']}** | **{t[k]['stale_unflagged']}** |")
    lines += ["", f"Token reduction with Meko slices: **{r['token_reduction']:.0%}**."]
    return "\n".join(lines) + "\n"


def plot(r: dict[str, Any], path: Path) -> Path:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    full_c, meko_c = "#f47230", "#257de0"  # validated categorical slots 2 and 1
    ink, muted, grid = "#191919", "#666666", "#e6e6e6"
    pids = sorted({row["patient_id"] for row in r["rows"]})
    get = {(row["patient_id"], row["strategy"]): row for row in r["rows"]}
    metrics = [("tokens", "Prompt tokens (lower is better)", "{:,.0f}"),
               ("leaks", "Withheld items leaked (lower is better)", "{:.0f}"),
               ("stale_unflagged", "Out-of-date values with no warning (lower is better)", "{:.0f}")]
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.6), dpi=150)
    x = range(len(pids))
    w = 0.38
    for ax, (key, title, fmt) in zip(axes, metrics):
        for off, strat, col, name in ((-w / 2, "full_prompt", full_c, "Full prompt"),
                                      (w / 2, "meko_slices", meko_c, "Meko slices")):
            vals = [get[(p, strat)][key] for p in pids]
            bars = ax.bar([i + off for i in x], vals, width=w - 0.04, color=col, label=name, zorder=2)
            for b, v in zip(bars, vals):
                ax.annotate(fmt.format(v), (b.get_x() + b.get_width() / 2, b.get_height()), ha="center",
                            va="bottom", fontsize=8, color=ink, xytext=(0, 2), textcoords="offset points")
        ax.set_title(title, fontsize=11, color=ink, loc="left")
        ax.set_xticks(list(x), [p.replace("SYN-", "") for p in pids], fontsize=9, color=muted)
        ax.tick_params(axis="y", labelsize=8, colors=muted)
        ax.grid(axis="y", color=grid, zorder=0)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(grid)
        if key != "tokens":
            ax.yaxis.set_major_locator(matplotlib.ticker.MaxNLocator(integer=True))
        ax.margins(y=0.12)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, frameon=False, fontsize=10, loc="upper right", ncol=2, bbox_to_anchor=(0.995, 0.99))
    t = r["totals"]
    fig.suptitle(f"Full prompt vs Meko-retrieved governed slices: {r['token_reduction']:.0%} fewer tokens, "
                 f"{t['meko_slices']['leaks']} leaks, need-to-know completeness {t['full_prompt']['completeness']:.0%}"
                 f" vs {t['meko_slices']['completeness']:.0%} (5 synthetic cases, specialist handoff)",
                 fontsize=11.5, color=ink, x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    fig.savefig(path, facecolor="white")
    plt.close(fig)
    return path
