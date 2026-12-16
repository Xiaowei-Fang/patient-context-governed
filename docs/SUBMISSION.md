# Submission checklist (ContextCon on HackerEarth)

Deadline: **Jan 17, 2027, 11:59 PM PT** (Jan 18, 07:59 in London). Aiming to be done by Jan 16.

## Done

- [x] Public repo with setup instructions (three-step quick start in the README)
- [x] Meko as the context layer: memory, knowledge base, artifacts, conversations (decision traces), promoted learnings
- [x] Five agents: intake, access governor, evidence, audit, learning loop
- [x] Five synthetic cases with sensitive fields, consent conflicts, stale and contradictory records
- [x] Tests (`pytest`)
- [x] Baseline table and chart (`results/`), also in the README
- [x] Architecture diagram, design notes, limitations
- [x] Demo script (`demo/SCRIPT.md`) and video (`demo/demo.mp4`, 3:24, 1280x720, narration and subtitles)
- [x] Everything re-run against live Meko: adapter, baseline, screenshots, video
- [x] Slides for the "Presentation" field: `docs/presentation.pdf` (source: `docs/presentation.pptx`)

## Still to do

1. Merge the open pull request into `main`.
2. Upload `demo/demo.mp4` to YouTube as **Unlisted**, using the title and description below.
3. On the HackerEarth page, click **Submit Now**, pick theme 6 (Patient Context, Governed) and fill in:
   * **Video URL**: the YouTube link
   * **Presentation**: upload `docs/presentation.pdf`
   * **Demo link**: the YouTube link again, or the repo's quick start (`https://github.com/Xiaowei-Fang/patient-context-governed#quick-start-three-steps`)
   * **Repository URL**: `https://github.com/Xiaowei-Fang/patient-context-governed`
   * **Documentation** (optional): the README link
   Then click **Publish Now**. You can still edit it until the deadline.
4. Optional: put the YouTube link in the README line "YouTube: link added at submission".

## YouTube upload text

**Title** (under 100 characters):

```
Patient Context, Governed: multi-agent patient handoff on Meko (ContextCon, synthetic data)
```

**Description:**

```
Patient Context, Governed: a multi-agent patient-context handoff built on Meko as the shared context layer.
Entry for ContextCon: Remember Everything (HackerEarth), theme 06, medical record management.

Five agents share one patient context in a Meko datapack:
- Intake: turns GP, hospital and pharmacy records into source-attributed facts and flags stale or conflicting entries.
- Access governor: retrieves only the slices a handoff needs and shows the GP, specialist and pharmacist only what each may see, with a rule and a reason for every masked field.
- Evidence: cites public guidance from a Meko knowledge base, and never searches with information the role may not see.
- Audit: answers "why did this role see this, and not that?" from the decision trace stored in Meko.
- Learning loop: a clinician's correction or preference is stored once in Meko and reused by every agent.

Measured on five synthetic handoffs against live Meko: 77% fewer prompt tokens than pasting the whole record (3,605 vs 15,815, tiktoken), the same 100% need-to-know completeness, 0 leaked restricted items instead of 19, and 0 out-of-date values without a warning instead of 5.

All patients are synthetic and fictional. This is not a medical device and gives no diagnosis or treatment advice.
The video is generated automatically (screen recording, synthetic voice, subtitles).

Code: https://github.com/Xiaowei-Fang/patient-context-governed

Chapters:
0:00 The problem
0:24 Intake into Meko
0:51 Access governor
1:18 Evidence with citations
1:36 Permission masking
2:14 Audit: why seen / not seen
2:33 Learning loop
3:02 Metrics
```

Chapter times come from the scene starts in `demo/video_check.json` (final render, 3:24).
