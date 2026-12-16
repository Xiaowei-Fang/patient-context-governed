"""Command-line interface: ``pcg <command>``."""

from __future__ import annotations

import argparse
import shutil
import sys

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from .config import load_settings
from .models import ROLES, list_patient_ids

console = Console()
ACTION_STYLE = {"show": "green", "show_redacted": "yellow", "summarize": "cyan", "mask": "red"}


def _print_view(view, citations) -> None:  # type: ignore[no-untyped-def]
    t = Table(title=f"{view.role.upper()} view of {view.patient_id}", show_lines=False, expand=True)
    for col in ("kind", "shown to this role", "decision", "rule"):
        t.add_column(col)
    for i in view.items:
        if i.fact.status == "superseded" and not any("show_trend" in x for x in i.learned):
            continue
        d = i.decision
        text = f"{d.label}: {d.value}".rstrip(": ") + (f" ({d.detail})" if d.detail else "")
        if i.learned:
            text += "  [learned]"
        t.add_row(i.fact.kind, escape(text), f"[{ACTION_STYLE[d.action]}]{d.action}[/]", d.rule_id)
    console.print(t)
    for msg in view.issues:
        console.print(f"[bold yellow]![/] {escape(msg)}")
    if citations:
        console.print("[bold]Evidence (reference only, not advice):[/]")
        for c in citations:
            console.print(f"  • {c.title} ({c.source}) {c.url}")


def cmd_handoff(args: argparse.Namespace) -> int:
    from .pipeline import run_handoff

    roles = tuple(args.role) if args.role else ROLES
    res = run_handoff(args.patient, roles=roles, force_intake=args.force)
    console.print(f"[bold]{res.ctx.patient_id}[/] handoff to {res.ctx.handoff.to_specialty}: {res.ctx.handoff.reason}")
    for role in roles:
        _print_view(res.views[role], res.evidence[role])
    console.print(f"[dim]Decision trace run {res.run_id} stored in Meko as artifact {res.trace_artifact[:12]}…[/]")
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    from .agents.audit import AuditAgent
    from .pipeline import run_handoff

    res = run_handoff(args.patient)
    agent = AuditAgent(None)
    from .trace import load_events

    events = agent.load_run(load_events(load_settings().state_dir, args.patient), res.run_id)
    if args.question:
        for a in agent.ask(res.ctx, events, args.question):
            console.print(f"• {escape(a)}")
        return 0
    table = agent.explain_all(res.ctx, events)
    t = Table(title=f"Why each role saw what it saw: {args.patient}", expand=True)
    t.add_column("fact")
    for r in ROLES:
        t.add_column(r)
    colour = {"shown": "green", "shown, detail withheld": "yellow", "summarised": "cyan", "masked": "red",
              "not retrieved": "dim"}
    for f in res.ctx.facts:
        t.add_row(f"{f.label} [dim]({f.kind})[/]", *[
            f"[{colour[table[f.id][r].outcome]}]{table[f.id][r].outcome}[/] {table[f.id][r].rule_id or ''}"
            for r in ROLES])
    console.print(t)
    return 0


def cmd_learn(args: argparse.Namespace) -> int:
    """Record the scripted demo corrections and print what changed for every role."""
    from .agents.learning import LearningAgent, compare, demo_learnings
    from .meko import make_client
    from .pipeline import run_handoff

    s = load_settings()
    meko = make_client(s)
    agent = LearningAgent(meko, s.state_dir)
    agent.clear(args.patient)
    before = run_handoff(args.patient, meko=meko, settings=s)
    for lr in demo_learnings(args.patient):
        agent.record(lr)
        console.print(f"[magenta]Stored learning[/] {lr.id}: {lr.target} -> {lr.value or lr.preference} "
                      f"(Meko memory {lr.memory_id}, promoted)")
    after = run_handoff(args.patient, meko=meko, settings=s)
    t = Table(title="Before vs after the clinician's corrections", expand=True)
    for col in ("role", "before", "after"):
        t.add_column(col)
    for c in compare(before, after).changes:
        t.add_row(c.role, f"[red]{escape(c.before)}[/]", f"[green]{escape(c.after)}[/]")
    console.print(t)
    return 0


def cmd_baseline(args: argparse.Namespace) -> int:
    from . import baseline

    result = baseline.run(repeats=args.repeats)
    paths = baseline.write_outputs(result)
    console.print(baseline.to_markdown(result))
    console.print("Wrote " + ", ".join(str(p.relative_to(p.parents[1])) for p in paths))
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .web.app import create_app

    console.print(f"Open http://{args.host}:{args.port}")
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="warning")
    return 0


def cmd_reset(args: argparse.Namespace) -> int:
    s = load_settings()
    if s.state_dir.exists():
        shutil.rmtree(s.state_dir)
    console.print(f"Cleared local state in {s.state_dir}" + (" (mock Meko store included)" if not s.live else
                                                             " (data in real Meko is kept)"))
    return 0


def cmd_meko_check(args: argparse.Namespace) -> int:
    """Check the configured Meko connection: list tools and resolve the datapack."""
    from .meko import make_client

    s = load_settings()
    client = make_client(s)
    console.print(f"Mode: [bold]{s.meko_mode}[/]  endpoint: {s.meko_mcp_url if s.live else 'in-memory mock'}")
    if hasattr(client.t, "list_tools"):
        tools = client.t.list_tools()
        console.print(f"{len(tools)} MCP tools: {', '.join(sorted(tools))}")
    console.print(f"Datapack '{s.meko_datapack}' -> {client.datapack_id}")
    client.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="pcg", description="Patient Context, Governed (synthetic data only)")
    sub = p.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("handoff", help="run intake -> governor -> evidence for one patient")
    h.add_argument("patient", choices=list_patient_ids())
    h.add_argument("--role", action="append", choices=list(ROLES))
    h.add_argument("--force", action="store_true", help="re-run intake even if the record is unchanged")
    h.set_defaults(fn=cmd_handoff)
    a = sub.add_parser("audit", help="explain why each role saw / did not see each fact")
    a.add_argument("patient", choices=list_patient_ids())
    a.add_argument("question", nargs="?", help="e.g. \"Why can't the specialist see the HIV diagnosis?\"")
    a.set_defaults(fn=cmd_audit)
    lp = sub.add_parser("learn", help="demo the learning loop: correct a field and a preference, show before/after")
    lp.add_argument("patient", nargs="?", default="SYN-P001", choices=list_patient_ids())
    lp.set_defaults(fn=cmd_learn)
    bp = sub.add_parser("baseline", help="measure full prompt vs Meko slices; writes results/")
    bp.add_argument("--repeats", type=int, default=3)
    bp.set_defaults(fn=cmd_baseline)
    sv = sub.add_parser("serve", help="start the web UI")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    sv.set_defaults(fn=cmd_serve)
    sub.add_parser("reset", help="clear local state (and the mock Meko store)").set_defaults(fn=cmd_reset)
    sub.add_parser("meko-check", help="verify the Meko connection").set_defaults(fn=cmd_meko_check)
    args = p.parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    sys.exit(main())
