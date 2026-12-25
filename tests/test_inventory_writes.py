# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Writers of the inventory that arrive together, and writes that fail.

The repository is the audit trail, so three things have to hold whoever writes
and whenever. A commit carries its own author's change and nothing else. A
change computed from a reading is refused or redone when that reading is no
longer the inventory, and never written over what came in between. And a write
that fails leaves the folder as it was, since what the folder holds is what the
next run plays.

The interleavings are forced rather than hoped for: a `Meeting` is a point two
writers can only pass together when nothing makes them take turns.
"""

from __future__ import annotations

import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from app.hosts.fake import FakeHostReader
from app.inventory.editor import Scope
from app.inventory.ptp import NETWORK
from app.inventory.repository import (
    INVENTORY_FILENAME,
    InventoryRepository,
    RepositoryError,
)
from app.inventory.service import InventoryService
from tests.test_container_removal import _forget, _record, _workloads
from tests.test_containers import WORKLOADS, _import


@pytest.fixture
def repository(tmp_path: Path) -> InventoryRepository:
    repository = InventoryRepository(tmp_path / "inventory")
    repository.initialise()
    return repository


@pytest.fixture
def inventory(repository: InventoryRepository) -> InventoryService:
    service = InventoryService(repository, FakeHostReader())
    service.ensure_seed()
    return service


class Meeting:
    """A point where two writers wait for each other, for half a second.

    Writers that can interleave both get here and go on together, each holding
    what it read before the other wrote. Writers that take turns cannot: the
    first waits alone, gives up and finishes, and the second does the same when
    its turn comes.
    """

    def __init__(self) -> None:
        self._barrier = threading.Barrier(2)

    def wait(self) -> None:
        try:
            self._barrier.wait(timeout=0.5)
        except threading.BrokenBarrierError:
            pass

    def before(self, function: Callable[..., Any]) -> Callable[..., Any]:
        def met(*args: Any, **kwargs: Any) -> Any:
            self.wait()
            return function(*args, **kwargs)

        return met


def together(*writers: Callable[[], Any]) -> list[Any]:
    """Run these at the same time, and answer with what each of them did."""
    with ThreadPoolExecutor(len(writers)) as pool:
        started = [pool.submit(writer) for writer in writers]
        return [writer.result() for writer in started]


def git(repository: InventoryRepository, *arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments],
        cwd=repository.path,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def carried(repository: InventoryRepository, commit: str) -> list[str]:
    """The files one commit changed."""
    return git(repository, "show", "--name-only", "--format=", commit).split()


def refuse_commits(repository: InventoryRepository) -> None:
    """Make git refuse every commit, after everything before it succeeded."""
    hook = repository.path / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho 'no space left on device' >&2\nexit 1\n")
    hook.chmod(0o755)


# One writer at a time


def test_files_saved_at_once_are_one_commit_each_by_their_own_author(
    repository: InventoryRepository, inventory: InventoryService
) -> None:
    def save(number: int):
        return inventory.save_file(
            f"files/{number}.conf", b"content\n", f"operator{number}"
        )

    commits = together(*(partial(save, number) for number in range(8)))

    for number, commit in enumerate(commits):
        assert commit.author == f"operator{number}"
        assert carried(repository, commit.hash) == [f"files/{number}.conf"]
    assert git(repository, "status", "--porcelain") == ""


def test_every_kind_of_write_takes_its_turn(repository: InventoryRepository) -> None:
    repository.commit(content="one\n", message="first", author="alice")
    repository.write_file("files/old.conf", b"old\n", "files: add old", "alice")
    undone = repository.write_file("files/bad.conf", b"bad\n", "files: bad", "alice")
    before = len(repository.history())

    together(
        lambda: repository.commit(content="two\n", message="second", author="bob"),
        lambda: repository.write_file("files/new.conf", b"new\n", "files: add", "eve"),
        lambda: repository.delete_file("files/old.conf", "files: remove", "carol"),
        lambda: repository.revert(undone.hash, "dave"),
        lambda: repository.record("collection: installed", "frank"),
    )

    changed = {
        commit.author: carried(repository, commit.hash)
        for commit in repository.history()[: len(repository.history()) - before]
    }
    assert changed == {
        "bob": [INVENTORY_FILENAME],
        "eve": ["files/new.conf"],
        "carol": ["files/old.conf"],
        "dave": ["files/bad.conf"],
        "frank": [],
    }
    assert git(repository, "status", "--porcelain") == ""


def test_a_commit_leaves_out_what_somebody_else_staged(
    repository: InventoryRepository,
) -> None:
    # What a service killed between `git add` and `git commit` leaves behind.
    (repository.path / "left.conf").write_text("staged and never committed\n")
    git(repository, "add", "left.conf")

    written = repository.commit(content="one\n", message="first", author="alice")
    event = repository.record("collection: installed", "bob")

    assert carried(repository, written.hash) == [INVENTORY_FILENAME]
    assert carried(repository, event.hash) == []


def test_two_saves_from_the_same_reading_leave_one_of_them(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = signed_in.get("/api/v1/inventory/raw").text
    read_at = signed_in.get("/api/v1/inventory").json()["commit"]
    # Both have passed the first look at `If-Match` by the time they get here.
    monkeypatch.setattr(
        InventoryService,
        "check_document",
        Meeting().before(InventoryService.check_document),
    )

    def save(note: str):
        return signed_in.put(
            "/api/v1/inventory/raw",
            json={"document": f"{raw}# {note}\n"},
            headers={"If-Match": read_at},
        )

    answers = together(partial(save, "alice"), partial(save, "bob"))

    assert sorted(answer.status_code for answer in answers) == [200, 409]
    refused = next(answer for answer in answers if answer.status_code == 409)
    assert refused.json()["error"]["code"] == "stale_write"
    assert signed_in.get("/api/v1/inventory/history").json()[1]["hash"] == read_at


# A change computed from a reading


def test_two_guests_declared_at_once_are_both_in_the_file(
    inventory: InventoryService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        inventory, "check_document", Meeting().before(inventory.check_document)
    )

    def declare(name: str):
        return inventory.declare_guest(name, {"vm_disk": "../files/a.qcow2"}, "alice")

    together(partial(declare, "guest1"), partial(declare, "guest2"))

    assert set(inventory.state().inventory.guests) == {"guest1", "guest2"}


def test_two_forms_saved_at_once_keep_both_changes(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        InventoryService, "save", Meeting().before(InventoryService.save)
    )

    def change(field: str, value: str):
        return signed_in.patch(
            "/api/v1/inventory/hosts/seapath-machine",
            json={"changes": {field: value}},
        )

    answers = together(
        partial(change, "ptp_interface", "eno12419"),
        partial(change, "gateway_addr", "192.168.200.254"),
    )

    assert [answer.status_code for answer in answers] == [200, 200]
    host = signed_in.get("/api/v1/inventory").json()["inventory"]["hosts"][
        "seapath-machine"
    ]
    assert host["ptp_interface"] == "eno12419"
    assert host["gateway_addr"] == "192.168.200.254"


def test_a_ptp_setup_keeps_a_network_entry_written_since_it_was_planned(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The setup adds its entries to the dictionary it read, and writes it whole.
    _import(signed_in, WORKLOADS)
    inventory = signed_in.app.state.inventory_service
    planned, written = threading.Event(), threading.Event()
    write = InventoryService.write_variables

    def overtaken(*args: Any, **kwargs: Any) -> Any:
        planned.set()
        written.wait(0.5)
        return write(*args, **kwargs)

    monkeypatch.setattr(InventoryService, "write_variables", overtaken)
    entry = {"50-site": [{"Match": [{"Name": "eno9"}]}]}

    def by_the_site() -> None:
        assert planned.wait(3)
        value = {NETWORK: entry}
        write(
            inventory,
            [(Scope("host", "elabo1"), value)],
            {"elabo1": value},
            "network: add 50-site",
            "bob",
        )
        written.set()

    answer, _ = together(
        lambda: signed_in.post(
            "/api/v1/inventory/ptp",
            json={"interfaces": {"elabo1": "eno4"}, "vlan": 100},
        ),
        by_the_site,
    )

    assert answer.status_code == 200, answer.text
    document = yaml.safe_load(signed_in.get("/api/v1/inventory/raw").text)
    assert "50-site" in document["all"]["hosts"]["elabo1"][NETWORK]


def test_a_workload_added_while_a_run_forgets_another_stays(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The listener of a deployment run writes `cluster_containers` from the
    # run's own thread, and the whole mapping is what it writes.
    _import(signed_in, WORKLOADS)
    record = _record(signed_in)
    containers = signed_in.app.state.container_service
    monkeypatch.setattr(
        InventoryService,
        "declare_container",
        Meeting().before(InventoryService.declare_container),
    )

    together(
        lambda: _forget(signed_in, record),
        lambda: containers.write_workload(
            "added", {"quadlets": ["../files/added.container"]}, "alice"
        ),
    )

    assert sorted(_workloads(signed_in)) == ["added", "nginxquadlet", "protect"]


def test_the_commit_answered_is_never_newer_than_the_text_beside_it(
    repository: InventoryRepository,
    inventory: InventoryService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A text read before a commit and sent back under it passes `If-Match`."""
    seeded = repository.head()
    document = repository.read()
    read = repository.read

    def read_then_overtaken() -> str:
        text = read()
        monkeypatch.setattr(repository, "read", read)
        repository.commit(
            content=document + "# bob\n", message="overtakes", author="bob"
        )
        return text

    monkeypatch.setattr(repository, "read", read_then_overtaken)

    assert inventory.state().commit == seeded


