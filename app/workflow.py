# ABOUTME: Coordinates Guardian, Scribe and RCM through serialized SQLite transactions.
# ABOUTME: Binds explicit review decisions to exact revisions and reconciles uncertain delivery.
import json
import sqlite3
import time
from datetime import timedelta
from pathlib import Path
from . import guardian, scribe, rcm
from .records import Digest, Encode


class Clinic:
    def __init__(self, path=":memory:", payerPath=":memory:"):
        self.db = sqlite3.connect(path, timeout=10, check_same_thread=False)
        self.db.execute("pragma foreign_keys=on")
        self.db.executescript(Path("app/schema.sql").read_text())
        self.payer = sqlite3.connect(payerPath, timeout=10, check_same_thread=False)
        self.payer.execute("create table if not exists receipt(requestKey text primary key,packet text)")

    def Close(self):
        self.db.close()
        self.payer.close()

    def Find(self, key):
        row = self.db.execute("select source,state from visit where id=?", (key,)).fetchone()
        if not row:
            raise ValueError("unknownVisit")
        return tuple(json.loads(x) for x in row)

    def History(self, key):
        return [
            dict(version=v, event=e, actor=a, created=t)
            for v, e, a, t in self.db.execute(
                "select version,event,actor,created from history where visitId=? order by version",
                (key,),
            )
        ]

    def Save(self, key, v, s, event, actor):
        s["version"] += 1
        self.db.execute("update visit set state=?,source=? where id=?", (Encode(s), Encode(v), key))
        self.db.execute(
            "insert into history(visitId,version,event,actor,snapshot) values(?,?,?,?,?)",
            (key, s["version"], event, actor, Encode(dict(visit=v, state=s))),
        )
        status = rcm.Receive(
            self.db,
            key,
            s["version"],
            key + "-" + str(s["version"]),
            dict(
                schema=1,
                event=event,
                patientId=v["chart"]["patientId"],
                gapId=s["gap"].get("gapId"),
                revision=s["revision"],
                stateDigest=Digest(s),
            ),
        )
        if status != "applied":
            raise ValueError("eventConflict")
        return s

    def Start(self, v):
        key = v["encounterId"]
        rows, mismatch = scribe.Sources(v)
        v = dict(v, sources=rows, quarantine=mismatch)
        gap = guardian.Decide(v)
        if "anchor" not in gap:
            raise ValueError(gap["reason"])
        state = dict(
            gap=gap,
            checklist=scribe.Checklist(gap),
            version=0,
            revision=0,
            note=None,
            signature=None,
            approval=None,
            claim=None,
            phase="prepare",
        )
        with self.db:
            added = self.db.execute(
                "insert or ignore into visit values(?,?,?,?)",
                (key, v["chart"]["patientId"], Encode(v), Encode(state)),
            ).rowcount
            if added:
                return self.Save(key, v, state, "BriefPrepared", "guardian")
            saved, current = self.Find(key)
            if saved["chart"] != v["chart"]:
                raise ValueError("identityConflict")
            return current

    def Reassess(self, key, version, **updates):
        allowed = {"events", "outside", "feed", "asOf", "booking", "exclusions"}
        if updates.keys() - allowed:
            raise ValueError("unknownEvidence")
        with self.db:
            self.db.execute("begin immediate")
            v, s = self.Find(key)
            if version != s["version"]:
                raise ValueError("staleRevision")
            prior = s["gap"]
            review = dict(s.get("review", {}), **updates)
            if any(
                e["patientId"] != v["chart"]["patientId"]
                for name in ("events", "outside")
                for e in review.get(name, [])
            ):
                raise ValueError("patientMismatch")
            if s.get("review") == review:
                return s
            gap = guardian.Decide(v, signed=bool(s["signature"]), identity=v["quarantine"], **review)
            changed = gap.get("anchor") != prior.get("anchor")
            if changed:
                s["withdrawn"] = prior.get("gapId")
                s["checklist"] = scribe.Checklist(gap) if gap.get("anchor") else []
            if s["claim"]:
                gap["financial"] = s["claim"]["status"]
            s.update(review=review, gap=gap)
            return self.Save(key, v, s, "BriefWithdrawn" if changed else "GapReassessed", "guardian")

    def Act(
        self,
        key,
        version,
        action,
        actor="viewer",
        *,
        reference=None,
        minutes=None,
        planReviewed=False,
        model=None,
    ):
        if actor != "clinician":
            raise ValueError("unauthorized")
        with self.db:
            inferOutsideWrite = action in ("draft", "amend") and model is not None
            if not inferOutsideWrite:
                self.db.execute("begin immediate")
            v, s = self.Find(key)
            if version != s["version"]:
                raise ValueError("staleRevision")
            note = s["note"]
            if action in ("draft", "amend", "sign", "approve") and (
                not s["gap"].get("anchor")
                or s["gap"]["task"] == "cancelled"
                or (s["gap"]["task"] == "completed" and not note)
            ):
                raise ValueError("briefUnavailable")
            event = action
            if action in ("draft", "amend"):
                if (action == "draft") != (note is None):
                    raise ValueError("invalidTransition")
                if action == "amend":
                    if s["claim"] and s["claim"]["status"] in ("sending", "unknown"):
                        raise ValueError("resolveDeliveryFirst")
                    if planReviewed:
                        sentence = "We reviewed the written action plan."
                        if any(
                            r["text"] == sentence and r["speaker"] == "Clinician" for r in v["sources"]
                        ):
                            raise ValueError("planAlreadyRecorded")
                        start = max(r["endMs"] for r in v["sources"])
                        v["sources"].append(
                            dict(
                                id="amend-" + str(s["revision"] + 1),
                                speaker="Clinician",
                                patientId=v["chart"]["patientId"],
                                encounterId=key,
                                version=1,
                                text=sentence,
                                recordedOn=v["service"],
                                author=actor,
                                startMs=start,
                                endMs=start + 1,
                            )
                        )
                    if minutes is not None:
                        if type(minutes) is not int or not 1 <= minutes <= 120:
                            raise ValueError("invalidTime")
                        v.update(minutes=minutes, attested=True, timeAuthor=actor)
                    if s["claim"] and s["claim"]["status"] != "ready":
                        s["claim"]["review"] = "linkedCorrection"
                    else:
                        s["claim"] = None
                proposed = scribe.Draft(v, reference, model=model)
                if inferOutsideWrite:
                    self.db.execute("begin immediate")
                    if self.Find(key)[1]["version"] != version:
                        raise ValueError("staleRevision")
                if action == "amend":
                    self.db.execute("delete from outbox where visitId=? and status='ready'", (key,))
                s.update(
                    note=proposed,
                    phase="alert" if proposed["alert"] else "draft",
                    revision=s["revision"] + 1,
                    signature=None,
                    approval=None,
                )
                if v["quarantine"]:
                    s["gap"] = guardian.Decide(v, identity=True)
                event = "PacketRevoked" if action == "amend" else "DraftPrepared"
            elif action == "reject" and note and not s["claim"]:
                s.update(phase="rejected", signature=None, approval=None)
            elif action == "sign" and s["phase"] == "draft":
                if note.get("reviewReasons"):
                    raise ValueError("modelReviewRequired")
                if note["billing"]["hold"] in ("urgentReview", "assessmentMissing", "patientMismatch"):
                    raise ValueError(note["billing"]["hold"])
                scribe.Validate(note["facts"], v["sources"])
                s.update(
                    signature=dict(by=actor, digest=Digest(note)),
                    phase="signed",
                    gap=guardian.Decide(v, signed=True, **s.get("review", {})),
                )
                event = "EncounterSigned"
            elif action == "approve" and s["phase"] == "signed" and not s["claim"]:
                packet = rcm.Packet(v, s)
                s["approval"] = dict(digest=Digest(packet), by=actor, revision=s["revision"])
                rcm.Check(v, s, packet)
                requestKey = Digest([key, "original"])
                s.update(
                    phase="approved",
                    claim=dict(
                        status="ready",
                        amount=packet["totalCents"],
                        submitted=packet["lines"][0]["code"],
                        requestKey=requestKey,
                    ),
                )
                self.db.execute(
                    "insert into outbox values(?,?,?,'ready',0)", (key, requestKey, Encode(packet))
                )
                event = "PacketApproved"
            elif action == "confirm" and s["signature"]:
                asOf = guardian.Day(s["gap"]["due"]) + timedelta(days=1)
                asOf = max(asOf, guardian.Day(v["service"]))
                s["gap"] = guardian.Decide(v, signed=True, **dict(s.get("review", {}), asOf=str(asOf)))
                if s["claim"]:
                    s["gap"]["financial"] = s["claim"]["status"]
                event = "CoverageConfirmed"
            elif action == "disposition" and s["phase"] == "alert":
                s["phase"] = "urgentReferral"
                event = "UrgentReviewAcknowledged"
            else:
                raise ValueError("invalidTransition")
            return self.Save(key, v, s, event, actor)

    def Send(self, key, version, *, loseReply=False, now=None):
        now = int(time.time()) if now is None else now
        with self.db:
            self.db.execute("begin immediate")
            v, s = self.Find(key)
            if version != s["version"] or not s["approval"]:
                raise ValueError("staleOrUnapproved")
            request, payload, status, lease = self.db.execute(
                "select requestKey,packet,status,lease from outbox where visitId=?", (key,)
            ).fetchone()
            packet = json.loads(payload)
            if status == "ready" and s["gap"].get("task") in ("review", "cancelled"):
                raise ValueError("briefUnavailable")
            rcm.Check(v, s, packet)
            if status == "accepted":
                return s
            if status == "sending" and lease > now:
                raise ValueError("reserved")
            if status == "ready":
                self.db.execute(
                    "update outbox set status='sending',lease=? where visitId=?", (now + 30, key)
                )
                s["claim"]["status"] = "sending"
                self.Save(key, v, s, "SubmissionReserved", "rcm")
        with self.db:
            self.db.execute("begin immediate")
            v, s = self.Find(key)
            rcm.Check(v, s, packet)
            if s["claim"]["status"] not in ("sending", "unknown"):
                return s
            with self.payer:
                ref = rcm.Receipt(self.payer, request, packet if status == "ready" else None)
            if loseReply or not ref:
                state = "unknown"
                s["claim"].update(status=state, review="statusInquiry")
            else:
                state = "accepted"
                s["claim"].update(status=state, ref=ref, review=None)
            self.db.execute("update outbox set status=? where visitId=?", (state, key))
            s.update(phase=state)
            s["gap"]["financial"] = state
            return self.Save(key, v, s, "ClaimOutcome", "rcm")

    def Respond(self, key, event, version=None):
        with self.db:
            self.db.execute("begin immediate")
            v, s = self.Find(key)
            if version is not None and version != s["version"]:
                raise ValueError("staleRevision")
            claim = s["claim"]
            if not claim:
                raise ValueError("claimMissing")
            result = rcm.Outcome(claim, event)
            if result in ("parked", "conflict"):
                self.db.execute("insert into quarantine values(?,?)", (event.get("ref"), Digest(event)))
            if result == "applied" and event["kind"] in ("remit", "reversal"):
                cents = event["paid"] if event["kind"] == "remit" else -claim["posted"]["paid"]
                self.db.execute(
                    "insert into journal values(?,?,?)", (event["ref"], event["kind"], cents)
                )
            s["gap"]["financial"] = claim["status"]
            s["phase"] = claim["status"] if s["approval"] else s["phase"]
            s["response"] = dict(result=result, event=event)
            return self.Save(key, v, s, "PayerResponse." + result, "rcm")


def Payment(ref):
    return dict(kind="remit", ref=ref, paid=8500, adjustment=3500, deposit=8500)
