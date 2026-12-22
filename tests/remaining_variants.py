# ABOUTME: Records remaining checks after the first failed assertion in S07, S08 and S10.
# ABOUTME: Reuses matching first drafts and calls Llama only on unseen S10 variants.
import json
from app.records import Load, Read
from app.llm import LocalModel
from app.scribe import Draft


def Remaining():
    run = Read("reports/llama/raw.json")
    if len(run["probes"]["S07"]["inference"]) != 2 or len(run["probes"]["S10"]["inference"]) != 1:
        raise ValueError("unexpected initial probe history")
    for key, field, target in [("V18", "time", "past"), ("V22", "certainty", "conditional")]:
        draft = run["visits"][key]["live"]["trace"][1]["note"]
        values = [f[field] for f in draft["facts"]]
        yield dict(
            probe="S07",
            firstDraft=key,
            field=field,
            target=target,
            observed=values,
            passed=target in values,
        )
    checked = run["visits"]["V01"]["live"]["trace"][0]["checklist"][2]["status"]
    yield dict(
        probe="S08",
        firstDraft="V01",
        field="status",
        target="unknown",
        observed=checked,
        passed=checked == "unknown",
    )
    v = Load()["V01"]
    for text in ("An acute flare in the ED.", "Possible mild persistent asthma."):
        model = LocalModel()
        note = Draft(dict(v, sources=[dict(v["sources"][0], text=text)]), model=model)
        hold = note["billing"]["hold"]
        yield dict(
            probe="S10",
            text=text,
            observed=hold,
            passed=hold == "assessmentMissing",
            target="assessmentMissing",
            verification=note["reviewReasons"],
            calls=model.calls,
        )


if __name__ == "__main__":
    print(json.dumps(list(Remaining()), indent=2))
