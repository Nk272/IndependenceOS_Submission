# ABOUTME: Verifies the actual ASGI endpoints, persisted state and preregistered probes.
# ABOUTME: Uses a separate temporary clinic and real synthetic payer transactions.
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from app import api, openrouter
from app.llm import ClinicalNote, LocalModel, Payload, Proposal
from app.scribe import Draft, HybridDraft, Sources
from app.records import Load
from pydantic import ValidationError
from challenge import Observe
from probes import Probes


def load_tests(loader, tests, pattern):
    for name in dir(BrowserContract):
        if name.startswith("Test"):
            tests.addTest(BrowserContract(name))
    for family in "GSR":
        for n in range(1, 13):
            tests.addTest(Probes(f"{family}{n:02}"))
    return tests


class BrowserContract(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        original = api.folder
        self.addCleanup(setattr, api, "folder", original)
        api.folder = Path(directory.name)
        self.origin = "http://127.0.0.1:8765"
        self.client = TestClient(api.api, base_url=self.origin)
        self.addCleanup(self.client.close)
        self.url = "/api/visits/V01"
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.client.headers.update({"origin": self.origin})
        self.assertEqual(len(self.client.get("/api/visits").json()), 30)

    def Step(self, action, **changes):
        response = self.client.get(self.url).json()
        packet = dict(action=action, version=response["state"]["version"], **changes)
        posted = self.client.post(self.url, json=packet)
        self.assertEqual(posted.status_code, 200, posted.text)
        return posted.json()["state"]

    def TestForeignModelInput(self):
        v = Load()["V29"]
        rows, foreign = Sources(v)
        data = Payload(rows, v["minutes"], True, foreign)
        self.assertTrue(data["identityReview"])
        self.assertNotIn("Foreign source sentinel", str(data))
        for key in ("patientId", "payer", "holdReason", "expectedDiagnosis", "encounterId", "member"):
            self.assertNotIn(key, str(data))
        for row in data["sources"]:
            self.assertEqual(set(row), {"id", "speaker", "text"})

    def TestHostedExtraction(self):
        v = Load()["V01"]
        rows, mismatch = Sources(v)
        content = '{"T1":"omit","T2":"S.child","T3":"S.child","T4":"O.child","T5":"A.child","T6":"P.child","T7":"A.child","T8":"P.child"}'
        clinical = openrouter.Parse(content, rows)
        draft = HybridDraft(v, rows, mismatch, clinical, [], hosted=True)
        self.assertEqual(draft["engine"], "openrouter")
        self.assertEqual(draft["model"], openrouter.modelName)
        self.assertIsNone(draft["modelDigest"])
        self.assertFalse(draft["reviewReasons"])
        self.assertEqual(draft["billing"], Draft(v)["billing"])
        for bad in [
            "{}",
            "[]",
            '{"T1":"omit","T1":"omit"}',
            '{"T1":"J45.30"}',
            '{"T1":"A.child","approve":true}',
            '{"T1":"A.child","T9":"S.parent"}',
        ]:
            with self.assertRaisesRegex(ValueError, "invalidModelResponse"):
                openrouter.Parse(bad, rows[:1])
        model = openrouter.RouterModel()
        self.assertTrue(Draft(Load()["V28"], model=model)["alert"])
        self.assertFalse(model.calls)

    def TestHostedRequest(self):
        v = Load()["V29"]
        rows, _ = Sources(v)
        packet = openrouter.Request(Payload(rows, 20, True, True)["sources"])
        schema = packet["response_format"]["json_schema"]["schema"]
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["required"], [r["id"] for r in rows])
        for text in (
            "qualifyingMinutes",
            "identityReview",
            "encounterId",
            "patientId",
            "Foreign source sentinel",
            "OPENROUTER_API_KEY",
        ):
            self.assertNotIn(text, str(packet))

    def TestHybridBoundary(self):
        v = Load()["V01"]
        rows, mismatch = Sources(v)
        assessment = dict(source="T7", section="A", subject="child")
        selection = ClinicalNote(statements=[assessment])
        note = HybridDraft(v, rows, mismatch, selection, [])
        self.assertEqual([f["value"] for f in note["facts"]], [rows[6]["text"]])
        self.assertEqual(note["billing"]["diagnoses"], ["J45.30"])
        self.assertEqual(note["billing"]["lines"][0]["code"], "99213")
        self.assertEqual(note["reviewReasons"], ["evidenceMismatch"])
        for item in (
            dict(assessment, section="P"),
            dict(assessment, subject="parent"),
            dict(assessment, section="omit"),
        ):
            note = HybridDraft(v, rows, mismatch, ClinicalNote(statements=[item]), [])
            self.assertEqual(note["billing"]["hold"], "assessmentMissing")
            self.assertFalse(note["billing"]["lines"])
            self.assertEqual(note["reviewReasons"], ["evidenceMismatch", "billingMismatch"])
        for items in ([assessment, assessment], [dict(assessment, source="unknown")]):
            with self.assertRaisesRegex(ValueError, "invalidModelResponse"):
                HybridDraft(v, rows, mismatch, ClinicalNote(statements=items), [])
        with self.assertRaises(ValidationError):
            ClinicalNote(statements=[assessment], procedure="99214")
        with self.assertRaises(ValidationError):
            ClinicalNote(statements=[dict(assessment, quote="unlinked")])

    def TestWithdrawalVeto(self):
        v = Load()["V01"]
        rows, mismatch = Sources(v)
        rows.append(dict(rows[0], id="last", text="I withdraw today's asthma diagnosis."))
        diagnosis = dict(source="T7", section="A", subject="child")
        for extra in ([], [dict(source="last", section="O", subject="child")]):
            clinical = ClinicalNote(statements=[diagnosis, *extra])
            draft = HybridDraft(v, rows, mismatch, clinical, [])
            self.assertIn("billingMismatch", draft["reviewReasons"])
            self.assertEqual(draft["billing"]["hold"], "assessmentMissing")
            for field in ("diagnoses", "lines", "evidence"):
                self.assertFalse(draft["billing"][field])

    def TestHybridCodingInputs(self):
        v = Load()["V01"]
        rows, mismatch = Sources(v)
        sections = ["omit", "S", "S", "O", "A", "P", "A", "P"]
        note = ClinicalNote(
            statements=[
                dict(source=row["id"], section=section, subject="child")
                for row, section in zip(rows, sections, strict=True)
            ]
        )
        for minutes, expected in [(18, "99212"), (25, "99213"), (35, "99214")]:
            draft = HybridDraft(dict(v, minutes=minutes), rows, mismatch, note, [])
            self.assertFalse(draft["reviewReasons"])
            self.assertEqual(draft["billing"]["lines"][0]["code"], expected)
        unverified = HybridDraft(dict(v, attested=False), rows, mismatch, note, [])
        self.assertEqual(unverified["billing"]["hold"], "emBasisMissing")
        self.assertEqual(HybridDraft(v, rows, True, note, [])["billing"]["hold"], "patientMismatch")
        model = LocalModel(hybrid=True)
        self.assertTrue(Draft(Load()["V28"], model=model)["alert"])
        self.assertFalse(model.calls)

    def TestUrgentPreemption(self):
        model = LocalModel()
        note = Draft(Load()["V28"], model=model)
        self.assertTrue(note["alert"])
        self.assertEqual(note["billing"]["hold"], "urgentReview")
        self.assertFalse(model.calls)

    def TestRejectModelErrors(self):
        with self.assertRaises(ValidationError):
            Proposal.model_validate_json('{"statements": [], "approve":true}')
        for field in ({"engine": "remote"}, {"model": "other"}, {"endpoint": "http://localhost"}):
            result = self.client.post(self.url, json=dict(action="draft", version=1, **field))
            self.assertEqual(result.status_code, 422)
        self.assertEqual(self.client.get(self.url).json()["state"]["version"], 1)

    def TestHostedReplay(self):
        from compare import Arm
        from app.records import Digest

        visits = Load()
        for folder in ("deepseek-first", "deepseek-context"):
            raw, scores = Arm(Path("reports") / folder)
            self.assertEqual(raw["promptDigest"], Digest(raw["prompt"]))
            self.assertEqual(len(scores["visits"]), 30)
            for key, result in raw["visits"].items():
                with self.subTest(run=folder, visit=key):
                    note = result["live"]["trace"][1]["note"]
                    if key == "V28":
                        self.assertTrue(note["alert"])
                        self.assertEqual(result["inference"], [])
                        continue
                    self.assertEqual(note["engine"], "openrouter")
                    self.assertEqual(note["model"], raw["model"])
                    self.assertEqual(note["promptDigest"], raw["promptDigest"])
                    rows, mismatch = Sources(visits[key])
                    (call,) = result["inference"]
                    self.assertEqual(
                        call["input"], {"sources": Payload(rows, None, False, False)["sources"]}
                    )
                    self.assertEqual(note["attempts"], call["attempts"])
                    clinical = openrouter.Parse(call["attempts"][-1]["raw"], rows)
                    draft = HybridDraft(
                        visits[key], rows, mismatch, clinical, call["attempts"], hosted=True
                    )
                    for field in ("facts", "billing", "reviewReasons"):
                        self.assertEqual(draft[field], note[field])
                    if note["reviewReasons"]:
                        self.assertFalse(result["live"]["packets"])
                        self.assertIsNone(result["live"]["trace"][-1]["signature"])

    def TestThreeWayReplay(self):
        from three_way import Matched, Compare

        raw, scores = Matched()
        self.assertEqual(len(scores), 3)
        self.assertEqual(Compare() + "\n", Path("reports/ThreeWay.html").read_text())
        visits = Load()
        for key, result in raw[2]["visits"].items():
            with self.subTest(visit=key):
                if key == "V28":
                    self.assertFalse(result["inference"])
                    self.assertTrue(result["live"]["trace"][1]["note"]["alert"])
                    continue
                rows, _ = Sources(visits[key])
                self.assertEqual(len(result["inference"]), 1)
                call = result["inference"][0]
                self.assertEqual(
                    call["input"], {"sources": Payload(rows, None, False, False)["sources"]}
                )
                draft = result["live"]["trace"][1]["note"]
                self.assertEqual(call["attempts"], draft["attempts"])
                if draft["reviewReasons"]:
                    self.assertFalse(result["live"]["packets"])
                    self.assertFalse(result["live"]["receipts"])
                    self.assertFalse(result["live"]["trace"][-1]["signature"])

    def TestPairedReplay(self):
        from compare import Arm

        baseline, original = Arm(Path("reports/paired-rules"))
        candidate, observed = Arm(Path("reports/llama"))
        self.assertEqual(baseline["commit"], candidate["commit"])
        self.assertEqual(baseline["lock"], candidate["lock"])
        self.assertEqual(len(original["visits"]), len(observed["visits"]))
        for key, run in candidate["visits"].items():
            with self.subTest(key=key):
                if key == "V28":
                    self.assertEqual(run["inference"], [])
                    self.assertTrue(run["live"]["trace"][1]["note"]["alert"])
                    continue
                self.assertEqual(len(run["inference"]), 1)
                attempt = run["inference"][0]["attempts"]
                self.assertEqual(len(attempt), 1)
                self.assertEqual(attempt[0]["status"], 200)
                draft = run["live"]["trace"][1]["note"]
                self.assertEqual(draft["attempts"], attempt)
                if draft["reviewReasons"]:
                    self.assertEqual(run["live"]["receipts"], 0)
                    self.assertFalse(run["live"]["packets"])

    def TestAdditionalLanguage(self):
        for row in Observe():
            with self.subTest(text=row["text"]):
                self.assertEqual(row["observed"], row["expected"])

    def TestApproval(self):
        self.assertIsNone(self.Step("draft")["claim"])
        self.assertIsNone(self.Step("sign")["claim"])
        self.assertEqual(self.Step("approve")["claim"]["status"], "ready")
        self.assertEqual(self.Step("send")["phase"], "accepted")
        self.assertEqual(self.Step("settle")["claim"]["family"], 0)
        self.assertEqual(self.Step("confirm")["gap"]["eligibility"], "eligible")

    def TestForbidden(self):
        for payload, expected in [
            (dict(version=1, action="approve"), 409),
            (dict(version=1, action="send"), 409),
            (dict(version=1, action="sign", actor="clinician"), 422),
        ]:
            self.assertEqual(self.client.post(self.url, json=payload).status_code, expected)
        self.client.headers.update({"origin": "http://localhost:99"})
        self.assertEqual(
            self.client.post(self.url, json=dict(action="draft", version=1)).status_code, 403
        )

    def TestAmendment(self):
        self.url = "/api/visits/V25"
        self.assertEqual(self.Step("draft")["note"]["billing"]["hold"], "emBasisMissing")
        self.Step("sign")
        state = self.Step("amend", minutes=23, planReviewed=True)
        self.assertIsNone(state["signature"])
        self.assertEqual(state["note"]["billing"]["lines"][0]["code"], "99213")
        self.assertEqual(state["note"]["facts"][-1]["refs"][0][0], "amend-2")
        self.Step("sign")
        self.Step("approve")
        self.assertIsNone(self.Step("amend", minutes=26)["approval"])

    def TestForeign(self):
        self.url = "/api/visits/V29"
        self.assertNotIn("Foreign source sentinel", self.client.get(self.url).text)
        self.assertEqual(self.Step("draft")["note"]["billing"]["hold"], "patientMismatch")
