# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""One run at a time for the machines of an inventory, whichever node launches it.

Each node takes its own lock and then reads the others'. The nodes here are two
services with a store each, and the command one sends the other is run by a real
shell against the other's directory, so what is tested is the script a machine
would run. See D84.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.errors import ApiError
from app.hosts.remote import RemoteRefused, RemoteRequest
from app.runs import elsewhere, fake
from app.runs import service as run_service
from app.runs.adapter import RunOutcome
from app.runs.elsewhere import PeerRuns
from app.runs.install import LOCK_DESCRIPTION, LOCK_ID
from app.runs.models import RunState
from app.runs.store import RunStore
from app.trust import known_hosts
from tests.fakes import asked
from tests.test_runs import build, inventory, trust, wait_for  # noqa: F401
from tests.test_runs_queue import GatedAdapter
from tests.test_software import _cluster

ADDRESSES = {"node1": "192.168.200.1", "node2": "192.168.200.2"}
PLAYBOOK = "seapath_setup_main"


@pytest.fixture(autouse=True)
def soon(monkeypatch: pytest.MonkeyPatch) -> None:
    """The waits of a node that found a run elsewhere, shortened."""
    monkeypatch.setattr(run_service, "_ELSEWHERE_FIRST_SECONDS", 0.02)
    monkeypatch.setattr(run_service, "_ELSEWHERE_LONGEST_SECONDS", 0.1)


class Cluster:
    """Two machines, their stores, and the shell between them."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.stores = {name: RunStore(tmp_path / name / "runs") for name in ADDRESSES}
        self.requests: list[RemoteRequest] = []
        self.before_answer: Callable[[RemoteRequest], None] = lambda request: None
        self.units = dict.fromkeys(ADDRESSES, "active")
        self.known_hosts = tmp_path / "known_hosts"
        self.accept(*ADDRESSES.values())
        self.site_key: tuple[Path, ...] = (tmp_path / "site_key",)
        tools = tmp_path / "bin"
        tools.mkdir()
        # `sudo -n /bin/sh -c ...` and `systemctl is-active <unit>`, which are
        # the only two programs the command needs besides the shell's own.
        (tools / "sudo").write_text('#!/bin/sh\nshift\nexec "$@"\n')
        (tools / "systemctl").write_text(
            '#!/bin/sh\n[ "$1 $2" = "is-active seapath-webui.service" ] || exit 9\n'
            '[ -n "$UNIT" ] || { echo "Failed to connect to bus" >&2; exit 1; }\n'
            'echo "$UNIT"\n[ "$UNIT" = active ]\n'
        )
        for tool in tools.iterdir():
            tool.chmod(0o755)
        self.path = f"{tools}{os.pathsep}{os.environ['PATH']}"

    def accept(self, *addresses: str) -> None:
        known_hosts.peer_record_file(self.known_hosts).unlink(missing_ok=True)
        known_hosts.accept_peers(
            self.known_hosts,
            {
                address: ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIpeer"]
                for address in addresses
            },
        )

    def run(self, request: RemoteRequest) -> str:
        """What `ssh` would do, minus the network."""
        self.requests.append(request)
        self.before_answer(request)
        name = next(
            name for name, address in ADDRESSES.items() if address == request.address
        )
        # The path is the same on every machine, and here each has its own.
        command = request.command.replace(
            str(self.tmp_path / "shared"), str(self.tmp_path / name / "runs")
        )
        done = subprocess.run(
            ["/bin/sh", "-c", command],
            capture_output=True,
            text=True,
            env={"PATH": self.path, "UNIT": self.units[name]},
            check=False,
        )
        if done.returncode:
            raise RemoteRefused(done.stderr.strip(), status=done.returncode)
        return done.stdout

    def peers(self, this_host: str | None, hosts: dict | None = None) -> PeerRuns:
        declared = {
            name: SimpleNamespace(ansible_host=address)
            for name, address in (hosts or ADDRESSES).items()
        }
        state = SimpleNamespace(
            this_host=this_host, inventory=SimpleNamespace(hosts=declared)
        )
        return PeerRuns(
            inventory=SimpleNamespace(desired=lambda: state),
            remote=self,
            keys=SimpleNamespace(
                private_key_file=self.tmp_path / "self_key",
                known_hosts_file=self.known_hosts,
                extra_key_files=lambda: self.site_key,
            ),
            ansible_user="ansible",
            runs_dir=self.tmp_path / "shared",
        )


@pytest.fixture
def cluster(tmp_path: Path) -> Cluster:
    return Cluster(tmp_path)


@pytest.fixture
def node(cluster, inventory, trust, tmp_path):  # noqa: F811
    """One of the two services, over its own store."""

    def make(name: str, adapter, hosts: dict | None = None, this_host: str = ""):
        return build(
            cluster.stores[name],
            inventory,
            trust,
            adapter,
            tmp_path,
            peers=cluster.peers(this_host or name, hosts),
        )

    return make


def until(condition: Callable[[], bool], what: str) -> None:
    deadline = time.time() + 5
    while not condition():
        assert time.time() < deadline, what
        time.sleep(0.005)


# What a launch does with a run going on another machine


def test_a_run_waits_for_the_one_going_on_another_machine(cluster, node) -> None:
    there, here = GatedAdapter(), GatedAdapter()
    first = node("node2", there).launch(PLAYBOOK, "bob")
    there.wait_started(1)
    service = node("node1", here)

    second = service.launch(PLAYBOOK, "alice")

    assert second.state is RunState.QUEUED
    assert "node2" in second.message
    assert first.id in second.message
    assert cluster.stores["node1"].load(second.id).message == second.message
    assert [record.id for record in service.queued()] == [second.id]
    # Waiting holds nothing: the other machine's next run must not find a lock
    # here that belongs to nobody going.
    assert not cluster.stores["node1"].locked()
    time.sleep(0.2)
    assert here.gates == []

    there.release(0)
    here.wait_started(1)
    going = service.get(second.id)
    assert going.state is RunState.RUNNING
    assert going.message is None
    here.release(0)
    assert wait_for(service, second.id).state is RunState.SUCCESS


def test_a_launch_that_does_not_wait_is_refused_with_the_machine_named(
    cluster, node
) -> None:
    there = GatedAdapter()
    first = node("node2", there).launch(PLAYBOOK, "bob")
    there.wait_started(1)
    service = node("node1", fake.FakeRunAdapter())

    with pytest.raises(ApiError) as refused:
        service.launch(PLAYBOOK, "alice", queue=False)

    assert refused.value.status_code == 409
    assert refused.value.code == "run_in_progress"
    assert "node2" in refused.value.message
    assert first.id in refused.value.message
    assert refused.value.detail == {"machines": ["node2"]}
    # Refused means it never was: no record, no directory and no lock.
    assert service.list() == []
    assert cluster.stores["node1"].directories() == []
    assert not cluster.stores["node1"].locked()
    there.release(0)


def test_two_nodes_launching_at_once_never_run_together(cluster, node) -> None:
    """Both have taken their lock before either reads the other's."""
    going, together = [], []

    class Watched(fake.FakeRunAdapter):
        def execute(self, *args, **kwargs) -> RunOutcome:
            going.append(self)
            together.append(len(going))
            time.sleep(0.05)
            going.remove(self)
            return super().execute(*args, **kwargs)

    both = threading.Barrier(2)
    met = []

    def meet(_request: RemoteRequest) -> None:
        if len(met) < 2:
            met.append(None)
            both.wait(5)

    cluster.before_answer = meet
    services = [node(name, Watched()) for name in ADDRESSES]
    records = [None, None]

    def launch(index: int) -> None:
        records[index] = services[index].launch(PLAYBOOK, "alice")

    threads = [threading.Thread(target=launch, args=(index,)) for index in (0, 1)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)

    for service, record in zip(services, records, strict=True):
        assert wait_for(service, record.id).state is RunState.SUCCESS
    assert together == [1, 1]


