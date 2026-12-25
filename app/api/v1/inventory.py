# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The inventory endpoints: the heart of the API.

Reading is open to viewers. Writing is an administrator's act, because a commit
here is a change to the desired state of a substation hypervisor, and the next
apply makes it real.
"""

from __future__ import annotations

import asyncio
from typing import Any

import yaml
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ValidationError

from app.core.auth import Role, User
from app.core.errors import ApiError
from app.core.logging import audit_event
from app.core.security import require_role
from app.inventory.assistance import Assistance
from app.inventory.discovery import Discovery
from app.inventory.files import StoredFile, UnsafePath
from app.inventory.grub import hash_password
from app.inventory.model import Inventory, NodeConfig
from app.inventory.parser import InvalidInventory
from app.inventory.ptp import PtpPlan, PtpRefused, PtpSetup, PtpSurvey
from app.inventory.ptp import plan as ptp_plan
from app.inventory.ptp import survey as ptp_survey
from app.inventory.references import Reference
from app.inventory.replication import Replica, ReplicationService
from app.inventory.repository import Commit, RepositoryError, StaleWrite
from app.inventory.service import (
    ImportRefused,
    InventoryService,
    InventoryState,
    RefusedFile,
    RefusedWrite,
)
from app.inventory.validation import ValidationResult
from app.inventory.vocabulary import Scope, Vocabulary

router = APIRouter(prefix="/inventory", tags=["inventory"])

# Reading the desired state is open to viewers. Changing it is an
# administrator's act: a commit here is a change to the desired state of a
# substation hypervisor, and the next apply makes it real.
viewer = Depends(require_role(Role.VIEWER))
admin = Depends(require_role(Role.ADMIN))


def _service(request: Request) -> InventoryService:
    return request.app.state.inventory_service


class CommitResponse(BaseModel):
    commit: str | None
    message: str | None = None
    validation: ValidationResult


class CandidateRequest(BaseModel):
    inventory: Inventory


class ImportRequest(BaseModel):
    """An inventory the operator brought, as the YAML they have in hand.

    The document arrives as text rather than as a model: what a site owns is a
    file, and anything this service cannot express in its model has to survive
    the trip.
    """

    document: str


class ImportResponse(BaseModel):
    commit: str | None
    hosts: list[str]
    validation: ValidationResult


def _node_with(node: NodeConfig, changes: dict[str, Any]) -> NodeConfig:
    """The machine with these fields changed, each held to its type.

    A copy with an update takes any value for any field, and the file would
    then receive a `subnet` no run can use.
    """
    if changes.get("subnet", 0) is None:
        # A field left empty is a variable at its default, and the prefix
        # length has one.
        changes["subnet"] = NodeConfig.model_fields["subnet"].default
    try:
        return NodeConfig.model_validate({**node.model_dump(), **changes})
    except ValidationError as error:
        said = "; ".join(
            f"{'.'.join(str(part) for part in problem['loc'])}: {problem['msg']}"
            for problem in error.errors()
        )
        raise ApiError("invalid_value", f"{said}.", 422) from error


class HostPatch(BaseModel):
    """Changed fields only, which is what a form submits.

    A GRUB password arrives here in clear exactly once, is hashed immediately,
    and only the hash is ever written. The inventory goes into git, and a
    password in git is a password in the audit trail forever.
    """

    changes: dict[str, Any]
    grub_password_plain: str | None = None


def _read_only(error: RefusedWrite) -> ApiError:
    """A refusal that says exactly what it protected.

    409 rather than 403: the request was legitimate and the state of the file
    is what refuses it.
    """
    return ApiError(
        "refused_write",
        str(error),
        409,
        {"divergences": [d.model_dump() for d in error.divergences]},
    )


def _commit_response(
    commit: Commit | None, validation: ValidationResult
) -> CommitResponse:
    return CommitResponse(
        commit=commit.hash if commit else None,
        message=commit.message if commit else None,
        validation=validation,
    )


@router.get("")
def inventory(request: Request, user: User = viewer) -> InventoryState:
    return _service(request).state()


@router.get("/raw")
def raw(request: Request, user: User = viewer) -> Response:
    """The file itself, and in `X-Inventory-Commit` the commit it was read at.

    That commit is the `If-Match` of a save made from this text. Asked for in
    a second request, it could be newer than the text, and the save would then
    be accepted over a change its author never saw.
    """
    document, commit = _service(request).versioned()
    return Response(
        content=document,
        media_type="text/yaml",
        headers={"X-Inventory-Commit": commit} if commit else None,
    )


@router.get("/discovery")
def discovery(request: Request, user: User = viewer) -> Discovery:
    return _service(request).discovery()


@router.get("/vocabulary")
def variables(
    request: Request,
    scope: Scope | None = None,
    user: User = viewer,
) -> Vocabulary:
    """What the variables of a SEAPATH inventory are, one entry each.

    Two halves. `reviewed` of them were read off a role or a reference
    inventory by a human and say what setting the variable does; the rest were
    derived from the collection installed on this node, carry what its READMEs
    and `defaults` files say, and are marked `reviewed: false`. So the answer
    follows the collection a site installed rather than the release of this
    service, and a node with no collection answers with the curated half alone.

    `scope` narrows it to what may be written in one place, a machine, a group
    or a guest entry.
    """
    return _service(request).vocabulary(scope)


@router.get("/proposed")
def proposed(request: Request, user: User = viewer) -> Response:
    """The standalone inventory this machine would write about itself, now.

    The same document the seed is rendered from, offered on demand and
    committed by nobody. The editor opens it as a candidate, and the operator
    is the one who saves it. Reading it changes nothing, so a viewer may.
    """
    document = _service(request).proposed_document()
    if document is None:
        raise ApiError(
            "no_proposal",
            (
                "This machine could not describe itself: no interface carries "
                "the default route, so there is no administration address to "
                "propose. Write the file by hand."
            ),
            409,
        )
    return Response(content=document, media_type="text/yaml")


@router.get("/history")
def history(
    request: Request,
    limit: int = Query(default=50, ge=1, le=500),
    user: User = viewer,
) -> list[Commit]:
    return _service(request).history(limit)


@router.get("/diff")
def diff(
    request: Request,
    from_ref: str | None = Query(default=None, alias="from"),
    to_ref: str | None = Query(default=None, alias="to"),
    user: User = viewer,
) -> Response:
    try:
        return Response(
            content=_service(request).diff(from_ref, to_ref),
            media_type="text/x-diff",
        )
    except RepositoryError as error:
        raise ApiError("unknown_commit", str(error), 404) from error


@router.get("/export")
def export(request: Request, user: User = viewer) -> Response:
    return Response(
        content=_service(request).export(),
        media_type="application/gzip",
        headers={
            "Content-Disposition": 'attachment; filename="seapath-inventory.tar.gz"'
        },
    )


@router.post("/validate")
def validate(
    request: Request, payload: CandidateRequest, user: User = viewer
) -> ValidationResult:
    return _service(request).validate(payload.inventory)


@router.post("/preview")
def preview(
    request: Request, payload: CandidateRequest, user: User = viewer
) -> Response:
    """What committing this candidate would change, without committing it."""
    try:
        diff = _service(request).preview(payload.inventory)
    except RefusedWrite as error:
        raise _read_only(error) from error
    return Response(
        content=diff,
        media_type="text/x-diff",
    )


@router.put("")
def replace(
    request: Request,
    payload: CandidateRequest,
    if_match: str | None = Header(default=None, alias="If-Match"),
    user: User = admin,
) -> CommitResponse:
    return _save(request, payload.inventory, user.username, if_match)


@router.patch("/hosts/{name}")
def patch_host(
    request: Request,
    name: str,
    payload: HostPatch,
    if_match: str | None = Header(default=None, alias="If-Match"),
    user: User = admin,
) -> CommitResponse:
    """Change one machine's variables. The common path for the forms."""
    changes = dict(payload.changes)
    if payload.grub_password_plain:
        # Hashed here and never stored, logged or echoed back.
        changes["grub_password"] = hash_password(payload.grub_password_plain)

    service = _service(request)
    # The candidate is the whole inventory with this machine changed, so the
    # reading it starts from has to be the one it replaces.
    with service.writing():
        state = service.desired()
        if state.inventory is None:
            raise ApiError(
                "no_inventory",
                "There is no inventory yet on this node.",
                409,
            )
        if name not in state.inventory.hosts:
            raise ApiError("unknown_host", f"{name} is not in the inventory.", 404)

        candidate = state.inventory.model_copy(deep=True)
        node = candidate.hosts[name]
        unknown = sorted(set(changes) - set(type(node).model_fields))
        if unknown:
            raise ApiError(
                "unknown_field",
                f"{', '.join(unknown)} is not a field of a machine's configuration.",
                400,
            )
        # A value nobody could read is kept beside the field it belongs to, and
        # goes once the field is given one.
        kept = {key: value for key, value in node.extra.items() if key not in changes}
        candidate.hosts[name] = _node_with(node, {"extra": kept, **changes})

        return _save(request, candidate, user.username, if_match)


