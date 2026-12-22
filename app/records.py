# ABOUTME: Restricts the local EHR adapter to frozen synthetic charts and visits.
# ABOUTME: Checks file provenance and visit identity before the clinical workflow.
import json
from hashlib import sha256
from pathlib import Path


def Encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def Digest(value):
    return sha256(Encode(value).encode()).hexdigest()


def Read(name):
    return json.loads(Path(name).read_text())


def Load(manifest=None):
    manifest = Read("data/manifest.json") if manifest is None else manifest
    lock = Read("evals/lock.json")
    if manifest != Read("data/manifest.json") or not manifest.get("export"):
        raise ValueError("untrustedManifest")
    for name in ("data/visits.json", "data/charts.json", "data/manifest.json"):
        if sha256(Path(name).read_bytes()).hexdigest() != lock[name]:
            raise ValueError("untrustedProjection")
    visits = Read("data/visits.json")
    if [v["chart"] for v in visits.values()] != Read("data/charts.json"):
        raise ValueError("untrustedChart")
    return visits
