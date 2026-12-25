# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""What a run is, while it happens and afterwards."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from app.runs.scope import RunScope


class RunState(str, Enum):
    QUEUED = "queued"
    """Accepted, staged, and waiting for the run ahead of it to end.

    Its inventory was frozen when it was queued, which is what the operator
    confirmed. It holds no lock and has reached no machine. See D76.
    """
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"
    """Ended with no final status.

    Almost always because the playbook rebooted the machine it was running
    from, which `seapath_setup_hardening.yaml` does on every host by design.
    Presented as "relaunch", never as a failure: the playbooks are idempotent,
    and converging again is the recovery.
    """


class StagedFile(BaseModel):
    """One file a run was given beside the inventory."""

    path: str
    size: int
    source: str
    """`inventory` for the versioned folder, `artefacts` for the store."""


class HostProgress(BaseModel):
    ok: int = 0
    changed: int = 0
    failed: int = 0
    skipped: int = 0
    unreachable: int = 0
    # A task that failed under `ignore_errors`. Ansible counts it in `ok` and
    # not in `failed`, and it is worth a column of its own: without one the
    # host table has no answer for the red line the stream just printed.
    ignored: int = 0
    last_task: str | None = None
    unreachable_message: str = ""
    """What SSH answered when no connection to this host was ever opened.

    Kept because it is the whole of why such a run stopped: the recap counts
    the host as dark and says nothing else, and the alternative is an operator
    downloading the log to read one line.
    """

    @property
    def reached(self) -> bool:
        return bool(self.ok or self.changed or self.failed or self.skipped)


class RunProgress(BaseModel):
    play: str | None = None
    task: str | None = None
    tasks_started: int = 0
    # Seconds per task, the longest a host took. `ansible-runner` reports a
    # duration on every host result, so this costs nothing and answers the
    # question a commissioning run raises: which step took the four minutes.
    # The longest rather than the sum, because hosts run in parallel and the
    # sum would describe a run nobody waited through.
    durations: dict[str, float] = Field(default_factory=dict)
    hosts: dict[str, HostProgress] = Field(default_factory=dict)
    # True once Ansible emitted its recap, which is what tells a finished run
    # from one whose machine went away underneath it.
    final_status_seen: bool = False


class RunRecord(BaseModel):
    """The run as `GET /runs/{id}` answers it."""

    id: str
    playbook: str
    playbook_id: str
    state: RunState = RunState.PENDING
    check: bool = False
    started_at: datetime | None = None
    finished_at: datetime | None = None
    launched_by: str
    # The pair that makes a deployment reproducible: which desired state, and
    # which version of the code that reads it.
    inventory_commit: str | None = None
    collection_version: str = "unknown"
    # What the catalogue entry accepted at launch. Kept so a relaunch repeats
    # the run rather than a neighbouring one: a run launched with
    # `skip_reboot_setup` relaunched without it reboots a machine the operator
    # had asked to leave up.
    variables: dict[str, Any] = Field(default_factory=dict)
    command: list[str] = Field(default_factory=list)
    # What the run was narrowed to, kept for the same reason the variables are:
    # a relaunch has to repeat the run rather than a wider one. The default
    # scope is a value like any other here, so a record says plainly that the
    # guests were left out rather than leaving it to be inferred from `command`.
    scope: RunScope = Field(default_factory=RunScope)
    machines: list[str] | None = None
    """The hosts the scope resolved to at launch, as the confirmation named them.

    What the run actually reached is `progress.hosts`, and the two differ
    exactly when something went wrong, which is why both are kept. `None` where
    the playbook's own patterns were not readable, which an empty list would
    report as a run that played nothing.
    """
    ends_with_reboot: str | None = None
    """The machine driving the run, when the run may reboot it.

    The playbook is then told to schedule that reboot and end. With one that
    does not know how, the run ends without a final status, and the record
    says so rather than calling it an interruption worth relaunching: a
    relaunch would update the machine and reboot it a second time.
    """
    return_code: int | None = None
    progress: RunProgress = Field(default_factory=RunProgress)
    message: str | None = None
    warnings: list[str] = Field(default_factory=list)
    """What was not known when the run started, and it started all the same.

    A machine that could not be asked whether a run was going there, so far.
    Apart from `message`, which the end of the run writes over.
    """
    # The files this run was given, beside the inventory: what the mirror of
    # the collection held at its root, and where each name came from. An
    # artefact leaves no trace in `git log`, so this is where "which quadlet
    # did that run actually push" is answered.
    files: list[StagedFile] = Field(default_factory=list)
    # The guest a generated play acts on, absent on every playbook of the
    # catalogue. It is what lets the VMs page find the run that read a guest's
    # metadata without opening every run directory to look.
    guest: str | None = None
    followups: bool = False
    """The run has ended and what listens for its end is still acting on it.

    A deployment run forgets how it created its guests only after its final
    state is saved, and that can take a minute of waiting for the exporters. A
    page that read itself again the moment the run ended would draw the table
    from before that commit, so it reads once more when this goes false.
    """

    @property
    def finished(self) -> bool:
        return self.state in (
            RunState.SUCCESS,
            RunState.FAILED,
            RunState.CANCELLED,
            RunState.INTERRUPTED,
        )