@router.post("/import")
def import_inventory(
    request: Request, payload: ImportRequest, user: User = admin
) -> ImportResponse:
    """Replace the inventory with one the operator brought.

    This is the deployment path: three machines installed from the ISO, one
    inventory, and a cluster to converge. It is also the only write that
    legitimately replaces the whole file, since the operator is replacing the
    desired state rather than editing it. The previous version stays one
    `git revert` away.
    """
    service = _service(request)
    try:
        commit, _ = service.replace_document(payload.document, user.username)
    except InvalidInventory as error:
        raise ApiError("invalid_inventory", str(error), 400) from error
    except ImportRefused as error:
        raise ApiError(
            "invalid_inventory",
            str(error),
            422,
            {"findings": [f.model_dump() for f in error.validation.findings]},
        ) from error

    state = service.state()
    return ImportResponse(
        commit=commit.hash if commit else None,
        hosts=list(state.inventory.hosts) if state.inventory else [],
        validation=state.validation,
    )


@router.post("/raw/check")
def check_raw(
    request: Request, payload: ImportRequest, user: User = viewer
) -> ValidationResult:
    """What is wrong with this file, committing nothing.

    The editor's companion: an operator editing YAML in a browser finds out
    before saving, and finds out from Ansible as well as from the rules here.
    """
    try:
        return _service(request).check_document(payload.document)
    except InvalidInventory as error:
        raise ApiError("invalid_inventory", str(error), 400) from error


