# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""What another machine is, read the way this one reads itself.

The cluster proposal needs, for every machine it will describe, what the seed
inventory needs for this one: the administration interface and its address,
the NICs, the disks and their stable names, the CPUs, the account holding UID
1000. `LocalHostReader` already answers all of it from a filesystem root, and
its parsers are the ones the suite exercises against a recorded tree. So a
remote machine is read by building that tree here, from one `ssh` and one
command, and handing it to the same reader. There is one set of parsers, and a
machine read over SSH answers exactly what it would answer about itself.

The command is fixed and built here: a POSIX shell script that prints the files
the reader opens, the links it resolves and the one command it runs, each as a
record. It reads, and nothing else. Two choices in it are deliberate:

- **the corosync authkey is tested, never read.** The reader tells a cluster
  member from its presence, and this service must never hold its content, so
  the script sends an empty file in its place;
- **`/etc/passwd` is sent as its UID 1000 line alone.** That is the only line
  the reader looks at, and the account list of a machine has no reason to
  travel further than the question asked of it.

`/etc/hosts` and `corosync.conf` travel whole: they say which cluster the
machine already belongs to (see `app/hosts/membership.py`), and neither holds a
secret.

Two readings are added that the local reader cannot make from inside its
container, because it has no `/run/udev`: the filesystem or partition table
signature of each whole disk, which is what separates an empty disk from one
whose content `cephadm` would wipe, and the interface flags `ip` reports, which
separate a link that is down from one nobody brought up.

The tree is written under a temporary directory and removed as soon as it has
been read. Every path a record names is checked before anything is written:
an absolute path under the five roots the script reads, with no `..` in it,
since the text comes from another machine.
"""

from __future__ import annotations

import json
import re
import shlex
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, Field

from app.hosts import membership
from app.hosts.local import LocalHostReader
from app.hosts.membership import Membership
from app.hosts.models import (
    BlockDevice,
    CpuReading,
    NetworkReading,
    NodeIdentity,
)
from app.hosts.reader import CommandResult
from app.hosts.remote import RemoteRefused, RemoteRequest, RemoteRunner

# The separator between records. A byte no file the script reads contains, so
# the content of a record never needs escaping.
_RS = "\x1e"

# Where a record may point. Anything else is dropped, and said so.
_ALLOWED = re.compile(
    r"^/(sys|proc|etc|dev/disk/by-path|run/udev/data)(/[A-Za-z0-9_.:+@,=-]+)+$"
)

# The command the script runs, and the one the reader asks its runner for.
_IP_ADDR = "ip -j addr show"

# A filesystem below which a disk cannot hold an OSD: `ceph-volume` refuses
# devices under five gigabytes.
MINIMUM_OSD_BYTES = 5 * 1024**3

# The script. Every helper prints nothing when the thing it is asked about is
# not there, so a machine without PTP hardware, without a quadlet or without
# `/run/udev` answers with fewer records rather than an error.
#
#   F <path>     the content of a file follows, up to the next record
#   E <path>     the path exists; its content is not sent
#   D <path>     a directory
#   L <path>     a link, its target follows
#   C <command>  the output of a command follows
#
# `R` is the root the paths are read under, empty on a machine. The suite runs
# the same script against a recorded tree by giving it one, so what is tested
# is the script that is sent rather than a description of it.
_SCRIPT = r"""
RS=$(printf '\036')
out() { printf '%s%s %s\n' "$RS" "$1" "$2"; }
f() {
  [ -f "$R$1" ] && [ -r "$R$1" ] || return 0
  v=$(cat "$R$1" 2>/dev/null) || return 0
  out F "$1" && printf '%s\n' "$v"
}
e() { [ -e "$R$1" ] && out E "$1"; return 0; }
d() { [ -d "$R$1" ] && out D "$1"; return 0; }
l() { [ -L "$R$1" ] && out L "$1" && readlink "$R$1"; return 0; }
each() {
  for x in "$R"$1; do
    [ -e "$x" ] || [ -L "$x" ] && printf '%s\n' "${x#"$R"}"
  done
  return 0
}
f /etc/hostname
f /etc/os-release
v=$(grep -E '^[^:]*:[^:]*:1000:' "$R/etc/passwd" 2>/dev/null) \
  && out F /etc/passwd && printf '%s\n' "$v"
d /etc/corosync
e /etc/corosync/authkey
f /etc/corosync/corosync.conf
f /etc/hosts
f /etc/containers/systemd/seapath-webui.container
f /proc/uptime
f /proc/sys/kernel/osrelease
f /proc/cmdline
f /proc/cpuinfo
f /proc/net/route
for x in present online isolated nohz_full; do f /sys/devices/system/cpu/$x; done
for c in $(each '/sys/devices/system/cpu/cpu[0-9]*'); do
  f $c/topology/physical_package_id
  f $c/topology/core_id
