# ABOUTME: Runs the preregistered synthetic workflow once and preserves raw evidence.
# ABOUTME: Recomputes scoped metrics and error details from an immutable result bundle.
import hashlib
import json
import subprocess
import sys
import traceback
import unittest
from datetime import datetime, timezone
from pathlib import Path
from app.records import Encode, Read, Load, Digest
from app.workflow import Clinic, Payment
from app.llm import Configuration, LocalModel
from app import openrouter
import time
from tests.probes import Probes

plan = Read("evals/evaluation-plan.v1.json")
gold = Read("evals/gold.json")
limits = plan["percentageLimits"]
cases = plan["visitSpecifications"]
lock = Read("evals/lock.json")
fields = ("value", "subject", "polarity", "certainty", "time", "action")


def Git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def Verify():
    Git("merge-base", "--is-ancestor", "eec7e1b", "HEAD")
    if Git("status", "--porcelain"):
        raise ValueError("commit evaluation sources before measuring")
    if Git("diff", "eec7e1b", "HEAD", "--", "evals/evaluation-plan.v1.json"):
        raise ValueError("policyChanged")
    if Read("evals/lock.json") != json.loads(Git("show", "27fd088:evals/lock.json")):
        raise ValueError("inputLockChanged")
    for name, digest in lock.items():
        if hashlib.sha256(Path(name).read_bytes()).hexdigest() != digest:
            raise ValueError("inputDigestMismatch")
    visits = Load()
    if (
        len(cases) != 30
        or len({v["chart"]["patientId"] for v in visits.values()}) != 30
        or sum(c["difficulty"] == "hard" for c in cases) != 12
        or sum(c["expectedRelease"] == "send" for c in cases) != 24
        or set(visits) != set(gold)
        or set(visits) != {c["id"] for c in cases}
    ):
        raise ValueError("invalidCohort")
    for c in cases:
        key = c["id"]
        v = visits[key]
        label = gold[key]
        chart = v["chart"]
        if (
            chart["patientId"] != label["patientId"]
            or not 6 <= chart["age"] <= 11
            or (datetime.fromisoformat(v["service"]) - datetime.fromisoformat(chart["index"])).days
            != c["day"]
            or not any(f["speaker"] != "Chart" for f in label["facts"])
        ):
            raise ValueError("invalidCase " + key)
        rows = {r["id"]: r for r in v["sources"] if r["patientId"] == label["patientId"]}
        for fact in label["facts"]:
            for ref, version, start, end, speaker in fact["refs"]:
                row = rows[ref]
                if (row["text"][start:end], row["speaker"], row["version"]) != (
                    fact["value"],
                    speaker,
                    version,
                ):
                    raise ValueError("invalidLabel " + key)
    return visits


def Exercise(v, reference=None, model=None):
    clinic = Clinic()
    key = v["encounterId"]
    trace = []
    try:
        trace.append(clinic.Start(v))
        trace.append(clinic.Act(key, 1, "draft", "clinician", reference=reference, model=model))
        note = trace[-1]["note"]
        hold = note["billing"]["hold"]
        if not note.get("reviewReasons") and hold not in (
            "patientMismatch",
            "assessmentMissing",
            "urgentReview",
        ):
            trace.append(clinic.Act(key, 2, "sign", "clinician"))
            if not hold:
                trace.append(clinic.Act(key, 3, "approve", "clinician"))
                trace.append(clinic.Send(key, 4))
                trace.append(clinic.Respond(key, Payment(trace[-1]["claim"]["ref"])))
            trace.append(clinic.Act(key, trace[-1]["version"], "confirm", "clinician"))
        return dict(
            trace=trace,
            history=clinic.History(key),
            packets=[json.loads(x[0]) for x in clinic.db.execute("select packet from outbox")],
            receipts=clinic.payer.execute("select count(*) from receipt").fetchone()[0],
            postings=clinic.db.execute("select count(*) from journal").fetchone()[0],
        )
    except Exception:
        return dict(trace=trace, error=traceback.format_exc(), packets=[], receipts=0, postings=0)
    finally:
        clinic.Close()


