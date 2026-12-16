"""Domain models shared by all agents. All patient data is synthetic."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from .config import DATA_DIR

Kind = Literal["identity", "contact", "problem", "medication", "allergy", "lab", "note", "social"]
Status = Literal["current", "superseded", "disputed", "historical"]
Role = Literal["gp", "specialist", "pharmacist"]
Action = Literal["show", "show_redacted", "summarize", "mask"]
ROLES: tuple[Role, ...] = ("gp", "specialist", "pharmacist")

#: Classes that are not sensitive on their own.
GENERAL_CLASSES = {"identifiers", "contact", "clinical", "social", "pregnancy"}


class Fact(BaseModel):
    """One normalised, source-attributed fact about a patient."""

    id: str
    patient_id: str
    kind: Kind
    label: str
    value: str = ""
    detail: str | None = None
    date: str | None = None
    source_id: str
    source_system: str = ""
    classes: list[str] = Field(default_factory=list)
    classified_by: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)
    status: Status = "current"
    related: list[str] = Field(default_factory=list)
    note: str | None = None  # intake's explanation for status/flags

    @property
    def sensitive_classes(self) -> list[str]:
        return [c for c in self.classes if c not in GENERAL_CLASSES]

    def as_text(self) -> str:
        """Single-line text stored in Meko memory. The [fact:...] tag maps search hits back."""
        parts = [f"{self.label}: {self.value}".strip(": ")]
        if self.detail:
            parts.append(f"({self.detail})")
        if self.date:
            parts.append(f"[{self.date}]")
        if self.status != "current":
            parts.append(f"<{self.status}>")
        return f"[fact:{self.id}] {self.kind.upper()} " + " ".join(parts)


class Consent(BaseModel):
    id: str
    scope: str
    granted: bool
    date: str
    note: str | None = None

    @property
    def audience(self) -> str:
        return self.scope.split(":")[1] if self.scope.count(":") >= 2 else "any"

    @property
    def category(self) -> str:
        return self.scope.split(":")[2] if self.scope.count(":") >= 2 else "general"


class Handoff(BaseModel):
    from_role: str
    to_specialty: str
    reason: str
    task: str
    gold_facts: list[str] = Field(default_factory=list)


class PatientContext(BaseModel):
    """Structured context produced by the Intake agent."""

    patient_id: str
    display_name: str
    facts: list[Fact]
    consents: list[Consent]
    handoff: Handoff
    demographic_flags: list[str] = Field(default_factory=list)
    issues: list[dict[str, Any]] = Field(default_factory=list)  # stale / conflict findings

    def fact(self, fact_id: str) -> Fact:
        for f in self.facts:
            if f.id == fact_id:
                return f
        raise KeyError(fact_id)


class Learning(BaseModel):
    """A clinician correction or preference, stored in Meko and reused by every agent."""

    id: str
    kind: Literal["field_correction", "preference"]
    patient_id: str | None = None  # None = applies to every patient (a preference)
    target: str  # fact label for corrections (e.g. "Metformin"); lab test or topic for preferences
    value: str | None = None  # corrected value
    preference: str | None = None  # e.g. "show_trend"
    roles: list[Role] = Field(default_factory=lambda: list(ROLES))
    author: str = "clinician"
    reason: str = ""
    created: str = ""
    memory_id: str | None = None


def patients_dir() -> Path:
    return DATA_DIR / "patients"


def list_patient_ids() -> list[str]:
    return sorted(p.stem for p in patients_dir().glob("SYN-P*.json"))


def load_raw(patient_id: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((patients_dir() / f"{patient_id}.json").read_text())
    if data.get("synthetic") is not True:
        raise ValueError(f"{patient_id} is not marked synthetic; refusing to load")
    return data