done
for n in $(each '/sys/class/net/*'); do
  d $n
  for x in address operstate carrier mtu speed; do f $n/$x; done
  e $n/bridge
  e $n/bonding
  e $n/tun_flags
  d $n/device
  e $n/device/physfn
  l $n/device/driver
  l $n/master
  for p in $(each "$n/device/ptp/ptp*"); do d $p; done
done
for p in $(each '/sys/class/ptp/ptp*'); do f $p/clock_name; done
for b in $(each '/sys/block/*'); do
  d $b
  for x in size dev removable ro device/model device/serial \
    queue/rotational; do f $b/$x; done
  for p in $(each "$b/${b##*/}*"); do f $p/partition; done
  for h in $(each "$b/holders/*"); do e $h; done
  m=$(cat "$R$b/dev" 2>/dev/null) || continue
  u=/run/udev/data/b$m
  v=$(grep -E '^E:ID_(FS_TYPE|FS_USAGE|PART_TABLE_TYPE)=' "$R$u" 2>/dev/null) \
    && out F "$u" && printf '%s\n' "$v"
done
for p in $(each '/dev/disk/by-path/*'); do l $p; done
out C 'ip -j addr show'
ip -j addr show 2>/dev/null
exit 0
"""


def script(root: str = "") -> str:
    """The command sent to a machine, reading under `root`.

    Empty on a machine, which is the only value production passes. The paths
    the records name never carry it, so a tree read in a test describes the
    same machine a real one would.
    """
    return f"R={shlex.quote(root)}\n{_SCRIPT}"


SCRIPT = script()


class SurveyRefused(Exception):
    """The machine could not be read, and the message says what ssh answered."""


class SurveyedDisk(BaseModel):
    """One whole disk, and whether it could become an OSD without loss."""

    device: BlockDevice
    signature: str | None = None
    """A filesystem, LVM or partition table udev found on the whole disk."""
    usable: bool = False
    """It could hold an OSD and nothing on it would be lost."""
    reason: str | None = None
    """Why it is not proposed, when it is not."""


class SurveyedMachine(BaseModel):
    """What one machine is, as its own reader would say it."""

    address: str
    identity: NodeIdentity
    cpu: CpuReading
    network: NetworkReading
    disks: list[SurveyedDisk] = Field(default_factory=list)
    ptp_interfaces: list[str] = Field(default_factory=list)
    """The NICs carrying a PTP hardware clock of their own."""
    virtual_functions: list[str] = Field(default_factory=list)
    """NICs that are SR-IOV functions of another one, never a cluster port."""
    admin_up: list[str] = Field(default_factory=list)
    """The interfaces somebody brought up, whatever their carrier says."""
    membership: Membership | None = None
    """The cluster the machine already belongs to, as its own files say."""
    lower: dict[str, str] = Field(default_factory=dict)
    """The device each VLAN or macvlan interface sits on, by name.

    An administration address on `vlan100` makes the NIC under it part of the
    administration network, though that NIC carries no address of its own.
    """
    warnings: list[str] = Field(default_factory=list)


def read(
    remote: RemoteRunner,
    request: Callable[[str, str], RemoteRequest],
    address: str,
) -> SurveyedMachine:
    """Read one machine at its administration address.

    `request` builds the `RemoteRequest` for an address and a command, with the
    keys and the `known_hosts` a run uses, so this module knows nothing about
    where they live.
    """
    try:
        output = remote.run(request(address, SCRIPT))
    except RemoteRefused as error:
        raise SurveyRefused(str(error)) from error
    return parse(address, output)


def parse(address: str, output: str) -> SurveyedMachine:
    """The machine a recorded output describes. The suite starts here."""
    root = Path(tempfile.mkdtemp(prefix="seapath-survey-"))
    try:
        commands, dropped = _materialise(output, root)
        reader = LocalHostReader(root=root, runner=_Replay(commands))
        identity = reader.node_identity()
        network = reader.network()
        disks = reader.disks()
        warnings = [*network.warnings, *disks.warnings]
        if dropped:
            warnings.append(
                f"{address} answered {dropped} record"
                f"{'s' if dropped > 1 else ''} outside what was asked, ignored."
            )
        return SurveyedMachine(
            address=address,
            identity=identity,
            cpu=reader.cpu(),
            network=network,
            disks=[
                _judge(device, _signature(root, device.name))
                for device in disks.devices
            ],
            ptp_interfaces=_with_own_clock(root),
            membership=membership.read(root / "etc", root / "etc/corosync", network),
            virtual_functions=_virtual_functions(root),
            admin_up=_admin_up(commands.get(_IP_ADDR, "")),
            lower=_lower(commands.get(_IP_ADDR, "")),
            warnings=warnings,
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)


class _Replay:
    """The reader's command runner, answering from what the script printed."""

    def __init__(self, outputs: dict[str, str]) -> None:
        self._outputs = outputs

    def run(self, argv: list[str], timeout: float = 5.0) -> CommandResult:
        output = self._outputs.get(" ".join(argv))
        if output is None or not output.strip():
            return CommandResult(127, "", f"{argv[0]} answered nothing on the machine")
        return CommandResult(0, output, "")


