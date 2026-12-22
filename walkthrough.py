# ABOUTME: Drives the working synthetic case with explicit simulated clinician actions.
# ABOUTME: Prints independent care, authorization and payer evidence without changing the demo.
from app.workflow import Clinic, Payment
from app.records import Load


def Walk():
    visit = Load()["V01"]
    key = visit["encounterId"]
    c = Clinic()
    try:
        state = c.Start(visit)
        print(visit["chart"]["name"], visit["service"], state["gap"])
        for item in state["checklist"]:
            print(item["topic"], item["question"])
        for action in ("draft", "sign", "approve"):
            state = c.Act(key, state["version"], action, "clinician")
            print(state["phase"], "outbox", c.db.execute("select count(*) from outbox").fetchone()[0])
            if action == "draft":
                for fact in state["note"]["facts"]:
                    print(fact["section"], fact["value"], fact["refs"])
                print(state["note"]["billing"])
        state = c.Send(key, state["version"])
        print(state["phase"], state["claim"]["ref"])
        state = c.Respond(key, Payment(state["claim"]["ref"]))
        state = c.Act(key, state["version"], "confirm", "clinician")
        print(state["gap"], state["claim"])
    finally:
        c.Close()


if __name__ == "__main__":
    Walk()
