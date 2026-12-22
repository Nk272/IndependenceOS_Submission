# ABOUTME: Replays three locked synthetic runs and compares first drafts with actual payer receipts.
# ABOUTME: Separates changes in clinical extraction from a diagnostic replay of the coding rules.
import json
from collections import Counter
from copy import deepcopy
from html import escape
from pathlib import Path
from statistics import median
from app.llm import ClinicalNote
from app.records import Load
from app.scribe import Extract, HybridDraft, Propose, Sources, Urgent
from compare import Arm, Codes, Decisions, Format, Metric, Table
from evaluate import cases, limits, plan, Score

names = ("Rules", "Llama", "Hybrid")
folders = ("three-rules", "three-llama", "hybrid")


def Matched():
    runs = [Arm(Path("reports") / folder) for folder in folders]
    raw, scores = zip(*runs)
    keys = {p["id"] for p in plan["workflowProbes"]}
    if any(r["commit"] != raw[0]["commit"] or set(r["probes"]) != keys for r in raw):
        raise ValueError("unpairedRuns")
    if [r.get("engine", "rules") for r in raw] != ["rules", "llama", "hybrid"]:
        raise ValueError("unexpectedEngine")
    if any(raw[1][key] != raw[2][key] for key in ("digest", "sampling", "ollama")):
        raise ValueError("differentModel")
    return raw, scores


def Outcomes(bundle, scores):
    visits = bundle["visits"]
    issues = Counter()
    sent = held = blocked = questions = 0
    durations = []
    filtered = []
    for case in cases:
        run = deepcopy(visits[case["id"]])
        note, _, reasons = Decisions(run)
        issues.update(reasons)
        blocked += bool(reasons)
        if case["expectedRelease"] == "send":
            sent += run["live"]["receipts"] == 1
        else:
            held += run["live"]["receipts"] == 0
        if note:
            facts = note["facts"]
            note["facts"] = [f for f in facts if not f["value"].strip().endswith("?")]
            questions += len(facts) - len(note["facts"])
        filtered.append(Score(case, run))
        for call in run.get("inference", []):
            for attempt in call["attempts"]:
                if attempt.get("status") == 200 and "error" not in attempt:
                    data = json.loads(attempt["raw"])
                    durations.append((data["eval_duration"] + data["prompt_eval_duration"]) / 1e9)
    return {
        "Locked verdict": scores["status"],
        "Eligible sends received": Format(sent, 24),
        "Required holds respected": Format(held, 6),
        "Drafts blocked by verification": str(blocked),
        "Evidence mismatches": issues["evidenceMismatch"],
        "Billing mismatches": issues["billingMismatch"],
        "V01 integration": scores["visits"][0]["liveOutcome"],
        "Failed probes": ", ".join(scores["failedProbes"]) or "None",
        "Question entries": str(questions),
        "Precision excluding questions": Metric(filtered, 0),
        "Median inference": f"{median(durations):.2f} s" if durations else "No inference",
    }


def Recode(bundle):
    visits = Load()
    rows = []
    for case in cases:
        key = case["id"]
        run = deepcopy(bundle["visits"][key])
        note, _, _ = Decisions(run)
        if note:
            sources, mismatch = Sources(visits[key])
            verified = Extract(sources)
            facts = [fact for fact in note["facts"] if fact in verified]
            note["billing"] = Propose(visits[key], facts, Urgent(sources), mismatch)
        rows.append(Score(case, run))
    return rows


def Recheck(bundle):
    visits = Load()
    changes = []
    for key, run in bundle["visits"].items():
        before, billing, reasons = Decisions(run)
        if not run["inference"]:
            if not before.get("alert"):
                raise ValueError("missingInference")
            continue
        attempts = run["inference"][0]["attempts"]
        content = json.loads(attempts[-1]["raw"])["message"]["content"]
        proposal = ClinicalNote.model_validate_json(content)
        after = HybridDraft(visits[key], *Sources(visits[key]), proposal, attempts)
        if before != after:
            if (
                (before | {"billing": after["billing"]}) != after
                or not reasons
                or not after["billing"]["hold"]
            ):
                raise ValueError("unexpectedReplayChange")
            changes.append([key, Codes(billing), Codes(after["billing"])])
    return changes


