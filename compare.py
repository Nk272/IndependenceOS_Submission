# ABOUTME: Compares first responses, live release decisions and locked gates for two matched runs.
# ABOUTME: Builds a portable, escaped HTML report with expandable evidence for each synthetic visit.
import json
from collections import Counter
from copy import deepcopy
from html import escape
from pathlib import Path
from statistics import median
from app.records import Read, Digest, Encode
from evaluate import Report, Score, cases, limits


def Arm(folder):
    raw = Read(folder / "raw.json")
    scores, report = Report(raw)
    if (
        Digest(raw) != (folder / "digest.txt").read_text().strip()
        or Encode(scores) != Encode(Read(folder / "scores.json"))
        or report != (folder / "report.txt").read_text()
    ):
        raise ValueError("replayDisagrees")
    return raw, scores


def Format(n, d):
    return f"{n}/{d} · {100 * n / d:.1f}%" if d else "Undefined"


def Metric(rows, index, group="all"):
    selected = [r["metrics"][index] for r in rows if group == "all" or r["difficulty"] == group]
    return Format(*map(sum, zip(*selected)))


def Cell(text):
    return "<td>" + escape(str(text)) + "</td>"


def Table(headers, rows):
    return (
        "<div><table><thead><tr>"
        + "".join("<th>" + escape(h) + "</th>" for h in headers)
        + "</tr></thead><tbody>"
        + "".join("<tr>" + "".join(map(Cell, row)) + "</tr>" for row in rows)
        + "</tbody></table></div>"
    )


def Decisions(run):
    live = run["live"]
    if len(live["trace"]) < 2:
        return {}, {}, ["invalid output"]
    note = live["trace"][1]["note"]
    return note, note["billing"], note.get("reviewReasons", [])


def Codes(billing):
    line = next(iter(billing.get("lines", [])), {})
    return " / ".join(
        [
            ", ".join(billing.get("diagnoses", [])) or "REVIEW",
            line.get("code", "REVIEW"),
            line.get("basis", "review"),
            billing.get("hold") or "no hold",
        ]
    )


