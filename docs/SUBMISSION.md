# Submission checklist: ContextCon (HackerEarth)

Deadline: **2027-01-17 23:59 PT = 2027-01-18 07:59 London**. Internal target: 2027-01-16.

## Done by the build (automated)

- [x] Public GitHub repo with setup instructions (README, three-step quick start)
- [x] Meko used as the context layer: memory, knowledge base, artifacts, conversations (decision traces), memory promotion (learnings)
- [x] Five agents: intake, access governor, evidence, audit, learning loop
- [x] Five synthetic cases with sensitive fields, consent conflicts, stale and contradictory records
- [x] Tests (`pytest`)
- [x] Measured baseline table and chart (`results/`), embedded in the README
- [x] Architecture diagram (mermaid), Decisions, Limitations
- [x] Verbatim demo script (`demo/SCRIPT.md`) and fully automated video (`demo/make_video.py` -> `demo/demo.mp4`)
- [ ] Live run against real Meko: `MEKO_MODE=live pcg meko-check`, `pcg baseline`, regenerate screenshots and video

## Left for the owner (about 10 minutes, no recording)

1. **Upload the video to YouTube as Unlisted** (youtube.com > Create > Upload video > select `demo/demo.mp4`).
   Paste the title and description below, set Visibility to **Unlisted**, and copy the link.
2. **Submit on HackerEarth** (https://www.hackerearth.com/lp/challenges/contextcon): theme 06 Medical record
   management, repo URL `https://github.com/Xiaowei-Fang/patient-context-governed`, and the YouTube link.
3. Optional: paste the YouTube link into the README line "YouTube: link added at submission".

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

Measured on five synthetic handoffs: far fewer prompt tokens than pasting the whole record, the same need-to-know completeness, and no leaked restricted items. See the README for the exact table.

All patients are synthetic and fictional. This is not a medical device and gives no diagnosis or treatment advice.
The video is generated automatically (screen recording, synthetic voice, subtitles).

Code: https://github.com/Xiaowei-Fang/patient-context-governed

Chapters:
0:00 The problem
0:25 Intake into Meko
0:55 Access governor
1:20 Evidence with citations
1:40 Permission masking
2:15 Audit: why seen / not seen
2:40 Learning loop
3:05 Metrics
```

The chapter times are filled in from `demo/video_check.json` after the final render.
