# ABOUTME: Builds a care episode from acute source encounters in local calendar time.
# ABOUTME: Tracks clinical work independently from quality evidence and claim outcome.
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

Day = date.fromisoformat


def DateOf(event):
    zone = ZoneInfo(event["zone"])
    start, end = (datetime.fromisoformat(event[k]) for k in ("start", "end"))
    if not start.tzinfo or not end.tzinfo or start > end:
        raise ValueError("invalidInterval")
    anchor = end if event["kind"] in ("inpatient", "observation") else start
    return anchor.astimezone(zone).date()


def Episode(events):
    candidates = {}
    try:
        for event in events:
            if event["kind"] not in ("emergency", "urgent", "inpatient", "observation"):
                continue
            if event.get("reason") not in ("233678006", "195967001") or event.get("invalidated"):
                continue
            if event["id"] in candidates and event != candidates[event["id"]]:
                return dict(reason="sourceConflict")
            candidates[event["id"]] = event
        ordered = sorted(candidates.values(), key=DateOf)
    except (ValueError, KeyError, TypeError, ZoneInfoNotFoundError):
        return dict(reason="invalidInterval")
    if not ordered:
        return dict(reason="noAcuteAsthma")
    if len({x["patientId"] for x in ordered}) > 1:
        return dict(reason="patientMismatch")
    group = [x for x in ordered if (DateOf(x) - DateOf(ordered[0])).days <= 30]
    if len({(e["start"], e["kind"]) for e in group}) != len(group):
        return dict(reason="possibleDuplicate")
    stays = [e for e in group if e["kind"] in ("inpatient", "observation")]
    if stays and len(stays) != len(group) and not all(e.get("prior") in candidates for e in stays):
        return dict(reason="mixedChain")
    anchor = (
        stays[-1]
        if stays
        else next(
            (e for e in group if e["kind"] == "emergency" and e.get("prior") == group[0]["id"]), group[0]
        )
    )
    return dict(anchor=anchor["id"], index=str(DateOf(anchor)), members=[x["id"] for x in group])


def Decide(
    visit,
    signed=False,
    *,
    asOf=None,
    outside=(),
    booking="open",
    exclusions=(),
    feed=True,
    identity=False,
    events=None,
):
    chart, payer = visit["chart"], visit["payer"]
    episode = Episode([chart] if events is None else events)
    if "reason" in episode:
        return dict(**episode, task="review", quality="review", eligibility="review", outreach=0)
    start = Day(episode["index"])
    due = start + timedelta(days=30)
    today = Day(asOf or visit["service"])
    eligibility, reason = "eligible", "verified"
    if not chart.get("birth") or identity:
        eligibility, reason = "review", "identity"
    else:
        birth = Day(chart["birth"])
        age = start.year - birth.year - ((start.month, start.day) < (birth.month, birth.day))
        if exclusions:
            eligibility, reason = "excluded", exclusions[0]
        elif not 5 <= age <= 64 or not date(2026, 1, 1) <= start <= date(2026, 12, 1):
            eligibility, reason = "excluded", "ageOrDate"
        elif payer.get("break"):
            eligibility, reason = "excluded", "enrollmentBreak"
        elif (
            not payer.get("start")
            or not payer.get("end")
            or Day(payer["start"]) > start
            or Day(payer["end"]) < due
            or today < due
            or not feed
        ):
            eligibility, reason = "pending", "awaitingCoverage"
    dates = [
        Day(v["date"])
        for v in outside
        if v.get("completed")
        and v.get("asthma")
        and v.get("kind") == "office"
        and v.get("patientId") == chart["patientId"]
    ]
    if signed:
        dates.append(Day(visit["service"]))
    completed = [d for d in dates if start < d <= today]
    matched = [d for d in completed if d <= due]
    task = (
        "scheduled"
        if booking == "scheduled"
        else "overdue"
        if today > start + timedelta(days=5)
        else "open"
    )
    if completed:
        task = "completed"
    if "death" in exclusions:
        task = "cancelled"
    elif "hospice" in exclusions or "cysticFibrosis" in exclusions or identity:
        task = "review"
    quality = (
        "matched"
        if matched
        else "missed"
        if today > due and feed and eligibility == "eligible"
        else "open"
    )
    if eligibility in ("excluded", "review"):
        quality = "inapplicable" if eligibility == "excluded" else "review"
    return dict(
        **episode,
        patientId=chart["patientId"],
        gapId="gap-" + episode["anchor"],
        rule="AAF-E-2026-demo",
        asOf=str(today),
        reason=reason,
        eligibility=eligibility,
        quality=quality,
        provisional=eligibility == "pending",
        task=task,
        target=[str(start + timedelta(days=d)) for d in (2, 5)],
        due=str(due),
        evidence=str(min(matched)) if matched else None,
        outreach=int(task in ("open", "overdue")),
    )