# What reaches a commit


def test_a_file_moved_in_one_commit_leaves_its_old_name(
    repository: InventoryRepository,
) -> None:
    repository.write_file("old/a.conf", b"the same bytes\n", "files: add", "alice")

    moved = repository.commit(
        content="one\n",
        message="containers: update",
        author="alice",
        files={"new/a.conf": b"the same bytes\n"},
        removed=["old/a.conf"],
    )

    assert git(repository, "status", "--porcelain") == ""
    assert git(repository, "ls-files").split() == [INVENTORY_FILENAME, "new/a.conf"]
    assert moved.hash == repository.head()
    assert not (repository.path / "old").exists()


def test_a_file_name_is_never_read_as_a_pattern(
    repository: InventoryRepository,
) -> None:
    (repository.path / "other.conf").write_text("staged by somebody else\n")
    git(repository, "add", "other.conf")

    commit = repository.write_file("*.conf", b"mine\n", "files: add", "alice")

    assert carried(repository, commit.hash) == ["*.conf"]


def test_a_removed_file_git_never_held_does_not_stop_the_commit(
    repository: InventoryRepository,
) -> None:
    (repository.path / "left.conf").write_text("by an earlier failure\n")

    commit = repository.commit(
        content="one\n", message="first", author="alice", removed=["left.conf"]
    )

    assert carried(repository, commit.hash) == [INVENTORY_FILENAME]
    assert not (repository.path / "left.conf").exists()