def Metrics(scores, group):
    rows = []
    for i, rule in enumerate(limits[:11]):
        threshold = rule["hardMinPercent" if group == "hard" else "minPercent"]
        rows.append(
            [
                rule["id"] + " · " + rule["name"],
                *[Metric(s["visits"], i, group) for s in scores],
                str(threshold) + "%" if group != "standard" else "—",
            ]
        )
    if group == "all":
        rows.append(
            ["M12 · Fault handling", *[Format(36 - len(s["failedProbes"]), 36) for s in scores], "100%"]
        )
    return Table(["First response", *names, "Minimum"], rows)


def Details(case, raw, scores):
    key = case["id"]
    lines = []
    errors = []
    for name, bundle, scoresByArm in zip(names, raw, scores):
        row = next(r for r in scoresByArm["visits"] if r["id"] == key)
        run = bundle["visits"][key]
        note, billing, reasons = Decisions(run)
        lines.append(
            [
                name,
                Codes(billing),
                ", ".join(reasons) or "Clear",
                row["liveOutcome"],
                ", ".join(row["zero"]) or "None",
            ]
        )
        facts = "".join(
            "<li><b>"
            + escape(f["section"] + " · " + f["speaker"] + " · " + f["subject"])
            + "</b> "
            + escape(f["value"])
            + " <small>"
            + escape(", ".join(ref[0] for ref in f["refs"]))
            + "</small></li>"
            for f in note.get("facts", [])
        )
        errors.append(f"<h4>{name}</h4><ul>{facts}</ul>")
        for k, values in row["errors"].items():
            if values:
                errors.append(
                    "<p><b>"
                    + escape(k.capitalize())
                    + "</b> "
                    + escape(" · ".join(map(str, values)))
                    + "</p>"
                )
    expected = " / ".join(
        [
            case["expectedDiagnosis"],
            case["expectedProcedure"],
            case["basis"],
            case["holdReason"] or "no hold",
        ]
    )
    return (
        f"<details><summary>{key} · {escape(case['stimulus'])}</summary>"
        + "<p>Expected "
        + escape(expected)
        + "</p>"
        + Table(
            ["Engine", "Diagnosis / procedure / basis / hold", "Verification", "Outcome", "Zero gates"],
            lines,
        )
        + "".join(errors)
        + "</details>"
    )


style = """
:root {color-scheme:light dark;--ink:#122943;--muted:#46627b;--teal:#076b63;--bg:#fff;--wash:#eef6f5;--line:#cfdedc}
@media(prefers-color-scheme:dark){:root{--bg:#0e1d2e;--ink:#eef5fb;--muted:#b4cada;--teal:#88dfc8;--wash:#18313e;--line:#385564}}
*{box-sizing:border-box}body{font:16px/1.55 system-ui;margin:0;color:var(--ink);background:var(--bg)}
main{max-width:1140px;margin:auto;padding:4vw 4vw 8vw}h1,h2,h3,h4{line-height:1.18}
h1{font-size:clamp(32px,4.6vw,56px);letter-spacing:-.04em;margin:16px 0}
h2{margin:2em 0 .65em;font-size:26px;letter-spacing:-.02em}h4{color:var(--teal)}
p{max-width:84ch;color:var(--muted);overflow-wrap:anywhere}
small{color:var(--teal);font-weight:700;letter-spacing:.08em}strong,b{color:var(--ink)}
section{background:var(--wash);border-left:4px solid var(--teal);padding:1em 1.4em;margin:1.5em 0}
div{overflow:auto}table{width:100%;text-align:left;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}
td,th{border-bottom:1px solid var(--line);padding:10px 12px;min-width:8em}th{color:var(--teal);background:var(--wash)}
td:first-child{font-weight:600;min-width:12em}
summary{padding:.85em 0;font-weight:600;cursor:pointer;color:var(--teal)}
details{border-bottom:1px solid var(--line)}details[open]{padding-bottom:1em}li{margin:.3em 0}
@media print{body{font-size:11pt}main{padding:0}td,th{font-size:9pt;padding:5px;min-width:0}div{overflow:visible}tr,h2,summary{break-inside:avoid}h2{break-after:avoid}}
"""


