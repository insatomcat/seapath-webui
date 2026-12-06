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
- **waits for them to negotiate,** then reads each one's carrier and speed;
- **sends three ICMPv6 echo requests to `ff02::1` on each link,** the
  all-nodes address of the link, from the link local address the kernel gives
  any interface that comes up. Whatever answers is in the neighbour table
  afterwards, with its MAC, and the MAC says which machine and which NIC;
- **puts back down the links it brought up,** in an `always` block, so a probe
  that fails half way still restores them.

It writes no file on the machine and leaves no state behind. The kernel
forgets the link local address when the link goes down, and the neighbour
entries with it.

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

# How long the links are given to negotiate and to finish duplicate address
# detection before anything is asked of them. Autonegotiation on a gigabit
# copper port takes up to three seconds, and the link local address is
# tentative for one more.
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

# The echo goes out only on a link this run brought up. A link that was up
# already belongs to something, a PTP port or a guest's, and is read without
# sending anything on it: its carrier, and the neighbours it already knows.
_ASK = r"""for i in $SEAPATH_WEBUI_LINKS; do
  [ -d "/sys/class/net/$i" ] || continue
  c=$(cat "/sys/class/net/$i/carrier" 2>/dev/null)
  s=$(cat "/sys/class/net/$i/speed" 2>/dev/null)
  v=0
  ip -6 -o addr show dev "$i" scope link 2>/dev/null | grep -q fe80 && v=1
  case " $SEAPATH_WEBUI_RAISED " in
    *" $i "*) raised=1 ;;
    *) raised=0 ;;
  esac
  if [ "$v" = 1 ] && [ "$raised" = 1 ]; then
    ping -6 -c 3 -w 3 "ff02::1%$i" >/dev/null 2>&1 \
      || ping6 -c 3 -w 3 -I "$i" ff02::1 >/dev/null 2>&1
  fi
  echo "L $i ${c:--} ${s:--} $v"
  ip -6 neigh show dev "$i" 2>/dev/null \
    | sed -n 's/.* lladdr \([0-9a-fA-F:]*\).*/N '"$i"' \1/p'
done
exit 0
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
    ipv6: bool = False
    """The link had a link local address to send from."""
    neighbours: list[str] = Field(default_factory=list)
    """The MACs that answered on the link, lower case."""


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
            "Brings up, for a few seconds, the links listed for each machine "
            "that are down and unconfigured, sends three ICMPv6 echo requests "
            "to ff02::1 on every listed link, and brings back down the ones it "
            "brought up. No file is written on any machine."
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
                            "name": "Ask every link who answers on it",
                            "ansible.builtin.shell": _ASK,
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
            _, name, carrier, speed, ipv6 = fields
            links[name] = LinkObservation(
                address=address,
                interface=name,
                carrier=None if carrier == "-" else carrier == "1",
                speed_mbps=_speed(speed),
                ipv6=ipv6 == "1",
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
