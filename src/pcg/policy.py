"""Role-based access policy: classification rules and ordered access rules.

The policy lives in ``data/policy/roles.yaml`` so clinicians and reviewers can
read and change it without touching code. Every decision names the rule that
made it, which is what the Audit agent shows.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from .config import DATA_DIR
from .models import Action, Consent, Fact, Role

ACTION_STRENGTH: dict[str, int] = {"show": 0, "show_redacted": 1, "summarize": 2, "mask": 3}


@dataclass(frozen=True)
class Rule:
    id: str
    action: Action
    reason: str
    when: dict[str, Any]
    redact_only_if_sensitive: bool = False
    summary_class: str | None = None  # use this class's summary text instead of the fact's own


@dataclass
class Decision:
    fact_id: str
    role: Role
    action: Action
    rule_id: str
    reason: str
    label: str
    value: str
    detail: str | None
    classes: list[str] = field(default_factory=list)
    consent_ids: list[str] = field(default_factory=list)

    @property
    def visible(self) -> bool:
        return self.action in ("show", "show_redacted")


@dataclass
class Policy:
    version: int
    roles: dict[str, dict[str, str]]
    classification_rules: list[dict[str, Any]]
    classes: dict[str, dict[str, str]]
    rules: list[Rule]

    # -- classification (used by Intake) ---------------------------------
    def classify(self, text: str, tags: list[str] | None = None) -> tuple[list[str], list[str]]:
        """Return (classes, rule_ids) for a piece of fact text and its source tags."""
        low = text.lower()
        tags = tags or []
        classes: list[str] = []
        fired: list[str] = []
        for r in self.classification_rules:
            hit = any(t in tags for t in r.get("tags", [])) or any(k in low for k in r.get("keywords", []))
            if hit and r["class"] not in classes:
                classes.append(r["class"])
                fired.append(r["id"])
        return classes, fired

    # -- access decisions (used by Access governor) ----------------------
    def refused_consents(self, fact: Fact, role: Role, consents: list[Consent]) -> list[Consent]:
        if role == "gp":
            return []
        out = []
        for c in consents:
            if c.granted or c.audience not in (role, "any"):
                continue
            if c.category == "general" or c.category in fact.classes:
                out.append(c)
        return out

    def decide(self, fact: Fact, role: Role, consents: list[Consent], demographic_flags: list[str]) -> Decision:
        refused = self.refused_consents(fact, role, consents)
        for rule in self.rules:
            if self._matches(rule.when, fact, role, refused, demographic_flags):
                action: Action = rule.action
                if rule.redact_only_if_sensitive and action == "show_redacted" and not fact.sensitive_classes:
                    action = "show"
                return self._render(fact, role, rule, action, refused)
        raise RuntimeError("policy has no default rule")  # pragma: no cover - R-99 always matches

    @staticmethod
    def _matches(w: dict[str, Any], fact: Fact, role: Role, refused: list[Consent], dflags: list[str]) -> bool:
        if "role" in w and role not in w["role"]:
            return False
        if "kind" in w and fact.kind not in w["kind"]:
            return False
        if "any_class" in w and not set(w["any_class"]) & set(fact.classes):
            return False
        if "not_class" in w and set(w["not_class"]) & set(fact.classes):
            return False
        if "flag" in w and w["flag"] not in fact.flags:
            return False
        if w.get("consent_refused") and not refused:
            return False
        return True

    def _render(self, fact: Fact, role: Role, rule: Rule, action: Action, refused: list[Consent]) -> Decision:
        label, value, detail = fact.label, fact.value, fact.detail
        sens = fact.sensitive_classes or [c for c in fact.classes if c != "clinical"] or [fact.kind]
        if action == "show_redacted":
            detail = "[withheld]" if fact.detail else None
        elif action == "summarize":
            cls = rule.summary_class or sens[0]
            spec = self.classes.get(cls, {})
            label = spec.get("label") or f"Restricted ({cls.replace('_', ' ')})"
            value = spec.get("summary", "Restricted information exists; ask the GP.")
            detail = None
        elif action == "mask":
            # The receiving role sees only that an item of this kind was withheld and why;
            # the sensitive category itself is visible only in the audit view.
            label, value, detail = f"[MASKED {fact.kind}]", "", None
        return Decision(fact.id, role, action, rule.id, rule.reason, label, value, detail,
                        list(fact.classes), [c.id for c in refused])


def _parse(raw: dict[str, Any]) -> Policy:
    rules = [Rule(r["id"], r["action"], r["reason"], r.get("when") or {}, bool(r.get("redact_only_if_sensitive")),
                  r.get("summary_class")) for r in raw["rules"]]
    ids = [r.id for r in rules]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate rule ids in policy")
    if rules[-1].when:
        raise ValueError("last policy rule must be an unconditional default")
    return Policy(raw["version"], raw["roles"], raw["classification_rules"], raw["classes"], rules)


def load_policy(path: Path | None = None) -> Policy:
    if path is None:
        return _default_policy()
    return _parse(yaml.safe_load(path.read_text()))


@lru_cache(maxsize=1)
def _default_policy() -> Policy:
    return _parse(yaml.safe_load((DATA_DIR / "policy" / "roles.yaml").read_text()))
