# Patient Context, Governed

> **ContextCon: Remember Everything** · Theme 06, medical record management
>
> **All patient data in this repository is synthetic and fictional.** This is not a medical device. It does not diagnose, and it gives no treatment advice.

When a GP refers a patient, the receiving clinician usually gets either too little context or the whole record. The whole record is expensive to process, buries what matters under stale and conflicting entries, and exposes information the patient never agreed to share.

**Patient Context, Governed** is a multi-agent handoff system that uses **[Meko](https://mekodata.ai)** as its shared context layer. Five agents build one patient context in a Meko datapack, retrieve only the slices a handoff needs, show each role (GP, specialist, pharmacist) only what it is allowed to see, explain every hidden field, and remember clinician corrections for next time.

**Demo video (3:24, generated automatically on live Meko: synthetic voice, subtitles, no human recording):** [`demo/demo.mp4`](demo/demo.mp4) · YouTube: _link added at submission_

![Three-role handoff view](docs/screenshots/handoff.png)

## Results at a glance

Same handoff task for five synthetic patients, prepared two ways: pasting the whole record and all guidance into the prompt, or retrieving governed slices from Meko. Reproduce with `pcg baseline`.

<!-- metrics:start -->
Meko mode: **live** · tokenizer: tiktoken cl100k_base · latency = median of 3 runs · generated 2026-12-16 21:55

| Case | Strategy | Tokens | Context latency (ms) | Completeness | Policy leaks | Stale values unflagged |
|---|---|---:|---:|---:|---:|---:|
| SYN-P001 | Full prompt | 3,601 | 0.23 | 10/10 | 2 | 3 |
| SYN-P001 | Meko slices | 1,055 | 3750.57 | 10/10 | 0 | 0 |
| SYN-P002 | Full prompt | 3,057 | 0.29 | 6/6 | 5 | 0 |
| SYN-P002 | Meko slices | 588 | 2559.29 | 6/6 | 0 | 0 |
| SYN-P003 | Full prompt | 2,985 | 0.42 | 6/6 | 2 | 0 |
| SYN-P003 | Meko slices | 611 | 2424.99 | 6/6 | 0 | 0 |
| SYN-P004 | Full prompt | 2,982 | 0.22 | 6/6 | 4 | 0 |
| SYN-P004 | Meko slices | 552 | 2543.82 | 6/6 | 0 | 0 |
| SYN-P005 | Full prompt | 3,190 | 0.5 | 7/7 | 6 | 2 |
| SYN-P005 | Meko slices | 799 | 2493.35 | 7/7 | 0 | 0 |
| **All 5** | **Full prompt** | **15,815** | **1.66** | **100%** | **19** | **5** |
| **All 5** | **Meko slices** | **3,605** | **13772.02** | **100%** | **0** | **0** |

Token reduction with Meko slices: **77%**.
<!-- metrics:end -->

![Baseline chart](results/baseline.png)

* **Tokens**: prompt size for the receiving specialist's handoff.
* **Completeness**: share of the case's need-to-know items (`gold_facts` in each case file) present in the context.
* **Policy leaks**: items the access policy withholds from the role that still appear in the context.
* **Stale values unflagged**: superseded values (an old eGFR, an old dose, a former address) that appear with no out-of-date marker.
* **Context latency**: time to assemble the context. Pasting a local file is faster than retrieval, so this column favours the full prompt; the gain from Meko is in what the model then has to read (tokens), what it must not see (leaks) and what it should not trust (stale values). Measured against live Meko over the internet: about 2.5 s per handoff for 7 to 8 memory searches and up to 8 knowledge-base searches, sent concurrently over one MCP session.

## What the five agents do

| Agent | What it does | Meko tools it uses |
|---|---|---|
| **Intake** | Normalises a multi-source synthetic record (GP export, hospital letters, pharmacy) into classified, source-attributed facts; flags stale labs, dose conflicts, contradictory allergies and outdated addresses. | `memory_add` (one memory per fact, in the patient's own Meko conversation), `artifact_put` (canonical context), `conversation_add_message` (trace) |
| **Access governor** | Turns the handoff task into sub-queries, retrieves only relevant slices, adds the complete safety lists (allergies, current medicines, active problems), then applies the ordered access policy per role. Every decision cites a rule. | `memory_search`, `artifact_get`, `conversation_add_message` |
| **Evidence** | Searches a knowledge base of paraphrased public guidance (NICE, BNF, MHRA, GMC) and cites the source. Never queries with facts withheld from the role, so restricted data cannot leak through a lookup. | `knowledgebase_upload_document`, `knowledgebase_document_status`, `knowledgebase_search` |
| **Audit** | Reads the decision trace back from Meko and answers "why did this role see this, and not that?" for every fact and role, in plain English, with rule id, consent record, the Meko query that found the fact and any learning that changed it. | `artifact_get`, `conversation_add_message` |
| **Learning loop** | Stores a clinician's correction (a field) or preference (e.g. "always show me the eGFR trend") and promotes it to shared datapack knowledge, so every agent applies it on the next run, for every role or every patient as scoped. | `memory_add`, `memory_promote`, `memory_get_all(promoted=True)`, `memory_search`, `memory_delete_all` (demo reset) |

## Where Meko is used

Meko is the only store the agents share. Nothing passes between agents except through the datapack:

* **Memory** holds every patient fact (one memory per fact, `run_id` = patient id, shared `agent_id` namespace) and every clinician learning (promoted, so all agents read it).
* **Knowledge base** holds the guidance corpus that the Evidence agent cites.
* **Artifacts** hold the canonical structured context per patient and the full decision trace of every run (versioned, content-hashed).
* **Conversations** hold one decision-trace message per agent step (input, output, reasoning, plan, metadata), which is Meko's own trace store.
* **Token tracking**: `track_token_usage` is available in the client for model calls.

The adapter speaks Meko's hosted **MCP** endpoint (`https://mcp.mekodata.ai/mcp`) with the official tool names and arguments from the [Meko MCP Server reference](https://docs.mekodata.ai/reference/mcp-server/). See [`src/pcg/meko/`](src/pcg/meko).

## Architecture

```mermaid
flowchart LR
  subgraph Sources["Synthetic sources"]
    GP[GP EHR export]
    HL[Hospital letters]
    PH[Pharmacy record]
  end
  subgraph Meko["Meko datapack (shared context layer)"]
    MEM[(Memory<br/>facts + learnings)]
    KB[(Knowledge base<br/>public guidance)]
    ART[(Artifacts<br/>canonical context, traces)]
    CONV[(Conversations<br/>decision traces)]
  end
  Sources --> IN[Intake agent]
  IN -- memory_add --> MEM
  IN -- artifact_put --> ART
  GOV[Access governor] -- memory_search --> MEM
  GOV -- artifact_get --> ART
  POL[[roles.yaml<br/>ordered access rules]] --> GOV
  EV[Evidence agent] -- knowledgebase_search --> KB
  GOV --> V1[GP view]
  GOV --> V2[Specialist view]
  GOV --> V3[Pharmacist view]
  EV --> V2
  CLIN((Clinician)) -- correction / preference --> LRN[Learning agent]
  LRN -- memory_add + memory_promote --> MEM
  IN & GOV & EV & LRN -- conversation_add_message --> CONV
  AUD[Audit agent] -- artifact_get --> ART
  AUD --> WHY[Why seen / not seen]
```

## Quick start (three steps)

```bash
git clone https://github.com/Xiaowei-Fang/patient-context-governed && cd patient-context-governed
python -m venv .venv && . .venv/bin/activate && pip install -e .
pcg serve        # open http://127.0.0.1:8000
```

That runs on the built-in offline Meko stand-in (`MEKO_MODE=mock`), so no account is needed to look around.

Other commands: `pcg handoff SYN-P001`, `pcg audit SYN-P002 "Why can't the specialist see the HIV diagnosis?"`, `pcg learn`, `pcg baseline`, `pcg meko-check`, `pcg reset`. Tests: `pip install -e ".[dev]" && pytest`. Screenshots: `python demo/screenshots.py` against a running `pcg serve`.

### Switching to real Meko

1. Create an API key in Meko Cloud: **Settings > API Keys > Generate API key** (it starts with `mko_tkn_`).
2. `cp .env.example .env`, then set `MEKO_MODE=live` and `MEKO_API_KEY=...` (or export them). Credentials are read only from the environment and never committed.
3. `pcg meko-check` lists the MCP tools and creates the datapack `pcg-contextcon-demo`; then `pcg serve` as before.

Nothing else changes: the same agents run against the real Meko over MCP. The results, screenshots and demo video in this repo were produced against live Meko (`mcp.mekodata.ai`).

### Using the same datapack from Claude

Because the context lives in Meko, an MCP client such as Claude Code can query the same datapack the agents wrote:

```bash
claude mcp add --transport http meko https://mcp.mekodata.ai/mcp --header "Authorization: Bearer $MEKO_API_KEY"
# then ask: "Search Meko datapack pcg-contextcon-demo for learnings about SYN-P001"
```

## Screenshots

| Audit: why seen / not seen | Learning loop: before vs after |
|---|---|
| ![Audit](docs/screenshots/audit.png) | ![Learning](docs/screenshots/learning.png) |

![Metrics page](docs/screenshots/metrics.png)

## Synthetic data

Five fictional cases in [`data/patients/`](data/patients), validated by [`data/schema/patient_record.schema.json`](data/schema/patient_record.schema.json). Names, addresses and phone numbers are invented; NHS numbers use the `999` test range; every file carries `"synthetic": true` and the loader refuses files without it.

| Case | Handoff | Edge cases |
|---|---|---|
| SYN-P001 | GP → nephrology | stale eGFR from a 2025 letter, metformin dose conflict between GP and pharmacy, mental-health history and therapy notes |
| SYN-P002 | GP → orthopaedics | HIV status restricted by consent vs the pharmacist's need to check interactions |
| SYN-P003 | GP → dermatology | contradictory allergy records (penicillin anaphylaxis vs "no known allergies"), safety-relevant pregnancy vs hidden reproductive history |
| SYN-P004 | GP → respiratory | adolescent confidentiality: contraception and cannabis use |
| SYN-P005 | GP → rheumatology | safeguarding, do-not-disclose address, outdated address in an old record, consent withdrawn for mental health |

The guidance corpus in [`data/guidelines/`](data/guidelines) is short **paraphrased** summaries of public UK guidance, each with its source URL, written for this demo. It is not clinical advice.

## Access policy

[`data/policy/roles.yaml`](data/policy/roles.yaml) is an ordered rule list (first match wins), each rule with an id and a plain-English reason that the audit view shows. Highlights:

* **R-01** allergies are never withheld (fail-safe).
* **R-03** a do-not-disclose address is masked for everyone but the GP.
* **R-04** current pregnancy is shared with every prescriber; reproductive history is not.
* **R-05** the pharmacist sees every medicine for interaction checks, with the indication withheld; the consent tension is logged.
* **R-06** a patient's consent refusal turns the item into a neutral "restricted, contact the GP" note.
* **R-99** default deny (data minimisation).

Masked items tell the receiving role only the kind of item and the reason; the sensitive category itself appears only in the audit view.

## Project layout

```
src/pcg/meko/       Meko client, live MCP transport, offline mock transport
src/pcg/agents/     intake, governor, evidence, audit, learning
src/pcg/policy.py   policy engine (rules from data/policy/roles.yaml)
src/pcg/pipeline.py end-to-end handoff
src/pcg/baseline.py measured baseline
src/pcg/web/        FastAPI + Jinja2 UI
data/               synthetic cases, schema, policy, guidance corpus
demo/               scenes.yaml (narration + actions), SCRIPT.md, make_video.py, demo.mp4
results/            baseline.json / .md / .png
tests/              unit and end-to-end tests
docs/SUBMISSION.md  submission checklist and video upload text
```

## Decisions

Choices made without asking, recorded so reviewers can see the reasoning.

1. **Meko over MCP, official tool names.** The adapter calls Meko's hosted MCP endpoint with the tool names and arguments from the Meko reference (`memory_add`, `memory_search`, `memory_promote`, `knowledgebase_*`, `artifact_*`, `conversation_*`). No invented endpoints.
2. **One client, two transports.** `MEKO_MODE=mock` swaps in an offline transport that accepts the same tool names and arguments, so tests and a first look need no key or network. `MEKO_MODE=live` uses real Meko; agent code is identical.
3. **Deterministic agents, no LLM in the loop.** Governance must be reproducible and testable, and judges can run everything without a model key. The output of the governor is exactly the context an LLM would receive, which is what the baseline measures.
4. **Policy as data.** Access rules live in YAML with ids and reasons, so clinicians and reviewers can read and change them without code.
5. **One memory per fact, scoped by patient.** Facts are written in a shared `agent_id` namespace, one Meko conversation per patient, and searches filter on that conversation's `run_id`, so any agent can retrieve a patient's slices and nothing crosses patients. The canonical structured context is also stored as an artifact, so complete safety lists never depend on a top-k search.
6. **Learnings are promoted memories.** Corrections and preferences use Meko's memory promotion so they become shared datapack knowledge, matching Meko's "Learnings" concept. Promotion moves a memory out of the private store, so agents read learnings back with `memory_get_all(promoted=True)`. Meko has no "un-promote", so the demo reset ignores learnings older than the reset time instead of deleting them; they stay in the datapack as history.
7. **Evidence never searches with withheld facts.** Retrieval is itself a disclosure channel, so evidence queries are built only from what the role may see, and each blocked fact is logged.
8. **Masked items don't reveal their category to the receiver.** The receiver sees "[MASKED problem]" and the rule's reason; the category is visible only in the audit view.
9. **Web UI over CLI for the demo, both provided.** A browser UI records cleanly for the video; the CLI covers every feature for scripting.
10. **Fully automated video.** `demo/make_video.py` records the UI with headless Chrome, narrates with neural TTS (edge-tts), burns in subtitles from the TTS word timings and self-checks duration, resolution and audio. No human voice or face.
11. **Adapted to the live server, verified 2026-12-16.** Running against real Meko showed four things the docs did not spell out, and the client handles each in one place (`src/pcg/meko/client.py`, `live.py`): almost every tool requires a `conversation_id` (the client opens a session conversation and injects it); `metadata` must be sent as a JSON string; `run_id` must be a UUID and is bound to the conversation of the write (so each patient gets its own Meko conversation, mapped in `.pcg_state/meko_runs.json`); and conversation messages must carry the conversation's own `agent_id` (the decision trace is written as the audit agent, with the step's agent in the message). The offline mock follows the same rules where it matters, and `tests/test_meko_live_shape.py` pins the wire format.
12. **Each distinct query is searched once per handoff, concurrently.** The three roles share sub-queries, so the governor and evidence agents reuse a result within one handoff instead of spending Meko search quota three times (the trace marks reused results), and independent searches go out in parallel over the one MCP session (live retrieval went from about 12 s to 2.5 s per handoff).
13. **Token counts** use `tiktoken` `cl100k_base` when available (`pip install -e ".[tokens]"`), else a documented word-piece approximation; the tokenizer used is printed with the results.

## Limitations

* Synthetic data only; five cases are enough to show the edge cases, not to validate clinically.
* The guidance corpus is a small set of paraphrased summaries; real deployments need licensed, current sources.
* Keyword classification of sensitivity is simple by design; a production system would combine coded data (SNOMED CT) with clinician review.
* The policy illustrates need-to-know and consent handling; it is not legal advice for any jurisdiction.

## License

Apache-2.0