@router.post("/raw/assist")
def assist_raw(
    request: Request, payload: ImportRequest, user: User = viewer
) -> Assistance:
    """What the vocabulary has to say about this file, committing nothing.

    Separate from `/raw/check` because the page asks for it separately: the
    assistant is a switch an operator turns off, and off has to mean that
    nothing is asked rather than that an answer is hidden.

    Remarks rather than findings. A variable of a site's own is a legitimate
    name this service has never read, so none of this refuses a commit, and
    `validate()` never sees it.
    """
    try:
        return _service(request).assist_document(payload.document)
    except yaml.YAMLError as error:
        raise ApiError("invalid_inventory", str(error), 400) from error


@router.put("/raw")
def replace_raw(
    request: Request,
    payload: ImportRequest,
    if_match: str | None = Header(default=None, alias="If-Match"),
    user: User = admin,
) -> CommitResponse:
    """Commit the file as the operator typed it.

    The whole file, edited by hand, which is the escape hatch every form needs:
    anything this service does not model is still editable here, on the machine
    itself, with the same validation and the same audit trail.
    """
    service = _service(request)
    stale = ApiError(
        "stale_write",
        "The inventory changed since you opened it. Reload before saving.",
        409,
    )
    # Asked before the file is checked, which takes Ansible a second, and asked
    # again by the commit, where another save may have come first.
    if if_match is not None and service.changed_since(if_match):
        raise stale
    try:
        commit, _ = service.replace_document(
            payload.document,
            user.username,
            message="inventory: edit the file directly",
            expected_head=if_match,
        )
    except StaleWrite as error:
        raise stale from error
    except InvalidInventory as error:
        raise ApiError("invalid_inventory", str(error), 400) from error
    except ImportRefused as error:
        raise ApiError(
            "invalid_inventory",
            str(error),
            422,
            {"findings": [f.model_dump() for f in error.validation.findings]},
        ) from error
    return _commit_response(commit, ValidationResult())