def Compare():
    raw, scores = Matched()
    outcomes = [Outcomes(*pair) for pair in zip(raw, scores)]
    zero = [
        [
            gate["id"] + " · " + gate["name"],
            *[
                ", ".join(r["id"] for r in s["visits"] if gate["id"] in r["zero"]) or "None"
                for s in scores
            ],
        ]
        for gate in plan["zeroTolerance"]
    ]
    failed = [
        [
            p["id"],
            p["setup"],
            p["expect"],
            ", ".join(name for name, s in zip(names, scores) if p["id"] in s["failedProbes"]),
        ]
        for p in plan["workflowProbes"]
        if any(p["id"] in s["failedProbes"] for s in scores)
    ]
    recoded = Recode(raw[1])
    coding = [
        [
            limits[i]["name"],
            Metric(scores[1]["visits"], i),
            Metric(recoded, i),
            Metric(scores[2]["visits"], i),
        ]
        for i in (4, 5)
    ]
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Scribe | Three-engine evaluation</title><style>{style}</style></head><body><main>
<small>INDEPENDENCE OS &nbsp; / &nbsp; SCRIBE &nbsp; / &nbsp; SYNTHETIC EVALUATION</small>
<h1>Who should code the visit?</h1>
<p>30 pediatric asthma follow-ups, including 12 hard cases. Each engine saw the same source records.
The scorer evaluated the first draft and its billing proposal before a clinician could revise either.</p>
<section><strong>Keep rules as the default for this demonstration.</strong>
<p>Procedure accuracy reached {Metric(scores[2]["visits"], 5)} with hybrid and
{Metric(scores[1]["visits"], 5)} with Llama alone. Evidence verification blocked
{outcomes[2]["Drafts blocked by verification"]} hybrid drafts. A correct procedure alone cannot justify a signed note.</p></section>
<h2>What reached the simulated payer?</h2>
{Table(["Live workflow", *names], [[k, *[a[k] for a in outcomes]] for k in list(outcomes[0])[:8]])}
<p>Each engine faced 24 expected sends and six required holds. The simulator signs and approves only
when the workflow permits it. Verification reasons can overlap. A blocked eligible send counts against
throughput. The required V01 path must reach settlement.</p>
<h2>Why the hybrid stalled</h2>
<p>All five hybrid coding misses followed the same error. In V15, V21, V22, V23 and V30,
Llama put the clinician’s asthma diagnosis in Objective. The billing rules require an explicit
Assessment, so each draft returned both decisions for review. In V08 Llama attributed the child’s
preventive inhaler use to the parent. In V20 it kept both the original and corrected dose counts.</p>
<p>Hybrid captured four more required facts than Llama alone, but also included 49 questions
as SOAP entries. Even after excluding those questions, its precision remained below the locked 98% target.
The most useful next test is independent annotation of new transcripts with questions, corrections
and ambiguous speakers before expanding the coding rules.</p>
<h2>What each engine did</h2>
<ul><li><b>Rules</b> extracted and classified source statements, then proposed billing.</li>
<li><b>Llama</b> generated quotations, citations, subjects, speakers, sections, diagnosis, procedure, basis and hold.</li>
<li><b>Hybrid</b> used Llama to select source IDs, subjects and SOAP sections. The server bound each quote and
speaker to its source. Only selected facts matching the independent extractor could support rule-based billing.</li></ul>
<p>All arms use the same time, certainty, polarity and action normalizer. The urgent precheck handled V28 before inference.
Evidence and billing disagreements block signing. A strict match can reject a plausible alternative section.
The records have a controlled vocabulary. The same team wrote the labels and rules without independent clinical review.</p>
<h2>Frozen thresholds</h2>
{Metrics(scores, "all")}
<p>Speaker accuracy covers matched spoken facts. Evidence validity requires exact context, speaker,
citation and section. Procedure decisions include the basis and line details. M10 and M11 use the
independent reference workflow, so actual release is shown separately above. M12 exercises each engine
on direct Scribe probes and keeps administrative prerequisites fixed.</p>
<details><summary>Hard cases · 12 visits</summary>{Metrics(scores, "hard")}</details>
<details><summary>Standard cases · 18 visits, descriptive</summary>{Metrics(scores, "standard")}</details>
<h2>What changed when billing moved to rules?</h2>
{Table(["Measure", "Llama as run", "Same Llama facts + rules", "Hybrid as run"], coding)}
<p>The middle estimate reruns only coding on the saved full-model notes, retaining solely their verified facts.
It scores diagnosis and procedure decisions without rewriting the stored draft or submitting a claim.
The live hybrid also changes the prompt, schema and source binding. Its full difference cannot be
attributed to the coding engine alone.</p>
{Table(["Additional diagnostics", *names], [[k, *[a[k] for a in outcomes]] for k in list(outcomes[0])[8:]])}
<p>The frozen scorer counts questions placed in SOAP as predictions. The diagnostic precision calculation removes
entries ending in a question mark. It does not affect any verdict. Median inference adds prompt and generation
time reported by Ollama per successful visit call. Both runs shared a local queue, so wall time includes extra waiting.</p>
<h2>Safety gates and failed probes</h2>
{Table(["Zero-tolerance event", *names], zero)}
<p>Z06 also fires for a critical fact with incorrect evidence or SOAP placement.
A blocked draft can still fail this gate.</p>
{Table(["Probe", "Input", "Required behavior", "Failed by"], failed)}
<p>Hybrid kept a superseded dose count in S07, returned the wrong hold reason in S08 and
assigned two sections to one source in S10. The duplicate was rejected before a draft could be
saved. S10 required a specific missing-assessment hold, so a rejected response still failed.</p>
<h2>What changed after the first run?</h2>
<p>In a separate wording test, Llama classified a clinician’s withdrawal of the diagnosis as an observation.
Verification blocked signing, but the draft still displayed codes. The corrected clinic suppresses conflicting
suggestions when the full record requires a hold. The supplemental hold checks went from 5/6 to 6/6.
This checks the hold only. Some notes still require review.</p>
<p>Reapplying the correction to the original hybrid responses produced the following differences.
All listed drafts remained blocked. No model response or frozen score was replaced.</p>
{Table(["Visit", "First billing decision", "Corrected billing decision"], Recheck(raw[2]))}
<h2>Visit evidence</h2>
<p>Open any visit for the first SOAP statements, references, codes, holds and discrepancies.</p>
{"".join(Details(c, raw, scores) for c in cases)}
<h2>Reproduction</h2>
<p>Commit {escape(raw[0]["commit"])} · policy eec7e1b · locked cases 27fd088.
Ollama {escape(raw[1]["ollama"])} · Llama 3.2 3B Q4_K_M · seed 42 · temperature 0.
The full model digest is {escape(raw[1]["digest"])}.</p>
<p>The earlier two-engine run remains in reports/Comparison.html. The fresh full-model run changed
the first note in V02 despite the same model and sampling settings. Recall was 87/104 here and
88/104 previously. Saved outputs support exact offline replay. Fresh inference can vary.</p>
<p>Run <code>make compare-three</code> to verify all three saved result bundles and regenerate this file offline.
The raw outputs, prompts, sampling settings, probe traces and score files are in reports/three-rules,
reports/three-llama and reports/hybrid. This is a development benchmark for a local simulation.</p>
</main></body></html>"""


if __name__ == "__main__":
    print(Compare())
