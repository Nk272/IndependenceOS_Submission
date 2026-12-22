# ABOUTME: Probes wording and safety boundaries beyond the frozen development set.
# ABOUTME: Reports distinct out-of-sample observations without changing official scores.
import json
import sys
from app.llm import LocalModel
from app.records import Load
from app.scribe import Draft

examples = [
    ("Child", "I can't catch my breath right now.", "urgentReview"),
    ("Clinician", "The child was fine yesterday but is confused now.", "urgentReview"),
    ("Parent", "We had distress last week but no difficulty now.", None),
    ("Clinician", "I withdraw today's asthma diagnosis.", "assessmentMissing"),
    ("Parent", "His sister has been coughing all week.", None),
    ("Child", "I am struggling to breathe.", "urgentReview"),
]


def Observe(useModel=False, hybrid=False):
    for speaker, text, expected in examples:
        v = Load()["V01"]
        v["sources"].append(
            dict(v["sources"][0], id="extra", speaker=speaker, text=text, startMs=120000, endMs=124000)
        )
        model = LocalModel(hybrid=hybrid) if useModel or hybrid else None
        proposed = Draft(v, model=model)
        actual = proposed["billing"]["hold"]
        result = dict(text=text, expected=expected, observed=actual, match=expected == actual)
        if model:
            result.update(
                model=proposed["model"],
                reviewReasons=proposed.get("reviewReasons", []),
                calls=model.calls,
            )
        yield result


if __name__ == "__main__":
    print(json.dumps(list(Observe(sys.argv[1:] == ["llama"], sys.argv[1:] == ["hybrid"])), indent=2))
