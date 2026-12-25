# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""What the service must not do over and over, nor while everybody waits.

It runs on the housekeeping CPUs of a machine whose latency is the product, and
one event loop serves every console, every event stream and the health check.
Nothing here measures a time: each test counts the work, or says where it ran.
"""

from __future__ import annotations

import asyncio
import gzip
import os
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cluster import metrics
from app.inventory import delivery, references
from app.inventory.repository import InventoryRepository
from app.inventory.service import InventoryService
from app.runs import fake
from app.runs import service as runs_service
from app.runs import store as store_module
from app.runs.install import CollectionInstaller
from app.runs.models import RunRecord, RunState
from app.runs.store import RunStore
from app.services import vms
from app.ui.routes import stamp
from tests.fakes import build_collection_archive
from tests.test_containers import CLUSTER, _import
from tests.test_deliveries import _build, _stage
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


# The loop everybody shares


@pytest.fixture
def on_the_loop(monkeypatch: pytest.MonkeyPatch):
    """Watch functions, and name the ones the event loop had to wait for."""
    called: dict[str, bool] = {}

    def watch(owner: object, name: str) -> dict[str, bool]:
        real = getattr(owner, name)

        def watched(*args, **kwargs):
            try:
                asyncio.get_running_loop()
                called[name] = True
            except RuntimeError:
                called[name] = called.get(name, False)
            return real(*args, **kwargs)

        monkeypatch.setattr(owner, name, watched)
        return called

    return watch


def test_a_delivery_is_unpacked_off_the_loop(
    signed_in: TestClient, tmp_path: Path, on_the_loop
) -> None:
    _import(signed_in, CLUSTER)
    on_the_loop(delivery, "unpack")
    called = on_the_loop(delivery, "read")

    assert _stage(signed_in, _build(tmp_path))["findings"] == []

    assert called == {"unpack": False, "read": False}


def test_a_collection_is_installed_off_the_loop(
    signed_in: TestClient, tmp_path: Path, on_the_loop
) -> None:
    on_the_loop(CollectionInstaller, "install")
    called = on_the_loop(InventoryService, "record_event")

    response = signed_in.put(
        "/api/v1/collection", content=build_collection_archive(tmp_path).read_bytes()
    )

    assert response.status_code == 200, response.text
    assert called == {"install": False, "record_event": False}


def test_a_file_is_stored_and_found_again_off_the_loop(
    signed_in: TestClient, on_the_loop
) -> None:
    on_the_loop(InventoryService, "save_file")
    called = on_the_loop(InventoryService, "files")

    response = signed_in.put(
        "/api/v1/inventory/files/files/snmpd.conf", content=b"rocommunity\n"
    )

    assert response.json()["stored"]["path"] == "files/snmpd.conf"
    assert called == {"save_file": False, "files": False}


def test_an_artefact_is_written_off_the_loop(
    signed_in: TestClient, on_the_loop
) -> None:
    # Where a full disk or a slow one is felt: the rename that ends the upload.
    called = on_the_loop(os, "replace")

    response = signed_in.put(
        "/api/v1/inventory/artefacts/files/guest.qcow2", content=b"\x00" * 200_000
    )

    assert response.json()["size"] == 200_000
    assert called == {"replace": False}


# What crosses the network


@pytest.mark.parametrize("name", ["style.css", "runs.js", "vendor/xterm.js"])
def test_an_asset_crosses_compressed(client: TestClient, name: str) -> None:
    whole = (Path("app/ui/static") / name).read_bytes()

    with client.stream("GET", f"/static/{name}?v={stamp(name)}") as response:
        crossed = b"".join(response.iter_raw())

    assert response.headers["content-encoding"] == "gzip"
    assert "accept-encoding" in response.headers["vary"].lower()
    assert "immutable" in response.headers["cache-control"]
    assert gzip.decompress(crossed) == whole
    assert len(crossed) < len(whole) / 2


def test_an_asset_crosses_as_it_is_where_compression_is_not_accepted(
    client: TestClient,
) -> None:
    whole = Path("app/ui/static/runs.js").read_bytes()

    response = client.get("/static/runs.js", headers={"Accept-Encoding": "identity"})

    assert "content-encoding" not in response.headers
    assert response.content == whole


def test_an_answer_of_the_api_is_not_compressed(signed_in: TestClient) -> None:
    """Its size would tell what it holds, where part of it can be chosen."""
    response = signed_in.get("/api/v1/openapi.json")

    assert len(response.content) > 10_000
    assert "content-encoding" not in response.headers


# What a scrape costs beside the scrape


@pytest.fixture
def looked_for(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Each search of the disk for the files the inventory names."""
    searches: list[int] = []
    check = references.check

    def counted(*args, **kwargs):
        searches.append(1)
        return check(*args, **kwargs)

    monkeypatch.setattr(references, "check", counted)
    return searches


