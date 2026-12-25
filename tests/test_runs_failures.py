# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Runs whose own service fails them: a full disk, a tree that cannot be staged.

One lock serialises every run of the node, so a run that ends without giving it
back is a node that refuses every run after it until somebody restarts the
service. And a record left saying `pending` reads as a run in progress that no
button can stop. Whatever fails, the lock is given back and the record says how
the run ended.
"""

from __future__ import annotations

import errno
import os
import threading
import time
from pathlib import Path

import pytest

from app.core.errors import ApiError
from app.runs import fake, staging
from app.runs import service as run_service
from app.runs.adapter import RunOutcome
from app.runs.models import RunState
from app.runs.store import RunLocked, RunStore
from tests.test_runs import (  # noqa: F401
    build,
    inventory,
    store,
    trust,
    wait_for,
    wait_for_the_lock,
)
from tests.test_runs_queue import GatedAdapter


class Disk:
    """The disk the records are written on, which a test fills and empties.

    Only the records are refused. The rest of a full disk is as real, and a
    record is what the end of a run always writes.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.full = False
        self._replace = os.replace
        monkeypatch.setattr(os, "replace", self._written)

    def _written(self, source, target, **kwargs) -> None:
        if self.full and Path(target).name == "run.json":
            raise OSError(errno.ENOSPC, "No space left on device")
        self._replace(source, target, **kwargs)


@pytest.fixture
def disk(monkeypatch: pytest.MonkeyPatch) -> Disk:
    return Disk(monkeypatch)


def test_a_run_ending_on_a_full_disk_gives_the_lock_back(
    store, inventory, trust, tmp_path, disk  # noqa: F811
) -> None:
    adapter = GatedAdapter()
    service = build(store, inventory, trust, adapter, tmp_path)
    heard: list[RunState] = []
    service.when_finished(lambda record: heard.append(record.state))
    first = service.launch("seapath_setup_main", "alice")
    adapter.wait_started(1)

    disk.full = True
    adapter.release(0)

    assert wait_for_the_lock(store)
    # The disk still says running, and the run is over: every reader is told so.
    assert wait_for(service, first.id).state is RunState.SUCCESS
    assert service.going() is None
    assert [record.state for record in service.list()] == [RunState.SUCCESS]
    with pytest.raises(ApiError) as refused:
        service.cancel(first.id)
    assert refused.value.code == "run_finished"

    disk.full = False
    second = service.launch("seapath_setup_main", "alice")
    adapter.release(1)
    assert wait_for(service, second.id).state is RunState.SUCCESS
    deadline = time.time() + 5
    while len(heard) < 2 and time.time() < deadline:
        time.sleep(0.01)
    assert heard == [RunState.SUCCESS, RunState.SUCCESS]


def test_a_log_the_disk_refuses_does_not_fail_the_run(
    store, inventory, trust, tmp_path, monkeypatch  # noqa: F811
) -> None:
    def refused(run_id: str, text: str) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(store, "append_log", refused)
    service = build(store, inventory, trust, fake.FakeRunAdapter(), tmp_path)

    record = service.launch("seapath_setup_main", "alice")

    # Every machine converged, which is what the operator has to be told.
    assert wait_for(service, record.id).state is RunState.SUCCESS


def test_a_run_the_disk_refuses_to_start_gives_the_lock_back(
    store, inventory, trust, tmp_path, disk  # noqa: F811
) -> None:
    def fill() -> None:
        disk.full = True

    adapter = fake.FakeRunAdapter()
    service = build(store, inventory, trust, adapter, tmp_path, before_launch=fill)

    with pytest.raises(OSError, match="No space left"):
        service.launch("seapath_setup_main", "alice")

    assert not store.locked()
    assert adapter.requests == []
    assert service.going() is None
    assert [record.state for record in service.list()] == [RunState.FAILED]


def test_a_run_whose_thread_cannot_start_gives_the_lock_back(
    store, inventory, trust, tmp_path, monkeypatch  # noqa: F811
) -> None:
    service = build(store, inventory, trust, fake.FakeRunAdapter(), tmp_path)
    start = threading.Thread.start

    def refused(thread: threading.Thread) -> None:
        if thread.name.startswith("run-"):
            raise RuntimeError("can't start new thread")
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", refused)

    with pytest.raises(RuntimeError, match="new thread"):
        service.launch("seapath_setup_main", "alice")

    assert not store.locked()
    assert service.going() is None
    assert "can't start new thread" in service.list()[0].message


@pytest.mark.parametrize("queue", [False, True])
def test_a_run_that_cannot_be_staged_is_recorded_as_failed(
    store, inventory, trust, tmp_path, monkeypatch, queue  # noqa: F811
) -> None:
    service = build(store, inventory, trust, fake.FakeRunAdapter(), tmp_path)
    stage = staging.stage

    def refused(*args, **kwargs):
        raise OSError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(staging, "stage", refused)

    with pytest.raises(OSError, match="Permission denied"):
        service.launch("seapath_setup_main", "alice", queue=queue)

    record = service.list()[0]
    assert record.state is RunState.FAILED
    assert record.finished_at is not None
    assert "Permission denied" in record.message
    assert service.going() is None
    # Nothing is left for a cancel to pretend to stop.
    with pytest.raises(ApiError) as answered:
        service.cancel(record.id)
    assert answered.value.code == "run_finished"

    monkeypatch.setattr(staging, "stage", stage)
    after = service.launch("seapath_setup_main", "alice")
    assert wait_for(service, after.id).state is RunState.SUCCESS


