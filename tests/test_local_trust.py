# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The trust this node has with itself, kept up to its addresses between starts.

A service that started before the administration address was up recorded no
address at all, and the first run into this very machine ended on `Host key
verification failed`. The refresh before every run is what makes the start's
timing irrelevant.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.bootstrap import (
    RefreshingRemoteRunner,
    node_addresses,
    refresh_local_trust,
    run_startup_tasks,
)
from app.core.settings import Settings
from app.hosts.fake import FakeHostReader
from app.hosts.models import InterfaceAddress, NetworkReading
from app.hosts.remote import FakeRemoteRunner, RemoteRefused, RemoteRequest
from app.inventory.repository import InventoryRepository
from app.inventory.service import InventoryService
from app.runs.service import RunPaths, RunService
from app.runs.store import RunStore
from app.trust import authorized_keys, known_hosts
from app.trust.service import TrustService
from tests.fakes import write_fake_collection

HOST_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIhostkey"
SITE_KEY = "ssh-rsa AAAAsite ansible@control-machine"


class AddresslessReader(FakeHostReader):
    """The machine as it reads before its static address is configured."""

    def network(self) -> NetworkReading:
        reading = super().network()
        for interface in reading.interfaces:
            if interface.name == reading.default_route_interface:
                interface.addresses = []
        return reading


def trust_for(settings: Settings) -> TrustService:
    settings.ansible_ssh_dir.mkdir(parents=True, exist_ok=True)
    settings.authorized_keys_file.write_text(SITE_KEY + "\n")
    return TrustService(
        ssh_dir=settings.ssh_dir,
        authorized_keys_file=settings.authorized_keys_file,
    )


def self_trust_line(settings: Settings) -> str:
    return next(
        line
        for line in settings.authorized_keys_file.read_text().splitlines()
        if "from=" in line
    )


def test_an_address_that_came_up_after_the_start_is_trusted_at_the_next_run(
    settings: Settings, host_tree: Path
) -> None:
    trust = trust_for(settings)
    known_hosts.ensure_local(
        settings.known_hosts_file, settings.ssh_config_dir, ["seapath-machine"]
    )
    trust.ensure_self_trust("seapath-machine", [])
    assert "192.168.200.125" not in settings.known_hosts_file.read_text()

    refresh_local_trust("seapath-machine", FakeHostReader(), trust, settings)

    assert (
        f"192.168.200.125 {HOST_KEY}"
        in settings.known_hosts_file.read_text().splitlines()
    )
    assert "192.168.200.125" in self_trust_line(settings)
    # The ISO's site key is the site's, and stays exactly where it was.
    assert settings.authorized_keys_file.read_text().splitlines()[0] == SITE_KEY


def test_a_refresh_keeps_the_keys_ssh_learnt_by_itself(
    settings: Settings, host_tree: Path
) -> None:
    # A guest accepting its host key on first use has it written by ssh into
    # the live file. Rewriting the file before each run would make every run a
    # first connection again.
    trust = trust_for(settings)
    settings.known_hosts_file.parent.mkdir(parents=True, exist_ok=True)
    settings.known_hosts_file.write_text(
        f"seapath-machine {HOST_KEY}\n10.132.159.193 ssh-ed25519 AAAAguest\n"
    )

    refresh_local_trust("seapath-machine", FakeHostReader(), trust, settings)

    assert "10.132.159.193 ssh-ed25519 AAAAguest" in (
        settings.known_hosts_file.read_text().splitlines()
    )


def test_a_refresh_with_nothing_moved_writes_nothing(
    settings: Settings, host_tree: Path
) -> None:
    names = ["seapath-machine", "192.168.200.125", "127.0.0.1", "localhost"]
    known_hosts.ensure_local(settings.known_hosts_file, settings.ssh_config_dir, names)

    assert not known_hosts.add_local(
        settings.known_hosts_file, settings.ssh_config_dir, names
    )