@pytest.mark.parametrize(
    ("path", "commit_of"),
    [
        (
            "/api/v1/inventory/raw",
            lambda answer: answer.headers.get("X-Inventory-Commit"),
        ),
        ("/api/v1/inventory/ptp", lambda answer: answer.json()["commit"]),
        ("/api/v1/containers", lambda answer: answer.json()["inventory_commit"]),
    ],
)
def test_a_reading_to_save_against_names_a_commit_no_newer_than_itself(
    signed_in: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    commit_of: Callable[[Any], str | None],
) -> None:
    _import(signed_in, WORKLOADS)
    imported = signed_in.get("/api/v1/inventory").json()["commit"]
    assert commit_of(signed_in.get(path)) == imported
    repository = signed_in.app.state.inventory_service._repository
    read = repository.read

    def read_then_overtaken() -> str:
        text = read()
        monkeypatch.setattr(repository, "read", read)
        repository.commit(content=text + "# bob\n", message="overtakes", author="bob")
        return text

    monkeypatch.setattr(repository, "read", read_then_overtaken)

    # The answer is the text from before bob's commit, so a save made from it
    # has to be refused rather than written over what bob did.
    assert commit_of(signed_in.get(path)) == imported
    assert signed_in.get("/api/v1/inventory").json()["commit"] != imported


