# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Three machines cabled the way the reference cluster inventory describes.

The fake the cluster proposal is read against, in the suite and under
`SEAPATH_WEBUI_USE_FAKES`, where the wizard reads these three instead of
reaching another machine.

`inventories/examples/seapath-cluster.yaml` names its machines `node1` to
`node3`, administers them on `eno1` in 192.168.200.0/24, gives node1 and node2
`eno2` and `eno3` for the ring and node3 `enp2s0` and `enp3s0`, and puts each
machine's `team0_0` towards the next one. These are those three machines, as
the survey reads them, and what the link probe would see between them. The
NIC names differ on node3 on purpose: it is what keeps a proposal from
passing by assuming identical hardware.
"""

from __future__ import annotations

from app.hosts.models import (
    BlockDevice,
    CpuReading,
    InterfaceAddress,
    NetworkInterface,
    NetworkReading,
    NodeIdentity,
)
from app.hosts.neighbours import Neighbour
from app.hosts.survey import SurveyedDisk, SurveyedMachine
from app.runs.linkprobe import LinkObservation

OSD_DISK = "/dev/disk/by-path/pci-0000:03:00.0-scsi-0:2:1:0"
SYSTEM_DISK = "/dev/disk/by-path/pci-0000:03:00.0-scsi-0:2:0:0"

# node, last octet, ring NICs, the MAC prefix its NICs share
_NODES = (
    ("node1", 121, ("eno2", "eno3"), "3c:ec:ef:00:01"),
    ("node2", 122, ("eno2", "eno3"), "3c:ec:ef:00:02"),
    ("node3", 123, ("enp2s0", "enp3s0"), "3c:ec:ef:00:03"),
)


def mac(node: int, nic: str) -> str:
    prefix = _NODES[node][3]
    suffix = {"eno1": "10", "eno12419": "40"}.get(nic)
    if suffix is None:
        suffix = "20" if nic == _NODES[node][2][0] else "30"
    return f"{prefix}:{suffix}"


def machine(
    index: int,
    *,
    hostname: str | None = None,
    disks: bool = True,
    up: tuple[str, ...] = (),
    address: str | None = None,
) -> SurveyedMachine:
    name, octet, ring, _ = _NODES[index]
    address = address or f"192.168.200.{octet}"

    def nic(
        nic_name: str, addresses: list[InterfaceAddress] | None = None, **extra
    ) -> NetworkInterface:
        return NetworkInterface(
            name=nic_name,
            kind="physical",
            mac=mac(index, nic_name),
            operstate="up" if addresses or nic_name in up else "down",
            carrier=True if addresses or nic_name in up else None,
            speed_mbps=1000 if addresses or nic_name in up else None,
            driver="igb",
            addresses=addresses or [],
            **extra,
        )

    interfaces = [
        NetworkInterface(name="lo", kind="loopback", mac="00:00:00:00:00:00"),
        nic(
            "eno1",
            [InterfaceAddress(address=address, prefix_length=24, family="inet")],
        ),
        nic(ring[0]),
        nic(ring[1]),
        nic("eno12419"),
    ]
    devices = [
        SurveyedDisk(
            device=BlockDevice(
                name="sda",
                path="/dev/sda",
                by_path=SYSTEM_DISK,
                size_bytes=480 * 10**9,
                partitions=["sda1", "sda2"],
                claimed=True,
                claim_reason="The device carries partitions.",
            ),
            usable=False,
            reason="The device carries partitions.",
        )
    ]
    if disks:
        devices.append(
            SurveyedDisk(
                device=BlockDevice(
                    name="sdb",
                    path="/dev/sdb",
                    by_path=OSD_DISK,
                    size_bytes=960 * 10**9,
                    model="SSDSC2KG960G8",
                    rotational=False,
                    claimed=False,
                ),
                usable=True,
            )
        )
    return SurveyedMachine(
        address=address,
        identity=NodeIdentity(
            hostname=hostname or name,
            seapath_distro="Debian",
            admin_account="admin",
        ),
        cpu=CpuReading(online=8, present=8),
        network=NetworkReading(
            interfaces=interfaces,
            default_route_interface="eno1",
            default_gateway="192.168.200.1",
        ),
        disks=devices,
        ptp_interfaces=["eno12419"],
        admin_up=["eno1", "lo", *up],
    )


def machines() -> list[SurveyedMachine]:
    return [machine(index) for index in range(3)]


def probe() -> list[LinkObservation]:
    """What the link probe sees on the reference ring.

    node1 eno2 to node2 eno3, node2 eno2 to node3 enp3s0, node3 enp2s0 to
    node1 eno3: every machine's first ring NIC towards the next one. And the
    PTP NIC has a carrier with nothing of ours at the other end.
    """
    cables = [
        ((0, "eno2"), (1, "eno3")),
        ((1, "eno2"), (2, "enp3s0")),
        ((2, "enp2s0"), (0, "eno3")),
    ]
    seen: list[LinkObservation] = []
    for one, other in cables:
        for near, far in ((one, other), (other, one)):
            seen.append(
                LinkObservation(
                    address=f"192.168.200.{_NODES[near[0]][1]}",
                    interface=near[1],
                    carrier=True,
                    speed_mbps=1000,
                    ipv6=True,
                    neighbours=[mac(*far)],
                )
            )
    for index in range(3):
        seen.append(
            LinkObservation(
                address=f"192.168.200.{_NODES[index][1]}",
                interface="eno12419",
                carrier=True,
                speed_mbps=1000,
                ipv6=True,
                neighbours=["00:1b:21:ff:ff:01"],
            )
        )
    return seen


def by_address() -> dict[str, SurveyedMachine]:
    return {machine.address: machine for machine in machines()}


def neighbours() -> dict[str, Neighbour]:
    """What the scan finds: the two machines besides the one serving the page."""
    return {
        f"192.168.200.{octet}": Neighbour(
            address=f"192.168.200.{octet}",
            hostname=name,
            fingerprint=f"SHA256:{octet:02x}" + ":00" * 31,
            version="0.0.0",
        )
        for name, octet, _, _ in _NODES[1:]
    }