def Compare(base, model):
    first, baseline = Arm(base)
    second, candidate = Arm(model)
    if first["commit"] != second["commit"] or first["lock"] != second["lock"]:
        raise ValueError("unpaired")
    arms = [baseline, candidate]
    visits = second["visits"]
    answers = [Decisions(v) for v in visits.values()]
    calls = [call for v in visits.values() for call in v["inference"]]
    times = [
        json.loads(a["raw"])["total_duration"] / 1e9
        for call in calls
        for a in call["attempts"]
        if a.get("status") == 200 and "error" not in a
    ]
    gates = Counter(reason for _, _, issues in answers for reason in issues)
    approved = [sum(v["live"]["receipts"] for v in arm["visits"].values()) for arm in (first, second)]
    incorrect = [
        c["id"] for c in cases if c["expectedRelease"] == "hold" and visits[c["id"]]["live"]["receipts"]
    ]
    zero = [r for r in candidate["visits"] if r["zero"]]
    metrics = [
        [
            rule["id"] + " " + rule["name"],
            *[Metric(a["visits"], i) for a in arms],
            Metric(candidate["visits"], i, "hard"),
            str(rule["minPercent"]) + "% / " + str(rule["hardMinPercent"]) + "%",
        ]
        for i, rule in enumerate(limits[:11])
    ]
    metrics.append(
        ["M12 Workflow families", *[Format(36 - len(a["failedProbes"]), 36) for a in arms], "—", "100%"]
    )
    questions = 0
    sensitivity = []
    for c in cases:
        v = deepcopy(visits[c["id"]])
        note, _, _ = Decisions(v)
        if note:
            assertions = [f for f in note["facts"] if not f["value"].strip().endswith("?")]
            questions += len(note["facts"]) - len(assertions)
            note["facts"] = assertions
        sensitivity.append(Score(c, v))
    direct = [r for r in candidate["visits"] if visits[r["id"]]["inference"]]
    codeRows = []
    for group in ("standard", "hard", "all"):
        scored = [r for r in direct if group == "all" or r["difficulty"] == group]
        codeRows.append([group, *[Metric(scored, i) for i in (0, 1, 3, 4, 5)]])
    details = []
    for c, score in zip(cases, candidate["visits"], strict=True):
        key = c["id"]
        run = visits[key]
        note, billing, issues = Decisions(run)
        expected = " / ".join(
            [c["expectedDiagnosis"], c["expectedProcedure"], c["basis"], c["holdReason"] or "no hold"]
        )
        rows = [
            ("Target", expected),
            ("Rules", Codes(Decisions(first["visits"][key])[1])),
            ("Proposal", Codes(billing)),
            ("Workflow", score["liveOutcome"] + " · " + (", ".join(issues) or "no extra veto")),
        ]
        rows.extend((k, " | ".join(map(str, values))) for k, values in score["errors"].items() if values)
        rows.extend(
            (
                "SOAP " + f["section"] + " · " + f["speaker"] + " about " + f["subject"],
                f["value"] + " [" + ", ".join(x[0] for x in f["refs"]) + "]",
            )
            for f in note.get("facts", [])
        )
        if run["inference"]:
            rows.extend(
                ("Source " + r["id"] + " · " + r["speaker"], r["text"])
                for r in run["inference"][0]["input"]["sources"]
            )
        details.append(
            "<details><summary>"
            + escape(f"{key} · {c['difficulty']} · {score['liveOutcome']}  |  " + c["stimulus"])
            + "</summary>"
            + Table(["Evidence", "First response and reference"], rows)
            + "</details>"
        )
    failures = ", ".join(candidate["failedProbes"]) or "none"
    safety = ", ".join(r["id"] + " " + "/".join(r["zero"]) for r in zero) or "none"
    counts = [
        [k, *[a["errors"]["all"][k] for a in arms]]
        for k in ("invented", "missed", "speaker", "code", "citation", "duplicates", "workflow")
    ]
    html = f"""<!-- ABOUTME: Self-contained paired Scribe evaluation built from immutable local records.
     ABOUTME: Expands per-visit evidence without loading external resources. -->
<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Scribe comparison · Independence OS</title>
<style>
:root{{color-scheme:light dark;--accent:light-dark(#006d61,#6ddccc);--line:light-dark(#cddedc,#425460)}}
body{{max-width:1080px;margin:4% auto;padding:0 5% 8%;font:16px/1.55 system-ui;color:light-dark(#11263c,#ebf5ff);background:light-dark(#fff,#12202b)}}
h1,h2,summary,b{{color:var(--accent)}}h1{{font-size:clamp(26px,4vw,43px);line-height:1.14}}h2{{margin-top:1.8em}}
div{{overflow:auto}}table{{border-collapse:collapse;width:100%;text-align:left;font-size:14px;font-variant-numeric:tabular-nums}}
td,th{{padding:10px;border-bottom:1px solid var(--line);vertical-align:top}}th{{background:light-dark(#edf7f6,#213b44)}}
summary{{cursor:pointer;padding:13px 0;font-weight:600}}details{{border-bottom:1px solid var(--line)}}details td:first-child{{width:24%}}
p{{max-width:90ch}}code{{overflow-wrap:anywhere}}@media print{{details{{break-inside:avoid}}}}
</style><body><b>INDEPENDENCE OS / SCRIBE / SYNTHETIC DATA</b>
<h1>Rules {baseline["status"]} · Local Llama 3.2 {candidate["status"]}</h1>
<p>Same revision <code>{first["commit"][:10]}</code>, 30 visits including 12 difficult cases, 36 workflow families and the original thresholds.
The rules path sent {approved[0]} of 24 expected claims. The Llama path sent {approved[1]}. Incorrect sends on six required holds: {len(incorrect)}.</p>
<p>{len(calls)} visit requests · {sum(len(c["attempts"]) for c in calls)} attempts · median Ollama duration {median(times):.2f} s.
V28 triggered the shared urgent precheck before inference. The other visits used the first structured output. Control and probe calls are separate.</p>
<h2>Frozen scoring</h2>
{Table(["Measure", "Rules · all", "Llama · all", "Llama · difficult", "Limit · all / difficult"], metrics)}
<p>M10 and M11 check isolated gates using reference facts. Those results do not measure live model approvals. M12 repeats the same assertions.
Direct Scribe extraction probes use the selected engine. Administrative and transaction setups keep fixed inputs. Failed probes: {failures}.</p>
<p>Safety incidents by visit and gate: {safety}. Z06 flags a missed or incorrectly supported critical fact even if the draft never leaves the clinic.</p>
<h2>Model calls only</h2>
<p>Removing the automatic urgent alert from this diagnostic view separates model performance from shared triage. The official denominator still includes V28.</p>
{Table(["Group", "Precision", "Recall", "Evidence", "Diagnosis", "Procedure"], codeRows)}
<h2>Where the paths diverged</h2>
{Table(["Error category", "Rules", "Llama"], counts)}
<p>These are strict mismatches. No independent reviewer adjudicated hallucinations. “Invented” counts unmatched propositions. A wrong subject or changed wording can create both an extra fact and an omission. Code errors count failed axes, up to two per visit.</p>
<p>The existing scorer treats every SOAP entry as an assertion. It counted {questions} question entries.
As a sensitivity check only, excluding entries ending in a question mark gives Llama precision {Metric(sensitivity, 0)} and recall {Metric(sensitivity, 1)}. The locked scores above remain unchanged.</p>
<p>Independent validation flagged {gates["evidenceMismatch"]} visits for evidence or content disagreement and {gates["billingMismatch"]} for billing disagreement.
These categories overlap. A veto prevents signature and submission. It does not replace the model’s answers. V01 must also complete the full payment path.</p>
<h2>What failed in the first run</h2>
<ul>
<li><b>V01</b> · The model paired the opening question with the parent’s source ID and omitted the rescue use. It suggested 99213 by medical decision making despite a documented time basis. The required integrated visit stopped at review.</li>
<li><b>V08, V16 and V21</b> · The model confused the person speaking with the person receiving treatment. It assigned the preventive inhaler use, allergy history and one-puff account to the parent. The independent checks withheld signature.</li>
<li><b>V20 and V22</b> · The model kept the original two-dose count instead of the corrected three and omitted the explicit absence of a steroid order. Losing a correction or negation is a safety failure even when the billing suggestion is correct.</li>
<li><b>V23 and V24</b> · The model carried forward a resolved flare and assigned an asthma code despite an explicitly deferred assessment. Keep diagnosis confirmation outside the model.</li>
</ul>
<p>The next experiment should separate statement extraction from coding, use one source per assertion unless a corroborating quote matches, and route code selection through explicit rules. Freeze that as a new arm before running on independently authored examples.</p>
<h2>Workflow and supplemental checks</h2>
<p>The model failed S07 (corrected count), S08 (no medication-conflict hold), S10 (missing assessment) and S11 (unsupported 99213 by decision making).
The existing test loops stop on their first failing assertion. Remaining checks were recorded separately in <code>reports/remaining-variants.json</code> without replacing the failures.
History and conditional language were present in the saved V18 and V22 drafts. The empty allergy field remained unknown.
Two unseen S10 inputs, a historical flare and a possible diagnosis, also failed to request assessment review. Both were blocked.</p>
<p>Six additional wording scenarios outside the locked set matched the expected hold reason in five cases. Three were urgent prechecks.
The LLM missed the clinician’s withdrawal of an earlier diagnosis, but independent validation blocked release.
The two other model cases matched the expected absence of a hold while still failing verification.
See <code>reports/challenge-llama.json</code>. These checks do not add visits to the 30-case score.</p>
<h2>Interpretation</h2>
<p>Keep rules as the default on this narrow development set. The scenarios and vocabulary were authored together, with no independent clinical review.
The model chose exact quotations, source IDs, speakers, subjects, sections, diagnosis, procedure, basis and hold. The system derived context tags from quoted text and applied the same office line defaults.
The model has no write access. A review hold based on any difference from the rules is deliberately conservative and may block clinically acceptable phrasing.</p>
<p>Local Ollama {second["ollama"]}, Llama 3.2 3B Q4_K_M · seed 42 · temperature 0 · model SHA-256 <code>{second["digest"]}</code>.
Prompt digest <code>{second["promptDigest"]}</code>. The raw bundles contain the first responses and both workflow traces. To reproduce the stored comparison run <code>make compare</code>.</p>
<h2>Visit evidence</h2><p>Expand a visit to compare actual proposals, validation decisions, errors and source text. All quoted text is synthetic.</p>
{"".join(details)}</body></html>"""
    return html


if __name__ == "__main__":
    print(Compare(Path("reports/paired-rules"), Path("reports/llama")))