def test_an_inventory_nobody_committed_names_no_commit(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    repository = signed_in.app.state.inventory_service._repository
    monkeypatch.setattr(repository, "head", lambda: None)

    answer = signed_in.get("/api/v1/inventory/raw")

    assert answer.status_code == 200
    assert "X-Inventory-Commit" not in answer.headers


# A write that fails


def test_a_file_being_read_is_replaced_rather_than_rewritten(
    repository: InventoryRepository,
) -> None:
    repository.commit(content="one\n", message="first", author="alice")
    repository.write_file("files/a.conf", b"one\n", "files: add", "alice")

    with (
        repository.inventory_file.open() as inventory,
        (repository.path / "files/a.conf").open() as companion,
    ):
        repository.commit(content="two\n", message="second", author="alice")
        repository.write_file("files/a.conf", b"two\n", "files: update", "alice")

        # Whoever had opened it reads the version it opened, whole.
        assert inventory.read() == "one\n"
        assert companion.read() == "one\n"
    assert repository.read() == "two\n"


def test_replacing_a_file_keeps_its_mode(repository: InventoryRepository) -> None:
    repository.write_file("files/hook.sh", b"#!/bin/sh\n", "files: add", "alice")
    (repository.path / "files/hook.sh").chmod(0o755)

    repository.write_file("files/hook.sh", b"#!/bin/bash\n", "files: update", "alice")

    assert (repository.path / "files/hook.sh").stat().st_mode & 0o777 == 0o755


def test_a_commit_git_refuses_leaves_the_folder_as_it_was(
    repository: InventoryRepository,
) -> None:
    repository.commit(content="one\n", message="first", author="alice")
    repository.write_file("files/kept.conf", b"one\n", "files: add", "alice")
    head = repository.head()
    refuse_commits(repository)

    for write in (
        lambda: repository.commit(
            content="two\n",
            message="second",
            author="bob",
            files={"files/kept.conf": b"two\n", "added/new.conf": b"new\n"},
        ),
        lambda: repository.commit(
            content="two\n",
            message="second",
            author="bob",
            removed=["files/kept.conf"],
        ),
        lambda: repository.write_file("files/kept.conf", b"two\n", "update", "bob"),
        lambda: repository.write_file("added/new.conf", b"new\n", "add", "bob"),
        lambda: repository.delete_file("files/kept.conf", "remove", "bob"),
    ):
        with pytest.raises(RepositoryError, match="no space left on device"):
            write()

        assert repository.read() == "one\n"
        assert repository.read_file("files/kept.conf") == b"one\n"
        assert not (repository.path / "added").exists()
        assert git(repository, "status", "--porcelain") == ""
        assert repository.head() == head


def test_a_revert_that_conflicts_leaves_the_inventory_as_it_was(
    repository: InventoryRepository,
) -> None:
    repository.commit(content="one\n", message="first", author="alice")
    second = repository.commit(content="two\n", message="second", author="alice")
    repository.commit(content="three\n", message="third", author="bob")

    with pytest.raises(RepositoryError, match="changed again since"):
        repository.revert(second.hash, "alice")

    # Git writes its conflict markers in the file, which is the desired state
    # of the machines.
    assert repository.read() == "three\n"
    assert git(repository, "status", "--porcelain") == ""
    # And the next write is a write like any other.
    assert repository.commit(content="four\n", message="fourth", author="bob")


def test_a_file_an_earlier_failure_left_uncommitted_can_be_saved_and_removed(
    signed_in: TestClient, settings
) -> None:
    for name in ("saved.conf", "removed.conf"):
        (settings.inventory_dir / name).write_text("never committed\n")

    saved = signed_in.put(
        "/api/v1/inventory/files/saved.conf", content=b"never committed\n"
    )
    removed = signed_in.delete("/api/v1/inventory/files/removed.conf")

    # The same bytes as on disk, and git holds none of them yet.
    assert saved.json()["commit"] is not None
    assert removed.status_code == 200
    assert not (settings.inventory_dir / "removed.conf").exists()


# Previews


def test_two_previews_at_once_each_show_their_own_candidate(
    repository: InventoryRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    repository.commit(content="one\n", message="first", author="alice")
    listed: list[str] = []
    meeting = Meeting()
    run = repository._run

    def met(*args: Any, **kwargs: Any) -> str:
        meeting.wait()
        listed.extend(file.path for file in repository.files())
        return run(*args, **kwargs)

    monkeypatch.setattr(repository, "_run", met)

    alice, bob = together(
        lambda: repository.diff_against("alice\n"),
        lambda: repository.diff_against("bob\n"),
    )

    assert "+alice" in alice and "+bob" not in alice
    assert "+bob" in bob and "+alice" not in bob
    for shown in (alice, bob):
        assert shown.startswith("diff --git a/inventory.yaml b/inventory.yaml\n")
        assert "+++ b/inventory.yaml\n" in shown
    # A question writes nothing in the folder a run copies.
    assert set(listed) == {INVENTORY_FILENAME}


def test_a_preview_of_the_first_inventory_names_the_file(
    repository: InventoryRepository,
) -> None:
    shown = repository.diff_against("one\n")

    assert "--- /dev/null\n+++ b/inventory.yaml\n" in shown
    assert "+one" in shown


# The rest of the service, while a writer waits


def test_an_upload_waiting_for_its_turn_does_not_hold_the_service(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    waiting = threading.Event()
    turn = threading.Event()
    save = InventoryService.save_file

    def saved_late(*args: Any, **kwargs: Any) -> Any:
        waiting.set()
        turn.wait(3)
        return save(*args, **kwargs)

    monkeypatch.setattr(InventoryService, "save_file", saved_late)

    def ask() -> float:
        assert waiting.wait(3)
        asked = time.monotonic()
        assert signed_in.get("/api/v1/inventory/raw").status_code == 200
        answered = time.monotonic() - asked
        turn.set()
        return answered

    uploaded, answered = together(
        lambda: signed_in.put("/api/v1/inventory/files/a.conf", content=b"a\n"), ask
    )

    assert uploaded.status_code == 200
    assert answered < 2