def test_a_run_going_here_is_seen_from_there(cluster, node) -> None:
    here = GatedAdapter()
    service = node("node1", here)
    service.launch(PLAYBOOK, "alice")
    here.wait_started(1)

    answer = cluster.peers("node2").ask("another")

    assert list(answer.going) == ["node1"]
    here.release(0)


def test_a_waiting_run_keeps_its_place_ahead_of_the_ones_behind_it(
    cluster, node
) -> None:
    there, here = GatedAdapter(), fake.FakeRunAdapter()
    node("node2", there).launch(PLAYBOOK, "bob")
    there.wait_started(1)
    service = node("node1", here)
    waiting = [
        service.launch(PLAYBOOK, "alice"),
        service.launch("seapath_setup_hardening", "alice"),
    ]
    assert [record.id for record in service.queued()] == [r.id for r in waiting]

    there.release(0)

    for record in waiting:
        assert wait_for(service, record.id).state is RunState.SUCCESS
    assert [request.run_id for request in here.requests] == [r.id for r in waiting]


def test_a_run_waiting_for_another_machine_is_taken_out_like_any_other(
    cluster, node
) -> None:
    there, here = GatedAdapter(), fake.FakeRunAdapter()
    node("node2", there).launch(PLAYBOOK, "bob")
    there.wait_started(1)
    service = node("node1", here)
    record = service.launch(PLAYBOOK, "alice")

    service.cancel(record.id)
    there.release(0)

    assert service.queued() == []
    time.sleep(0.2)
    assert service.get(record.id).state is RunState.CANCELLED
    assert here.requests == []
    until(lambda: not cluster.stores["node1"].locked(), "The lock was kept")


