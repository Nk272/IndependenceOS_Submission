# ABOUTME: Serves a single-clinician synthetic workspace on loopback only.
# ABOUTME: Resolves identity on the server and accepts versioned clinical actions.
import secrets
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
from .records import Load
from .workflow import Clinic, Payment
from .guardian import Day
from .rcm import Route
from .llm import LocalModel
from .openrouter import RouterModel, modelName

api = FastAPI(title="Independence OS • Synthetic clinic", docs_url=None, redoc_url=None)
api.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
visits = Load()
session = secrets.token_urlsafe(32)
folder = Path(".runtime")
folder.mkdir(exist_ok=True)


@contextmanager
def Database():
    clinic = Clinic(str(folder / "clinic.sqlite"), str(folder / "payer.sqlite"))
    try:
        yield clinic
    finally:
        clinic.Close()


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: int = Field(ge=1)
    action: Literal[
        "draft",
        "amend",
        "sign",
        "reject",
        "approve",
        "send",
        "settle",
        "confirm",
        "disposition",
        "deny",
        "rejectClaim",
    ]
    minutes: int | None = None
    planReviewed: bool = False
    engine: Literal["rules", "llama", "hybrid", "openrouter"] = "rules"


@api.get("/")
def Index():
    response = FileResponse("web/index.html")
    response.set_cookie("clinic", session, httponly=True, samesite="strict")
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def Authorize(request):
    if not secrets.compare_digest(request.cookies.get("clinic", ""), session):
        raise HTTPException(403, "Open the synthetic clinic first.")
    if request.method == "POST" and request.headers.get("origin") != str(request.base_url).rstrip("/"):
        raise HTTPException(403, "Invalid clinic origin.")


@api.get("/api/visits")
def ListVisits(request: Request):
    Authorize(request)
    result = []
    with Database() as clinic:
        for key, v in visits.items():
            state = clinic.Start(v)
            chart = v["chart"]
            result.append(
                dict(
                    id=key,
                    name=chart["name"],
                    age=chart["age"],
                    phase=state["phase"],
                    day=(Day(v["service"]) - Day(chart["index"])).days,
                    claim=bool(state["claim"]),
                )
            )
    return result


def Current(clinic, key):
    if key not in visits:
        raise HTTPException(404, "Unknown synthetic visit")
    clinic.Start(visits[key])
    return visits[key]["encounterId"]


def Detail(clinic, visitId):
    v, state = clinic.Find(visitId)
    return dict(
        visit=v, state=state, history=clinic.History(visitId), routeHold=Route(v), routerModel=modelName
    )


@api.get("/api/visits/{key}")
def View(key: str, request: Request):
    Authorize(request)
    with Database() as clinic:
        return Detail(clinic, Current(clinic, key))


@api.post("/api/visits/{key}")
def Update(key: str, decision: Decision, request: Request):
    Authorize(request)
    with Database() as clinic:
        visitId = Current(clinic, key)
        _, state = clinic.Find(visitId)
        action = decision.action
        try:
            if decision.version != state["version"]:
                raise ValueError("staleRevision")
            if action == "send":
                clinic.Send(visitId, decision.version)
            elif action in ("settle", "deny", "rejectClaim"):
                if state["phase"] != "accepted":
                    raise ValueError("invalidTransition")
                ref = state["claim"]["ref"]
                event = (
                    Payment(ref)
                    if action == "settle"
                    else dict(
                        ref=ref, kind="denied" if action == "deny" else "277CA", reason="syntheticReview"
                    )
                )
                clinic.Respond(visitId, event, version=decision.version)
            else:
                clinic.Act(
                    visitId,
                    decision.version,
                    action,
                    "clinician",
                    minutes=decision.minutes,
                    planReviewed=decision.planReviewed,
                    model=RouterModel()
                    if decision.engine == "openrouter"
                    else LocalModel(hybrid=decision.engine == "hybrid")
                    if decision.engine != "rules"
                    else None,
                )
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        return Detail(clinic, visitId)


api.mount("/static", StaticFiles(directory="web"), name="static")