def _materialise(output: str, root: Path) -> tuple[dict[str, str], int]:
    commands: dict[str, str] = {}
    dropped = 0
    for record in output.split(_RS)[1:]:
        header, _, body = record.partition("\n")
        kind, _, name = header.partition(" ")
        body = body[:-1] if body.endswith("\n") else body
        if kind == "C":
            commands[name.strip()] = body
            continue
        if kind not in {"F", "E", "D", "L"} or not _allowed(name):
            dropped += 1
            continue
        target = root / name.lstrip("/")
        if kind == "D":
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if kind == "L":
            # The reader only ever reads a link's last component, and a link
            # that pointed anywhere else inside this tree would be one the
            # machine chose. Only the name crosses over.
            if not target.is_symlink() and not target.exists():
                target.symlink_to(Path(body.strip()).name or "unknown")
            continue
        if target.is_dir() or target.is_symlink():
            dropped += 1
            continue
        target.write_text(body + "\n" if kind == "F" else "")
    return commands, dropped


def _allowed(name: str) -> bool:
    return bool(_ALLOWED.match(name)) and ".." not in name.split("/")


def _signature(root: Path, device: str) -> str | None:
    dev = root / "sys/block" / device / "dev"
    try:
        number = dev.read_text().strip()
    except OSError:
        return None
    data = root / "run/udev/data" / f"b{number}"
    try:
        lines = data.read_text().splitlines()
    except OSError:
        return None
    values = dict(
        line[2:].split("=", 1)
        for line in lines
        if line.startswith("E:") and "=" in line
    )
    return values.get("ID_FS_TYPE") or values.get("ID_PART_TABLE_TYPE") or None


def _judge(device: BlockDevice, signature: str | None) -> SurveyedDisk:
    """Whether a disk can be proposed as an OSD, and why not when it cannot.

    The `cephadm` role zaps every volume `ceph_osd_disks` names that the
    running cluster does not claim, so naming a disk is erasing it. A disk is
    proposed only when nothing on it could be lost.
    """
    reason = None
    if device.removable:
        reason = "It is removable."
    elif device.read_only:
        reason = "It is read only."
    elif device.claimed:
        reason = device.claim_reason or "It is in use."
    elif signature:
        reason = (
            f"It carries a {signature} signature, and the cephadm role would "
            "wipe it."
        )
    elif not device.by_path:
        reason = "It has no /dev/disk/by-path name, which ceph_osd_disks needs."
    elif device.size_bytes is not None and device.size_bytes < MINIMUM_OSD_BYTES:
        reason = "It is smaller than the five gigabytes ceph-volume accepts."
    return SurveyedDisk(
        device=device, signature=signature, usable=reason is None, reason=reason
    )


def _with_own_clock(root: Path) -> list[str]:
    found = []
    for interface in sorted(_children(root / "sys/class/net")):
        if any(_children(interface / "device" / "ptp")):
            found.append(interface.name)
    return found


def _virtual_functions(root: Path) -> list[str]:
    return sorted(
        interface.name
        for interface in _children(root / "sys/class/net")
        if (interface / "device" / "physfn").exists()
    )


def _admin_up(raw: str) -> list[str]:
    return sorted(
        entry["ifname"]
        for entry in _ip_entries(raw)
        if "UP" in (entry.get("flags") or [])
    )


def _lower(raw: str) -> dict[str, str]:
    return {
        entry["ifname"]: str(entry["link"])
        for entry in _ip_entries(raw)
        if isinstance(entry.get("link"), str) and entry["link"]
    }


def _ip_entries(raw: str) -> list[dict]:
    try:
        payload = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, list):
        return []
    return [
        entry for entry in payload if isinstance(entry, dict) and entry.get("ifname")
    ]


def _children(path: Path) -> list[Path]:
    try:
        return list(path.iterdir())
    except OSError:
        return []


__all__ = [
    "MINIMUM_OSD_BYTES",
    "SCRIPT",
    "SurveyRefused",
    "SurveyedDisk",
    "SurveyedMachine",
    "parse",
    "read",
]