def test_a_run_taken_out_while_the_others_are_asked_never_starts(cluster, node) -> None:
    there, here = GatedAdapter(), fake.FakeRunAdapter()
    node("node2", there).launch(PLAYBOOK, "bob")
    there.wait_started(1)
    service = node("node1", here)
    record = service.launch(PLAYBOOK, "alice")
    # Held where this node has its own lock and is reading the other's.
    asking, answer = threading.Event(), threading.Event()

    def hold(_request: RemoteRequest) -> None:
        if cluster.stores["node1"].locked():
            asking.set()
            answer.wait(5)

    cluster.before_answer = hold
    there.release(0)
    assert asking.wait(5)

    service.cancel(record.id)
    answer.set()

    until(lambda: not cluster.stores["node1"].locked(), "The lock was kept")
    time.sleep(0.05)
    assert service.get(record.id).state is RunState.CANCELLED
    assert here.requests == []


def test_the_inventory_can_be_written_while_the_others_are_asked(
    cluster, node, inventory  # noqa: F811
) -> None:
    asking, answer = threading.Event(), threading.Event()

    def hold(_request: RemoteRequest) -> None:
        asking.set()
        answer.wait(5)

    cluster.before_answer = hold
    service = node("node1", fake.FakeRunAdapter())
    launching = threading.Thread(target=service.launch, args=(PLAYBOOK, "alice"))
    launching.start()
    assert asking.wait(5)
    written = threading.Event()

    def write() -> None:
        with inventory.writing():
            written.set()

    threading.Thread(target=write, daemon=True).start()
    try:
        assert written.wait(2), "A write waited for a machine to answer"
    finally:
        answer.set()
        launching.join(5)


# What does not hold a run back


def test_a_machine_that_does_not_answer_is_named_and_the_run_starts(
    cluster, node
) -> None:
    def gone(_request: RemoteRequest) -> None:
        raise RemoteRefused("ssh: connect to host node2 port 22:\nNo route to host.")

    cluster.before_answer = gone
    adapter = fake.FakeRunAdapter()
    service = node("node1", adapter)

    record = service.launch(PLAYBOOK, "alice")

    asked(adapter, record.id)
    done = wait_for(service, record.id)
    assert done.state is RunState.SUCCESS
    (warning,) = done.warnings
    assert "node2" in warning
    assert warning.endswith(
        "node2: ssh: connect to host node2 port 22: No route to host."
    )


def test_a_reading_that_breaks_does_not_keep_the_lock(cluster, node) -> None:
    def broken(_request: RemoteRequest) -> None:
        raise ValueError("a bug")

    cluster.before_answer = broken
    service = node("node1", fake.FakeRunAdapter())

    record = service.launch(PLAYBOOK, "alice")

    assert wait_for(service, record.id).state is RunState.SUCCESS
    until(lambda: not cluster.stores["node1"].locked(), "The lock was kept")


def test_a_node_without_the_site_key_says_whom_it_could_not_ask(cluster, node) -> None:
    cluster.site_key = ()
    service = node("node1", fake.FakeRunAdapter())

    done = wait_for(service, service.launch(PLAYBOOK, "alice").id)

    assert cluster.requests == []
    (warning,) = done.warnings
    assert "node2" in warning
    assert "site key" in warning


def test_a_machine_whose_host_key_was_never_accepted_is_not_connected_to(
    cluster, node
) -> None:
    cluster.accept()
    service = node("node1", fake.FakeRunAdapter())

    done = wait_for(service, service.launch(PLAYBOOK, "alice").id)

    assert cluster.requests == []
    (warning,) = done.warnings
    assert "node2" in warning
    assert "host key" in warning


def test_a_machine_alone_asks_nobody(cluster, node) -> None:
    service = node("node1", fake.FakeRunAdapter(), hosts={"node1": ADDRESSES["node1"]})

    done = wait_for(service, service.launch(PLAYBOOK, "alice").id)

    assert cluster.requests == []
    assert done.warnings == []


def test_a_collection_installed_on_another_machine_holds_nothing_back(cluster) -> None:
    cluster.stores["node2"].acquire(LOCK_ID, LOCK_DESCRIPTION)

    assert cluster.peers("node1").ask("mine").going == {}


def test_a_node_does_not_wait_for_its_own_lock_under_another_name(cluster) -> None:
    """An inventory that names no machine as this one lists this one too."""
    cluster.stores["node1"].acquire("mine")

    assert cluster.peers(None).ask("mine").going == {}


