# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Which NIC is cabled to which machine, asked of the machines themselves.

The cluster network of a SEAPATH cluster is two NICs per machine, cabled
directly to the two other machines, and `team0_0` and `team0_1` name them. On
a machine fresh from the ISO those NICs are administratively down, because
systemd-networkd manages the administration interface alone, and a link that
is down has no carrier to read and no address to answer on. Nothing that only
reads can see the cabling. D83 records the decision this module carries out:
an opt-in run brings the candidate links up, asks who is at the other end of
each, and puts them back down.

What it does to a machine, all of it:

- **brings up the links it was given that are down,** and only those that
  carry no address and belong to no bridge or bond. A link that is up was
  brought up by somebody, and is read and left as it is;
- **waits for them to negotiate;**
- **sends three Ethernet frames on each link it brought up,** to the
  broadcast address, with ethertype `0x88B5` (the IEEE 802 local experimental
  one) and a fixed marker as payload, and listens on every listed link for
  the frames the other machines send. The source address of a frame heard is
  the MAC of the NIC at the other end of the cable, and the MAC says which
  machine and which NIC. It then reads each link's carrier and speed;
- **puts back down the links it brought up,** in an `always` block, so a probe
  that fails half way still restores them.

Frames, rather than any protocol above them, because SEAPATH boots with
`ipv6.disable=1` and these links carry no IPv4 address: there is no IP stack on
them to ask anything of. A raw frame needs none, and leaves nothing behind: no
address, no neighbour entry, no route. It writes no file on the machine.

The frames go out at fixed points of a listening window every machine opens at
the same task of the play. The machines start that task within a second or so
of each other, and a frame sent late in the window still reaches a machine
that started up to that much later, so the exchange does not depend on the
machines being in step.

The play has the shape [D30](../../docs/decisions.md) gives every play written
here: generated into the run's staged tree, and an ordinary run otherwise, with
the lock, the event stream and the record. The machines are named in the play
by their administration address, since the inventory that will describe them
does not exist yet: this is how the proposal finds out what to write in it.
"""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from app.runs.catalogue import PlaybookEntry, Precondition, Preview, Reboots

GENERATOR = "seapath-webui"
ENTRY_ID = "probe_cluster_links"

# The group the machines are added to, and the variable naming where each
# machine's answer is brought back. Both are this play's own.
_GROUP = "seapath_webui_link_probe"
RESULTS_VARIABLE = "seapath_webui_link_probe_results"

# How long the links are given to negotiate before anything is sent on them.
# Autonegotiation on a gigabit copper port takes up to three seconds, and a
# fibre port can take longer.
SETTLE_SECONDS = 8

# What the kernel accepts as an interface name. Checked before a name reaches
# the play, since it comes from a request body.
_INTERFACE_NAME = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")

_RAISE = r"""for i in $SEAPATH_WEBUI_LINKS; do
  [ -d "/sys/class/net/$i" ] || continue
  ip -o link show dev "$i" | grep -q '[<,]UP[,>]' && continue
  [ -e "/sys/class/net/$i/master" ] && continue
  [ -n "$(ip -o addr show dev "$i")" ] && continue
  ip link set dev "$i" up && echo "$i"
done
exit 0
"""

# What every machine runs, under `python3 -I -`, at the same task of the play.
# It listens for nine seconds on every listed link, and at 1.5, 4.5 and 7.5
# seconds sends one frame on each link this run brought up. A link that was up
# already belongs to something, a PTP port or a guest's: it is listened on, and
# nothing is sent on it.
#
# `probe` takes the sockets, the clock and the wait from its caller, so the
# suite runs this very text against a simulated link; the machine runs the
# block under `__main__`, which gives it the real ones.
#
# One line per link, `L <name> <carrier> <speed> <sent>`, then one `N <name>
# <mac>` per machine heard on it.
_LISTEN = r"""import os

ETHERTYPE = 0x88B5
MARK = b"seapath-webui link probe"
BROADCAST = b"\xff" * 6
PACKET_OUTGOING = 4
WINDOW = 9.0
SEND_AT = (1.5, 4.5, 7.5)
NET = "/sys/class/net"


def value(path):
    try:
        with open(path) as handle:
            return handle.read().strip()
    except OSError:
        return ""


def frame(mac):
    source = bytes.fromhex(mac.replace(":", ""))
    return (BROADCAST + source + ETHERTYPE.to_bytes(2, "big") + MARK).ljust(60, b"\0")


def heard_from(data):
    if data[12:14] != ETHERTYPE.to_bytes(2, "big"):
        return None
    if data[14 : 14 + len(MARK)] != MARK:
        return None
    return ":".join("%02x" % byte for byte in data[6:12])


