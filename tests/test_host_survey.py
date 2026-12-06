# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Reading another machine: the script that is sent, and what is made of it.

The script runs here, under `sh`, against the recorded machine every reader
test uses, so what is tested is the command a machine receives rather than a
description of it.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from app.hosts import survey
from app.hosts.remote import FakeRemoteRunner, RemoteRequest
from tests.hostfixture import build_host_tree

_IP = json.dumps(
    [
        {"ifname": "lo", "flags": ["LOOPBACK", "UP"], "addr_info": []},
        {
            "ifname": "eno1",
            "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"],
            "addr_info": [
                {"family": "inet", "local": "192.168.200.121", "prefixlen": 24}
            ],
        },
        {
            "ifname": "vlan100",
            "link": "eno1",
            "flags": ["UP"],
            "addr_info": [],
        },
    ]
)


def _run(root: Path) -> str:
    completed = subprocess.run(
        ["sh", "-c", survey.script(str(root))],
        capture_output=True,
        text=True,
        check=True,
    )
    # The recorded tree has no iproute2 to answer, so the record the script
    # opens for it is given the output a machine would print.
    head, _, _ = completed.stdout.rpartition("\x1eC ip -j addr show\n")
    return f"{head}\x1eC ip -j addr show\n{_IP}\n"


@pytest.fixture
def output(tmp_path: Path) -> str:
    return _run(build_host_tree(tmp_path / "machine"))


def test_the_machine_reads_as_its_own_reader_would_read_it(output: str) -> None:
    machine = survey.parse("192.168.200.121", output)

    assert machine.identity.hostname == "node1"
    assert machine.identity.admin_account == "admin"
    assert machine.identity.seapath_distro == "Debian"
    assert machine.cpu.online == 8
    assert machine.cpu.isolated == [4, 5, 6, 7]
    eno1 = next(i for i in machine.network.interfaces if i.name == "eno1")
    assert eno1.kind == "physical"
    assert eno1.driver == "igb"
    assert eno1.mac == "3c:ec:ef:00:11:22"
    assert [a.address for a in eno1.addresses] == ["192.168.200.121"]
    assert machine.network.default_route_interface == "eno1"
    assert machine.network.default_gateway == "192.168.200.1"
    assert machine.admin_up == ["eno1", "lo", "vlan100"]
    assert machine.lower == {"vlan100": "eno1"}


def test_only_an_empty_disk_with_a_stable_name_is_usable(output: str) -> None:
    disks = {d.device.name: d for d in survey.parse("x", output).disks}

    assert disks["sdb"].usable
    assert disks["sdb"].device.by_path.endswith("scsi-0:2:1:0")
    assert not disks["sda"].usable
    assert "partitions" in disks["sda"].reason
    assert not disks["sdc"].usable


def test_a_disk_with_a_signature_is_never_proposed(tmp_path: Path) -> None:
    root = build_host_tree(tmp_path / "machine")
    (root / "sys/block/sdb/dev").write_text("8:16\n")
    udev = root / "run/udev/data"
    udev.mkdir(parents=True)
    (udev / "b8:16").write_text("S:disk/by-id/x\nE:ID_FS_TYPE=LVM2_member\n")

    disk = next(
        d for d in survey.parse("x", _run(root)).disks if d.device.name == "sdb"
    )

    assert disk.signature == "LVM2_member"
    assert not disk.usable
    assert "wipe" in disk.reason


def test_the_corosync_authkey_is_tested_and_never_read(tmp_path: Path) -> None:
    root = build_host_tree(tmp_path / "machine")
    (root / "etc/corosync").mkdir(parents=True, exist_ok=True)
    (root / "etc/corosync/authkey").write_text("SECRET-MATERIAL")

    output = _run(root)

    assert "SECRET-MATERIAL" not in output
    assert survey.parse("x", output).identity.mode.value == "cluster"


def test_the_account_list_travels_as_its_uid_1000_line(output: str) -> None:
    assert "ansible:x:998" not in output
    assert "admin:x:1000:1000" in output


def test_a_record_outside_what_was_asked_is_dropped(output: str) -> None:
    hostile = (
        output
        + "\x1eF /root/.ssh/id_ed25519\nkey\n"
        + "\x1eF /sys/../../etc/shadow\nx\n"
        + "\x1eL /dev/disk/by-path/evil\n../../../../etc/passwd\n"
    )

    machine = survey.parse("192.168.200.121", hostile)

    assert any("2 records outside" in warning for warning in machine.warnings)


def test_a_machine_that_refuses_says_what_ssh_answered() -> None:
    remote = FakeRemoteRunner()
    remote.refusal = "Host key verification failed."

    def request(address: str, command: str) -> RemoteRequest:
        return RemoteRequest(
            address=address,
            user="ansible",
            command=command,
            private_key_file=Path("/k"),
            known_hosts_file=Path("/h"),
        )

    with pytest.raises(survey.SurveyRefused, match="Host key verification"):
        survey.read(remote, request, "192.168.200.122")
    assert remote.requests[0].command == survey.SCRIPT


def test_the_command_sent_reads_from_the_root_of_the_machine() -> None:
    assert survey.SCRIPT.startswith("R=''\n")


def test_the_cluster_a_machine_is_in_travels_with_it(tmp_path: Path) -> None:
    root = build_host_tree(tmp_path / "machine")
    (root / "etc/corosync").mkdir(parents=True, exist_ok=True)
    (root / "etc/corosync/authkey").write_text("SECRET-MATERIAL")
    (root / "etc/corosync/corosync.conf").write_text(
        "nodelist {\n  node {\n    ring0_addr: node1\n  }\n"
        "  node {\n    ring0_addr: node2\n  }\n}\n"
    )
    (root / "etc/hosts").write_text(
        "127.0.0.1 localhost\n192.168.55.1 node1 ccv1\n192.168.55.2 node2 ccv2\n"
    )

    output = _run(root)
    machine = survey.parse("192.168.200.121", output)

    assert "SECRET-MATERIAL" not in output
    assert machine.membership is not None
    assert [m.shown for m in machine.membership.members] == ["ccv1", "ccv2"]
