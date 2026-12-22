# ABOUTME: Checks the approved professional claim against clinical and payer evidence.
# ABOUTME: Reconciles a local payer ledger and preserves delayed or conflicting responses.
import re
from .records import Encode, Digest
from .scribe import Propose, Sources, Urgent, Validate


def Route(v):
    p = v["payer"]
    if (
        not p.get("start")
        or not p.get("end")
        or not p["start"] <= v["service"] <= p["end"]
        or p.get("break")
    ):
        return "coverageInactive"
    if p.get("verified") != v["service"]:
        return "verifyEligibility"
    if not p.get("member") or not all(
        re.fullmatch(r"[0-9]{10}", p.get(k) or "") for k in ("rendering", "billing")
    ):
        return "missingIdentifier"
    if not p.get("network") or not p.get("benefits"):
        return "benefitsReview"
    if p.get("primary") and not p.get("primaryDisposition"):
        return "primaryDisposition"
    if p.get("route") != "MolinaDirect":
        return "delegatedReview"
    if p.get("model") != "fee":
        return "encounterReporting"
    if p.get("auth") not in ("exempt", "approved"):
        return "authorizationRequired"


def Packet(v, state):
    note = state["note"]
    if note.get("reviewReasons"):
        raise ValueError("modelReviewRequired")
    if not state.get("signature") or state["signature"]["digest"] != Digest(note):
        raise ValueError("signatureRequired")
    if note["billing"]["hold"] or not note["billing"]["lines"] or not note["billing"]["diagnoses"]:
        raise ValueError(note["billing"]["hold"] or "missingCodes")
    if Route(v):
        raise ValueError(Route(v))
    p = v["payer"]
    return dict(
        patientId=v["chart"]["patientId"],
        subscriber=v["chart"]["name"],
        encounterId=v["encounterId"],
        member=p["member"],
        serviceDate=v["service"],
        pos="11",
        revision=state["revision"],
        noteDigest=Digest(note),
        route=p["route"],
        rendering=p["rendering"],
        billing=p["billing"],
        diagnoses=note["billing"]["diagnoses"],
        lines=note["billing"]["lines"],
        evidence=note["billing"]["evidence"],
        totalCents=12000,
        currency="USD",
        kind="original",
        payerDigest=Digest(p),
    )


def Check(v, state, packet):
    approval = state.get("approval")
    if not approval or approval["by"] != "clinician" or state["signature"]["by"] != "clinician":
        raise ValueError("approvalRequired")
    expected = Packet(v, state)
    for key in expected:
        if Encode(packet.get(key)) != Encode(expected[key]):
            raise ValueError("changed:" + key)
    if Digest(packet) != approval["digest"] or packet != expected:
        raise ValueError("snapshotMismatch")
    rows, mismatch = Sources(v)
    facts = Validate(state["note"]["facts"], rows)
    if Propose(v, facts, Urgent(rows), mismatch) != state["note"]["billing"]:
        raise ValueError("sourceMismatch")


def Receipt(payer, key, packet=None):
    if packet is not None:
        payer.execute("insert or ignore into receipt values(?,?)", (key, Encode(packet)))
    row = payer.execute("select packet from receipt where requestKey=?", (key,)).fetchone()
    if row and packet is not None and row[0] != Encode(packet):
        raise ValueError("keyConflict")
    return "PAY-" + key[:14] if row else None


def Outcome(claim, event):
    if not claim.get("ref") or claim["ref"] != event.get("ref"):
        return "parked"
    kind = event["kind"]
    if kind == "pending" and claim["status"] not in ("accepted", "pending"):
        return "late"
    if kind == "reversal":
        if claim.get("reversed"):
            return "duplicate"
        if not claim.get("posted"):
            return "parked"
        claim.update(reversed=True, balance=0, status="reversed", review="linkedCorrection")
        return "applied"
    if kind == "void":
        if claim.get("status") == "void":
            return "duplicate"
        claim.update(status="void", review="linkedCorrection", voidOf=claim["ref"])
        return "applied"
    if kind == "remit":
        if claim.get("posted"):
            return "duplicate" if claim["posted"] == event else "conflict"
        paid, adjustment = event["paid"], event["adjustment"]
        if (
            not all(type(x) is int and x >= 0 for x in (paid, adjustment, event["deposit"]))
            or paid + adjustment != claim["amount"]
            or event["deposit"] != paid
        ):
            claim.update(status="unbalanced", review="reconcile")
            return "held"
        claim.update(posted=event, status="settled", balance=paid, family=0, review=None)
        return "applied"
    if claim.get("posted"):
        return "late"
    reviews = {
        "999": "repairFormat",
        "277CA": "repairClaim",
        "denied": "dispute",
        "downcoded": "reviewLevel",
        "pending": None,
    }
    if kind not in reviews:
        raise ValueError("unknownOutcome")
    claim.update(status=kind, review=reviews[kind], reason=event.get("reason"))
    return "applied"


def Poll(claim, days, filing=None):
    if days > 7 and claim["status"] in ("accepted", "pending"):
        claim.update(review="queryAndEscalate", filing=filing)
        return "statusInquiry"
    return "wait"


def Receive(db, stream, seq, eventId, body):
    payload = Encode(body)
    prior = db.execute("select stream,seq,payload from inbox where id=?", (eventId,)).fetchone()
    if prior:
        if prior == (stream, seq, payload):
            return "duplicate"
        db.execute("insert into quarantine values(?,?)", (eventId, Digest(body)))
        return "conflict"
    if seq < 1 or db.execute("select 1 from inbox where stream=? and seq=?", (stream, seq)).fetchone():
        db.execute("insert into quarantine values(?,?)", (eventId, Digest(body)))
        return "conflict"
    db.execute("insert into inbox values(?,?,?,?,0)", (eventId, stream, seq, payload))
    cursor = db.execute("select count(*) from inbox where stream=? and applied=1", (stream,)).fetchone()[
        0
    ]
    if cursor + 1 != seq:
        return "parked"
    while db.execute(
        "update inbox set applied=1 where stream=? and seq=?", (stream, cursor + 1)
    ).rowcount:
        cursor += 1
    return "applied"
