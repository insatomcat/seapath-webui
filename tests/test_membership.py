# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The cluster a machine already belongs to, read from its own files.

The files below are the ones a node of the demo cluster carries, as
`configure_ha` and `network_buildhosts` wrote them.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.hosts import membership
from app.hosts.membership import Source
from app.hosts.models import InterfaceAddress, NetworkInterface, NetworkReading

HOSTS = """\
127.0.0.1\tlocalhost
::1\t\tlocalhost ip6-localhost ip6-loopback
ff02::1\t\tip6-allnodes
ff02::2\t\tip6-allrouters

192.168.55.1 node1 ccv1
192.168.55.2 node2 ccv2
192.168.55.3 node3 ccv3
10.132.159.74 ccv-admin ccv-admin
"""

COROSYNC = """\
totem {
\tversion: 2
\tcluster_name: seapath
}

nodelist {
\tnode {
\t\tring0_addr: node1
\t\tnodeid: 1
\t}
\tnode {
\t\tring0_addr: node2
\t\tnodeid: 2
\t}
\tnode {
\t\tring0_addr: node3
\t\tnodeid: 3
\t}
}

quorum {
\tprovider: corosync_votequorum
}
"""


def _network(team0: str | None = "192.168.55.1") -> NetworkReading:
    interfaces = [
        NetworkInterface(
            name="macvlan0",
            kind="virtual",
            addresses=[
                InterfaceAddress(
                    address="10.132.159.71", prefix_length=24, family="inet"
                )
            ],
        )
    ]
    if team0:
        interfaces.append(
            NetworkInterface(
                name="team0",
                kind="virtual",
                addresses=[
                    InterfaceAddress(address=team0, prefix_length=24, family="inet")
                ],
            )
        )
    return NetworkReading(interfaces=interfaces, default_route_interface="macvlan0")


@pytest.fixture
def etc(tmp_path: Path) -> Path:
    root = tmp_path / "etc"
    (root / "corosync").mkdir(parents=True)
    (root / "hosts").write_text(HOSTS)
    return root


def test_a_formed_cluster_is_read_from_its_nodelist(etc: Path) -> None:
    (etc / "corosync/corosync.conf").write_text(COROSYNC)
    (etc / "corosync/authkey").write_bytes(b"\0" * 128)

    found = membership.read(etc, etc / "corosync", _network())

    assert found is not None
    assert found.source is Source.COROSYNC
    assert found.network == "192.168.55.0/24"
    assert [m.names for m in found.members] == [
        ["node1", "ccv1"],
        ["node2", "ccv2"],
        ["node3", "ccv3"],
    ]
    assert [m.cluster_address for m in found.members] == [
        "192.168.55.1",
        "192.168.55.2",
        "192.168.55.3",
    ]
    assert found.includes("CCV2")
    assert not found.includes("elabo1")
    assert [m.shown for m in found.members] == ["ccv1", "ccv2", "ccv3"]


def test_the_default_corosync_conf_of_the_package_says_nothing(etc: Path) -> None:
    # Debian ships one, with a nodelist, on every machine. Without the authkey
    # nobody formed a cluster with it.
    (etc / "corosync/corosync.conf").write_text(COROSYNC)

    assert membership.read(etc, etc / "corosync", _network(team0=None)) is None


def test_a_cluster_network_names_the_machines_before_corosync_does(
    etc: Path,
) -> None:
    found = membership.read(etc, etc / "corosync", _network())

    assert found is not None
    assert found.source is Source.CLUSTER_NETWORK
    assert [m.shown for m in found.members] == ["ccv1", "ccv2", "ccv3"]
    assert "cluster network 192.168.55.0/24" in found.described()


def test_a_fresh_machine_belongs_to_nothing(etc: Path) -> None:
    (etc / "hosts").write_text("127.0.0.1 localhost\n10.132.159.71 seapath\n")

    assert membership.read(etc, etc / "corosync", _network(team0=None)) is None


def test_a_nodelist_naming_addresses_is_resolved_through_the_hosts_file(
    etc: Path,
) -> None:
    (etc / "corosync/corosync.conf").write_text(
        COROSYNC.replace("ring0_addr: node", "ring0_addr: 192.168.55.")
    )
    (etc / "corosync/authkey").write_bytes(b"\0")

    found = membership.read(etc, etc / "corosync", _network())

    assert found is not None
    assert [m.names for m in found.members][1] == ["node2", "ccv2"]
    assert found.members[1].cluster_address == "192.168.55.2"


def test_missing_files_read_as_no_cluster(tmp_path: Path) -> None:
    assert membership.read(tmp_path, tmp_path / "corosync", _network(None)) is None