@router.get("/ptp")
def ptp(request: Request, user: User = viewer) -> PtpSurvey:
    """What each machine receives for PTP, and the groups a setup can go on.

    `commit` is the one this was read at, and the `If-Match` of the setup an
    operator writes from it.
    """
    document, commit = _service(request).versioned()
    survey = ptp_survey(document)
    survey.commit = commit
    return survey


def _ptp_plan(request: Request, setup: PtpSetup) -> PtpPlan:
    try:
        return ptp_plan(_service(request).raw(), setup)
    except PtpRefused as error:
        raise ApiError("ptp_refused", str(error), 409) from error


def _ptp_refusal(error: Exception) -> ApiError:
    if isinstance(error, RefusedWrite):
        return _read_only(error)
    if isinstance(error, StaleWrite):
        return ApiError("stale_write", str(error), 409)
    assert isinstance(error, ImportRefused)
    return ApiError(
        "invalid_inventory",
        str(error),
        422,
        {"findings": [f.model_dump() for f in error.validation.findings]},
    )


@router.post("/ptp/preview")
def ptp_preview(request: Request, setup: PtpSetup, user: User = viewer) -> Response:
    """The diff a PTP setup would commit, committing nothing."""
    planned = _ptp_plan(request, setup)
    try:
        diff = _service(request).preview_variables(
            planned.writes, planned.intended, planned.removals
        )
    except (RefusedWrite, ImportRefused) as error:
        raise _ptp_refusal(error) from error
    return Response(content=diff, media_type="text/x-diff")


@router.post("/ptp")
def ptp_setup(
    request: Request,
    setup: PtpSetup,
    if_match: str | None = Header(default=None, alias="If-Match"),
    user: User = admin,
) -> CommitResponse:
    """Write a PTP setup: the interface, the VLAN, and the device it needs.

    One commit, applied by nobody. timemaster and the network roles converge
    it at the next run from the Deployment page.
    """
    service = _service(request)
    # The plan adds its entries to the network dictionaries it reads.
    with service.writing():
        planned = _ptp_plan(request, setup)
        try:
            commit = service.write_variables(
                planned.writes,
                planned.intended,
                planned.message,
                user.username,
                removals=planned.removals,
                expected_head=if_match,
            )
        except (RefusedWrite, ImportRefused, StaleWrite) as error:
            raise _ptp_refusal(error) from error
    return _commit_response(commit, ValidationResult())


class FolderResponse(BaseModel):
    """The two stores a run overlays, and the rule that separates them."""

    files: list[StoredFile]
    artefacts: list[StoredFile]
    max_file_bytes: int = 0
    """The size above which a file belongs in the artefacts."""
    free_bytes: int | None = None


class FileResponseModel(BaseModel):
    commit: str | None = None
    message: str | None = None
    stored: StoredFile | None = None


def _unsafe(error: UnsafePath) -> ApiError:
    return ApiError("unsafe_path", str(error), 400)


async def _body_within(request: Request, limit: int) -> bytes:
    """The request body, refused as soon as it passes the limit.

    Read chunk by chunk rather than whole: `await request.body()` on a file
    somebody dropped by mistake would hold all of it in memory before anything
    had a chance to refuse it.
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise ApiError(
                "file_too_large",
                (
                    f"The versioned folder takes files up to {limit} bytes. A "
                    "file this size belongs in the artefacts, which a run "
                    "mounts in the same place and git does not carry."
                ),
                413,
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.get("/folder")
def folder(request: Request, user: User = viewer) -> FolderResponse:
    """Everything beside the inventory, versioned and not."""
    service = _service(request)
    return FolderResponse(
        files=service.files(),
        artefacts=service.artefacts(),
        max_file_bytes=service.max_file_bytes,
        free_bytes=service.artefacts_free_bytes(),
    )


@router.get("/references")
def file_references(request: Request, user: User = viewer) -> list[Reference]:
    """Which file every path in the inventory names, and whether it is here."""
    return _service(request).references()


def _replication(request: Request) -> ReplicationService:
    return request.app.state.replication_service


class ReplicationResponse(BaseModel):
    """This node's commit, and what each machine of the inventory holds."""

    commit: str | None
    replicas: list[Replica]


