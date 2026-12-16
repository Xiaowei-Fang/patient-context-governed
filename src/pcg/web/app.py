"""Minimal web UI (FastAPI + Jinja2). Run with ``pcg serve``."""

from __future__ import annotations

import json
import threading
from collections import Counter
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Form, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.requests import Request

from ..agents.audit import AuditAgent, meko_calls_table
from ..agents.learning import Comparison, LearningAgent, compare, new_learning
from ..config import REPO_ROOT, Settings, load_settings
from ..meko import MekoClient, make_client
from ..models import ROLES, list_patient_ids, load_raw
from ..pipeline import HandoffResult, run_handoff
from ..policy import load_policy
from ..trace import load_events

ROLE_LABELS = {"gp": "GP (record owner)", "specialist": "Specialist", "pharmacist": "Pharmacist"}
TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


class AppState:
    def __init__(self, settings: Settings, meko: MekoClient) -> None:
        self.settings = settings
        self.meko = meko
        self.results: dict[str, HandoffResult] = {}
        self.before: dict[str, HandoffResult] = {}
        self.comparisons: dict[str, Comparison] = {}
        self.lock = threading.Lock()

    def result(self, pid: str, refresh: bool = False) -> HandoffResult:
        if pid not in list_patient_ids():
            raise HTTPException(404, "unknown patient")
        with self.lock:
            if refresh or pid not in self.results:
                self.results[pid] = run_handoff(pid, meko=self.meko, settings=self.settings)
            return self.results[pid]


