# Demo script: Patient Context, Governed: governed multi-agent patient handoff on Meko

Verbatim English narration for the < 5 minute demo video. The video is generated automatically (`python demo/make_video.py`): screen recording of the web UI, synthetic voice (TTS), burned-in subtitles. Nobody records, appears or speaks. All patients are synthetic.

Total: 508 words (about 3.4 minutes at 150 words per minute).

## Problem (30 s)

**On screen:** goto `/`; wait `2`; highlight `.grid-cases`

> When a GP refers a patient, the receiving clinician gets either too little context, or the whole record. The whole record wastes tokens, buries what matters under stale and conflicting entries, and exposes things the patient never agreed to share. Patient Context, Governed fixes this with five agents that share one patient context in Meko. Every patient you will see is synthetic.

## Handoff (2 min), part 1: intake

**On screen:** click `#open-SYN-P001`; wait `2`; highlight `.issue`

> Ada is being referred to the kidney team. The intake agent read three sources: the GP record, an old hospital letter, and the pharmacy. It wrote twenty-nine facts into Meko memory, scoped to this patient, and stored the canonical context as a versioned Meko artifact. It also caught two problems. An eGFR of fifty-eight from twenty twenty-five is out of date, and the GP and the pharmacy disagree on the metformin dose.

## Handoff (2 min), part 2: access governor

**On screen:** highlight `#view-gp`; wait `3`; highlight `#view-specialist`; scroll_to `#view-specialist .a-summarize`; highlight `#view-specialist .a-summarize`

> The access governor turns the referral task into searches, and Meko returns only the slices that matter: kidney function, diabetes medicines, and allergies. Then the policy decides, fact by fact, for each role, and every decision cites a rule. The GP sees everything. The kidney specialist gets the full medicine list, but the depression diagnosis becomes a one-line note to ask the GP, and the reason for sertraline is withheld.

## Handoff (2 min), part 3: evidence

**On screen:** scroll_to `#view-specialist .cite`; highlight `#view-specialist .cite`

> The evidence agent searches a Meko knowledge base of public guidance, from NICE and the BNF, and cites every source. It only searches with facts this role is allowed to see, so withheld information cannot leak through a lookup. It returns reference material, never advice about the patient.

## Permission masking (1 min)

**On screen:** goto `/case/SYN-P002`; highlight `#view-specialist`; wait `6`; highlight `#view-pharmacist`; wait `6`; goto `/case/SYN-P005`; highlight `#view-specialist .a-summarize`

> Masking matters most when needs collide. Tomasz lives with HIV and asked that only his GP knows. His orthopaedic surgeon sees only that restricted information exists, and to call the GP before prescribing. The pharmacist, who must check drug interactions, sees the antiretroviral tablet but not the diagnosis, and that override is logged. Eleanor disclosed domestic abuse. Every role except the GP gets one instruction: contact her only through the practice. Her refuge address, and an outdated address from an old hospital record, are masked. Allergies are never hidden from anyone.

## Audit (30 s)

**On screen:** goto `/case/SYN-P002/audit`; type `#ask -> Why can't the specialist see the HIV diagnosis?`; click `#ask-btn`; highlight `.answer`; scroll_to `#matrix`

> So why did an agent see this, and not that? The audit agent reads the decision trace back from Meko and answers in plain English: rule R-zero-six, the patient's consent record, and the Meko query that found the fact. The matrix shows every fact against every role, including what retrieval left out.

## Learning loop (30 s)

**On screen:** goto `/case/SYN-P001/learning`; click `#corr-submit`; click `#pref-submit`; scroll_to `#changes`; highlight `#changes`

> Now the learning loop. The GP confirms metformin five hundred milligrams twice daily, and a kidney specialist asks to always see the eGFR trend. Both are stored in Meko and promoted to shared knowledge. On the next run every agent applies them: the conflict is resolved for all three roles, and specialists now see the trend, fifty-eight, forty-seven, forty-one.

## Metrics (30 s)

**On screen:** goto `/metrics`; highlight `.kpi`

> Finally, the numbers. Across five synthetic handoffs, Meko slices use seventy-seven percent fewer tokens than pasting in the whole record, with the same need-to-know completeness, zero leaked restricted items instead of nineteen, and no out-of-date values without a warning. Patient Context, Governed: the right context, for the right clinician, with a reason for everything.
