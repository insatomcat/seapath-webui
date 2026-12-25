# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Launching playbooks, and watching them.

Launching a run is an administrator's act. It converges a live substation
hypervisor, it restarts whatever the roles decide to restart, and some entries
reboot the machine at the end.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.core.auth import Role, User
from app.core.errors import ApiError
from app.core.security import get_cookie_names_from, get_sessions_from, require_role
from app.runs.models import RunRecord, RunState
from app.runs.scope import RunScope, ScopeChoices
from app.runs.service import PlaybookAvailability, RunService
from app.services.vms import DEPLOY_PLAYBOOK

router = APIRouter(tags=["runs"])

viewer = Depends(require_role(Role.VIEWER))
operator = Depends(require_role(Role.OPERATOR))
admin = Depends(require_role(Role.ADMIN))

# How often the event stream looks for new lines. The file is appended to by
# the run thread, so this is a tail, not a poll of anything expensive.
_STREAM_INTERVAL = 0.4


def _service(request: Request) -> RunService:
    return request.app.state.run_service


class LaunchRequest(BaseModel):
    playbook: str = Field(description="An id from GET /playbooks")
    check: bool = False
    variables: dict[str, Any] = Field(default_factory=dict)
    scope: RunScope | None = Field(
        default=None,
        description=(
            "Which machines to play, as groups and hosts of the inventory. "
            "Omitted, or both lists empty, means the playbook's own hosts "
            "minus the VMs group. Every name has to be one "
            "GET /playbooks/scopes offers"
        ),
    )
    root_passwords: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "A root password per guest name, for the console of a guest this "
            "run creates. Hashed on the way in and written into the copy of "
            "the inventory this run makes for itself, which is wiped when it "
            "ends: the repository never holds it, so it is sent here rather "
            "than declared with the guest. Accepted on a deployment playbook "
            "only. Write only, and absent from every answer, every log and "
            "the run's own record"
        ),
    )
    queue: bool = Field(
        default=False,
        description=(
            "Wait for the run that is going, rather than be refused with "
            "run_in_progress. The run is checked and its inventory staged "
            "now, so what it plays is what was confirmed, and it starts when "
            "every run queued before it has ended, whatever they ended with. "
            "The queue does not survive a restart of the service"
        ),
    )


class LaunchResponse(BaseModel):
    run_id: str
    state: str = Field(description="running, or queued when it waits its turn")
    position: int | None = Field(
        default=None,
        description="Its place in the queue, 1 for the next to start",
    )
    preview: str = Field(
        description="The check mode quality of this playbook: full, partial or none"
    )


@router.get("/playbooks")
def playbooks(
    request: Request,
    id: Annotated[
        list[str] | None,
        Query(
            description=(
                "Narrow the answer to the entries named, repeated once per "
                "entry. A page that draws one launch panel asks for one entry "
                "rather than the whole catalogue."
            ),
        ),
    ] = None,
    user: User = viewer,
) -> list[PlaybookAvailability]:
    """The catalogue, with why each entry is or is not offered right now."""
    return _service(request).playbooks(set(id) if id else None)


@router.get("/playbooks/scopes")
def scopes(request: Request, user: User = viewer) -> ScopeChoices:
    """What a run may be narrowed to: the inventory's groups and its hosts.

    Read from the file rather than from the typed model, so an adopted
    inventory offers the groups it actually declares.
    """
    return _service(request).scopes()


@router.post("/runs", status_code=202)
def launch(
    request: Request, payload: LaunchRequest, user: User = admin
) -> LaunchResponse:
    service = _service(request)
    if payload.root_passwords and payload.playbook not in DEPLOY_PLAYBOOK.values():
        # Refused rather than ignored: the seed is read by the creation block
        # of the two deployment roles and by nothing else, so a password sent
        # with any other playbook is one the sender believes is being set.
        raise ApiError(
            "invalid_seed",
            f"A root password is read when a guest is created, and "
            f"{payload.playbook} creates none. Send it with "
            f"{' or '.join(sorted(DEPLOY_PLAYBOOK.values()))}.",
            400,
        )
    record = service.launch(
        playbook_id=payload.playbook,
        launched_by=user.username,
        variables=payload.variables,
        check=payload.check,
        scope=payload.scope,
        root_passwords=payload.root_passwords,
        queue=payload.queue,
    )
    # By the id the run was recorded under: a playbook asked for by the name it
    # had before upstream renamed it runs under its current one.
    entry = next(item for item in service.entries() if item.id == record.playbook_id)
    # Carried back so the UI can refuse to present a partial check as a
    # guarantee.
    position = None
    if record.state is RunState.QUEUED:
        waiting = [item.id for item in service.queued()]
        position = waiting.index(record.id) + 1 if record.id in waiting else None
    return LaunchResponse(
        run_id=record.id,
        state=record.state.value,
        position=position,
        preview=entry.preview.value,
    )