def probe(links, raised, open_link, clock, wait):
    present = [name for name in links if os.path.isdir(NET + "/" + name)]
    sockets = {}
    for name in present:
        try:
            sockets[name] = open_link(name)
        except OSError:
            pass
    heard = {name: [] for name in present}
    sent = set()
    due = list(SEND_AT)
    start = clock()
    while True:
        elapsed = clock() - start
        while due and due[0] <= elapsed:
            due.pop(0)
            for name in present:
                mac = value(NET + "/" + name + "/address")
                if name not in raised or name not in sockets or len(mac) != 17:
                    continue
                try:
                    sockets[name].send(frame(mac))
                    sent.add(name)
                except OSError:
                    pass
        if elapsed >= WINDOW:
            break
        for name, data, kind in wait(sockets, min([WINDOW] + due) - elapsed):
            mac = None if kind == PACKET_OUTGOING else heard_from(data)
            if mac and mac not in heard[name]:
                heard[name].append(mac)
    lines = []
    for name in present:
        carrier = value(NET + "/" + name + "/carrier") or "-"
        speed = value(NET + "/" + name + "/speed") or "-"
        lines.append("L %s %s %s %d" % (name, carrier, speed, name in sent))
        lines.extend("N %s %s" % (name, mac) for mac in heard[name])
    return lines


if __name__ == "__main__":
    import select
    import socket
    import time

    def open_link(name):
        link = socket.socket(
            socket.AF_PACKET, socket.SOCK_RAW, socket.htons(ETHERTYPE)
        )
        link.bind((name, ETHERTYPE))
        return link

    def wait(sockets, timeout):
        names = {link: name for name, link in sockets.items()}
        if not names:
            time.sleep(max(timeout, 0))
            return []
        ready = select.select(list(names), [], [], max(timeout, 0))[0]
        got = []
        for link in ready:
            try:
                data, address = link.recvfrom(2048)
            except OSError:
                continue
            got.append((names[link], data, address[2]))
        return got

    for line in probe(
        os.environ.get("SEAPATH_WEBUI_LINKS", "").split(),
        set(os.environ.get("SEAPATH_WEBUI_RAISED", "").split()),
        open_link,
        time.monotonic,
        wait,
    ):
        print(line)
"""


class _PlayDumper(yaml.SafeDumper):
    """Writes a script as the block it is, so the run's trace reads like one."""


def _block(dumper: yaml.SafeDumper, data: str) -> yaml.ScalarNode:
    style = "|" if "\n" in data else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)


_PlayDumper.add_representer(str, _block)


class ProbeRefused(ValueError):
    """The request names something no play may be built from."""


class ProbeTarget(BaseModel):
    address: str
    interfaces: list[str]


class LinkObservation(BaseModel):
    """One link, as the machine at this end of it saw it."""

    address: str
    interface: str
    carrier: bool | None = None
    speed_mbps: int | None = None
    sent: bool = False
    """This machine announced itself on the link: the probe brought it up."""
    neighbours: list[str] = Field(default_factory=list)
    """The MACs heard announcing themselves on the link, lower case."""


def entry(targets: list[ProbeTarget]) -> PlaybookEntry:
    """The catalogue shape of one probe. Never offered on the Deployment page."""
    machines = ", ".join(target.address for target in targets)
    return PlaybookEntry(
        id=ENTRY_ID,
        playbook=f"{GENERATOR}.{ENTRY_ID}",
        title=f"Probe the cluster links of {machines}",
        # The play adds the machines itself, by address, so it names none the
        # inventory holds: the reachability precondition has nothing to say,
        # and the scope is the play's own.
        targets=["localhost"],
        preview=Preview.NONE,
        reboots=Reboots.NO,
        disruption=(
            "Brings up, for about twenty seconds, the links listed for each "
            "machine that are down and unconfigured, sends three Ethernet "
            "frames of ethertype 0x88B5 on each of those, listens on every "
            "listed link, and brings back down the ones it brought up. No "
            "file is written on any machine."
        ),
        requires=[Precondition.SELF_TRUST],
        reviewed=True,
        results_variable=RESULTS_VARIABLE,
    )