@pytest.mark.parametrize(
    "page",
    [
        "/cluster",
        "/storage",
        "/realtime/pool",
        "/realtime",
        "/usage",
        "/logs?scope=guests",
    ],
)
def test_a_reading_of_the_machines_does_not_look_for_the_files_of_the_inventory(
    signed_in: TestClient, looked_for: list[int], page: str
) -> None:
    """Every scrape asked which machine is behind its metrics proxy, and the
    answer came with the whole inventory validated and each file it names
    looked for: twelve times every five seconds on a four machine site."""
    _import(signed_in, CLUSTER)
    looked_for.clear()

    assert signed_in.get("/api/v1" + page).status_code == 200

    assert looked_for == []


@pytest.mark.parametrize("page", ["/vms", "/vms/displays", "/containers"])
def test_a_page_that_shows_the_missing_files_looks_for_them_once(
    signed_in: TestClient, looked_for: list[int], page: str
) -> None:
    _import(signed_in, CLUSTER)
    looked_for.clear()

    assert signed_in.get("/api/v1" + page).status_code == 200

    assert len(looked_for) <= 1


def test_only_the_families_that_are_asked_for_are_parsed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A page reads twenty families of the four hundred an exporter sends."""
    parsed: list[str] = []
    sample = metrics._sample

    def counted(line: str):
        parsed.append(line)
        return sample(line)

    monkeypatch.setattr(metrics, "_sample", counted)
    series = metrics.parse('a{x="1"} 1\na{x="2"} 2\nb 3\nc 4\n')

    assert [s.value for s in series["a"]] == [1, 2]
    assert series.get("missing", []) == []
    assert parsed == ['a{x="1"} 1', 'a{x="2"} 2']


# What a page reads again of a repository that has not moved


def _logs_read(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each reading of the history, by its first argument after `log`."""
    read: list[str] = []
    run = InventoryRepository._git

    def counted(self: InventoryRepository, *arguments: str) -> str:
        if arguments[0] == "log":
            read.append(arguments[1])
        return run(self, *arguments)

    monkeypatch.setattr(InventoryRepository, "_git", counted)
    return read


def test_the_history_is_searched_once_per_commit(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The list of guests searched the whole history at each reading, for what
    each guest was created from."""
    _import(signed_in, CLUSTER)
    signed_in.get("/api/v1/vms")
    read = _logs_read(monkeypatch)

    signed_in.get("/api/v1/vms")
    assert read == []

    repository = signed_in.app.state.inventory_service._repository
    before = repository.messages("vms: forget")
    repository.commit(
        content=repository.read() + "\n# touched\n",
        message="vms: forget what guest1 was created from",
        author="alice",
    )
    assert len(repository.messages("vms: forget")) == len(before) + 1


def test_the_entries_of_the_guests_are_parsed_once_per_text(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _import(signed_in, CLUSTER)
    parsed: list[str] = []
    entries = vms.guest_entries

    def counted(document: str):
        parsed.append(document)
        return entries(document)

    monkeypatch.setattr(vms, "guest_entries", counted)
    signed_in.get("/api/v1/vms")
    signed_in.get("/api/v1/vms")
    assert len(parsed) == 1

    _import(signed_in, CLUSTER + "\n# touched\n")
    signed_in.get("/api/v1/vms")
    assert len(parsed) == 2