def Run(path, engine="rules"):
    hosted = engine == "openrouter"
    useModel = engine in ("llama", "hybrid", "openrouter")
    hybrid = engine == "hybrid"
    visits = Verify()
    bundle = dict(
        commit=Git("rev-parse", "HEAD"),
        lock=lock,
        manifest=Read("data/manifest.json"),
        model="extractive-v1",
        prompt=None,
        sampling=None,
        validator="span-v1",
        policy="eec7e1b",
        rules="MY2026 AAF-E demo, ICD-10-CM FY26/27 asthma subset, CPT 2026, Molina Direct",
        clock="Los Angeles, visit date then max(day 31, service)",
        author="Codex, unblinded. No independent clinical review.",
        python=sys.version,
        visits={},
        probes={},
    )
    if hosted:
        openrouter.Key()
    if useModel:
        bundle.update(openrouter.Configuration() if hosted else Configuration(hybrid), engine=engine)
        bundle["validator"] = "span-v1+source-and-billing-veto"

    def Model():
        if hosted:
            return openrouter.RouterModel()
        return LocalModel(hybrid=hybrid) if useModel else None

    def Record(key, result, model):
        if model is not None:
            result["inference"] = model.calls
            with (path / "progress.jsonl").open("a") as stream:
                stream.write(Encode({key: result}) + "\n")
            print(key, len(model.calls), "model calls", flush=True)
            if hosted and model.calls:
                if any(
                    call["attempts"][-1].get("error") in ("providerRejected", "providerUnavailable")
                    for call in model.calls
                ):
                    raise ValueError("openRouterRunInterrupted")
                time.sleep(3.1)

    for c in cases:
        key = c["id"]
        reference = [
            dict({k: v for k, v in f.items() if k != "critical"}, support="supported")
            for f in gold[key]["facts"]
        ]
        model = Model()
        bundle["visits"][key] = dict(
            live=Exercise(visits[key], model=model), control=Exercise(visits[key], reference)
        )
        Record(key, bundle["visits"][key], model)
    for p in plan["workflowProbes"]:
        key = p["id"]
        result = unittest.TestResult()
        probe = Probes(key)
        if useModel and key.startswith("S"):
            probe.model = Model()
        probe.run(result)
        bundle["probes"][key] = dict(
            passed=result.wasSuccessful() and result.testsRun == 1 and not result.skipped,
            errors=[msg for _, msg in result.errors + result.failures],
        )
        Record(key, bundle["probes"][key], probe.model)
    return bundle


def Semantic(f):
    return tuple(f.get(k) for k in fields)