def play(targets: list[ProbeTarget], ansible_user: str = "ansible") -> str:
    """The two plays, as YAML."""
    checked = [_checked(target) for target in targets]
    if not checked:
        raise ProbeRefused("A probe needs at least one machine.")
    adds = [
        {
            "name": target.address,
            "groups": _GROUP,
            "ansible_host": target.address,
            "ansible_user": ansible_user,
            "ansible_connection": "ssh",
            "ansible_python_interpreter": "/usr/bin/python3",
            "ansible_remote_tmp": "/tmp/.ansible/tmp",
            "seapath_webui_links": " ".join(target.interfaces),
        }
        for target in checked
    ]
    document = [
        {
            "name": "Name the machines this probe reaches",
            "hosts": "localhost",
            "gather_facts": False,
            "tasks": [
                {
                    "name": "Make room for what each machine answers",
                    "ansible.builtin.file": {
                        "path": f"{{{{ {RESULTS_VARIABLE} }}}}",
                        "state": "directory",
                        "mode": "0700",
                    },
                },
                {
                    "name": "Add each machine by its administration address",
                    "ansible.builtin.add_host": {
                        key: f"{{{{ item.{key} }}}}" for key in adds[0]
                    },
                    "loop": adds,
                    "loop_control": {"label": "{{ item.name }}"},
                },
            ],
        },
        {
            "name": "Ask each candidate link who is at the other end",
            "hosts": _GROUP,
            "gather_facts": False,
            "become": True,
            "environment": {"SEAPATH_WEBUI_LINKS": "{{ seapath_webui_links }}"},
            "tasks": [
                {
                    "name": "Probe the links",
                    "block": [
                        {
                            "name": "Bring up the listed links that are down",
                            "ansible.builtin.shell": _RAISE,
                            "register": "seapath_webui_raised",
                            "changed_when": (
                                "seapath_webui_raised.stdout_lines | length > 0"
                            ),
                        },
                        {
                            "name": "Let the links negotiate",
                            "ansible.builtin.wait_for": {"timeout": SETTLE_SECONDS},
                        },
                        {
                            "name": "Ask every link who is at the other end",
                            "ansible.builtin.command": {
                                "argv": ["/usr/bin/python3", "-I", "-"],
                                "stdin": _LISTEN,
                            },
                            "environment": {
                                "SEAPATH_WEBUI_RAISED": (
                                    "{{ seapath_webui_raised.stdout_lines"
                                    " | join(' ') }}"
                                )
                            },
                            "register": "seapath_webui_links_seen",
                            "changed_when": False,
                        },
                        {
                            "name": "Bring the answer back",
                            "ansible.builtin.copy": {
                                "content": "{{ seapath_webui_links_seen.stdout }}\n",
                                "dest": (
                                    f"{{{{ {RESULTS_VARIABLE} }}}}/"
                                    "{{ inventory_hostname }}.txt"
                                ),
                                "mode": "0600",
                            },
                            "delegate_to": "localhost",
                            "become": False,
                        },
                    ],
                    "always": [
                        {
                            "name": "Bring back down the links this probe brought up",
                            "ansible.builtin.command": {
                                "argv": [
                                    "ip",
                                    "link",
                                    "set",
                                    "dev",
                                    "{{ item }}",
                                    "down",
                                ]
                            },
                            "loop": (
                                "{{ seapath_webui_raised.stdout_lines | default([]) }}"
                            ),
                            "changed_when": True,
                        }
                    ],
                }
            ],
        },
    ]
    return yaml.dump(document, Dumper=_PlayDumper, sort_keys=False, width=1000)


def read(results: list[Path]) -> list[LinkObservation]:
    """What the machines answered, from the files the run brought back."""
    observations: list[LinkObservation] = []
    for path in results:
        if path.suffix != ".txt":
            continue
        observations.extend(parse(path.stem, path.read_text(errors="replace")))
    return observations


def parse(address: str, text: str) -> list[LinkObservation]:
    links: dict[str, LinkObservation] = {}
    for line in text.splitlines():
        fields = line.split()
        if len(fields) == 5 and fields[0] == "L":
            _, name, carrier, speed, sent = fields
            links[name] = LinkObservation(
                address=address,
                interface=name,
                carrier=None if carrier == "-" else carrier == "1",
                speed_mbps=_speed(speed),
                sent=sent == "1",
            )
        elif len(fields) == 3 and fields[0] == "N" and fields[1] in links:
            mac = fields[2].lower()
            if mac not in links[fields[1]].neighbours:
                links[fields[1]].neighbours.append(mac)
    return list(links.values())


def _speed(raw: str) -> int | None:
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def _checked(target: ProbeTarget) -> ProbeTarget:
    try:
        address = str(ipaddress.ip_address(target.address))
    except ValueError as error:
        raise ProbeRefused(f"{target.address!r} is not an address.") from error
    bad = [name for name in target.interfaces if not _INTERFACE_NAME.match(name)]
    if bad:
        raise ProbeRefused(f"{', '.join(map(repr, bad))} cannot be an interface name.")
    if not target.interfaces:
        raise ProbeRefused(f"No link of {address} was given to probe.")
    return ProbeTarget(address=address, interfaces=sorted(set(target.interfaces)))


__all__ = [
    "ENTRY_ID",
    "GENERATOR",
    "RESULTS_VARIABLE",
    "LinkObservation",
    "ProbeRefused",
    "ProbeTarget",
    "entry",
    "parse",
    "play",
    "read",
]
