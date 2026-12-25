# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The cluster proposal, against the reference inventory and around it.

The claim is the one the renderer makes for a standalone machine: what this
service writes is equivalent to what an engineer writes by hand. Here the hand
written file is the upstream cluster example, and the machines are the three
it describes, so the proposal for them has to resolve to the same variables,
host for host.
"""

from __future__ import annotations

import subprocess
import tracemalloc
from pathlib import Path

import pytest
import yaml

from app.hosts.membership import Member, Membership, Source
from app.hosts.models import InterfaceAddress, NetworkInterface
from app.inventory.clusterproposal import (
    Evidence,
    Level,
    Proposal,
    WizardInput,
    candidates,
    propose,
)
from app.inventory.model import Mode
from app.inventory.parser import parse
from app.inventory.resolve import resolve
from app.inventory.validation import validate
from app.runs.linkprobe import LinkObservation
from tests import clusterfixture
from tests.conftest import ANSIBLE_INVENTORY

GOLDEN = Path(__file__).parent / "golden"

# What the reference inventory answers that discovery cannot know.
REFERENCE_ANSWERS = {
    "ntp_servers": ["185.254.101.25"],
    "dns_servers": ["192.168.200.1"],
    "grub_password": (
        "grub.pbkdf2.sha512.65536.REPLACE_WITH_GENERATED_SALT."
        "REPLACE_WITH_GENERATED_HASH"
    ),
}


def _propose(**changes) -> Proposal:
    data = {
        "machines": clusterfixture.machines(),
        "links": clusterfixture.probe(),
        "answers": dict(REFERENCE_ANSWERS),
        "this_address": "192.168.200.121",
    }
    data.update(changes)
    return propose(WizardInput(**data))


def _errors(proposal: Proposal) -> list[str]:
    return [note.message for note in proposal.notes if note.level is Level.ERROR]


def _question(proposal: Proposal, identifier: str):
    return next(q for q in proposal.questions if q.id == identifier)


# The reference


def test_the_proposal_resolves_to_the_reference_inventory() -> None:
    proposal = _propose()

    assert proposal.ready, proposal.notes
    ours = resolve(proposal.document)
    theirs = resolve((GOLDEN / "cluster-reference.yaml").read_text())
    # The example writes one DNS server as a string, which the role reads as
    # a list of one.
    for variables in theirs.values():
        variables["dns_servers"] = [variables["dns_servers"]]
    assert ours == theirs


def test_the_proposal_matches_its_golden_file() -> None:
    # The layout is part of what an operator reads, so it is held too.
    assert _propose().document == (GOLDEN / "proposed-cluster.yaml").read_text()


def test_the_proposal_is_a_valid_cluster_inventory() -> None:
    inventory = parse(_propose().document)

    assert inventory.mode is Mode.CLUSTER
    assert inventory.cluster_members == ["node1", "node2", "node3"]
    assert validate(inventory).valid


def test_the_proposal_is_deterministic() -> None:
    assert _propose().document == _propose().document


@pytest.mark.skipif(
    ANSIBLE_INVENTORY is None,
    reason="ansible-core is not installed in this environment",
)
def test_ansible_itself_parses_the_proposal(tmp_path: Path) -> None:
    path = tmp_path / "inventory.yaml"
    path.write_text(_propose().document)

    completed = subprocess.run(
        [str(ANSIBLE_INVENTORY), "--list", "-i", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    listed = yaml.safe_load(completed.stdout)
    assert sorted(listed["cluster_machines"]["hosts"]) == ["node1", "node2", "node3"]
    node3 = listed["_meta"]["hostvars"]["node3"]
    assert node3["team0_0"] == "enp2s0"
    assert node3["br_rstp_priority"] == 12288


def test_every_value_says_where_it_came_from() -> None:
    document = _propose().document

    assert "team0_0: eno2  # Cabled to node2 (eno3), seen by the link probe" in (
        document
    )
    assert "br_rstp_priority: 12288  # Do not modify, used by RSTP" in document


# The links


def test_without_the_probe_the_cluster_interfaces_are_asked() -> None:
    proposal = _propose(links=[])

    question = _question(proposal, "cluster_interfaces.192.168.200.123")
    assert question.required
    # A NIC with its own PTP clock is kept out of the guess.
    assert question.value == ["enp2s0", "enp3s0"]
    assert not proposal.ready
    assert proposal.document is not None


def test_answering_the_cluster_interfaces_settles_them() -> None:
    answers = dict(REFERENCE_ANSWERS)
    for index, pair in enumerate(
        (["eno2", "eno3"], ["eno2", "eno3"], ["enp2s0", "enp3s0"])
    ):
        answers[f"cluster_interfaces.192.168.200.{121 + index}"] = pair

    proposal = _propose(links=[], answers=answers)

    assert proposal.ready, proposal.notes
    assert {machine.evidence for machine in proposal.machines} == {Evidence.ANSWERED}


def test_one_interface_twice_is_refused() -> None:
    answers = dict(REFERENCE_ANSWERS)
    answers["cluster_interfaces.192.168.200.121"] = ["eno2", "eno2"]

    proposal = _propose(answers=answers)

    assert any("two different cluster interfaces" in m for m in _errors(proposal))
    assert not proposal.ready


def test_two_links_with_a_carrier_are_a_pair_whose_order_was_not_seen() -> None:
    machines = [
        clusterfixture.machine(0, up=("eno2", "eno3")),
        clusterfixture.machine(1, up=("eno2", "eno3")),
        clusterfixture.machine(2, up=("enp2s0", "enp3s0")),
    ]

    proposal = _propose(machines=machines, links=[])

    assert {machine.evidence for machine in proposal.machines} == {Evidence.CARRIER}
    assert proposal.ready, proposal.notes
    assert _question(proposal, "cluster_interfaces.192.168.200.121").unsure


def test_a_link_reaching_two_machines_is_said_to_be_on_a_switch() -> None:
    links = clusterfixture.probe()
    links[0] = links[0].model_copy(
        update={
            "neighbours": [
                clusterfixture.mac(1, "eno3"),
                clusterfixture.mac(2, "enp2s0"),
            ]
        }
    )

    proposal = _propose(links=links)

    assert any("on a switch" in note.message for note in proposal.notes)


def test_a_cluster_bridge_already_there_is_read_rather_than_proposed() -> None:
    machines = clusterfixture.machines()
    for index, machine in enumerate(machines):
        ring = [
            i
            for i in machine.network.interfaces
            if i.name.startswith(("eno2", "eno3", "enp"))
        ]
        for interface in ring:
            interface.master = "ovs-system"
            interface.carrier = True
        machine.network.interfaces.append(
            NetworkInterface(
                name="team0",
                kind="virtual",
                addresses=[
                    InterfaceAddress(
                        address=f"10.10.10.{11 + index}",
                        prefix_length=24,
                        family="inet",
                    )
                ],
            )
        )

    proposal = _propose(machines=machines, links=[])

    assert {machine.evidence for machine in proposal.machines} == {Evidence.CONFIGURED}
    assert _question(proposal, "cluster_network").value == "10.10.10.0/24"
    assert [m.cluster_address for m in proposal.machines] == [
        "10.10.10.11",
        "10.10.10.12",
        "10.10.10.13",
    ]


def test_the_nic_under_an_administration_vlan_is_never_a_candidate() -> None:
    machine = clusterfixture.machine(0)
    admin = next(i for i in machine.network.interfaces if i.name == "eno1")
    vlan = admin.model_copy(update={"name": "vlan100", "kind": "virtual"})
    admin.addresses = []
    machine.network.interfaces.append(vlan)
    machine.lower["vlan100"] = "eno1"

    names = [interface.name for interface in candidates(machine, "vlan100")]

    assert "eno1" not in names
    assert names == ["eno12419", "eno2", "eno3"]


# Names and roles


def test_machines_fresh_from_the_iso_with_one_name_are_renamed() -> None:
    machines = [clusterfixture.machine(i, hostname="seapath") for i in range(3)]

    proposal = _propose(machines=machines)

    assert [machine.name for machine in proposal.machines] == [
        "node1",
        "node2",
        "node3",
    ]
    assert _question(proposal, "name.192.168.200.121").unsure
    assert any("renames it" in note.message for note in proposal.notes)
    assert proposal.ready


def test_a_name_given_twice_is_refused() -> None:
    answers = dict(REFERENCE_ANSWERS)
    answers["name.192.168.200.122"] = "node1"

    assert any(
        "Two machines are called node1" in m for m in _errors(_propose(answers=answers))
    )


def test_a_machine_with_nothing_for_ceph_is_proposed_as_the_observer() -> None:
    machines = [
        clusterfixture.machine(0),
        clusterfixture.machine(1),
        clusterfixture.machine(2, disks=False),
    ]

    proposal = _propose(machines=machines)

    assert proposal.ready, proposal.notes
    assert _question(proposal, "role.192.168.200.123").unsure
    document = yaml.safe_load(proposal.document)
    assert list(document["observers"]["hosts"]) == ["node3"]
    assert list(document["hypervisors"]["hosts"]) == ["node1", "node2"]
    node3 = document["cluster_machines"]["hosts"]["node3"]
    assert "ceph_osd_disks" not in node3
    assert "ptp_interface" not in document["all"]["hosts"]["node3"]


def test_a_hypervisor_with_no_disk_is_refused() -> None:
    machines = [
        clusterfixture.machine(0),
        clusterfixture.machine(1),
        clusterfixture.machine(2, disks=False),
    ]
    answers = dict(REFERENCE_ANSWERS)
    answers["role.192.168.200.123"] = "hypervisor"

    proposal = _propose(machines=machines, answers=answers)

    assert _question(proposal, "osd_disks.192.168.200.123").required
    assert any("no Ceph disk" in m for m in _errors(proposal))
    assert not proposal.ready


def test_two_observers_are_refused() -> None:
    answers = dict(REFERENCE_ANSWERS)
    answers["role.192.168.200.122"] = "observer"
    answers["role.192.168.200.123"] = "observer"

    assert any(
        "at least two hypervisors" in m for m in _errors(_propose(answers=answers))
    )


def test_a_disk_with_a_signature_is_offered_with_what_it_costs() -> None:
    machine = clusterfixture.machine(0)
    disk = machine.disks[1]
    disk.usable = False
    disk.signature = "LVM2_member"
    disk.reason = (
        "It carries a LVM2_member signature, and the cephadm role would wipe it."
    )
    machines = [machine, clusterfixture.machine(1), clusterfixture.machine(2)]
    answers = dict(REFERENCE_ANSWERS)
    # Nothing else on it is usable, which alone would make it the observer.
    answers["role.192.168.200.121"] = "hypervisor"
    answers["osd_disks.192.168.200.121"] = [clusterfixture.OSD_DISK]

    proposal = _propose(machines=machines, answers=answers)

    option = _question(proposal, "osd_disks.192.168.200.121").options[0]
    assert "wipe" in option.warning
    assert any("wipe" in note.message for note in proposal.notes)


# The cluster network


def test_the_cluster_network_avoids_one_a_machine_already_has() -> None:
    machine = clusterfixture.machine(0)
    machine.network.interfaces.append(
        NetworkInterface(
            name="br-lab",
            kind="bridge",
            addresses=[
                InterfaceAddress(
                    address="192.168.55.9", prefix_length=24, family="inet"
                )
            ],
        )
    )

    proposal = _propose(machines=[machine, *clusterfixture.machines()[1:]])

    assert _question(proposal, "cluster_network").value == "192.168.56.0/24"
    assert proposal.machines[0].cluster_address == "192.168.56.1"


def test_a_cluster_network_overlapping_the_administration_one_is_refused() -> None:
    answers = dict(REFERENCE_ANSWERS)
    answers["cluster_network"] = "192.168.200.0/24"

    proposal = _propose(answers=answers)

    assert any("overlaps" in m for m in _errors(proposal))
    assert proposal.document is None


# The options


def test_conntrackd_leaves_the_machines_own_addresses_out() -> None:
    answers = dict(REFERENCE_ANSWERS)
    answers["conntrackd"] = True

    document = yaml.safe_load(_propose(answers=answers).document)

    ignored = document["cluster_machines"]["vars"]["conntrackd_ignore_ip_list"]
    assert "IPv4_address 127.0.0.1\n" in ignored
    assert "IPv4_address 192.168.200.121\n" in ignored
    assert "IPv4_address 192.168.55.3\n" in ignored


def test_a_grub_password_is_hashed_and_the_hash_becomes_the_answer() -> None:
    answers = dict(REFERENCE_ANSWERS)
    answers["grub_password"] = "correct horse"

    proposal = _propose(answers=answers)

    value = _question(proposal, "grub_password").value
    assert value.startswith("grub.pbkdf2.sha512.")
    assert "correct horse" not in proposal.document
    assert yaml.safe_load(proposal.document)["all"]["vars"]["grub_password"] == value


def test_the_service_image_is_pinned_to_the_version_each_machine_runs() -> None:
    machines = clusterfixture.machines()
    for machine in machines:
        machine.identity.service_image = "registry.example/seapath-webui:latest"
    versions = {m.address: "1.2.3" for m in machines}

    document = yaml.safe_load(_propose(machines=machines, versions=versions).document)

    assert document["all"]["vars"]["seapath_webui_image"] == (
        "registry.example/seapath-webui:1.2.3"
    )

    versions["192.168.200.123"] = "1.2.4"
    document = yaml.safe_load(_propose(machines=machines, versions=versions).document)
    assert "seapath_webui_image" not in document["all"]["vars"]
    assert document["all"]["hosts"]["node3"]["seapath_webui_image"].endswith(":1.2.4")


# Refusals


def test_a_cluster_is_three_machines() -> None:
    proposal = _propose(machines=clusterfixture.machines()[:2])

    assert proposal.document is None
    assert any("three hypervisors or two" in m for m in _errors(proposal))


def test_the_ptp_interface_is_proposed_only_when_one_nic_has_a_carrier() -> None:
    links = [link for link in clusterfixture.probe() if link.interface != "eno12419"]

    proposal = _propose(links=links)

    assert _question(proposal, "ptp_interface.192.168.200.121").value == ""
    assert (
        "ptp_interface"
        not in yaml.safe_load(proposal.document)["all"]["hosts"]["node1"]
    )


def test_an_observation_of_an_unknown_mac_reaches_nobody() -> None:
    links = clusterfixture.probe() + [
        LinkObservation(
            address="192.168.200.121",
            interface="eno9",
            carrier=True,
            neighbours=["de:ad:be:ef:00:01"],
        )
    ]

    proposal = _propose(links=links)

    assert proposal.ready
    assert not any("eno9" in note.message for note in proposal.notes)


# The clusters the machines already belong to


def _belonging(*hostnames: str) -> Membership:
    return Membership(
        source=Source.COROSYNC,
        network="192.168.55.0/24",
        members=[
            Member(names=[name], cluster_address=f"192.168.55.{index}")
            for index, name in enumerate(hostnames, start=1)
        ],
    )


def test_a_machine_of_another_cluster_is_refused_with_its_members_named() -> None:
    machines = clusterfixture.machines()
    machines[0].membership = _belonging("node1", "ccv2", "ccv3")

    proposal = _propose(machines=machines)

    errors = _errors(proposal)
    assert any(
        "node1 already belongs to a cluster of node1, ccv2 and ccv3" in message
        and "node2 and node3 are not part of it" in message
        for message in errors
    ), errors
    assert not proposal.ready


def test_three_machines_of_one_cluster_are_described_as_they_stand() -> None:
    machines = clusterfixture.machines()
    for machine in machines:
        machine.membership = _belonging("node1", "node2", "node3")

    proposal = _propose(machines=machines)

    assert proposal.ready, proposal.notes
    assert any("already form a cluster" in n.message for n in proposal.notes)


def test_a_cable_heard_from_one_end_only_is_read_from_that_end() -> None:
    # node1's two ring ports were up before the probe: it sent nothing on
    # them, so it heard nobody, while node2 and node3 heard node1 on theirs.
    links = [
        (
            link.model_copy(update={"neighbours": [], "sent": False})
            if link.address == "192.168.200.121" and link.interface in ("eno2", "eno3")
            else link
        )
        for link in clusterfixture.probe()
    ]

    assert _propose(links=links).document == _propose().document


def test_a_probe_seeing_only_other_machines_says_so() -> None:
    links = [
        (
            link.model_copy(update={"neighbours": ["02:00:00:00:00:01"]})
            if link.address == "192.168.200.121"
            else link
        )
        for link in clusterfixture.probe()
    ]
    # The other two no longer see node1 either: its cables go elsewhere.
    owned = {clusterfixture.mac(0, nic) for nic in ("eno2", "eno3", "eno12419")}
    links = [
        link.model_copy(
            update={"neighbours": [m for m in link.neighbours if m not in owned]}
        )
        for link in links
    ]

    proposal = _propose(links=links)

    assert any(
        "none of them is one of the three chosen" in note.message
        and note.host == "192.168.200.121"
        for note in proposal.notes
    )


# Answers and readings that do not fit together


def _on_the_ring(machine, address: str, prefix: int = 24) -> None:
    machine.network.interfaces.append(
        NetworkInterface(
            name="team0",
            kind="virtual",
            addresses=[
                InterfaceAddress(address=address, prefix_length=prefix, family="inet")
            ],
        )
    )


def test_a_machine_joining_two_configured_ones_takes_a_free_address() -> None:
    """A replaced machine: two of the three already hold their ring address."""
    machines = clusterfixture.machines()
    _on_the_ring(machines[1], "192.168.55.1")
    _on_the_ring(machines[2], "192.168.55.2")

    proposal = _propose(machines=machines)

    assert [m.cluster_address for m in proposal.machines] == [
        "192.168.55.3",
        "192.168.55.1",
        "192.168.55.2",
    ]


def test_one_ring_address_on_two_machines_is_refused() -> None:
    machines = clusterfixture.machines()
    for machine in machines:
        _on_the_ring(machine, "192.168.55.1")

    proposal = _propose(machines=machines)

    assert any("192.168.55.1" in message for message in _errors(proposal))
    assert not proposal.ready


def test_a_vast_cluster_network_is_not_listed_address_by_address() -> None:
    answers = {**REFERENCE_ANSWERS, "cluster_network": "10.0.0.0/8"}

    tracemalloc.start()
    proposal = _propose(answers=answers)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert [m.cluster_address for m in proposal.machines] == [
        "10.0.0.1",
        "10.0.0.2",
        "10.0.0.3",
    ]
    assert peak < 50 * 1024 * 1024


def test_a_ptp_port_answered_before_it_became_a_cluster_port_is_refused() -> None:
    """The page sends every answer back, the ones a later answer undid too."""
    machines = clusterfixture.machines()
    machines[0].ptp_interfaces = ["eno12419", "eno3"]
    address = machines[0].address
    answers = {
        **REFERENCE_ANSWERS,
        f"ptp_interface.{address}": "eno12419",
        f"cluster_interfaces.{address}": ["eno12419", "eno2"],
    }

    proposal = _propose(machines=machines, answers=answers)

    assert any("eno12419" in m and "PTP" in m for m in _errors(proposal))
    assert not proposal.ready
    assert "ptp_interface" not in resolve(proposal.document)["node1"]


@pytest.mark.parametrize("interface", ["eno9", "br0", "eno1"])
def test_a_cluster_interface_nobody_offered_is_refused(interface) -> None:
    address = "192.168.200.121"
    offered = _question(_propose(), f"cluster_interfaces.{address}").options
    assert interface not in [option.value for option in offered]
    answers = {
        **REFERENCE_ANSWERS,
        f"cluster_interfaces.{address}": [interface, "eno2"],
    }

    proposal = _propose(answers=answers)

    assert any(interface in message for message in _errors(proposal))
    assert not proposal.ready


def test_a_role_nobody_offered_is_refused() -> None:
    answers = {**REFERENCE_ANSWERS, "role.192.168.200.121": "hypervisr"}

    proposal = _propose(answers=answers)

    assert any("hypervisr" in message for message in _errors(proposal))
    assert not proposal.ready


def test_names_differing_by_their_case_alone_are_one_name() -> None:
    answers = {**REFERENCE_ANSWERS, "name.192.168.200.121": "NODE2"}

    proposal = _propose(answers=answers)

    assert any("Two machines are called" in message for message in _errors(proposal))


@pytest.mark.parametrize("name", ["yes", "123", "0x1f", "1e3", "null"])
def test_a_name_yaml_reads_as_something_else_is_quoted(name) -> None:
    answers = {**REFERENCE_ANSWERS, "name.192.168.200.121": name}

    proposal = _propose(answers=answers)

    assert proposal.ready, proposal.notes
    assert name in parse(proposal.document).cluster_members
    assert name in resolve(proposal.document)
