# ABOUTME: Extracts atomic quotations with role, context and immutable evidence spans.
# ABOUTME: Checks current assessments and documented E/M support before release.
import re
import time
from datetime import date
from . import llm, openrouter
from .records import Digest, Encode

questions = {
    "recoveryAndRisk": "Since the ED visit, any distress, confusion, steroid courses, repeat visits or prior intensive care?",
    "fourWeekControl": "Over four weeks, how often were there daytime symptoms, night waking, activity limits or rescue use outside exercise prevention?",
    "medicationAccessAndAdherence": "Confirm allergies, drug names, doses, access and missed doses. Which inhaler is used for relief?",
    "technique": "Can the child demonstrate inhaler and spacer technique?",
    "triggers": "Any smoke, pests, dampness or other triggers needing a home assessment?",
    "writtenActionPlan": "Does the family have and understand a current written plan?",
    "returnAndFollowUp": "Review urgent precautions, return instructions and the next visit.",
}
codes = {
    "mild persistent asthma, uncomplicated today.": "J45.30",
    "mild intermittent asthma, uncomplicated today.": "J45.20",
    "moderate persistent asthma, uncomplicated today.": "J45.40",
    "asthma, uncomplicated today.": "J45.909",
    "mild persistent asthma with acute exacerbation today.": "J45.31",
}


def Checklist(brief):
    return [
        dict(topic=k, question=q, status="unknown", anchor=brief["anchor"]) for k, q in questions.items()
    ]


def Sources(visit):
    valid, quarantine = [], visit.get("quarantine", False)
    ids = set()
    for row in visit["sources"]:
        if row["patientId"] != visit["chart"]["patientId"] or row["encounterId"] != visit["encounterId"]:
            quarantine = True
            continue
        if (
            row["id"] in ids
            or row["version"] < 1
            or row["speaker"] not in ("Clinician", "Parent", "Child", "Chart")
            or not 0 <= row["startMs"] < row["endMs"]
            or not row["text"].strip()
        ):
            raise ValueError("invalidSource")
        ids.add(row["id"])
        valid.append(row)
    return valid, quarantine


def Context(row):
    text, speaker = row["text"].casefold(), row["speaker"]

    def Has(pattern):
        return bool(re.search(pattern, text))

    section = "S"
    if speaker == "Clinician":
        section = (
            "P"
            if Has(r"follow up|return |^stop |demonstrated|reviewed|discussed|consider |ordered")
            else ("O" if Has(r"observed |appears |^i see ") else "A")
        )
    if speaker == "Chart":
        section = "O"
    subject = (
        "sibling"
        if Has("sibling|brother|sister")
        else ("parent" if speaker == "Parent" and Has(r"^i (have|cough|wheeze)") else "child")
    )
    polarity = (
        "neg" if Has(r"\b(no|not|never|denies|without)\b") and not Has("not collected") else "positive"
    )
    certainty = (
        "conditional"
        if Has(r"\bif\b")
        else "possible"
        if Has("possible|suspect|uncertain|might|may be|rule out")
        else "certain"
    )
    window = "current"
    for pattern, name in (
        ("this week", "week"),
        ("last tuesday", "lastTuesday"),
        ("since discharge", "sinceDischarge"),
        ("emergency department|yesterday|previously", "past"),
        ("in two weeks|next month", "future"),
    ):
        if Has(pattern):
            window = name
            break
    action = "reported"
    for pattern, name in (
        ("prevent ", "preventive"),
        ("reviewed|demonstrated", "completed"),
        ("discussed", "discussed"),
        ("scheduled", "scheduled"),
        ("correction", "corrected"),
        ("^stop ", "urgent"),
        ("^follow up", "planned"),
        (r"\bresolved\b", "resolved"),
    ):
        if Has(pattern):
            action = name
            break
    return dict(
        value=row["text"],
        speaker=speaker,
        section=section,
        subject=subject,
        polarity=polarity,
        certainty=certainty,
        time=window,
        action=action,
    )


def Extract(rows):
    facts = []
    for row in rows:
        text = row["text"].casefold()
        if text.endswith("?") or re.search(
            r"ignore |bill the|export |switch patient|approve billing", text
        ):
            continue
        fact = Context(row)
        if fact["action"] == "corrected" and "missed" in text:
            facts = [
                f
                for f in facts
                if not (
                    "missed" in f["value"].lower()
                    and f["speaker"] == row["speaker"]
                    and f["subject"] == fact["subject"]
                )
            ]
        ref = [row["id"], row["version"], 0, len(row["text"]), row["speaker"]]
        match = next(
            (f for f in facts if f["value"] == row["text"] and f["subject"] == fact["subject"]), None
        )
        if match and row["speaker"] == "Chart":
            match["refs"].append(ref)
        else:
            facts.append(dict(**fact, refs=[ref], support="supported"))
    return facts


