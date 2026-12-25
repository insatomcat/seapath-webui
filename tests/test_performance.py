# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""What the service must not do over and over, nor while everybody waits.

It runs on the housekeeping CPUs of a machine whose latency is the product, and
one event loop serves every console, every event stream and the health check.
Nothing here measures a time: each test counts the work, or says where it ran.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from app.runs import fake
from app.runs import service as runs_service
from app.runs import store as store_module
from app.runs.models import RunRecord, RunState
from app.runs.store import RunStore
from tests.test_runs import (  # noqa: F401
    build,
    inventory,
    store,
    trust,
    wait_for,
)

# The record of a run going


def _task(index: int) -> list[dict]:
    data = {"task": f"Task {index}", "host": "node1", "duration": 1.0}
    return [
        {"event": "playbook_on_task_start", "event_data": data},
        {"event": "runner_on_ok", "event_data": data},
    ]


@pytest.fixture
def written(monkeypatch: pytest.MonkeyPatch) -> list[RunState]:
    """The state of every record written, in order."""
    states: list[RunState] = []
    save = RunStore.save

    def counted(self: RunStore, record: RunRecord) -> None:
        states.append(record.state)
        save(self, record)

    monkeypatch.setattr(RunStore, "save", counted)
    return states


def test_a_record_is_not_written_again_for_every_event(
    store, inventory, trust, tmp_path, written  # noqa: F811
) -> None:
    adapter = fake.FakeRunAdapter()
    adapter.events = [event for index in range(400) for event in _task(index)]
    adapter.events += fake.successful_run()
    service = build(store, inventory, trust, adapter, tmp_path)

    run = service.launch("seapath_setup_main", "alice")
    record = wait_for(service, run.id, 30)

    # Once a second at most, whatever a second holds.
    going = written.count(RunState.RUNNING)
    lasted = (record.finished_at - record.started_at).total_seconds()
    assert going <= 2 + lasted
    # What it ended with is whole, and so is the trace.
    assert record.progress.hosts["node1"].last_task == "Task 399"
    assert len(record.progress.durations) >= 400
    assert len(list(service.events(run.id))) >= 800


def test_a_long_task_is_shown_while_it_goes(
    store, inventory, trust, tmp_path, monkeypatch  # noqa: F811
) -> None:
    """The last event before a silence is written too, however close it came."""
    monkeypatch.setattr(runs_service, "_RECORD_SECONDS", 0.05, raising=False)
    silent, done = threading.Event(), threading.Event()

    class Slow(fake.FakeRunAdapter):
        def execute(self, request, on_event, on_output, should_cancel):
            for index in range(50):
                for event in _task(index):
                    on_event(event)
            on_event(_task(50)[0])
            silent.set()
            done.wait(10)
            return super().execute(request, on_event, on_output, should_cancel)

    service = build(store, inventory, trust, Slow(), tmp_path)
    run = service.launch("seapath_setup_main", "alice")
    try:
        assert silent.wait(10)
        deadline = time.time() + 5
        while service.get(run.id).progress.task != "Task 50":
            assert time.time() < deadline, "the page still shows an earlier task"
            time.sleep(0.01)
    finally:
        done.set()
    assert wait_for(service, run.id).state is RunState.SUCCESS


# The runs already over


def _over(run_id: str, **fields) -> RunRecord:
    return RunRecord(
        id=run_id,
        playbook="p",
        playbook_id="p",
        launched_by="alice",
        **{"state": RunState.SUCCESS, **fields},
    )


@pytest.fixture
def parsed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The id of every record read off its file, in order."""
    ids: list[str] = []
    parse = RunRecord.model_validate_json

    def counted(*args, **kwargs) -> RunRecord:
        record = parse(*args, **kwargs)
        ids.append(record.id)
        return record

    monkeypatch.setattr(RunRecord, "model_validate_json", counted)
    return ids


def test_a_run_that_is_over_is_read_once(tmp_path: Path, parsed: list[str]) -> None:
    kept = RunStore(tmp_path / "runs")
    for index in range(20):
        kept.create(_over(f"run-{index:02}"))
    kept.create(_over("run-99", state=RunState.RUNNING))

    first, again = kept.list(200), kept.list(200)

    assert first == again
    assert len(first) == 21
    # The one still going is read each time, since it moves.
    assert sorted(parsed) == [f"run-{index:02}" for index in range(20)] + ["run-99"] * 2


def test_a_run_read_before_is_answered_as_it_is_now(tmp_path: Path) -> None:
    kept = RunStore(tmp_path / "runs")
    kept.create(_over("run-1", followups=True))
    held = kept.load("run-1")

    # A reader changing its copy changes nobody else's.
    held.message = "mine"
    assert kept.load("run-1").message is None

    # The listeners of a run are done after it ended, which is written then.
    kept.save(_over("run-1", followups=False))
    assert kept.load("run-1").followups is False

    # By another hand than this store's.
    path = kept.directory("run-1") / "run.json"
    path.write_text(_over("run-1", message="edited").model_dump_json())
    assert kept.load("run-1").message == "edited"

    path.unlink()
    assert kept.load("run-1") is None
    assert kept.list() == []


def test_the_runs_held_in_memory_are_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_module, "_HELD_RECORDS", 5, raising=False)
    kept = RunStore(tmp_path / "runs")
    for index in range(12):
        kept.create(_over(f"run-{index:02}"))

    assert len(kept.list(200)) == 12
    # The newest, which are the ones every page asks for.
    assert sorted(kept._read) == [f"run-{index:02}" for index in range(7, 12)]