@pytest.mark.parametrize(
    ("unit", "going"),
    [
        ("active", True),
        ("reloading", True),
        # The run is still being stopped with the service.
        ("deactivating", True),
        # A run does not survive its service, so the lock is what is left of it.
        ("inactive", False),
        ("failed", False),
        ("activating", False),
    ],
)
def test_the_lock_of_a_service_that_is_down_is_ignored(cluster, unit, going) -> None:
    cluster.stores["node2"].acquire("theirs")
    cluster.units["node2"] = unit

    answer = cluster.peers("node1").ask("mine")

    assert bool(answer.going) is going
    assert answer.silent == {}


def test_a_machine_that_cannot_say_whether_its_service_runs_is_silent(cluster) -> None:
    cluster.stores["node2"].acquire("theirs")
    cluster.units["node2"] = ""

    answer = cluster.peers("node1").ask("mine")

    assert answer.going == {}
    assert "Failed to connect to bus" in answer.silent["node2"]


def test_a_lock_being_written_counts_as_held(cluster) -> None:
    """The file exists an instant before it names its holder."""
    store = cluster.stores["node2"]
    store.acquire("theirs")
    next((cluster.tmp_path / "node2/runs").glob(".lock")).write_text("")

    assert list(cluster.peers("node1").ask("mine").going) == ["node2"]


def test_an_answer_that_is_something_else_is_silence(cluster) -> None:
    peers = cluster.peers("node1")
    cluster.run = lambda request: "This account is currently not available.\n"
    peers._remote = SimpleNamespace(run=cluster.run)

    answer = peers.ask("mine")

    assert answer.going == {}
    assert "not available" in answer.silent["node2"]


def test_only_the_machines_waited_for_are_asked_again(cluster) -> None:
    hosts = {**ADDRESSES, "node3": "192.168.200.3"}

    cluster.peers("node1", hosts).ask("mine", only=("node2",))

    assert [request.address for request in cluster.requests] == [ADDRESSES["node2"]]


# The reading itself


def test_the_command_reads_and_writes_nothing() -> None:
    assert elsewhere.command(Path("/var/lib/seapath-webui/runs")) == (
        "sudo -n /bin/sh -c '"
        'case "$(systemctl is-active seapath-webui.service)" in '
        '"") exit 1 ;; '
        "active|reloading|deactivating) "
        "if [ -e /var/lib/seapath-webui/runs/.lock ]; then "
        "echo seapath-webui-lock held; "
        "cat /var/lib/seapath-webui/runs/.lock 2>/dev/null || :; "
        "else echo seapath-webui-lock free; fi ;; "
        "*) echo seapath-webui-lock free ;; "
        "esac'"
    )


def test_a_machine_that_is_gone_costs_seconds(cluster) -> None:
    cluster.peers("node1").ask("mine")

    (request,) = cluster.requests
    assert request.connect_timeout <= 5
    assert request.timeout <= 10
    assert request.extra_key_files == cluster.site_key
    assert request.user == "ansible"


def test_the_waits_grow_and_are_never_the_same_on_two_nodes(monkeypatch) -> None:
    monkeypatch.setattr(run_service, "_ELSEWHERE_FIRST_SECONDS", 2.0)
    monkeypatch.setattr(run_service, "_ELSEWHERE_LONGEST_SECONDS", 15.0)

    first = {run_service._pause(1) for _ in range(50)}
    late = {run_service._pause(30) for _ in range(50)}

    assert len(first) > 1
    assert all(1.0 <= pause <= 2.0 for pause in first)
    assert all(7.5 <= pause <= 15.0 for pause in late)


# Through the application


def test_the_service_asks_the_other_machines_of_its_inventory(
    signed_in, settings, run_adapter, remote_runner, tmp_path
) -> None:
    client = signed_in
    key = tmp_path / "site_key"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True
    )
    _cluster(client, settings, key)
    remote_runner.requests.clear()
    body = {"playbook": "seapath_setup_main"}

    answer = client.post("/api/v1/runs", json=body)

    assert answer.status_code == 202, answer.text
    command = elsewhere.command(settings.runs_dir)
    assert sorted(
        request.address
        for request in remote_runner.requests
        if request.command == command
    ) == ["192.168.200.126", "192.168.200.127"]
    asked(run_adapter, answer.json()["run_id"])
    until(
        lambda: client.get("/api/v1/runs/queue").json()["going"] is None,
        "The run never ended",
    )

    remote_runner.answers = {
        "is-active seapath-webui": "seapath-webui-lock held\nabc\nRun abc\n"
    }
    until(lambda: not (settings.runs_dir / ".lock").exists(), "The lock was never free")
    refused = client.post("/api/v1/runs", json=body)

    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "run_in_progress"
    assert "Run abc" in refused.json()["error"]["message"]