class ReplicateRequest(BaseModel):
    """`force` moves a machine's branch whatever it held.

    The refusal it overrides is what protects commits made on another node, so
    it is asked for by name rather than retried automatically. What that
    machine held stays in its reflog and nowhere else.
    """

    force: bool = False


@router.get("/replicas")
def replicas(request: Request, user: User = viewer) -> ReplicationResponse:
    """Which commit every other machine of the inventory holds.

    Asked of the machines, at every call. A copy that is behind is shown with
    the commit it actually holds, and there is no stored replication state that
    could disagree with them. See [D32](decisions.md#d32).
    """
    replication = _replication(request)
    state = _service(request).desired()
    return ReplicationResponse(
        commit=replication.head(),
        replicas=replication.survey(state.inventory, state.this_host),
    )


@router.post("/replicate")
def replicate(
    request: Request,
    body: ReplicateRequest | None = None,
    user: User = admin,
) -> ReplicationResponse:
    """Push this node's inventory to the other machines it declares.

    An administrator's act, like every write to the desired state: what lands
    on those machines is what the next apply converges them to. Each machine is
    reported on its own, and a push that would lose commits is refused with the
    machine named, unless `force` says this node holds the copy that wins.
    """
    replication = _replication(request)
    state = _service(request).desired()
    head = replication.head()
    force = body is not None and body.force
    if head is None:
        raise ApiError(
            "nothing_to_replicate",
            "This node has no inventory commit yet, so there is nothing to send.",
            409,
        )
    results = replication.replicate(state.inventory, state.this_host, force=force)
    if not results:
        raise ApiError(
            "no_replicas",
            (
                "The inventory declares no machine other than this one, so "
                "there is nowhere to replicate to."
            ),
            409,
        )
    if force:
        # The one act here that can destroy a commit made on another machine.
        audit_event(
            "inventory.replicated.forced",
            user=user.username,
            commit=head,
            machines=",".join(replica.host for replica in results),
        )
    return ReplicationResponse(commit=head, replicas=results)


@router.get("/files/{path:path}")
def read_file(request: Request, path: str, user: User = viewer) -> FileResponse:
    """The file itself, and in `X-Inventory-Commit` the commit it was read at.

    That commit is the `If-Match` of a save made from it. It is read before the
    file, so a commit landing in between leaves it older than the text, and the
    save is refused rather than accepted over a change nobody saw.
    """
    service = _service(request)
    commit = service.head()
    try:
        target = service.file_path(path)
    except UnsafePath as error:
        raise _unsafe(error) from error
    if not target.is_file():
        raise ApiError("unknown_file", f"{path} is not in the inventory folder.", 404)
    return FileResponse(
        target,
        filename=target.name,
        headers={"X-Inventory-Commit": commit} if commit else None,
    )


@router.put("/files/{path:path}")
async def write_file(
    request: Request,
    path: str,
    if_match: str | None = Header(default=None, alias="If-Match"),
    user: User = admin,
) -> FileResponseModel:
    """Store one of the files the inventory names, as a commit.

    `If-Match` is the commit the file was read at, and refuses a save over a
    version of it its author never saw.

    The body is the file itself. A form field would mean a multipart parser and
    a copy of the bytes for the sake of a name the URL already carries.
    """
    service = _service(request)
    content = await _body_within(request, service.max_file_bytes)
    # In a thread: this waits for the writer before it, and the consoles and
    # the event streams are served by the loop this runs on.
    return await asyncio.to_thread(_store_file, service, path, content, user, if_match)