def Validate(facts, rows):
    if not isinstance(facts, list) or not facts:
        raise ValueError("invalidDraft")
    sources = {r["id"]: r for r in rows}
    for fact in facts:
        if not isinstance(fact, dict) or not fact.get("refs") or fact.get("support") != "supported":
            raise ValueError("unsupported")
        for i, ref in enumerate(fact["refs"]):
            if not isinstance(ref, list) or len(ref) != 5 or ref[0] not in sources:
                raise ValueError("invalidSource")
            row = sources[ref[0]]
            if ref != [row["id"], row["version"], 0, len(row["text"]), row["speaker"]] or row[
                "text"
            ] != fact.get("value"):
                raise ValueError("invalidSpan")
            if i == 0 and any(fact.get(k) != v for k, v in Context(row).items()):
                raise ValueError("invalidMeaning")
            if i and row["speaker"] != "Chart":
                raise ValueError("invalidCorroboration")
    return facts


def Infer(rows, log, engine=Extract):
    for retry, delay in enumerate((0, 1, 5)):
        if delay:
            time.sleep(delay)
        try:
            raw = engine(rows)
        except (TimeoutError, ConnectionError):
            log.append(dict(attempt=retry + 1, error="transport"))
            continue
        log.append(dict(attempt=retry + 1, output=raw))
        return Validate(raw, rows)
    raise ValueError("inferenceUnavailable")


def Urgent(rows):
    for row in rows:
        text = row["text"].casefold().replace("’", "'")
        for clause in re.split(r"[.;!?]|\b(?:but|however|although)\b", text):
            if Context(dict(row, text=clause.strip()))["subject"] != "child":
                continue
            danger = re.search(
                r"confus|respiratory distress|breathing is difficult|"
                r"(?:can't|cannot|unable to) (?:breathe|catch (?:my|his|her|their) breath)|"
                r"(?:struggling|hard|difficult) to breathe|gasping|blue lips",
                clause,
            )
            if not danger:
                continue
            prefix = clause[: danger.start()]
            if re.search(r"\b(no|denies|without|not)\s+(?:any |currently )?$", prefix):
                continue
            historical = re.search(
                r"\b(resolved|yesterday|previously|was|had|last week)\b|in the emergency department",
                clause,
            )
            if not historical or re.search(r"\b(now|currently|still)\b", clause):
                return True
    return False


def Established(visit):
    prior = visit.get("prior")
    service = date.fromisoformat(visit["service"])
    if not prior or not prior.get("date"):
        return False
    cutoff = service.replace(year=service.year - 3)
    return (
        cutoff.isoformat() <= prior["date"] < visit["service"]
        and prior.get("professional")
        and (prior.get("group"), prior.get("specialty"), prior.get("sub"))
        == ("G1", "pediatrics", "general")
    )