def test_the_queue_outlives_a_run_it_could_not_start(
    store, inventory, trust, tmp_path, disk  # noqa: F811
) -> None:
    turns: list[None] = []

    def refuse_the_second() -> None:
        turns.append(None)
        # The disk fills as the second run's turn comes, and is emptied before
        # the third's.
        disk.full = len(turns) == 2
        if disk.full:
            raise OSError(errno.ENOSPC, "No space left on device")

    adapter = GatedAdapter()
    service = build(
        store, inventory, trust, adapter, tmp_path, before_launch=refuse_the_second
    )
    first = service.launch("seapath_setup_main", "alice", queue=True)
    adapter.wait_started(1)
    second = service.launch("seapath_setup_main", "bob", queue=True)
    third = service.launch("seapath_setup_main", "carol", queue=True)

    adapter.release(0)
    adapter.release(1)

    assert wait_for(service, first.id).state is RunState.SUCCESS
    assert wait_for(service, third.id).state is RunState.SUCCESS
    ended = service.get(second.id)
    assert ended.state is RunState.FAILED
    assert "No space left" in ended.message


def test_a_lock_that_cannot_be_written_is_not_left_behind(
    store: RunStore, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    opened = os.fdopen

    def full(descriptor: int, *args, **kwargs):
        os.close(descriptor)
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "fdopen", full)
    with pytest.raises(OSError, match="No space left"):
        store.acquire("20261010T000000")
    monkeypatch.setattr(os, "fdopen", opened)

    store.acquire("20261010T010000")
    with pytest.raises(RunLocked, match="20261010T010000"):
        store.acquire("20261010T020000")


class Unstoppable(GatedAdapter):
    """Ansible on a machine that does not let this service stop it.

    Runner sends its signal, ignores the refusal, and waits for the playbook to
    end on its own. It then says `canceled` all the same, with a return code of
    its own making.
    """

    def __init__(self, events: list[dict]) -> None:
        super().__init__()
        self._played = events

    def execute(self, request, on_event, on_output, should_cancel) -> RunOutcome:
        self.started.release()
        gate = threading.Event()
        self.gates.append(gate)
        gate.wait(5)
        for event in self._played:
            on_event(event)
        return RunOutcome(
            return_code=254 if should_cancel() else 0, cancelled=should_cancel()
        )


@pytest.mark.parametrize(
    ("events", "state"),
    [
        (fake.successful_run(), RunState.SUCCESS),
        (fake.failed_run(), RunState.FAILED),
        (fake.unreachable_run(), RunState.FAILED),
        (fake.interrupted_run(), RunState.CANCELLED),
    ],
)
def test_a_cancelled_run_that_played_to_its_end_says_how_it_ended(
    store, inventory, trust, tmp_path, events, state  # noqa: F811
) -> None:
    adapter = Unstoppable(events)
    service = build(store, inventory, trust, adapter, tmp_path)
    record = service.launch("seapath_setup_main", "alice")
    adapter.wait_started(1)

    service.cancel(record.id)
    adapter.release(0)

    ended = wait_for(service, record.id)
    assert ended.state is state
    if state is RunState.CANCELLED:
        assert ended.warnings == []
        assert "stopped part way" in ended.message
        return
    # The page used to say the machines were left between two states.
    assert "part way" not in (ended.message or "")
    assert ended.warnings == [run_service.PLAYED_ON]
    # Runner invents 254 for a run it was asked to cancel.
    assert ended.return_code is None


def test_a_run_that_goes_on_after_its_cancellation_says_so_while_it_does(
    store, inventory, trust, tmp_path, monkeypatch  # noqa: F811
) -> None:
    monkeypatch.setattr(run_service, "_CANCEL_SECONDS", 0.0)
    adapter = Unstoppable(fake.interrupted_run())
    service = build(store, inventory, trust, adapter, tmp_path)
    record = service.launch("seapath_setup_main", "alice")
    adapter.wait_started(1)

    service.cancel(record.id)
    adapter.release(0)
    wait_for(service, record.id)

    notices = [e for e in store.events(record.id) if e["kind"] == "notice"]
    # Once, whatever the number of events that follow.
    assert len(notices) == 1
    assert "still going" in notices[0]["message"]
    # Where it can be stopped from.
    assert "seapath-webui" in notices[0]["message"]


def test_a_run_that_stops_when_asked_says_nothing_more(
    store, inventory, trust, tmp_path  # noqa: F811
) -> None:
    adapter = Unstoppable(fake.interrupted_run())
    service = build(store, inventory, trust, adapter, tmp_path)
    record = service.launch("seapath_setup_main", "alice")
    adapter.wait_started(1)

    # Answered with the run, which goes on until the signal reaches it.
    assert service.cancel(record.id).state is RunState.RUNNING
    # What was on its way when the signal left still arrives.
    adapter.release(0)
    wait_for(service, record.id)

    assert [e for e in store.events(record.id) if e["kind"] == "notice"] == []