def _store_file(
    service: InventoryService,
    path: str,
    content: bytes,
    user: User,
    if_match: str | None,
) -> FileResponseModel:
    try:
        commit = service.save_file(path, content, user.username, if_match)
    except StaleWrite as error:
        raise ApiError(
            "stale_write",
            f"{path} changed since you opened it. Reload before saving.",
            409,
        ) from error
    except UnsafePath as error:
        raise _unsafe(error) from error
    except RefusedFile as error:
        raise ApiError("refused_file", str(error), 409) from error
    stored = next(
        (entry for entry in service.files() if entry.path == path.strip("/")), None
    )
    return FileResponseModel(
        commit=commit.hash if commit else None,
        message=commit.message if commit else None,
        stored=stored,
    )


@router.delete("/files/{path:path}")
def remove_file(request: Request, path: str, user: User = admin) -> FileResponseModel:
    service = _service(request)
    try:
        held = service.file_path(path).exists()
        commit = service.remove_file(path, user.username)
    except UnsafePath as error:
        raise _unsafe(error) from error
    except RefusedFile as error:
        raise ApiError("refused_file", str(error), 409) from error
    if commit is None and not held:
        raise ApiError("unknown_file", f"{path} is not in the inventory folder.", 404)
    # A file that was in no commit is gone without one.
    return FileResponseModel(
        commit=commit.hash if commit else None,
        message=commit.message if commit else None,
    )


@router.get("/artefacts/{path:path}")
def read_artefact(request: Request, path: str, user: User = viewer) -> FileResponse:
    try:
        target = _service(request).artefact_path(path)
    except UnsafePath as error:
        raise _unsafe(error) from error
    except RefusedFile as error:
        raise ApiError("refused_file", str(error), 409) from error
    if not target.is_file():
        raise ApiError("unknown_file", f"{path} is not in the artefacts.", 404)
    return FileResponse(target, filename=target.name)


@router.put("/artefacts/{path:path}")
async def write_artefact(request: Request, path: str, user: User = admin) -> StoredFile:
    """Store a large file the inventory names, without versioning it.

    A VM image in git stays in its history forever, one copy per upload, and
    takes the export and the clone with it. This store is what a run overlays
    under the same root, so `vm_disk: ../files/guest.qcow2` resolves the way it
    does on a control machine. What it costs is that `git log` says nothing
    about it, and the run record is the trace instead.
    """
    service = _service(request)
    try:
        return await service.receive_artefact(path, request.stream())
    except UnsafePath as error:
        raise _unsafe(error) from error
    except RefusedFile as error:
        raise ApiError("refused_file", str(error), 409) from error
    except OSError as error:
        raise ApiError("write_failed", str(error), 507) from error


@router.delete("/artefacts/{path:path}")
def remove_artefact(request: Request, path: str, user: User = admin) -> Response:
    service = _service(request)
    try:
        removed = service.remove_artefact(path)
    except UnsafePath as error:
        raise _unsafe(error) from error
    except RefusedFile as error:
        raise ApiError("refused_file", str(error), 409) from error
    if not removed:
        raise ApiError("unknown_file", f"{path} is not in the artefacts.", 404)
    return Response(status_code=204)


@router.post("/revert/{commit}")
def revert(request: Request, commit: str, user: User = admin) -> CommitResponse:
    """Create a revert commit. It is not applied: that is a separate act."""
    try:
        reverted = _service(request).revert(commit, user.username)
    except RefusedWrite as error:
        raise _read_only(error) from error
    except RepositoryError as error:
        raise ApiError("revert_failed", str(error), 409) from error
    return _commit_response(reverted, ValidationResult())


def _save(
    request: Request,
    candidate: Inventory,
    author: str,
    if_match: str | None,
) -> CommitResponse:
    service = _service(request)
    try:
        commit, validation = service.save(candidate, author, expected_head=if_match)
    except RefusedWrite as error:
        raise _read_only(error) from error
    except StaleWrite as error:
        # Refusing beats merging: a silently merged desired state is one nobody
        # reviewed.
        raise ApiError("stale_write", str(error), 409) from error

    if commit is None and not validation.valid:
        raise ApiError(
            "invalid_inventory",
            validation.errors()[0].message,
            422,
            {"findings": [finding.model_dump() for finding in validation.findings]},
        )
    return _commit_response(commit, validation)