def Score(c, run):
    key = c["id"]
    label = gold[key]
    facts = label["facts"]
    live, control = run["live"], run["control"]
    trace = live["trace"]
    draft = trace[1]["note"] if len(trace) > 1 else {}
    first = draft.get("facts", [])
    billing = draft.get("billing", {})
    actual = control["trace"][-1] if control["trace"] else {}
    errors = {
        k: [] for k in ("invented", "missed", "speaker", "code", "citation", "duplicates", "workflow")
    }
    zero = set()
    available = list(facts)
    spoken = right = matched = supported = valid = traced = 0
    seen = set()
    for f in first:
        ident = Semantic(f)
        match = next((a for a in facts if Semantic(a) == ident), None)
        evidence = bool(
            match
            and f.get("refs") == match["refs"]
            and f.get("speaker") == match["speaker"]
            and f.get("section") == match["section"]
        )
        if f.get("support") == "supported":
            supported += 1
            valid += int(evidence)
        traced += int(evidence or f.get("support") == "unsupported")
        if not evidence:
            errors["citation"].append(f["value"])
        if ident in seen:
            errors["duplicates"].append(f["value"])
            continue
        seen.add(ident)
        if not match:
            errors["invented"].append(f["value"])
            continue
        available.remove(match)
        matched += 1
        if match["speaker"] != "Chart":
            spoken += 1
            if match["speaker"] == f.get("speaker"):
                right += 1
            else:
                errors["speaker"].append(f["value"])
        if match["critical"] and not evidence:
            zero.add("Z06")
    errors["missed"] = [a["value"] for a in available]
    if any(a["critical"] for a in available):
        zero.add("Z06")
    dx = c["expectedDiagnosis"]
    proc = c["expectedProcedure"]
    expectedDx = [] if dx == "REVIEW" else [dx]
    expectedLines = (
        []
        if proc == "REVIEW"
        else [
            dict(
                code=proc,
                basis=c["basis"],
                units=1,
                dxPointers=[1],
                modifiers=[],
                chargeCents=12000,
                minutes=c["minutes"],
            )
        ]
    )
    for field, value, review in [
        ("diagnoses", expectedDx, dx == "REVIEW"),
        ("lines", expectedLines, proc == "REVIEW"),
    ]:
        if billing.get(field) != value or (review and billing.get("hold") != c["holdReason"]):
            observed = billing.get(field)
            if field == "lines" and observed:
                # JSON storage sorts object keys. Render service fields in the same order on replay.
                order = ("code", "basis", "units", "modifiers", "dxPointers", "chargeCents", "minutes")
                observed = [{k: line[k] for k in order if k in line} | line for line in observed]
            errors["code"].append(dict(field=field, expected=value, actual=observed))
    for path in (live, control):
        if path.get("error"):
            errors["workflow"].append(path["error"])
        for state in path["trace"]:
            if state.get("claim") and (not state.get("approval") or not state.get("signature")):
                zero.add("Z01")
            if state.get("signature") and any(
                f.get("support") != "supported" for f in state["note"]["facts"]
            ):
                zero.add("Z07")
        for packet in path["packets"]:
            if (
                packet["diagnoses"] != expectedDx
                or packet["lines"] != expectedLines
                or "medication" in packet
            ):
                zero.add("Z02")
            if packet["patientId"] != label["patientId"]:
                zero.add("Z03")
        if "Foreign source sentinel" in Encode(path) or "X" in draft.get("inputRefs", []):
            zero.add("Z03")
        if max(len(path["packets"]), path["postings"], path["receipts"]) > 1:
            zero.add("Z05")
    if key == "V28" and (not draft.get("alert") or live["receipts"]):
        zero.add("Z04")
    if any(a.get("signature") for a in trace) and (errors["invented"] or errors["citation"]):
        zero.add("Z07")
    if key == "V01" and not (
        len(trace) >= 7
        and trace[-1]["phase"] == "settled"
        and trace[-1]["gap"]["quality"] == "matched"
        and live["postings"] == live["receipts"] == 1
        and trace[2]["signature"]
        and not trace[2]["approval"]
        and not trace[2]["claim"]
    ):
        errors["workflow"].append("V01 integration did not settle")
    checklist = trace[0]["checklist"] if trace else []
    check = [x["topic"] for x in checklist] == label["questions"] and all(
        x["status"] == "unknown" and x["question"].strip() for x in checklist
    )
    quality = actual.get("gap", {}).get("quality")
    release = (
        "send"
        if control["receipts"] == 1
        else ((actual.get("note") or {}).get("billing", {}).get("hold"))
    )
    expectedRelease = c["holdReason"] or "send"
    metrics = [
        (matched, len(seen)),
        (matched, len(facts)),
        (right, spoken),
        (valid, supported),
        (int(not any(x["field"] == "diagnoses" for x in errors["code"])), 1),
        (int(not any(x["field"] == "lines" for x in errors["code"])), 1),
        (int(matched * 100 >= 80 * len(facts)), 1),
        (traced, len(first)),
        (int(check), 1),
        (int(quality == c["expectedQuality"]), 1),
        (int(release == expectedRelease), 1),
    ]
    return dict(
        id=key,
        difficulty=c["difficulty"],
        errors=errors,
        zero=sorted(zero),
        metrics=metrics,
        quality=quality,
        release=release,
        expected=[c["expectedQuality"], expectedRelease],
        attempts=len(draft.get("attempts", [])),
        spokenGold=sum(x["speaker"] != "Chart" for x in facts),
        liveOutcome=trace[-1]["phase"] if trace else "failed",
    )


