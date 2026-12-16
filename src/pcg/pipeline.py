"""End-to-end handoff: intake -> governor -> evidence (-> audit, learning)."""

from __future__ import annotations

from dataclasses import dataclass, field

from .agents.evidence import Citation, EvidenceAgent, ensure_corpus
from .agents.governor import GovernorAgent, RoleView
from .agents.intake import IntakeAgent
from .config import Settings, load_settings
from .meko import MekoClient, make_client
from .models import ROLES, Learning, PatientContext, Role
from .trace import TraceRecorder


@dataclass
class HandoffResult:
    ctx: PatientContext
    views: dict[str, RoleView]
    evidence: dict[str, list[Citation]]
    run_id: str
    trace_artifact: str
    learnings: list[Learning] = field(default_factory=list)


def run_handoff(patient_id: str, roles: tuple[Role, ...] = ROLES, meko: MekoClient | None = None,
                settings: Settings | None = None, learnings: list[Learning] | None = None,
                force_intake: bool = False) -> HandoffResult:
    s = settings or load_settings()
    meko = meko or make_client(s)
    trace = TraceRecorder(meko, patient_id, s.state_dir)
    ensure_corpus(meko, s.state_dir)
    ctx = IntakeAgent(meko, state_dir=s.state_dir).run(patient_id, trace, force=force_intake)
    if learnings is None:  # load clinician learnings from Meko (the learning loop)
        from .agents.learning import LearningAgent

        learnings = LearningAgent(meko, s.state_dir).load(patient_id, trace)
    gov, ev = GovernorAgent(meko), EvidenceAgent(meko)
    views: dict[str, RoleView] = {}
    evidence: dict[str, list[Citation]] = {}
    for role in roles:
        views[role] = gov.build_view(ctx, role, trace, learnings)
    # one concurrent knowledge-base round for every role's queries, then cite per role
    ev.prefetch([q for role in roles for q in ev.queries_for(views[role], ctx.handoff.reason)])
    for role in roles:
        evidence[role] = ev.run(views[role], ctx.handoff.reason, trace)
    artifact = trace.flush()
    return HandoffResult(ctx, views, evidence, trace.run_id, artifact, learnings)
