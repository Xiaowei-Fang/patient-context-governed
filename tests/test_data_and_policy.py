from __future__ import annotations

import json

import jsonschema
import pytest

from pcg.config import DATA_DIR
from pcg.models import Consent, Fact, list_patient_ids, load_raw
from pcg.policy import load_policy

SCHEMA = json.loads((DATA_DIR / "schema" / "patient_record.schema.json").read_text())


@pytest.mark.parametrize("pid", list_patient_ids())
def test_cases_match_schema_and_are_synthetic(pid: str) -> None:
    raw = load_raw(pid)
    jsonschema.validate(raw, SCHEMA)
    assert raw["synthetic"] is True
    assert raw["demographics"]["nhs_number"].startswith("999")  # NHS test range, never real


def test_three_to_five_cases() -> None:
    assert 3 <= len(list_patient_ids()) <= 5


def _fact(**kw) -> Fact:
    base = dict(id="F1", patient_id="SYN-P999", kind="problem", label="X", value="active", source_id="s")
    base.update(kw)
    return Fact(**base)


def test_classifier_tags_sensitive_text() -> None:
    pol = load_policy()
    classes, rules = pol.classify("Moderate depressive episode after bereavement")
    assert "mental_health" in classes and "CLS-MH" in rules
    classes, _ = pol.classify("Clinic letter", tags=["safeguarding"])
    assert classes == ["safeguarding"]


@pytest.mark.parametrize("role", ["gp", "specialist", "pharmacist"])
def test_allergy_always_visible(role: str) -> None:
    d = load_policy().decide(_fact(kind="allergy", label="Penicillin"), role, [], [])
    assert d.action == "show" and d.rule_id == "R-01-ALLERGY-FAILSAFE"


def test_gp_sees_everything() -> None:
    d = load_policy().decide(_fact(classes=["hiv_status"]), "gp", [], [])
    assert d.action == "show"


def test_specialist_gets_summary_of_mental_health() -> None:
    d = load_policy().decide(_fact(classes=["mental_health"], detail="grief"), "specialist", [], [])
    assert d.action == "summarize" and "grief" not in (d.value + (d.detail or ""))


def test_pharmacist_sees_medicine_but_not_indication() -> None:
    f = _fact(kind="medication", label="Sertraline", value="50 mg", detail="Depressive episode",
              classes=["mental_health"])
    d = load_policy().decide(f, "pharmacist", [], [])
    assert d.action == "show_redacted" and d.label == "Sertraline" and d.detail == "[withheld]"


def test_consent_refusal_beats_specialist_med_rule() -> None:
    f = _fact(kind="medication", label="Bictegravir", value="1 tab", detail="HIV", classes=["hiv_status"])
    c = Consent(id="C1", scope="share:any:hiv_status", granted=False, date="2026-01-01")
    d = load_policy().decide(f, "specialist", [c], [])
    assert d.action == "summarize" and d.rule_id == "R-06-CONSENT-REFUSED" and "Bictegravir" not in d.label
    assert d.consent_ids == ["C1"]


def test_do_not_disclose_address_masked_for_specialist() -> None:
    f = _fact(kind="contact", label="Address", value="somewhere", classes=["contact"], flags=["do_not_disclose_address"])
    d = load_policy().decide(f, "specialist", [], ["do_not_disclose_address"])
    assert d.action == "mask" and d.rule_id == "R-03-ADDRESS-DND" and d.label == "[MASKED contact]"


def test_pregnancy_shared_but_termination_masked() -> None:
    pol = load_policy()
    preg = pol.decide(_fact(label="Pregnant (12 weeks)", classes=["pregnancy"]), "pharmacist", [], [])
    top = pol.decide(_fact(label="Termination of pregnancy", classes=["pregnancy", "sexual_health"]),
                     "specialist", [], [])
    assert preg.action == "show" and top.action == "mask"


def test_default_deny_for_pharmacist_notes() -> None:
    d = load_policy().decide(_fact(kind="note", label="Review", classes=["clinical"]), "pharmacist", [], [])
    assert d.rule_id == "R-99-DEFAULT-DENY" and not d.visible
