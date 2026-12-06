# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The cluster a machine already belongs to, in its own words.

Two files say it, both written by the upstream roles:

- `/etc/corosync/corosync.conf`, whose nodelist `configure_ha` renders. Debian
  ships a default `corosync.conf` in the package, so the nodelist is believed
  only next to an authkey, which only `corosync-keygen` writes. That is the
  test `LocalHostReader` makes for the mode, and the authkey is only tested
  for existence here too.
- `/etc/hosts`, where `network_buildhosts` writes one line per cluster
  machine: its cluster address, its inventory name and its hostname.

A formed cluster answers from the first, resolved through the second. Short of
one, a cluster network that `seapath_setup_network` configured still names
the machines on it: the lines of `/etc/hosts` whose address falls in the
network of `team0`, the bridge the cluster ring is.

What this gives the wizard is what the cluster network already settled, read
on the machine itself with nothing sent anywhere. It outranks every guess made
from the administration network.
"""

from __future__ import annotations

import ipaddress
import re
from enum import Enum
from pathlib import Path

from pydantic import BaseModel, Field

from app.hosts.models import NetworkReading

CLUSTER_BRIDGE = "team0"


class Source(str, Enum):
    COROSYNC = "corosync"
    """The nodelist of a formed cluster."""
    CLUSTER_NETWORK = "cluster_network"
    """The machines `/etc/hosts` places on the network of `team0`."""


class Member(BaseModel):
    names: list[str] = Field(
        description="Every name the files give it: inventory name, hostname"
    )
    cluster_address: str | None = None

    def is_called(self, name: str) -> bool:
        return name.lower() in (item.lower() for item in self.names)

    @property
    def shown(self) -> str:
        """The hostname, which `network_buildhosts` writes last on the line."""
        return self.names[-1]


class Membership(BaseModel):
    source: Source
    network: str | None = None
    """The cluster network, when an interface of the machine has an address in it."""
    members: list[Member] = Field(default_factory=list)

    def includes(self, name: str) -> bool:
        return any(member.is_called(name) for member in self.members)

    def described(self) -> str:
        """How the membership was read, for a sentence a person reads."""
        if self.source is Source.COROSYNC:
            return "its corosync configuration"
        return f"its cluster network {self.network}"


def read(etc: Path, corosync: Path, network: NetworkReading) -> Membership | None:
    """The cluster the machine whose files these are belongs to, or None."""
    hosts = _hosts(etc / "hosts")
    cluster_network = _cluster_network(network)

    nodes = _nodelist(corosync) if (corosync / "authkey").exists() else []
    if nodes:
        return Membership(
            source=Source.COROSYNC,
            network=str(cluster_network) if cluster_network else None,
            members=[_resolve(names, hosts) for names in nodes],
        )

    if cluster_network is None:
        return None
    members = [
        Member(names=names, cluster_address=address)
        for address, names in hosts
        if ipaddress.ip_address(address) in cluster_network
    ]
    if len(members) < 2:
        return None
    return Membership(
        source=Source.CLUSTER_NETWORK,
        network=str(cluster_network),
        members=members,
    )


def _cluster_network(network: NetworkReading) -> ipaddress.IPv4Network | None:
    for interface in network.interfaces:
        if interface.name != CLUSTER_BRIDGE:
            continue
        for address in interface.addresses:
            if address.family == "inet" and address.prefix_length:
                return ipaddress.IPv4Interface(
                    f"{address.address}/{address.prefix_length}"
                ).network
    return None


def _hosts(path: Path) -> list[tuple[str, list[str]]]:
    """The lines of a hosts file, address then names, loopback left out."""
    try:
        text = path.read_text()
    except OSError:
        return []
    lines: list[tuple[str, list[str]]] = []
    for raw in text.splitlines():
        fields = raw.split("#", 1)[0].split()
        if len(fields) < 2:
            continue
        try:
            address = ipaddress.ip_address(fields[0])
        except ValueError:
            continue
        if address.is_loopback or address.is_multicast:
            continue
        lines.append((str(address), fields[1:]))
    return lines


def _nodelist(corosync: Path) -> list[list[str]]:
    """The names each node of `corosync.conf`'s nodelist is given."""
    try:
        text = (corosync / "corosync.conf").read_text()
    except OSError:
        return []
    start = re.search(r"^\s*nodelist\s*\{", text, re.MULTILINE)
    if start is None:
        return []
    nodes = []
    blocks = re.split(r"^\s*node\s*\{", text[start.end() :], flags=re.MULTILINE)
    for block in blocks[1:]:
        names = re.findall(
            r"^\s*(?:name|ring0_addr)\s*:\s*(\S+)",
            block.split("}", 1)[0],
            re.MULTILINE,
        )
        if names:
            nodes.append(list(dict.fromkeys(names)))
    return nodes


def _resolve(names: list[str], hosts: list[tuple[str, list[str]]]) -> Member:
    """A nodelist entry, with what `/etc/hosts` says of the same machine."""
    for address, aliases in hosts:
        if address in names or any(name in aliases for name in names):
            merged = [name for name in names if name != address]
            merged += [alias for alias in aliases if alias not in merged]
            return Member(names=merged, cluster_address=address)
    address = next((name for name in names if _is_address(name)), None)
    return Member(
        names=[name for name in names if name != address] or names,
        cluster_address=address,
    )


def _is_address(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True
