# Patient Context, Governed

> ContextCon: Remember Everything · Theme 06 (medical record management)
>
> **All patient data in this repository is synthetic and fictional.** This is not a medical device and gives no diagnosis or treatment advice.

A multi-agent patient-context handoff system that uses **[Meko](https://mekodata.ai)** as its shared context layer. When a GP refers a patient, five agents build one governed context in Meko and show each role (GP, specialist, pharmacist) only what it needs, explain every masked field, and remember clinician corrections.

_Work in progress: sections marked TODO are filled in later stages._

## The problem (TODO)

## Where Meko is used (TODO)

## Quick start (TODO)

## Architecture (TODO)

## Metrics (TODO)

## Synthetic data

Five fictional cases in [`data/patients/`](data/patients), validated by [`data/schema/patient_record.schema.json`](data/schema/patient_record.schema.json). Names, addresses and phone numbers are invented; NHS numbers use the `999` test range. Each case exercises edge cases:

| Case | Handoff | Edge cases |
|---|---|---|
| SYN-P001 | GP → nephrology | stale eGFR from a 2025 letter, metformin dose conflict between GP and pharmacy, mental-health history |
| SYN-P002 | GP → orthopaedics | HIV status restricted by consent vs pharmacist's need to check interactions |
| SYN-P003 | GP → dermatology | contradictory allergy records, safety-relevant pregnancy vs hidden reproductive history |
| SYN-P004 | GP → respiratory | adolescent confidentiality: contraception and cannabis use |
| SYN-P005 | GP → rheumatology | safeguarding, do-not-disclose address, outdated address, consent withdrawn for mental health |

## Access policy

Roles and rules live in [`data/policy/roles.yaml`](data/policy/roles.yaml): an ordered rule list (first match wins), every rule with an id and a plain-English reason that the audit view shows.

## Decisions

Choices made without asking, so reviewers can see the reasoning.

1. **Meko over MCP.** The app talks to Meko's hosted MCP endpoint (`https://mcp.mekodata.ai/mcp`) with the official tool names (`memory_add`, `memory_search`, `knowledgebase_search`, `context_search`, `conversation_add_message`, `artifact_put`, ...). Source: the [Meko MCP Server reference](https://docs.mekodata.ai/reference/mcp-server/).
2. **Mock with the same shape.** `MEKO_MODE=mock` swaps in an offline transport that accepts the same tool names and arguments, so tests and the demo run without a key. `MEKO_MODE=live` uses real Meko; nothing else changes.
3. **Deterministic agents.** The agents use rules, not an LLM, so the governance behaviour is reproducible and testable, and judges can run the demo with no model key.
4. **Policy as data.** Access rules are YAML, not code, so a clinician or reviewer can read and change them.

## License

Apache-2.0