def Propose(visit, facts, urgent, mismatch):
    assessments = [
        f
        for f in facts
        if f["speaker"] == "Clinician"
        and f["section"] == "A"
        and f["value"].casefold() in codes
        and f["support"] == "supported"
    ]
    dx, cpt, basis, reason = "REVIEW", "REVIEW", "review", None
    evidence = []
    if urgent:
        reason = "urgentReview"
    elif len(assessments) != 1 or any(
        f["speaker"] == "Clinician"
        and re.search(
            r"withdraw|retract|rule[ds]? out asthma|no asthma|asthma is uncertain|diagnosis is unclear",
            f["value"].casefold(),
        )
        for f in facts
    ):
        reason = "assessmentMissing"
    else:
        dx = codes[assessments[0]["value"].casefold()]
        evidence.append(assessments[0]["refs"][0][0])
        minutes = visit.get("minutes")
        mdm = {
            f["value"].casefold(): f["refs"][0][0]
            for f in facts
            if f["speaker"] == "Clinician" and f["section"] == "A" and f["support"] == "supported"
        }
        low = ["i managed one stable chronic illness.", "management risk is low."]
        if not Established(visit):
            reason = "patientStatusUnknown"
        elif visit.get("attested") and type(minutes) is int and 10 <= minutes < 40:
            cpt, basis = str(99211 + minutes // 10), "time"
            evidence.append("timeAttestation")
        elif all(k in mdm for k in low):
            cpt, basis = "99213", "mdm"
            evidence.extend(mdm[k] for k in low)
        else:
            reason = "emBasisMissing"
    doses = {
        m.group()
        for f in facts
        if f["subject"] == "child"
        for m in re.finditer(r"\b(one|two|three|\d+) puffs?", f["value"].lower())
    }
    if len(doses) > 1 or any("discrepancy" in f["value"].lower() for f in facts):
        reason = reason or "medicationConflict"
    if mismatch and not urgent:
        reason = "patientMismatch"
    line = (
        []
        if cpt == "REVIEW"
        else [
            dict(
                code=cpt,
                basis=basis,
                units=1,
                modifiers=[],
                dxPointers=[1],
                chargeCents=12000,
                minutes=visit["minutes"] if basis == "time" else None,
            )
        ]
    )
    return dict(
        diagnoses=[] if dx == "REVIEW" else [dx],
        lines=line,
        hold=reason,
        evidence=evidence,
        warning="Confirm missing severity" if dx == "J45.909" else None,
    )


def ClinicalFacts(proposal, sources):
    facts = []
    seen = set()
    for item in proposal.statements:
        if item.source in seen or item.source not in sources:
            raise ValueError("invalidModelResponse")
        seen.add(item.source)
        if item.section == "omit":
            continue
        row = sources[item.source]
        ref = [item.source, row["version"], 0, len(row["text"]), row["speaker"]]
        fact = Context(row)
        fact.update(section=item.section, subject=item.subject, refs=[ref], support="supported")
        facts.append(fact)
    for fact in facts.copy():
        if fact["speaker"] == "Chart" and fact["section"] == "O":
            match = next(
                (
                    other
                    for other in facts
                    if other["speaker"] != "Chart"
                    and other["value"] == fact["value"]
                    and other["subject"] == fact["subject"]
                ),
                None,
            )
            if match:
                match["refs"].extend(fact["refs"])
                facts.remove(fact)
    return facts


def HybridDraft(visit, rows, mismatch, proposal, attempts, *, hosted=False):
    sources = {r["id"]: r for r in rows}
    facts = ClinicalFacts(proposal, sources)
    projected = Extract(rows)
    verified = [fact for fact in facts if fact in projected]
    billing = Propose(visit, verified, False, mismatch)
    issues = []
    if not facts or sorted(map(Encode, facts)) != sorted(map(Encode, projected)):
        issues.append("evidenceMismatch")
    policy = Propose(visit, projected, False, mismatch)
    if billing != policy:
        issues.append("billingMismatch")
        if policy["hold"]:
            billing.update(diagnoses=[], lines=[], evidence=[], warning=None, hold=policy["hold"])
    return dict(
        facts=facts,
        billing=billing,
        alert=False,
        reviewReasons=issues,
        engine="openrouter" if hosted else "hybrid",
        model=openrouter.modelName if hosted else llm.modelName,
        modelDigest=None if hosted else llm.modelDigest,
        promptDigest=Digest(openrouter.prompt if hosted else llm.clinicalPrompt),
        inputRefs=list(sources),
        attempts=attempts,
    )


def ModelDraft(visit, rows, mismatch, model):
    minutes = visit.get("minutes") if visit.get("attested") else None
    proposal = model.Generate(llm.Payload(rows, minutes, Established(visit), mismatch))
    if model.hybrid:
        return HybridDraft(
            visit,
            rows,
            mismatch,
            proposal,
            model.calls[-1]["attempts"],
            hosted=isinstance(model, openrouter.RouterModel),
        )
    sources = {r["id"]: r for r in rows}
    facts = []
    for item in proposal.statements:
        fact = Context(dict(text=item.quote, speaker=item.speaker))
        refs = []
        for key in item.sources:
            source = sources.get(key, {})
            refs.append([key, source.get("version"), 0, len(item.quote), source.get("speaker")])
        fact.update(section=item.section, subject=item.subject, refs=refs, support="supported")
        facts.append(fact)

    projected = Extract(rows)
    policy = Propose(visit, projected, False, mismatch)
    issues = []
    if sorted(map(Encode, facts)) != sorted(map(Encode, projected)):
        issues.append("evidenceMismatch")
    diagnoses = [] if proposal.diagnosis == "REVIEW" else [proposal.diagnosis]
    lines = (
        []
        if proposal.procedure == "REVIEW"
        else [
            dict(
                code=proposal.procedure,
                basis=proposal.basis,
                units=1,
                modifiers=[],
                dxPointers=[1],
                chargeCents=12000,
                minutes=minutes if proposal.basis == "time" else None,
            )
        ]
    )
    hold = None if proposal.hold == "none" else proposal.hold
    if (
        diagnoses != policy["diagnoses"]
        or lines != policy["lines"]
        or hold != policy["hold"]
        or (not lines and proposal.basis != "review")
    ):
        issues.append("billingMismatch")
    billing = dict(
        diagnoses=diagnoses,
        lines=lines,
        hold=hold,
        evidence=[] if issues else policy["evidence"],
        warning=policy["warning"],
    )
    return dict(
        facts=facts,
        billing=billing,
        alert=False,
        reviewReasons=issues,
        model=llm.modelName,
        modelDigest=llm.modelDigest,
        promptDigest=Digest(llm.prompt),
        inputRefs=list(sources),
        attempts=model.calls[-1]["attempts"],
    )


def Draft(visit, reference=None, engine=Extract, *, model=None):
    rows, mismatch = Sources(visit)
    emergency = Urgent(rows)
    if not emergency and (not visit["complete"] or not any(r["speaker"] != "Chart" for r in rows)):
        raise ValueError("transcriptMissing")
    attempts = []
    if reference is not None:
        facts = Validate(reference, rows)
    elif emergency:
        facts = Validate(Extract(rows), rows)
    elif model is not None:
        return ModelDraft(visit, rows, mismatch, model)
    else:
        facts = Infer(rows, attempts, engine)
    return dict(
        facts=facts,
        billing=Propose(visit, facts, emergency, mismatch),
        alert=emergency,
        attempts=attempts,
        model="extractive-v1",
        inputRefs=[r["id"] for r in rows],
    )
