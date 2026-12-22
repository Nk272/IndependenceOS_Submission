# ABOUTME: Selects distinct synthetic children at a documented asthma ED discharge.
# ABOUTME: Freezes a minimum chart projection and records source export provenance.
import csv
import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

root = Path(".runtime/full/output/csv")
zone = ZoneInfo("America/Los_Angeles")


def Digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def Rows(name):
    with (root / name).open(encoding="utf-8-sig") as source:
        yield from csv.DictReader(source)


def Select():
    patients = {p["Id"]: p for p in Rows("patients.csv")}
    selected = {}
    for event in sorted(Rows("encounters.csv"), key=lambda e: e["START"]):
        if event["CODE"] != "183478001" or event["ENCOUNTERCLASS"] != "emergency":
            continue
        patient = patients[event["PATIENT"]]
        index = datetime.fromisoformat(event["START"]).astimezone(zone).date()
        birth = date.fromisoformat(patient["BIRTHDATE"])
        age = index.year - birth.year - ((index.month, index.day) < (birth.month, birth.day))
        if not (date(2026, 1, 1) <= index <= date(2026, 11, 29) and 6 <= age <= 11):
            continue
        if (
            patient["DEATHDATE"]
            or not event["STOP"]
            or "asthma" not in event["REASONDESCRIPTION"].lower()
        ):
            continue
        selected.setdefault(
            patient["Id"],
            dict(
                patientId=patient["Id"],
                birth=patient["BIRTHDATE"],
                name=re.sub(r"\d+", "", patient["FIRST"] + " " + patient["LAST"]),
                age=age,
                id=event["Id"],
                start=event["START"],
                end=event["STOP"],
                kind="emergency",
                code=event["CODE"],
                reason=event["REASONCODE"],
                diagnosis=event["REASONDESCRIPTION"],
                zone=zone.key,
                index=str(index),
                provider=event["PROVIDER"],
            ),
        )
    candidates = sorted(
        selected.values(),
        key=lambda x: (
            abs(x["age"] - 9),
            abs((date.fromisoformat(x["index"]) - date(2026, 8, 1)).days),
            x["id"],
        ),
    )
    print(len(candidates), "distinct eligible children", {x["reason"] for x in candidates})
    if len(candidates) < 30:
        raise ValueError("Expand cohort before selection")
    charts = Path("data/charts.json")
    charts.write_text(json.dumps(candidates[:30], indent=2, ensure_ascii=False))
    manifest = dict(
        generator="Synthea 4.0.0",
        java="Temurin 21.0.13.1",
        seed=42,
        args="-s 42 -cs 42 -r 20261231 -E 20261231 -p 36000 -a 7-11 -m asthma --generate.thread_pool_size=4 --exporter.csv.export=true --exporter.csv.included_files=patients.csv,encounters.csv --exporter.years_of_history=2 --exporter.fhir.export=false --exporter.hospital.fhir.export=false --exporter.practitioner.fhir.export=false --generate.log_patients.detail=none California",
        jar=Digest(Path(".runtime/engine.jar")),
        zone="UTC",
        export={p.name: Digest(p) for p in root.glob("*.csv")},
        projection=Digest(charts),
        selection="ED snapshot only, first qualifying visit per child, ranked by proximity to example age/date. Home disposition and all subsequent events are scenario assumptions.",
        eligible=len(candidates),
        pilot="6000 insufficient, expanded to 36000",
    )
    Path("data/manifest.json").write_text(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    Select()
