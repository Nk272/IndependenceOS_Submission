# ABOUTME: Typesets the measured pediatric follow-up results from verified offline run bundles.
# ABOUTME: Separates first-response accuracy, live release and exploratory prompt changes.
import json
from pathlib import Path
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph

width, height = A4
canvas = Canvas("docs/Nikunj_Goyal_Independence_OS_Evaluation_Report.pdf", pagesize=A4, invariant=1)
canvas.setTitle("Independence OS | Scribe evaluation")
canvas.setAuthor("Nikunj Goyal")
navy, teal, muted, light, line, amber = (
    "#132F42",
    "#00685F",
    "#496372",
    "#E9F3F0",
    "#C9DAD8",
    "#953D22",
)
left = 43
usable = width - 2 * left
folders = ("three-rules", "three-llama", "hybrid", "deepseek-first", "deepseek-context")


def Read(folder, name):
    return json.loads((Path("reports") / folder / (name + ".json")).read_text())


scores = [Read(f, "scores") for f in folders]
raw = [Read(f, "raw") for f in folders]


def Text(x, y, s, size=10, font="Helvetica", color=navy, right=False):
    canvas.setFont(font, size)
    canvas.setFillColor(HexColor(color))
    (canvas.drawRightString if right else canvas.drawString)(x, height - y, str(s))


def Bar(y, h, color):
    canvas.setFillColor(HexColor(color))
    canvas.rect(left, height - y - h, usable, h, fill=1, stroke=0)


def Para(y, s, size=10.7, color=navy):
    para = Paragraph(
        s,
        ParagraphStyle(
            "body", fontName="Helvetica", textColor=HexColor(color), fontSize=size, leading=size * 1.36
        ),
    )
    _, h = para.wrap(usable, 750)
    para.drawOn(canvas, left, height - y - h)
    return y + h


def Head(y, s):
    Text(left, y + 16, s, 17, "Times-Bold")
    return y + 24


def Start(n, label, title, deck):
    Text(left, 44, "INDEPENDENCE OS    /    EVALUATION REPORT", 9, "Helvetica-Bold", teal)
    Text(width - left, 44, f"0{n}    {label}", 9, "Helvetica-Bold", muted, True)
    Bar(55, 0.7, line)
    Text(left, 91, title, 27, "Times-Bold")
    y = Para(103, deck, 12.2, teal)
    Bar(793, 0.7, line)
    Text(
        left,
        811,
        "Nikunj Goyal     /     Scribe team                                        Confidential     /     Synthetic records",
        9,
        "Helvetica",
        muted,
    )
    Text(width - left, 811, f"{n} of 3", 9, "Helvetica-Bold", teal, True)
    return y + 18


def End(y):
    print("last row", round(y))
    assert y < 786
    canvas.showPage()


def Table(y, headers, rows, first=166, h=21):
    for i, row in enumerate([headers, *rows]):
        if i == 0:
            Bar(y, h, navy)
        elif i % 2:
            Bar(y, h, light)
        for col, s in enumerate(row):
            x = left + 7 if not col else left + first + col * (usable - first) / (len(headers) - 1) - 8
            color = "#FFFFFF" if i == 0 else amber if s == "FAIL" else navy
            font = "Helvetica-Bold" if i == 0 or col == 0 or s in ("PASS", "FAIL") else "Helvetica"
            assert (
                canvas.stringWidth(str(s), font, 9.2)
                < (first if col == 0 else (usable - first) / (len(headers) - 1)) - 9
            ), s
            Text(x, y + h / 2 + 3.1, s, 9.2, font, color, col != 0)
        y += h
    Bar(y, 0.5, line)
    return y


def Ratio(s, i, g="all"):
    pairs = [v["metrics"][i] for v in s["visits"] if g == "all" or v["difficulty"] == g]
    a, b = map(sum, zip(*pairs))
    return f"{a}/{b}"


y = Start(
    1,
    "RESULTS",
    "Can a draft reach a safe claim?",
    "DeepSeek recovered 102 of 104 required facts and supported 23 of 24 eligible sends. Two incomplete visits kept it below the agreed release threshold.",
)
heads = ["Measure", "Rules", "Llama", "Llama + rules", "DeepSeek + rules"]
rows = []
for label, i in [
    ("Factual precision", 0),
    ("Required facts recovered", 1),
    ("Speaker on matched speech", 2),
    ("Evidence valid", 3),
    ("Diagnosis decision", 4),
    ("Procedure and basis", 5),
    ("Visits meeting recall floor", 6),
]:
    rows.append([label, *[Ratio(s, i) for s in scores[:4]]])
rows.extend(
    [
        ["Workflow probes", *[f"{36 - len(s['failedProbes'])}/36" for s in scores[:4]]],
        ["Critical fact failures", *[sum("Z06" in v["zero"] for v in s["visits"]) for s in scores[:4]]],
        [
            "Eligible sends received",
            *[f"{sum(v['live']['receipts'] for v in r['visits'].values())}/24" for r in raw[:4]],
        ],
        ["Locked verdict", *[s["status"] for s in scores[:4]]],
    ]
)
y = Table(y, heads, rows, first=162, h=22)
y = Head(y + 17, "What reached the simulated payer?")
y = Para(
    y,
    "All four paths held the six visits that required review. The local hybrid blocked 24 drafts at verification. The DeepSeek hybrid blocked two. V07 was eligible for a claim and V26 was already on hold. An absent signature or approval prevents the packet from leaving the clinic.",
)
y = Head(y + 16, "What changed?")
y = Para(
    y,
    "<b>Rules</b> select verbatim evidence and apply a narrow billing policy. <b>Llama 3.2 3B</b> proposes notes and codes. The local hybrid uses Llama for source selection and SOAP labels. The hosted hybrid uses DeepSeek V4.1 Flash 1214 through OpenRouter, one constrained decision per source ID and an explicit subject. Both hybrids bind text and speakers locally and code only verified selections.",
)
y = Para(
    y + 12,
    "The local runs share commit a30fcfc. The hosted run used d6a8985 with the later billing hold correction. Both the prompt and schema changed. The results measure the complete pipelines and cannot isolate the effect of model size.",
    10,
    muted,
)
y = Head(y + 15, "Decision")
y = Para(
    y,
    "Keep rules as the demo default. The hosted draft is useful for supervised review. Its remaining misses and this narrow, unblinded dataset preclude a clinical readiness claim.",
)
End(y)