def create_app(settings: Settings | None = None, meko: MekoClient | None = None) -> FastAPI:
    s = settings or load_settings()
    state = AppState(s, meko or make_client(s))
    app = FastAPI(title="Patient Context, Governed")
    app.state.pcg = state

    def page(request: Request, name: str, nav: str = "cases", **ctx: Any) -> HTMLResponse:
        return TEMPLATES.TemplateResponse(request, name, {"mode": s.meko_mode, "nav": nav, "roles": ROLES,
                                                          "role_labels": ROLE_LABELS, **ctx})

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request) -> HTMLResponse:
        cases = []
        for pid in list_patient_ids():
            raw = load_raw(pid)
            cases.append({"patient_id": pid, "name": raw["demographics"].get("preferred_name")
                          or raw["demographics"]["name"].split()[0], "handoff": raw["handoff"],
                          "scenario": raw.get("scenario", "")})
        return page(request, "index.html", cases=cases)

    @app.get("/case/{pid}", response_class=HTMLResponse)
    def case(request: Request, pid: str, refresh: bool = False) -> HTMLResponse:
        res = state.result(pid, refresh)
        return page(request, "case.html", ctx=res.ctx, res=res)

    def _audit_data(pid: str, q: str | None) -> dict[str, Any]:
        res = state.result(pid)
        agent = AuditAgent(state.meko)
        try:  # read the trace back from Meko (source of truth); fall back to the local cache
            events = agent.load_from_meko(res.trace_artifact)
        except Exception:  # noqa: BLE001
            events = agent.load_run(load_events(s.state_dir, pid), res.run_id)
        table = agent.explain_all(res.ctx, events)
        answers = agent.ask(res.ctx, events, q) if q else []
        calls = meko_calls_table(state.meko)
        return {"res": res, "table": table, "answers": answers, "summary": agent.summary(table),
                "calls": calls, "events": events}

    @app.get("/case/{pid}/audit", response_class=HTMLResponse)
    def audit(request: Request, pid: str, q: str | None = None) -> HTMLResponse:
        d = _audit_data(pid, q)
        res = d["res"]
        used = {e.rule_id for e in d["events"] if e.rule_id}
        rules = [r for r in load_policy().rules if r.id in used]
        tool_counts = ", ".join(f"{k} ×{v}" for k, v in Counter(c["tool"] for c in d["calls"]).most_common(6))
        return page(request, "audit.html", ctx=res.ctx, run_id=res.run_id, table=d["table"], answers=d["answers"],
                    q=q, summary=d["summary"], calls=d["calls"], rules=rules, tool_counts=tool_counts)

    @app.get("/api/case/{pid}")
    def api_case(pid: str) -> JSONResponse:
        res = state.result(pid)
        return JSONResponse({
            "patient_id": pid, "run_id": res.run_id, "trace_artifact": res.trace_artifact,
            "views": {r: {"items": [i.as_dict() for i in v.items], "issues": v.issues,
                          "text": v.render_text()} for r, v in res.views.items()},
            "evidence": {r: [c.as_dict() for c in cs] for r, cs in res.evidence.items()},
        })

    @app.get("/api/case/{pid}/ask")
    def api_ask(pid: str, q: str) -> JSONResponse:
        return JSONResponse({"answers": _audit_data(pid, q)["answers"]})

    @app.get("/metrics", response_class=HTMLResponse)
    def metrics(request: Request) -> HTMLResponse:
        path = REPO_ROOT / "results" / "baseline.json"
        data = json.loads(path.read_text()) if path.exists() else None
        return page(request, "metrics.html", nav="metrics", data=data)

    @app.get("/results/{name}")
    def result_file(name: str) -> FileResponse:
        p = (REPO_ROOT / "results" / name).resolve()
        if p.parent != (REPO_ROOT / "results").resolve() or not p.exists():
            raise HTTPException(404)
        return FileResponse(p)

    @app.post("/admin/reset")
    def reset() -> RedirectResponse:
        state.results.clear()
        return RedirectResponse("/", status_code=303)

    # -- learning loop ---------------------------------------------------
    def _learning_page(request: Request, pid: str) -> HTMLResponse:
        res = state.result(pid)
        learnings = LearningAgent(state.meko, s.state_dir).load(pid)
        correctable = sorted({f.label for f in res.ctx.facts if f.kind in ("medication", "allergy", "problem")})
        labs = sorted({f.label for f in res.ctx.facts if f.kind == "lab"})
        return page(request, "learning.html", ctx=res.ctx, learnings=learnings, correctable=correctable, labs=labs,
                    comparison=state.comparisons.get(pid))

    @app.get("/case/{pid}/learning", response_class=HTMLResponse)
    def learning(request: Request, pid: str) -> HTMLResponse:
        return _learning_page(request, pid)

    @app.post("/case/{pid}/learning")
    def learning_post(pid: str, kind: str = Form(...), target: str = Form(...), value: str = Form(""),
                      reason: str = Form(""), role: str = Form(""), preference: str = Form("show_trend")
                      ) -> RedirectResponse:
        before = state.result(pid)
        if kind == "field_correction":
            lr = new_learning("field_correction", target, patient_id=pid, value=value, reason=reason)
        else:
            lr = new_learning("preference", target, patient_id=None, preference=preference,
                              roles=[role] if role in ROLES else None, author=f"Dr {role or 'clinician'} (synthetic)",
                              reason=reason)
        LearningAgent(state.meko, s.state_dir).record(lr)
        prev = state.comparisons.get(pid)
        baseline = state.before.setdefault(pid, before)
        after = state.result(pid, refresh=True)
        state.comparisons[pid] = compare(baseline, after)
        _ = prev
        return RedirectResponse(f"/case/{pid}/learning#compare", status_code=303)

    @app.post("/case/{pid}/learning/reset")
    def learning_reset(pid: str) -> RedirectResponse:
        LearningAgent(state.meko, s.state_dir).clear(pid)
        state.comparisons.pop(pid, None)
        state.before.pop(pid, None)
        state.result(pid, refresh=True)
        return RedirectResponse(f"/case/{pid}/learning", status_code=303)

    @app.get("/api/case/{pid}/learning")
    def api_learning(pid: str) -> JSONResponse:
        comp = state.comparisons.get(pid)
        return JSONResponse({"learnings": [lr.model_dump() for lr in LearningAgent(state.meko, s.state_dir).load(pid)],
                             "changes": [c.__dict__ for c in comp.changes] if comp else []})

    return app
