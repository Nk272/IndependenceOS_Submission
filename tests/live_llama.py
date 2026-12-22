# ABOUTME: Verifies real local Llama responses and authorization at the ASGI boundary.
# ABOUTME: Keeps these live inference checks separate from offline and frozen evaluation results.
import json
import unittest

from app.llm import ClinicalNote, LocalModel, Proposal
from app.records import Load
from app.scribe import Draft, Propose, Extract
from test_clinic import BrowserContract


class Live(BrowserContract):
    def TestLocal(self):
        data = self.Step("draft", engine="llama")
        note = data["note"]
        self.assertEqual(note["model"], "llama3.2:latest")
        response = json.loads(note["attempts"][-1]["raw"])
        proposal = Proposal.model_validate_json(response["message"]["content"])
        self.assertEqual([x.quote for x in proposal.statements], [x["value"] for x in note["facts"]])
        self.assertEqual(proposal.diagnosis, next(iter(note["billing"]["diagnoses"]), "REVIEW"))
        self.assertEqual(
            proposal.procedure, next((x["code"] for x in note["billing"]["lines"]), "REVIEW")
        )
        self.assertIsNone(data["approval"])
        self.assertIsNone(data["claim"])
        if note["reviewReasons"]:
            denied = self.client.post(self.url, json=dict(action="sign", version=data["version"]))
            self.assertEqual(
                (denied.status_code, denied.json()), (409, {"detail": "modelReviewRequired"})
            )
        new = self.Step("amend", engine="rules")
        self.assertEqual(new["note"]["model"], "extractive-v1")
        self.assertEqual(new["revision"], 2)
        self.assertIsNone(new["signature"])

    def TestHybrid(self):
        state = self.Step("draft", engine="hybrid")
        note = state["note"]
        self.assertEqual(note["engine"], "hybrid")
        self.assertIsNone(state["approval"])
        self.assertIsNone(state["claim"])
        response = json.loads(note["attempts"][-1]["raw"])
        clinical = ClinicalNote.model_validate_json(response["message"]["content"])
        chosen = [item.source for item in clinical.statements if item.section != "omit"]
        self.assertEqual(chosen, [f["refs"][0][0] for f in note["facts"]])
        v = Load()["V01"]
        selected = [f for f in note["facts"] if f in Extract(v["sources"])]
        self.assertEqual(note["billing"], Propose(v, selected, False, False))
        if note["reviewReasons"]:
            rejected = self.client.post(self.url, json=dict(action="sign", version=state["version"]))
            self.assertEqual(
                (rejected.status_code, rejected.json()), (409, {"detail": "modelReviewRequired"})
            )
        else:
            self.assertIsNone(self.Step("sign")["approval"])
        revised = self.Step("amend", engine="rules")
        self.assertEqual(revised["revision"], 2)
        self.assertIsNone(revised["signature"])
        self.assertIsNone(revised["claim"])

    def TestMissingDiagnosis(self):
        v = Load()["V01"]
        v["sources"] = [dict(v["sources"][0], id="Z1", speaker="Child", text="My backpack feels heavy.")]
        note = Draft(v, model=LocalModel())
        self.assertEqual(Propose(v, Extract(v["sources"]), False, False)["hold"], "assessmentMissing")
        self.assertTrue(note["reviewReasons"] or note["billing"]["hold"] == "assessmentMissing")


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.TestSuite(Live(name) for name in ("TestLocal", "TestMissingDiagnosis", "TestHybrid"))
    )
    raise SystemExit(0 if result.wasSuccessful() else 1)
