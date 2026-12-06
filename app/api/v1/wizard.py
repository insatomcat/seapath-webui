# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The cluster wizard: find, read, probe, propose.

Every step is an administrator's act. Finding asks the administration network
a question, reading opens a connection to each machine with the key that
converges it, and probing brings links up on three hypervisors. None of them
writes the inventory: the proposal is a document the editor opens, and saving
it is the commit, through the endpoint every save goes through.

The steps keep nothing on the server. The page sends back what the previous
step answered, so a proposal is asked for again after every answer without a
session to expire. See `app/inventory/wizard.py`.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.core.auth import Role, User
from app.core.errors import ApiError
from app.core.logging import audit_event
from app.core.security import require_role
from app.inventory.clusterproposal import WizardInput
from app.inventory.wizard import (
    ClusterWizard,
    ProbeAnswer,
    ProposalAnswer,
    ScanAnswer,
    SurveyAnswer,
    WizardRefused,
    WizardState,
)
from app.runs.linkprobe import ProbeTarget

router = APIRouter(prefix="/inventory/wizard", tags=["inventory"])

viewer = Depends(require_role(Role.VIEWER))
admin = Depends(require_role(Role.ADMIN))


def _wizard(request: Request) -> ClusterWizard:
    return request.app.state.cluster_wizard


def _refused(error: WizardRefused) -> ApiError:
    return ApiError(error.code, error.message, error.status)


class ScanRequest(BaseModel):
    addresses: list[str] = Field(
        default_factory=list,
        description=(
            "Addresses to ask besides the administration network, for a "
            "machine numbered outside it"
        ),
    )


class SurveyRequest(BaseModel):
    addresses: list[str] = Field(
        description=(
            "The machines to read, in ring order: each one's `team0_0` is "
            "cabled to the next one"
        )
    )


class ProbeRequest(BaseModel):
    targets: list[ProbeTarget]


class ProbeLaunched(BaseModel):
    run_id: str
    state: str


@router.get("")
def state(request: Request, user: User = viewer) -> WizardState:
    """This node's administration network, and whether the others can be read."""
    try:
        return _wizard(request).state()
    except WizardRefused as error:
        raise _refused(error) from error


@router.post("/scan")
async def scan(
    request: Request, payload: ScanRequest, user: User = admin
) -> ScanAnswer:
    """Look for the machines running this service on the administration network.

    One TLS connection to port 8006 per address, and `/healthz` where one
    answers. No SSH connection is made to an address found here.
    """
    try:
        answer = await _wizard(request).scan(payload.addresses)
    except WizardRefused as error:
        raise _refused(error) from error
    audit_event(
        "wizard.scan",
        user=user.username,
        network=answer.network,
        asked=answer.asked,
        found=len(answer.machines) - 1,
    )
    return answer


@router.post("/survey")
def survey(
    request: Request, payload: SurveyRequest, user: User = admin
) -> SurveyAnswer:
    """Read what each chosen machine is, over the connection a run makes.

    One `ssh` per machine, one fixed command that reads `/sys`, `/proc` and a
    few files of `/etc`, and nothing written anywhere. A machine whose host key
    has not been accepted, or that no key reaches, is reported rather than
    tried.
    """
    try:
        answer = _wizard(request).survey(payload.addresses)
    except WizardRefused as error:
        raise _refused(error) from error
    audit_event(
        "wizard.survey",
        user=user.username,
        machines=",".join(machine.address for machine in answer.machines),
        refused=",".join(answer.refused),
    )
    return answer


@router.post("/probe", status_code=202)
def probe(request: Request, payload: ProbeRequest, user: User = admin) -> ProbeLaunched:
    """Bring up the listed links that are down, ask who answers, bring them down.

    A run like any other, queued behind a run that is going, with its record
    and its event stream. See D83 for what it does to a machine, all of it.
    """
    try:
        record = _wizard(request).launch_probe(payload.targets, user.username)
    except WizardRefused as error:
        raise _refused(error) from error
    return ProbeLaunched(run_id=record.id, state=record.state.value)


@router.get("/probe/{run_id}")
def probe_result(request: Request, run_id: str, user: User = viewer) -> ProbeAnswer:
    """What a link probe saw, once it has ended."""
    try:
        return _wizard(request).probe(run_id)
    except WizardRefused as error:
        raise _refused(error) from error


@router.post("/proposal")
def proposal(
    request: Request, payload: WizardInput, user: User = admin
) -> ProposalAnswer:
    """The cluster inventory the readings, the probe and the answers describe.

    Committed by nobody: the page opens it in the editor. A GRUB password
    answered in clear comes back as its hash, which the page keeps as the
    answer from then on.
    """
    return _wizard(request).propose(payload)