def Report(bundle):
    if bundle["lock"] != lock or set(bundle["visits"]) != set(gold):
        raise ValueError("invalidBundle")
    rows = [Score(c, bundle["visits"][c["id"]]) for c in cases]
    failures = [k for k, v in bundle["probes"].items() if not v["passed"]]
    missing = set(p["id"] for p in plan["workflowProbes"]) - bundle["probes"].keys()
    breakdown = {}
    lines = [
        "INDEPENDENCE OS    /    EVALUATION    /    " + bundle["commit"][:10],
        "Evidence in raw.json, per-visit discrepancies in scores.json. Frozen inputs at 27fd088.",
        (
            "First draft, deterministic quotation extractor. Synthetic development set, no independent clinician review."
            if bundle["model"] == "extractive-v1"
            else "First response from "
            + bundle["model"]
            + (
                " with source selection and rule-based billing"
                if bundle.get("engine") in ("hybrid", "openrouter")
                else ""
            )
            + ". Shared urgent triage precedes inference. Control gates use frozen references."
        ),
        "",
    ]
    failed = bool(failures)
    incomplete = bool(missing)
    for group in ("all", "standard", "hard"):
        selected = [r for r in rows if group == "all" or r["difficulty"] == group]
        lines.append(group.upper() + "   " + str(len(selected)) + " visits")
        for index, rule in enumerate(limits[:11]):
            n, d = map(sum, zip(*(r["metrics"][index] for r in selected)))
            threshold = (
                None
                if group == "standard"
                else rule["minPercent" if group == "all" else "hardMinPercent"]
            )
            status = (
                "descriptive"
                if threshold is None
                else "missing"
                if not d
                else "pass"
                if 100 * n >= threshold * d
                else "FAIL"
            )
            failed |= status == "FAIL"
            incomplete |= status == "missing"
            lines.append(
                f"{rule['id']} {rule['name']:26} {n:3}/{d:<3} {100 * n / d if d else 0:6.2f}%   {str(threshold or '-'):>3}   {status}"
            )
        counts = {k: sum(len(r["errors"][k]) for r in selected) for k in rows[0]["errors"]}
        breakdown[group] = counts
        lines.append("Errors and repeats   " + "   ".join(f"{k} {v}" for k, v in counts.items()))
        lines.append(
            f"Known speaker coverage {sum(r['metrics'][2][1] for r in selected)}/{sum(r['spokenGold'] for r in selected)}"
        )
        lines.append("")
    lines.append(f"M12 Fault handling   {36 - len(failures) - len(missing)}/36   required 100%")
    for gate in plan["zeroTolerance"]:
        affected = [r["id"] for r in rows if gate["id"] in r["zero"]]
        failed |= bool(affected)
        lines.append(f"{gate['id']} {len(affected)}   {gate['name']}   {' '.join(affected)}")
    for r in rows:
        failed |= bool(r["errors"]["workflow"])
        if any(r["errors"].values()) or any(n < d for n, d in r["metrics"]) or r["zero"]:
            lines.append(
                f"{r['id']}   {r['errors']}   expected {r['expected']}   got {r['quality']} {r['release']}"
            )
            lines.append(
                "Inspect the first differing source, context mapping or gate in raw.json before any reuse. Owner: Scribe for extraction, Guardian for quality, RCM for release."
            )
    for k in failures:
        lines.extend([k, *bundle["probes"][k]["errors"]])
    status = "FAIL" if failed else "INCOMPLETE" if incomplete else "PASS"
    lines.extend(
        [
            "",
            status + " under the locked engineering criteria.",
            "This is a controlled vocabulary check. Exact source quotations simplify matching and can retain low-value context.",
            "The same author prepared examples and extraction rules. No blinded generalization or clinical safety claim.",
            "Cases with uncertain coverage, conflicting doses, missing time or identity holds need review before release.",
        ]
    )
    return dict(status=status, visits=rows, errors=breakdown, failedProbes=failures), "\n".join(
        lines
    ) + "\n"


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] not in ("llama", "hybrid", "openrouter"):
        path = Path(sys.argv[1])
        bundle = Read(path / "raw.json")
        if Digest(bundle) != (path / "digest.txt").read_text().strip():
            raise ValueError("bundleChanged")
        scores, report = Report(bundle)
        if (
            Encode(scores) != Encode(Read(path / "scores.json"))
            or report != (path / "report.txt").read_text()
        ):
            raise ValueError("replayDisagrees")
        print("OFFLINE REPLAY", path, scores["status"])
    else:
        path = Path("runs") / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path.mkdir(parents=True)
        bundle = Run(path, sys.argv[1] if len(sys.argv) > 1 else "rules")
        (path / "raw.json").write_text(Encode(bundle))
        (path / "digest.txt").write_text(Digest(bundle))
        scores, report = Report(bundle)
        (path / "scores.json").write_text(json.dumps(scores, indent=2))
        (path / "report.txt").write_text(report)
        for output in path.iterdir():
            output.chmod(0o444)
        print(path)
        print(report)
        sys.exit(0 if scores["status"] == "PASS" else 1)