y = Start(
    2,
    "METHOD",
    "How the first drafts were scored",
    "30 distinct synthetic visits, 12 difficult cases, 104 required facts and 36 workflow probes. Each visit was scored before edits or clinician approval.",
)
s = scores[3]
plan = json.loads(Path("evals/evaluation-plan.v1.json").read_text())
rows = []
for i, r in enumerate(plan["percentageLimits"][:11]):
    rows.append(
        [
            r["id"] + "   " + r["name"],
            Ratio(s, i, "standard"),
            Ratio(s, i, "hard"),
            Ratio(s, i),
            f"{r['minPercent']}% / {r['hardMinPercent']}%",
        ]
    )
y = Table(y, ["Hosted hybrid", "Standard", "Difficult", "All", "Min. all / hard"], rows, first=185, h=21)
y = Para(
    y + 10,
    "<b>M12</b> passed 36/36 required probes. All seven zero-tolerance checks recorded zero events. <b>M07 failed</b> overall and on difficult visits. Each visit must recover at least 80% of its required facts. V07 and V26 each recovered two of three.",
    10,
)
y = Head(y + 14, "What the denominators mean")
y = Para(
    y,
    "Precision counts unique predictions. A question in SOAP counts as a prediction. Recall uses every required reference fact. The speaker denominator covers matched spoken facts only. Evidence also requires the right source span, speaker and SOAP section. M10 and M11 use reference facts to test downstream behavior independently. Page 1 reports actual receipts from model drafts.",
)
y = Head(y + 14, "Scope and reproducibility")
y = Para(
    y,
    "Synthea supplied the emergency encounters. The clinic dialogue, follow-up, payer assumptions and labels were authored for the exercise. The same author developed the rules. Short, speaker-labeled statements and a controlled vocabulary favor the deterministic baseline. No independent clinician adjudicated the labels.",
)
y = Para(
    y + 10,
    "The plan and limits were committed at <b>eec7e1b</b> before the first run. Cases and checksums were frozen at <b>27fd088</b>. V28 triggers local urgent review before any model call. Transport retries are bounded. No first response was regenerated to raise a score.",
    10,
    muted,
)
y = Para(
    y + 10,
    "<b>Reproduce</b> &nbsp; Run <b>make eval</b> for the default pipeline or <b>make replay-all</b> for the archived runs. A successful replay means the stored scores and report reproduced exactly, including any failing verdict.",
    10,
    teal,
)
End(y)

y = Start(
    3,
    "FAILURE ANALYSIS",
    "Where verification mattered",
    "The strongest model made no coding errors on this set. Its main weakness was dropping statements that establish how much history the family can provide.",
)
y = Table(
    y,
    ["Error count", *heads[1:]],
    [
        [label, *[s["errors"]["all"][k] for s in scores[:4]]]
        for label, k in [
            ("Unmatched predictions", "invented"),
            ("Missed facts", "missed"),
            ("Wrong speaker", "speaker"),
            ("Wrong code fields", "code"),
            ("Citation errors", "citation"),
        ]
    ],
    first=162,
    h=21,
)
y = Para(
    y + 9,
    "Counts can overlap. A wrong subject can produce both an unmatched prediction and a missing reference fact. Questions account for 31 Llama and 49 local hybrid entries. An unmatched prediction need not be fabricated text.",
    9.7,
    muted,
)
y = Head(y + 12, "Two missed statements in the primary hosted run")
y = Para(
    y,
    "<b>V07 · Standard.</b> The caregiver could describe only four days since discharge. The model omitted T3. Inferring a longer symptom history from that report would be unsafe. The note remained unsigned and a valid send was lost.",
)
y = Para(
    y + 8,
    "<b>V26 · Difficult.</b> The family reported its first visit here. The model omitted T3. The separate established-patient check still withheld the procedure. Both omissions suggest the model discounted contextual evidence. Scribe should surface unclassified context for review.",
)
y = Head(y + 12, "A follow-up experiment went backwards")
y = Para(
    y,
    "After seeing these errors, we tested a stronger instruction to retain context on the same 30 visits (68b42b6). In ten visits the model attributed the child's history to the parent. Fact recall fell to 94/104, three visits failed the critical fact gate and only 16 eligible claims reached the payer. This exploratory prompt remains separate. The primary prompt stays active.",
)
y = Head(y + 12, "What to check next")
y = Para(
    y,
    "In five local hybrid misses, the diagnosis went into Objective. Coding required an Assessment and returned review. The detailed local comparison is in reports/ThreeWay.html. Next, freeze unseen conversations with corrections, longer turns and mixed speakers. Have clinicians label them independently before further prompt changes.",
)
y = Para(
    y + 12,
    "<b>Run evidence</b> &nbsp; reports/deepseek-first and reports/deepseek-context include raw responses, per-visit scores, threshold reports and digests. The primary run used 42 calls with a median visit request time of 674 ms. Provider routing can change. The hosted model weights are outside the repository.",
    9.7,
    muted,
)
End(y)
canvas.save()