class RunSummary(BaseModel):
    """A run as a list answers it: what it was, when, and how it ended.

    What a run *did* stays on `GET /runs/{id}`: the tasks it ran and how long
    each took, the hosts it reached, the command, the variables it was launched
    with and the files it was given. A record carries a duration per task, so
    fifty of them in a list was a hundred and forty kilobytes for a page that
    draws five fields per row, fetched over an ssh tunnel to a substation. See
    D47.
    """

    id: str
    playbook: str
    playbook_id: str
    state: str
    check: bool = False
    started_at: datetime | None = None
    finished_at: datetime | None = None
    launched_by: str
    inventory_commit: str | None = None
    collection_version: str = "unknown"
    return_code: int | None = None
    guest: str | None = None
    message: str | None = None


@router.get("/runs")
def runs(
    request: Request,
    limit: int = Query(default=50, ge=1, le=500),
    user: User = viewer,
) -> list[RunSummary]:
    return [
        RunSummary.model_validate(record.model_dump())
        for record in _service(request).list(limit)
    ]


class RunQueue(BaseModel):
    going: RunSummary | None = Field(
        description="The run holding the lock, absent when none is going"
    )
    queued: list[RunSummary] = Field(
        description="The runs waiting their turn, the next one first"
    )


@router.get("/runs/queue")
def queue(request: Request, user: User = viewer) -> RunQueue:
    """The run that is going and the ones waiting behind it.

    What the top bar asks on every page, and a small answer: the history is
    `GET /runs`. A queued run is taken out with `POST /runs/{id}/cancel`.
    """
    service = _service(request)
    going = service.going()
    return RunQueue(
        going=RunSummary.model_validate(going.model_dump()) if going else None,
        queued=[
            RunSummary.model_validate(record.model_dump())
            for record in service.queued()
        ],
    )


@router.get("/runs/{run_id}")
def run(request: Request, run_id: str, user: User = viewer) -> RunRecord:
    record = _service(request).get(run_id)
    if record is None:
        raise ApiError("unknown_run", f"There is no run {run_id}.", 404)
    return record


@router.get("/runs/{run_id}/log")
def log(request: Request, run_id: str, user: User = viewer) -> Response:
    if _service(request).get(run_id) is None:
        raise ApiError("unknown_run", f"There is no run {run_id}.", 404)
    return Response(content=_service(request).log(run_id), media_type="text/plain")


@router.post("/runs/{run_id}/cancel")
def cancel(request: Request, run_id: str, user: User = operator) -> RunRecord:
    """Best effort, and honest that a cancelled convergence leaves a partial state."""
    return _service(request).cancel(run_id)


@router.get("/runs/{run_id}/events")
async def events(
    request: Request,
    run_id: str,
    offset: int = Query(default=0, ge=0),
    user: User = viewer,
) -> StreamingResponse:
    """Server sent events, one per Ansible task event.

    Resumable by index: a browser that reconnects after the machine rebooted
    asks for what it has not seen, rather than replaying a whole convergence.
    """
    service = _service(request)
    if service.get(run_id) is None:
        raise ApiError("unknown_run", f"There is no run {run_id}.", 404)

    sessions = get_sessions_from(request)
    cookie = request.cookies.get(get_cookie_names_from(request).session)

    async def stream():
        index = offset
        while True:
            # Before the events. A run writes its last event and then its final
            # state, so the events read after a record that says finished are
            # all of them.
            record = service.get(run_id)
            for event in service.events(run_id, index):
                yield f"id: {index}\ndata: {json.dumps(event)}\n\n"
                index += 1

            if record is not None and record.finished:
                # The last thing a client receives is the verdict, so a browser
                # that missed the state change still learns how it ended.
                yield ("event: state\n" f"data: {json.dumps(_final(record))}\n\n")
                return
            if await request.is_disconnected():
                return
            await asyncio.sleep(_STREAM_INTERVAL)
            if sessions.resolve(cookie) is None:
                # Signed out, in this tab or another. The page asks again, and
                # is sent to the sign in page like any other.
                return

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


def _final(record: RunRecord) -> dict[str, Any]:
    return {
        "state": record.state.value,
        "message": record.message,
        "return_code": record.return_code,
        "hosts": {
            host: progress.model_dump()
            for host, progress in record.progress.hosts.items()
        },
        # The Runs page draws "Where the time went" from this verdict too, and
        # a finished run is not read again after its replay.
        "durations": record.progress.durations,
    }