def test_the_start_without_an_address_still_trusts_the_loopback(
    settings: Settings, host_tree: Path, tmp_path: Path
) -> None:
    # What the start records when it comes too early: enough for the console,
    # and nothing the run into the administration address could use.
    trust = trust_for(settings)
    reader = AddresslessReader()
    inventory = InventoryService(InventoryRepository(tmp_path / "inventory"), reader)
    runs = RunService(
        store=RunStore(tmp_path / "runs"),
        adapter=None,
        inventory=inventory,
        trust=trust,
        paths=RunPaths(
            collections_root=write_fake_collection(tmp_path / "collections"),
            private_key_file=settings.self_private_key_file,
            known_hosts_file=settings.known_hosts_file,
            ssh_config_file=tmp_path / "root/.ssh/config",
        ),
        hostname="seapath-machine",
    )

    run_startup_tasks("seapath-machine", reader, trust, inventory, runs, settings)

    live = settings.known_hosts_file.read_text()
    assert f"127.0.0.1 {HOST_KEY}" in live
    assert "192.168.200.125" not in live
    assert "192.168.200.125" not in self_trust_line(settings)
    assert authorized_keys.installed(settings.authorized_keys_file)

    refresh_local_trust("seapath-machine", FakeHostReader(), trust, settings)

    assert f"192.168.200.125 {HOST_KEY}" in settings.known_hosts_file.read_text()
    assert "192.168.200.125" in self_trust_line(settings)


class StrictRunner:
    """Answers like ssh with `StrictHostKeyChecking=yes` and the `from=` clause.

    A connection succeeds only when `known_hosts` holds a key for the address
    and, for this node, when its own key is allowed from that address.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def run(self, request: RemoteRequest) -> str:
        if request.address not in known_hosts.recorded_names(request.known_hosts_file):
            raise RemoteRefused("Host key verification failed.", status=255)
        if request.address == "192.168.200.125" and (
            request.address not in self_trust_line(self.settings)
        ):
            raise RemoteRefused("Permission denied (publickey).", status=255)
        return "answered"


def request_for(settings: Settings, address: str) -> RemoteRequest:
    return RemoteRequest(
        address=address,
        user="ansible",
        command="true",
        private_key_file=settings.self_private_key_file,
        known_hosts_file=settings.known_hosts_file,
    )


def test_a_reading_into_an_address_that_came_up_after_the_start_is_repaired(
    settings: Settings, host_tree: Path
) -> None:
    # The wizard reading this node for the cluster proposal, before any run:
    # the peers an operator accepted answered and this node was refused.
    trust = trust_for(settings)
    known_hosts.ensure_local(
        settings.known_hosts_file, settings.ssh_config_dir, ["seapath-machine"]
    )
    trust.ensure_self_trust("seapath-machine", [])
    known_hosts.accept_peers(
        settings.known_hosts_file, {"192.168.200.126": ["ssh-ed25519 AAAApeer"]}
    )
    strict = StrictRunner(settings)
    with pytest.raises(RemoteRefused):
        strict.run(request_for(settings, "192.168.200.125"))

    runner = RefreshingRemoteRunner(
        strict,
        lambda: refresh_local_trust(
            "seapath-machine", FakeHostReader(), trust, settings
        ),
    )

    assert runner.run(request_for(settings, "192.168.200.125")) == "answered"
    assert runner.run(request_for(settings, "192.168.200.126")) == "answered"
    assert settings.authorized_keys_file.read_text().splitlines()[0] == SITE_KEY


def test_a_reading_into_a_recorded_address_repairs_nothing(
    settings: Settings, host_tree: Path
) -> None:
    names = ["seapath-machine", "192.168.200.125", "127.0.0.1", "localhost"]
    known_hosts.ensure_local(settings.known_hosts_file, settings.ssh_config_dir, names)
    repairs: list[None] = []
    runner = RefreshingRemoteRunner(
        FakeRemoteRunner({"true": "answered"}), lambda: repairs.append(None)
    )

    assert runner.run(request_for(settings, "192.168.200.125")) == "answered"
    assert repairs == []


def test_a_peer_nobody_accepted_is_still_refused_after_the_repair(
    settings: Settings, host_tree: Path
) -> None:
    trust = trust_for(settings)
    runner = RefreshingRemoteRunner(
        StrictRunner(settings),
        lambda: refresh_local_trust(
            "seapath-machine", FakeHostReader(), trust, settings
        ),
    )

    with pytest.raises(RemoteRefused, match="Host key verification failed"):
        runner.run(request_for(settings, "192.168.200.199"))
    assert "192.168.200.199" not in settings.known_hosts_file.read_text()


class GatewaylessReader(FakeHostReader):
    """A machine whose administration network has no gateway.

    The shape of a substation hypervisor on an isolated network: no default
    route at all, the administration address on an interface of its own, and
    other interfaces carrying the addresses of other networks.
    """

    def network(self) -> NetworkReading:
        reading = super().network()
        reading.default_route_interface = None
        reading.default_gateway = None
        for interface in reading.interfaces:
            if interface.name == "eno2":
                interface.addresses = [
                    InterfaceAddress(
                        address="12.64.1.201", prefix_length=24, family="inet"
                    )
                ]
        return reading


class DeclaredInventory:
    """The inventory, as far as the trust reads it: this node's entry."""

    def __init__(self, address: str) -> None:
        self.address = address

    def desired(self) -> SimpleNamespace:
        node = SimpleNamespace(ansible_host=self.address)
        return SimpleNamespace(
            inventory=SimpleNamespace(hosts={"hyper1": node}), this_host="hyper1"
        )


