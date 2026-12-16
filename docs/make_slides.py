"""Build the submission slides (docs/presentation.pptx, and a PDF if LibreOffice is installed).

    pip install python-pptx
    python docs/make_slides.py

Numbers come from results/baseline.json and pictures from docs/screenshots/, so rerun this
after `pcg baseline` or `python demo/screenshots.py`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Emu, Inches, Pt

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "presentation.pptx"
SHOTS = ROOT / "docs" / "screenshots"
REPO = "github.com/Xiaowei-Fang/patient-context-governed"

INK = RGBColor(0x1F, 0x22, 0x2B)
MUTED = RGBColor(0x5F, 0x66, 0x75)
ACCENT = RGBColor(0x4A, 0x3A, 0xFF)
SOFT = RGBColor(0xF1, 0xF2, 0xF7)
FONT = "Arial"

prs = Presentation()
prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
W, H = prs.slide_width, prs.slide_height
BLANK = prs.slide_layouts[6]


def text(slide, x, y, w, h, lines, size=18, color=INK, bold=False, align=PP_ALIGN.LEFT, spacing=6):
    """Add a text box. `lines` is a string or a list of strings / (string, options) pairs."""
    box = slide.shapes.add_textbox(x, y, w, h)
    tf = box.text_frame
    tf.word_wrap = True
    items = [lines] if isinstance(lines, str) else lines
    for i, item in enumerate(items):
        s, opt = (item, {}) if isinstance(item, str) else item
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.space_after = Pt(spacing)
        r = p.add_run()
        r.text = s
        r.font.name = FONT
        r.font.size = Pt(opt.get("size", size))
        r.font.bold = opt.get("bold", bold)
        r.font.color.rgb = opt.get("color", color)
    return box


def header(slide, title, kicker=None):
    if kicker:
        text(slide, Inches(0.6), Inches(0.35), Inches(12), Inches(0.4), kicker, size=13, color=ACCENT, bold=True)
    text(slide, Inches(0.6), Inches(0.7), Inches(12.2), Inches(0.9), title, size=30, bold=True)


def footer(slide, n):
    text(slide, Inches(0.6), Inches(7.0), Inches(9), Inches(0.3),
         "Patient Context, Governed · ContextCon theme 6 · synthetic data only", size=10, color=MUTED)
    text(slide, Inches(11.7), Inches(7.0), Inches(1.0), Inches(0.3), str(n), size=10, color=MUTED, align=PP_ALIGN.RIGHT)


def card(slide, x, y, w, h, title, body, title_color=INK):
    shp = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, y, w, h)
    shp.adjustments[0] = 0.08
    shp.fill.solid()
    shp.fill.fore_color.rgb = SOFT
    shp.line.fill.background()
    text(slide, x + Inches(0.2), y + Inches(0.15), w - Inches(0.4), Inches(0.5), title, size=17, bold=True,
         color=title_color)
    text(slide, x + Inches(0.2), y + Inches(0.6), w - Inches(0.4), h - Inches(0.7), body, size=13, color=MUTED)


def picture(slide, path, x, y, max_w, max_h):
    from PIL import Image

    with Image.open(path) as im:
        iw, ih = im.size
    scale = min(max_w / iw, max_h / ih)
    pic = slide.shapes.add_picture(str(path), x, y, Emu(int(iw * scale)), Emu(int(ih * scale)))
    pic.line.color.rgb = RGBColor(0xDD, 0xDF, 0xE6)
    return pic


r = json.loads((ROOT / "results" / "baseline.json").read_text())
tot = r["totals"]
full, meko = tot["full_prompt"], tot["meko_slices"]
reduction = round(100 * (1 - meko["tokens"] / full["tokens"]))

# 1. title
s = prs.slides.add_slide(BLANK)
bar = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(0.25), H)
bar.fill.solid()
bar.fill.fore_color.rgb = ACCENT
bar.line.fill.background()
text(s, Inches(0.9), Inches(2.0), Inches(11), Inches(0.5), "ContextCon: Remember Everything · Theme 6",
     size=16, color=ACCENT, bold=True)
text(s, Inches(0.9), Inches(2.5), Inches(11.5), Inches(1.2), "Patient Context, Governed", size=48, bold=True)
text(s, Inches(0.9), Inches(3.6), Inches(11), Inches(1.2),
     "Five agents share one patient record in Meko. Each clinician sees only what they need, "
     "every hidden field has a reason, and corrections are remembered.", size=20, color=MUTED)
text(s, Inches(0.9), Inches(5.6), Inches(11), Inches(0.9),
     [REPO, "All patients are synthetic. Not a medical device; no diagnosis or treatment advice."],
     size=13, color=MUTED)

# 2. problem
s = prs.slides.add_slide(BLANK)
header(s, "A referral carries too little context, or all of it", "The problem")
card(s, Inches(0.6), Inches(1.9), Inches(3.9), Inches(3.2), "Too much",
     "Paste the whole record into the prompt: thousands of tokens, most of them irrelevant to the receiving clinician.")
card(s, Inches(4.7), Inches(1.9), Inches(3.9), Inches(3.2), "Stale and conflicting",
     "An old eGFR from a scanned letter. A GP dose that the pharmacy changed. 'No known allergies' next to a real "
     "allergy. Nothing tells the reader which one to trust.")
card(s, Inches(8.8), Inches(1.9), Inches(3.9), Inches(3.2), "Over-shared",
     "HIV status, mental health, a refuge address. The patient never agreed to share these with every team, "
     "and nobody can say afterwards who saw what, or why.")
text(s, Inches(0.6), Inches(5.5), Inches(12), Inches(1.0),
     "Goal: give each role (GP, specialist, pharmacist) the right slice of the record, flag what's out of date, "
     "explain every withheld field, and keep an audit trail.", size=17)
footer(s, 2)

# 3. agents
s = prs.slides.add_slide(BLANK)
header(s, "Five agents, one shared context", "How it works")
agents = [
    ("Intake", "Turns GP, hospital and pharmacy records into source-tagged facts. Flags stale labs, dose "
               "conflicts, contradictory allergies, old addresses."),
    ("Governor", "Splits the referral task into searches, pulls only the relevant facts from Meko, then "
                        "applies the access policy per role. Every decision cites a rule."),
    ("Evidence", "Cites public guidance (NICE, BNF, MHRA) from a Meko knowledge base. Never searches with facts the "
                 "role can't see."),
    ("Audit", "Answers 'why did this role see this, and not that?' for every fact, from the decision trace."),
    ("Learning loop", "A clinician's correction or preference is stored once and applied by every agent on the "
                      "next run."),
]
for i, (name, body) in enumerate(agents):
    x = Inches(0.6) + i * Inches(2.5)
    card(s, x, Inches(1.9), Inches(2.35), Inches(3.9), name, body, title_color=ACCENT)
text(s, Inches(0.6), Inches(6.1), Inches(12), Inches(0.6),
     "Deterministic agents (no LLM in the loop): the governor's output is exactly the context a model would receive.",
     size=14, color=MUTED)
footer(s, 3)

# 4. meko
s = prs.slides.add_slide(BLANK)
header(s, "Meko is the only thing the agents share", "Use of Meko")
rows = [
    ("Memory", "memory_add / memory_search", "one memory per fact, one conversation per patient"),
    ("Learnings", "memory_promote / memory_get_all(promoted)", "clinician corrections, shared by every agent"),
    ("Knowledge base", "knowledgebase_upload_document / _search", "13 paraphrased public guidance documents"),
    ("Artifacts", "artifact_put / artifact_get", "canonical patient context and each run's full trace"),
    ("Conversations", "conversation_create / add_message", "one decision-trace message per agent step"),
]
tbl = s.shapes.add_table(len(rows) + 1, 3, Inches(0.6), Inches(1.9), Inches(12.1), Inches(3.6)).table
tbl.columns[0].width, tbl.columns[1].width, tbl.columns[2].width = Inches(2.4), Inches(4.9), Inches(4.8)
for j, h in enumerate(("Meko feature", "Tools", "What we keep there")):
    c = tbl.cell(0, j)
    c.text = h
for i, row in enumerate(rows, start=1):
    for j, v in enumerate(row):
        tbl.cell(i, j).text = v
for i in range(len(rows) + 1):
    for j in range(3):
        c = tbl.cell(i, j)
        c.fill.solid()
        c.fill.fore_color.rgb = ACCENT if i == 0 else (SOFT if i % 2 else RGBColor(0xFF, 0xFF, 0xFF))
        for p in c.text_frame.paragraphs:
            for run in p.runs:
                run.font.name = FONT
                run.font.size = Pt(14)
                run.font.bold = i == 0
                run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF) if i == 0 else INK
text(s, Inches(0.6), Inches(5.8), Inches(12), Inches(1.0),
     ["Runs on live Meko over MCP (mcp.mekodata.ai). The same datapack can be queried from Claude Code "
      "or any MCP client.", "Offline mock with the same tool names for tests and a first look."],
     size=14, color=MUTED)
footer(s, 4)

# 5-7. screenshots
for n, (shot, kicker, title, note) in enumerate([
    ("handoff.png", "Access governor", "Same patient, three different views",
     "Ada (GP → nephrology). The specialist gets a one-line note instead of the depression diagnosis; the "
     "pharmacist sees every medicine but not why it was prescribed. Stale eGFR and dose conflict flagged for all."),
    ("audit.png", "Audit", "Why can't the specialist see the HIV diagnosis?",
     "Rule R-06 (consent refused), the patient's consent record, and the Meko query that found the fact. "
     "The matrix covers every fact against every role."),
    ("learning.png", "Learning loop", "Correct it once, every agent follows",
     "The GP confirms the metformin dose; a nephrologist asks for the eGFR trend. Both go into Meko as "
     "promoted learnings; the next run resolves the conflict for all three roles."),
], start=5):
    s = prs.slides.add_slide(BLANK)
    header(s, title, kicker)
    picture(s, SHOTS / shot, Inches(0.6), Inches(1.7), Inches(8.4), Inches(5.1))
    text(s, Inches(9.3), Inches(1.9), Inches(3.5), Inches(4.5), note, size=15, color=MUTED)
    footer(s, n)

# 8. results
s = prs.slides.add_slide(BLANK)
header(s, f"{reduction}% fewer tokens, no leaks", "Measured on five synthetic handoffs")
kpis = [
    (f"{meko['tokens']:,}", f"prompt tokens vs {full['tokens']:,}"),
    (f"{round(100 * meko['completeness'])}%", f"need-to-know items kept (full prompt {round(100 * full['completeness'])}%)"),
    (str(meko["leaks"]), f"restricted items leaked vs {full['leaks']}"),
    (str(meko["stale_unflagged"]), f"stale values without a warning vs {full['stale_unflagged']}"),
]
for i, (big, small) in enumerate(kpis):
    x = Inches(0.6) + i * Inches(3.05)
    shp = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, Inches(1.8), Inches(2.85), Inches(1.5))
    shp.adjustments[0] = 0.08
    shp.fill.solid()
    shp.fill.fore_color.rgb = SOFT
    shp.line.fill.background()
    text(s, x + Inches(0.2), Inches(1.9), Inches(2.5), Inches(0.7), big, size=32, bold=True, color=ACCENT)
    text(s, x + Inches(0.2), Inches(2.6), Inches(2.5), Inches(0.7), small, size=12, color=MUTED)
picture(s, ROOT / "results" / "baseline.png", Inches(0.6), Inches(3.55), Inches(12.1), Inches(3.3))
footer(s, 8)

# 9. wrap-up
s = prs.slides.add_slide(BLANK)
header(s, "Try it", "Run it yourself")
text(s, Inches(0.6), Inches(1.8), Inches(6.2), Inches(3.5), [
    ("git clone https://" + REPO, {"size": 14}),
    ("pip install -e .", {"size": 14}),
    ("pcg serve   →  http://127.0.0.1:8000", {"size": 14}),
    ("", {}),
    ("Live Meko: set MEKO_MODE=live and MEKO_API_KEY, then pcg meko-check.", {"size": 14, "color": MUTED}),
    ("Other commands: pcg handoff, pcg audit, pcg learn, pcg baseline.", {"size": 14, "color": MUTED}),
], size=14)
card(s, Inches(7.2), Inches(1.8), Inches(5.5), Inches(4.4), "Limits", [
    "Five synthetic cases: enough to show the edge cases, not to validate clinically.",
    "Guidance corpus is a small set of paraphrased summaries.",
    "Sensitivity tagging is keyword-based; real systems would use coded data plus clinician review.",
    "The policy illustrates need-to-know and consent handling. It isn't legal advice.",
])
footer(s, 9)

prs.save(OUT)
print("Wrote", OUT.relative_to(ROOT))
soffice = shutil.which("soffice") or shutil.which("libreoffice")
if soffice:
    subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", str(OUT.parent), str(OUT)],
                   check=True, capture_output=True)
    print("Wrote", OUT.with_suffix(".pdf").relative_to(ROOT))