def test_a_machine_without_a_default_route_trusts_the_address_runs_connect_to(
    settings: Settings, host_tree: Path
) -> None:
    trust = trust_for(settings)
    reader = GatewaylessReader()

    refresh_local_trust(
        "seapath-machine",
        reader,
        trust,
        settings,
        DeclaredInventory("192.168.200.125"),
    )

    live = settings.known_hosts_file.read_text().splitlines()
    assert f"192.168.200.125 {HOST_KEY}" in live
    assert "192.168.200.125" in self_trust_line(settings)
    # Only the address the inventory names: the machine's other networks stay
    # out of the restriction.
    assert "12.64.1.201" not in settings.known_hosts_file.read_text()
    assert "12.64.1.201" not in self_trust_line(settings)
    assert settings.authorized_keys_file.read_text().splitlines()[0] == SITE_KEY


def test_an_inventory_address_this_machine_does_not_carry_is_not_trusted(
    settings: Settings, host_tree: Path
) -> None:
    # Recording this machine's key under an address another machine answers
    # on would hand that machine this one's identity.
    trust = trust_for(settings)

    refresh_local_trust(
        "seapath-machine",
        GatewaylessReader(),
        trust,
        settings,
        DeclaredInventory("192.168.200.200"),
    )

    assert "192.168.200.200" not in settings.known_hosts_file.read_text()
    assert "192.168.200.200" not in self_trust_line(settings)


def test_the_default_route_and_the_inventory_address_are_both_kept() -> None:
    # A machine whose inventory names an address off the default route's
    # interface is reached at that address by a run, and at the other by the
    # form's proposal: both are this machine.
    class SplitReader(FakeHostReader):
        def network(self) -> NetworkReading:
            reading = GatewaylessReader().network()
            reading.default_route_interface = "eno1"
            return reading

    assert node_addresses(SplitReader(), "12.64.1.201") == [
        "192.168.200.125",
        "12.64.1.201",
    ]
    assert node_addresses(SplitReader(), "192.168.200.125") == ["192.168.200.125"]
    assert node_addresses(GatewaylessReader(), None) == []
