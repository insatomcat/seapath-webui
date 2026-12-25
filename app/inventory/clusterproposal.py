# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""A cluster inventory, proposed from what three machines say they are.

The standalone proposal is one machine describing itself. This is three, read
over the connection a run makes, plus what the link probe saw at the end of
each cable, plus whatever the operator answered. The function is pure: the
same machines, observations and answers give the same file, which is what
lets the page ask again after every answer, and what lets the suite hold the
result against the reference inventory.

The shape is `inventories/examples/seapath-cluster.yaml`, deliberately: the
administration addresses and NICs on `all.hosts`, the shared values on
`all.vars`, the ring and the OSD disks on `cluster_machines`, the isolated
CPUs on `hypervisors`. A site that compares the proposal with the example it
learned from should find the same file with its own values in it.

Every value says where it came from. The machines are read rather than
trusted to agree, and when they leave something open the answer is a
question: a required one when no value can be proposed with any confidence,
an optional one when the roles' own default is a sound choice and an operator
in a hurry can leave it. The comments in the file carry the same evidence, so
the file read on its own a year later still says why `team0_0` is `eno2`.

Discovery proposes, it never decides, and nothing here is committed. The page
opens the document in the editor, and saving it is the operator's act.
"""

from __future__ import annotations

import io
import ipaddress
import re
import textwrap
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.scalarstring import LiteralScalarString

from app.hosts.models import NetworkInterface
from app.hosts.survey import SurveyedMachine
from app.inventory.discovery import pinned_image, propose_isolation
from app.inventory.editor import _as_ansible
from app.inventory.grub import hash_password
from app.inventory.model import WEBUI_IMAGE_VARIABLE
from app.inventory.renderer import FIXED_HOST_VARS, PTP_DOMAIN_ALIASES
from app.runs.linkprobe import LinkObservation

# The size of the ring this proposal writes, which is the size SPEC.md caps a
# cluster at: three hypervisors, or two and an observer.
MACHINES = 3

# What the reference inventory uses, kept unless a machine already holds an
# address inside it.
DEFAULT_CLUSTER_NETWORK = "192.168.55.0/24"

# Set on the last machine of the ring, as the reference inventory sets it.
RSTP_PRIORITY = 12288

# The values the reference inventory writes and no question here changes.
LIVEMIGRATION_USER = "libvirtadmin"
CEPH_CONF_OVERRIDES: dict[str, Any] = {
    "global": {
        "osd_pool_default_size": "{{ groups['hypervisors'] | length }}",
        "osd_pool_default_min_size": 1,
        "osd_crush_chooseleaf_type": 1,
        "mon_osd_min_down_reporters": 1,
    },
    "mon": {"auth_allow_insecure_global_id_reclaim": False},
    "osd": {"osd memory target": 8076326604},
}

# The resolver the standalone proposal writes, for the same reason: it answers
# from anywhere, and the site replaces it with its own.
DEFAULT_DNS_SERVERS = ["8.8.8.8"]

# The account the reference inventories name, when a machine has none at UID
# 1000. See `discovery.py` for why the name matters.
DEFAULT_ADMIN_USER = "admin"

_HOSTNAME = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$", re.IGNORECASE)

_HEADER = (
    "SEAPATH cluster inventory, proposed by seapath-webui from what {names} "
    "reported about themselves.",
    "A plain Ansible inventory, in the shape of the reference "
    "inventories/examples/seapath-cluster.yaml. The comments say where each "
    "value came from. Nothing is committed until this file is saved, and once "
    "saved it is edited in place, comments included.",
)

# Where the variables of a host entry start, under `all.hosts.<name>` and
# `cluster_machines.hosts.<name>` alike.
_HOST_INDENT = 6


class Section(str, Enum):
    MACHINES = "machines"
    NETWORK = "network"
    CLUSTER = "cluster"
    TIME = "time"
    CEPH = "ceph"
    REALTIME = "realtime"
    OPTIONS = "options"


class Kind(str, Enum):
    TEXT = "text"
    CHOICE = "choice"
    PAIR = "pair"
    """Two interfaces, in order: `team0_0` then `team0_1`."""
    DISKS = "disks"
    LIST = "list"
    BOOL = "bool"
    PASSWORD = "password"
    NUMBER = "number"


class Option(BaseModel):
    value: Any
    label: str
    detail: str | None = None
    warning: str | None = None
    """Choosing it costs something, and this says what."""


class Question(BaseModel):
    id: str
    section: Section
    kind: Kind
    label: str
    help: str = ""
    host: str | None = None
    """The administration address of the machine this question is about."""
    options: list[Option] = Field(default_factory=list)
    value: Any = None
    """What the proposal used: the answer, or what was proposed."""
    answered: bool = False
    required: bool = False
    """Nothing could be proposed with confidence, so the operator has to say."""
    unsure: bool = False
    """A value was proposed, and it is worth a look."""


class Level(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class Note(BaseModel):
    level: Level
    message: str
    host: str | None = None


class Evidence(str, Enum):
    CONFIGURED = "configured"
    """The cluster bridge already exists on the machine."""
    PROBED = "probed"
    """The machine at the other end of each cable answered on it."""
    CARRIER = "carrier"
    """Two links have a carrier, and which cable goes where was not seen."""
    GUESSED = "guessed"
    ANSWERED = "answered"
    MISSING = "missing"


class ProposedLink(BaseModel):
    variable: str
    interface: str
    peer: str | None = None
    """The name of the machine at the other end, when it was seen."""
    peer_interface: str | None = None


class ProposedMachine(BaseModel):
    address: str
    name: str
    role: str
    this_node: bool = False
    admin_interface: str | None = None
    cluster_address: str | None = None
    links: list[ProposedLink] = Field(default_factory=list)
    evidence: Evidence = Evidence.MISSING
    osd_disks: list[str] = Field(default_factory=list)
    ptp_interface: str | None = None
    isolcpus: str | None = None
    version: str | None = None


class WizardInput(BaseModel):
    machines: list[SurveyedMachine]
    """In ring order: each machine's `team0_0` is cabled to the next one."""
    versions: dict[str, str] = Field(default_factory=dict)
    """The version of this service answering on each address."""
    this_address: str | None = None
    links: list[LinkObservation] = Field(default_factory=list)
    answers: dict[str, Any] = Field(default_factory=dict)


class Proposal(BaseModel):
    document: str | None = None
    machines: list[ProposedMachine] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)
    notes: list[Note] = Field(default_factory=list)
    ready: bool = False
    """No required question is open and nothing refuses the file."""


class _Context:
    """What every step reads and adds to, so each step stays one function."""

    def __init__(self, data: WizardInput) -> None:
        self.data = data
        self.answers = data.answers
        self.questions: list[Question] = []
        self.notes: list[Note] = []

    def ask(self, question: Question) -> Any:
        """Record the question, with the answer folded in when there is one."""
        if question.id in self.answers:
            answer = self.answers[question.id]
            question.value = answer
            question.answered = True
            question.required = False
            question.unsure = False
        self.questions.append(question)
        return question.value

    def note(self, level: Level, message: str, host: str | None = None) -> None:
        self.notes.append(Note(level=level, message=message, host=host))


def propose(data: WizardInput) -> Proposal:
    context = _Context(data)
    machines = data.machines
    if len(machines) != MACHINES:
        context.note(
            Level.ERROR,
            f"A SEAPATH cluster is {MACHINES} machines, three hypervisors or two "
            f"and an observer, and {len(machines)} were chosen.",
        )
        return Proposal(notes=context.notes)
    if len({machine.address for machine in machines}) != MACHINES:
        context.note(Level.ERROR, "The same machine was chosen twice.")
        return Proposal(notes=context.notes)

    names = _names(context, machines)
    _memberships(context, machines, names)
    roles = _roles(context, machines, names)
    admin = {machine.address: _admin(context, machine) for machine in machines}
    links = _cluster_links(context, machines, names, admin)
    network, cluster_ips = _cluster_network(context, machines)
    ptp = _ptp(context, machines, names, roles, admin, links)
    disks = _disks(context, machines, names, roles)
    isolation = _isolation(context, machines, names, roles)
    shared = _shared(context, machines, names, cluster_ips)

    proposed = [
        ProposedMachine(
            address=machine.address,
            name=names[machine.address],
            role=roles[machine.address],
            this_node=machine.address == data.this_address,
            admin_interface=admin[machine.address][0],
            cluster_address=cluster_ips.get(machine.address),
            links=links[machine.address][0],
            evidence=links[machine.address][1],
            osd_disks=disks.get(machine.address, []),
            ptp_interface=ptp.get(machine.address),
            isolcpus=isolation.get(machine.address),
            version=data.versions.get(machine.address),
        )
        for machine in machines
    ]

    document = None
    if network is not None and all(len(machine.links) == 2 for machine in proposed):
        document = _render(context, proposed, admin, network, shared)

    open_questions = [q for q in context.questions if q.required and not q.answered]
    errors = [note for note in context.notes if note.level is Level.ERROR]
    return Proposal(
        document=document,
        machines=proposed,
        questions=context.questions,
        notes=context.notes,
        ready=document is not None and not open_questions and not errors,
    )


# Names


def _names(context: _Context, machines: list[SurveyedMachine]) -> dict[str, str]:
    current = [machine.identity.hostname for machine in machines]
    names: dict[str, str] = {}
    for index, machine in enumerate(machines):
        hostname = machine.identity.hostname
        usable = bool(_HOSTNAME.match(hostname)) and current.count(hostname) == 1
        proposed = hostname if usable else f"node{index + 1}"
        value = context.ask(
            Question(
                id=f"name.{machine.address}",
                section=Section.MACHINES,
                kind=Kind.TEXT,
                label=f"Name of {machine.address}",
                help=(
                    "The host key in the inventory. `network_buildhosts` names "
                    "the machine after it, so this renames the machine on the "
                    "first convergence when it differs from its current name, "
                    f"{hostname}."
                ),
                host=machine.address,
                value=proposed,
                unsure=not usable,
            )
        )
        names[machine.address] = str(value or proposed).strip()
        if not usable:
            context.note(
                Level.WARNING,
                (
                    f"{machine.address} is called {hostname!r}, which "
                    + (
                        "another of the three machines is called too"
                        if current.count(hostname) > 1
                        else "cannot be a hostname"
                    )
                    + f". It is proposed as {proposed}, which renames it."
                ),
                machine.address,
            )
    # Host names are compared without their case, by `/etc/hosts` and by DNS.
    chosen = [name.lower() for name in names.values()]
    for address, name in names.items():
        if not _HOSTNAME.match(name):
            context.note(Level.ERROR, f"{name!r} cannot be a hostname.", address)
        elif chosen.count(name.lower()) > 1:
            context.note(Level.ERROR, f"Two machines are called {name}.", address)
    return names


# The clusters the machines already belong to


def _memberships(
    context: _Context, machines: list[SurveyedMachine], names: dict[str, str]
) -> None:
    """Refuse to put together machines that already belong to other clusters.

    What a machine's corosync nodelist or cluster network says is settled, and
    it outranks the choice made on the administration network. Converging a
    proposal that mixes two clusters would reform a running cluster around
    machines it does not know, so it is an error rather than a remark.
    """
    belonging = [
        (machine, machine.membership) for machine in machines if machine.membership
    ]
    if not belonging:
        return
    mixed = False
    for machine, membership in belonging:
        outsiders = [
            names[other.address]
            for other in machines
            if other is not machine and not membership.includes(other.identity.hostname)
        ]
        if not outsiders:
            continue
        mixed = True
        context.note(
            Level.ERROR,
            (
                f"{names[machine.address]} already belongs to a cluster of "
                f"{_enumerate([member.shown for member in membership.members])}, "
                f"read from {membership.described()}, and "
                f"{_enumerate(outsiders)} "
                f"{'is' if len(outsiders) == 1 else 'are'} not part of it. "
                "Choose the machines of that cluster: converging this proposal "
                "would reform it around machines it does not know."
            ),
            machine.address,
        )
    if not mixed:
        context.note(
            Level.INFO,
            (
                "These three machines already form a cluster, read from "
                f"{belonging[0][1].described()}. The proposal "
                "describes it as it stands."
            ),
        )


# Roles


def _roles(
    context: _Context, machines: list[SurveyedMachine], names: dict[str, str]
) -> dict[str, str]:
    without_disk = [
        machine.address
        for machine in machines
        if not any(disk.usable for disk in machine.disks)
    ]
    # One machine with nothing to give Ceph, beside two that have something,
    # is what an observer looks like. Anything else is three hypervisors.
    observer = without_disk[0] if len(without_disk) == 1 else None
    roles: dict[str, str] = {}
    for machine in machines:
        proposed = "observer" if machine.address == observer else "hypervisor"
        roles[machine.address] = str(
            context.ask(
                Question(
                    id=f"role.{machine.address}",
                    section=Section.MACHINES,
                    kind=Kind.CHOICE,
                    label=f"Role of {names[machine.address]}",
                    help=(
                        "A hypervisor runs guests and gives Ceph its disks. An "
                        "observer only votes, so that two hypervisors keep a "
                        "quorum when one of them is down."
                    ),
                    host=machine.address,
                    options=[
                        Option(value="hypervisor", label="Hypervisor"),
                        Option(value="observer", label="Observer"),
                    ],
                    value=proposed,
                    unsure=proposed == "observer",
                )
            )
        )
    for address, role in roles.items():
        if role not in ("hypervisor", "observer"):
            context.note(Level.ERROR, f"{role!r} is not a role.", address)
    hypervisors = [address for address, role in roles.items() if role == "hypervisor"]
    if len(hypervisors) < 2:
        context.note(
            Level.ERROR,
            "A cluster needs at least two hypervisors: an observer runs no guest "
            "and holds no Ceph data.",
        )
    return roles


# The administration network


def _admin(
    context: _Context, machine: SurveyedMachine
) -> tuple[str | None, int | None, str | None]:
    """The interface carrying the address the machine was read at, its prefix
    and the gateway when the default route leaves through it."""
    for interface in machine.network.interfaces:
        for address in interface.addresses:
            if address.address == machine.address:
                gateway = (
                    machine.network.default_gateway
                    if machine.network.default_route_interface == interface.name
                    else None
                )
                return interface.name, address.prefix_length, gateway
    context.note(
        Level.ERROR,
        (
            f"{machine.address} answered, but none of its interfaces carries "
            "that address, so the administration interface is unknown. A "
            "machine reached through address translation cannot be described "
            "from here."
        ),
        machine.address,
    )
    return (
        machine.network.default_route_interface,
        None,
        machine.network.default_gateway,
    )


def admin_interface(machine: SurveyedMachine) -> str | None:
    """The interface carrying the address the machine was read at."""
    for interface in machine.network.interfaces:
        if any(item.address == machine.address for item in interface.addresses):
            return interface.name
    return machine.network.default_route_interface


def _administrative(machine: SurveyedMachine, interface: str | None) -> set[str]:
    """The administration interface, what it is built on, and what is in it."""
    if interface is None:
        return set()
    names = {interface}
    lower = machine.lower.get(interface)
    if lower:
        names.add(lower)
    names.update(
        item.name for item in machine.network.interfaces if item.master in names
    )
    return names


def candidates(
    machine: SurveyedMachine, admin_interface: str | None
) -> list[NetworkInterface]:
    """The NICs that could be a cluster port, the ones a probe is offered."""
    excluded = _administrative(machine, admin_interface)
    found = []
    for interface in machine.network.interfaces:
        if interface.kind != "physical" or interface.name in excluded:
            continue
        if interface.name in machine.virtual_functions:
            continue
        if any(
            address.family == "inet" or ":" not in address.address
            for address in interface.addresses
        ):
            continue
        # A port of the cluster bridge carries `ovs-system` as its master.
        # Anything else in a bridge or a bond is somebody else's.
        if interface.master not in (None, "ovs-system"):
            continue
        found.append(interface)
    return sorted(found, key=lambda item: item.name)


# The cluster links


def _cluster_links(
    context: _Context,
    machines: list[SurveyedMachine],
    names: dict[str, str],
    admin: dict[str, tuple[str | None, int | None, str | None]],
) -> dict[str, tuple[list[ProposedLink], Evidence]]:
    owners = _mac_owners(machines)
    observed: dict[str, list[LinkObservation]] = {}
    for observation in _both_ends(context.data.links, machines, owners):
        observed.setdefault(observation.address, []).append(observation)

    found: dict[str, tuple[list[ProposedLink], Evidence]] = {}
    pairs: dict[str, list[str]] = {}
    seen: dict[str, dict[str, tuple[str, str | None]]] = {}
    for index, machine in enumerate(machines):
        offered = candidates(machine, admin[machine.address][0])
        nearby = _neighbours(
            context, machine, observed.get(machine.address, []), owners, names
        )
        seen[machine.address] = nearby
        following = machines[(index + 1) % MACHINES].address
        previous = machines[(index - 1) % MACHINES].address
        pair, evidence = _pair(machine, offered, nearby, following, previous, observed)
        pairs[machine.address] = pair
        found[machine.address] = ([], evidence)

    # The cluster network contradicting the choice. A port that has a carrier
    # and sees somebody, on a machine none of whose ports sees one of the
    # other two, is cabled to a machine that was not chosen.
    for machine in machines:
        if seen[machine.address]:
            continue
        elsewhere = [
            observation.interface
            for observation in observed.get(machine.address, [])
            if observation.carrier and observation.neighbours
        ]
        if elsewhere:
            context.note(
                Level.WARNING,
                (
                    f"The probe saw machines at the other end of "
                    f"{_enumerate(elsewhere)} on {names[machine.address]}, and "
                    "none of them is one of the three chosen. If these are its "
                    "ring ports, it is cabled to other machines."
                ),
                machine.address,
            )

    # A machine whose cables were not seen borrows the names another machine
    # was seen using, which is right on identical hardware and a guess
    # everywhere else. It is asked either way.
    known = [
        pairs[address]
        for address, (_, ev) in found.items()
        if ev is not Evidence.GUESSED and pairs[address]
    ]
    for machine in machines:
        address = machine.address
        free = [item.name for item in candidates(machine, admin[address][0])]
        evidence = found[address][1]
        if evidence is Evidence.GUESSED:
            borrowed = next((pair for pair in known if set(pair) <= set(free)), None)
            # A NIC with a PTP clock of its own is kept for PTP when there is a
            # choice: it is the one that receives the grandmaster.
            plain = sorted(free, key=lambda name: name in machine.ptp_interfaces)
            pairs[address] = borrowed or plain[:2]
            if len(pairs[address]) < 2:
                evidence = Evidence.MISSING
                pairs[address] = []
        value = context.ask(
            Question(
                id=f"cluster_interfaces.{address}",
                section=Section.CLUSTER,
                kind=Kind.PAIR,
                label=f"Cluster interfaces of {names[address]}",
                help=_link_help(evidence),
                host=address,
                options=[
                    _interface_option(item, seen[address].get(item.name), names)
                    for item in candidates(machine, admin[address][0])
                ],
                value=pairs[address],
                required=evidence in (Evidence.GUESSED, Evidence.MISSING),
                unsure=evidence is Evidence.CARRIER,
            )
        )
        if f"cluster_interfaces.{address}" in context.answers:
            chosen = [str(item) for item in (value or []) if item]
            if len(chosen) != 2 or chosen[0] == chosen[1]:
                context.note(
                    Level.ERROR,
                    f"{names[address]} needs two different cluster interfaces.",
                    address,
                )
                chosen = []
            unknown = [name for name in chosen if name not in free]
            if unknown:
                context.note(
                    Level.ERROR,
                    f"{_enumerate(unknown)} cannot be a cluster interface of "
                    f"{names[address]}: it is no free NIC of that machine.",
                    address,
                )
            pairs[address] = chosen
            evidence = Evidence.ANSWERED if chosen else Evidence.MISSING
        if evidence is Evidence.MISSING:
            context.note(
                Level.ERROR,
                (
                    f"{names[address]} has fewer than two NICs that could be "
                    "cluster ports: physical, outside the administration "
                    "network, with no address and in no bridge or bond."
                ),
                address,
            )
        found[address] = (
            [
                ProposedLink(
                    variable=variable,
                    interface=interface,
                    peer=names.get(seen[address].get(interface, ("", None))[0]),
                    peer_interface=seen[address].get(interface, ("", None))[1],
                )
                for variable, interface in zip(
                    ("team0_0", "team0_1"), pairs[address], strict=False
                )
            ],
            evidence,
        )
    return found


def _mac_owners(machines: list[SurveyedMachine]) -> dict[str, tuple[str, str]]:
    owners: dict[str, tuple[str, str]] = {}
    for machine in machines:
        for interface in machine.network.interfaces:
            if interface.mac and interface.kind != "loopback":
                owners.setdefault(
                    interface.mac.lower(), (machine.address, interface.name)
                )
    return owners


def _both_ends(
    links: list[LinkObservation],
    machines: list[SurveyedMachine],
    owners: dict[str, tuple[str, str]],
) -> list[LinkObservation]:
    """Every cable as seen from both of its ends, when one end saw it.

    A machine hears the frames of the other end only when that end sent them,
    and it sends only on a link the probe brought up. A link that was up
    already is silent, so the machine at its other end hears nobody, while it
    heard that machine. A cable joins the same two ports read from either end,
    so what one end heard is written into the other end's observation too.
    """
    own = {
        (machine.address, interface.name): interface.mac.lower()
        for machine in machines
        for interface in machine.network.interfaces
        if interface.mac
    }
    by_place = {
        (link.address, link.interface): link.model_copy(deep=True) for link in links
    }
    for link in links:
        mine = own.get((link.address, link.interface))
        if mine is None:
            continue
        for mac in link.neighbours:
            place = owners.get(mac)
            if place is None or place[0] == link.address:
                continue
            other = by_place.setdefault(
                place,
                LinkObservation(address=place[0], interface=place[1], carrier=True),
            )
            if mine not in other.neighbours:
                other.neighbours.append(mine)
    return list(by_place.values())


def _neighbours(
    context: _Context,
    machine: SurveyedMachine,
    observations: list[LinkObservation],
    owners: dict[str, tuple[str, str]],
    names: dict[str, str],
) -> dict[str, tuple[str, str | None]]:
    """For each probed link of this machine, the machine at the other end."""
    nearby: dict[str, tuple[str, str | None]] = {}
    for observation in observations:
        peers: dict[str, set[str]] = {}
        for mac in observation.neighbours:
            owner = owners.get(mac)
            if owner and owner[0] != machine.address:
                peers.setdefault(owner[0], set()).add(owner[1])
        if len(peers) == 1:
            peer, interfaces = next(iter(peers.items()))
            nearby[observation.interface] = (
                peer,
                next(iter(interfaces)) if len(interfaces) == 1 else None,
            )
        elif len(peers) > 1:
            context.note(
                Level.WARNING,
                (
                    f"{observation.interface} on {names[machine.address]} reaches "
                    f"{' and '.join(names[peer] for peer in sorted(peers))} at "
                    "once, so it is on a switch rather than cabled to one "
                    "machine. A ring port is cabled to one."
                ),
                machine.address,
            )
    return nearby


def _pair(
    machine: SurveyedMachine,
    offered: list[NetworkInterface],
    nearby: dict[str, tuple[str, str | None]],
    following: str,
    previous: str,
    observed: dict[str, list[LinkObservation]],
) -> tuple[list[str], Evidence]:
    """`team0_0` then `team0_1`, and how they were found."""
    offered_names = [item.name for item in offered]
    bridge = next(
        (item for item in machine.network.interfaces if item.name == "team0"), None
    )
    if bridge is not None:
        ports = [item.name for item in offered if item.master == "ovs-system"]
        if len(ports) == 2:
            towards_next = next(
                (name for name in ports if nearby.get(name, ("",))[0] == following),
                ports[0],
            )
            return [
                towards_next,
                next(n for n in ports if n != towards_next),
            ], Evidence.CONFIGURED

    towards = {
        peer: interface
        for interface, (peer, _) in nearby.items()
        if interface in offered_names
    }
    if (
        following in towards
        and previous in towards
        and towards[following] != towards[previous]
    ):
        return [towards[following], towards[previous]], Evidence.PROBED

    # Two links with a carrier and nobody seen on them: both ends were up
    # before the probe, so neither sent anything, or the survey found two links
    # already up. Which one goes where does not matter to the roles, since both
    # ports join the one bridge, so the pair is usable and only the order is
    # unseen.
    lit = [
        observation.interface
        for observation in observed.get(machine.address, [])
        if observation.carrier and observation.interface in offered_names
    ]
    if not lit:
        lit = [
            item.name
            for item in offered
            if item.carrier and item.name in machine.admin_up and item.master is None
        ]
    if len(lit) == 2:
        return sorted(lit), Evidence.CARRIER
    return [], Evidence.GUESSED


def _link_help(evidence: Evidence) -> str:
    return {
        Evidence.CONFIGURED: ("Read from the cluster bridge the machine already has."),
        Evidence.PROBED: (
            "Seen by the link probe: the machine at the other end of each "
            "cable answered on it. `team0_0` is the one cabled to the next "
            "machine of the ring, `team0_1` to the previous one."
        ),
        Evidence.CARRIER: (
            "These two links have a carrier, and nothing answered on them, so "
            "which machine each one reaches was not seen. Both join the same "
            "bridge, so the order does not change what the roles configure."
        ),
        Evidence.GUESSED: (
            "Not seen. The proposal borrows the names another machine uses, "
            "or takes the first two free NICs. Run the link probe, or choose "
            "the two NICs cabled to the other machines."
        ),
        Evidence.MISSING: "Not enough free NICs to choose from.",
        Evidence.ANSWERED: "As answered.",
    }[evidence]


def _interface_option(
    interface: NetworkInterface,
    reaches: tuple[str, str | None] | None,
    names: dict[str, str],
) -> Option:
    detail = ", ".join(
        part
        for part in (
            interface.mac,
            interface.driver,
            f"{interface.speed_mbps} Mb/s" if interface.speed_mbps else None,
            (
                (
                    f"cabled to {names.get(reaches[0], reaches[0])}"
                    + (f" ({reaches[1]})" if reaches[1] else "")
                )
                if reaches
                else None
            ),
        )
        if part
    )
    return Option(value=interface.name, label=interface.name, detail=detail or None)


# The cluster network


def _cluster_network(
    context: _Context, machines: list[SurveyedMachine]
) -> tuple[ipaddress.IPv4Network | None, dict[str, str]]:
    configured: dict[str, ipaddress.IPv4Interface] = {}
    for machine in machines:
        for interface in machine.network.interfaces:
            if interface.name != "team0":
                continue
            for address in interface.addresses:
                if ":" not in address.address and address.prefix_length:
                    configured[machine.address] = ipaddress.IPv4Interface(
                        f"{address.address}/{address.prefix_length}"
                    )
    networks = {item.network for item in configured.values()}
    if len(configured) == MACHINES and len(networks) == 1:
        proposed = str(networks.pop())
    else:
        proposed = _free_network(machines)

    answer = context.ask(
        Question(
            id="cluster_network",
            section=Section.CLUSTER,
            kind=Kind.TEXT,
            label="Cluster network",
            help=(
                "The addresses of the ring, which corosync and Ceph use. Each "
                "machine takes the next address in ring order, and "
                "`cephadm_network` is this network."
            ),
            value=proposed,
        )
    )
    try:
        network = ipaddress.IPv4Network(str(answer).strip(), strict=False)
    except ValueError:
        context.note(Level.ERROR, f"{answer!r} is not an IPv4 network.")
        return None, {}
    if network.num_addresses < 8:
        context.note(Level.ERROR, f"{network} is too small for three machines.")
        return None, {}
    clash = _clashes(network, machines)
    if clash:
        context.note(Level.ERROR, clash)
        return None, {}
    # An address a machine already has stays with it, and the others take what
    # is left: a machine replaced in a running cluster is the usual case, and
    # the first address of the network is then somebody's.
    held = {
        place: str(item.ip) for place, item in configured.items() if item.ip in network
    }
    for place, ip in held.items():
        if list(held.values()).count(ip) > 1:
            context.note(
                Level.ERROR,
                f"{ip} is the cluster address of more than one machine. Correct "
                "it on the machines before describing them.",
                place,
            )
    # Read one at a time: a network may hold millions of them.
    free = (str(ip) for ip in network.hosts() if str(ip) not in held.values())
    return network, {
        machine.address: held.get(machine.address) or next(free) for machine in machines
    }


def _free_network(machines: list[SurveyedMachine]) -> str:
    preferred = ipaddress.IPv4Network(DEFAULT_CLUSTER_NETWORK)
    for third in [preferred.network_address.packed[2], *range(56, 255)]:
        candidate = ipaddress.IPv4Network(f"192.168.{third}.0/24")
        if not _clashes(candidate, machines):
            return str(candidate)
    return DEFAULT_CLUSTER_NETWORK


def _clashes(
    network: ipaddress.IPv4Network, machines: list[SurveyedMachine]
) -> str | None:
    for machine in machines:
        for interface in machine.network.interfaces:
            if interface.name == "team0":
                continue
            for address in interface.addresses:
                if ":" in address.address or not address.prefix_length:
                    continue
                held = ipaddress.IPv4Interface(
                    f"{address.address}/{address.prefix_length}"
                )
                if held.network.overlaps(network):
                    return (
                        f"{network} overlaps {held.network}, which "
                        f"{machine.identity.hostname} already has on "
                        f"{interface.name}. Two networks on one machine with "
                        "the same addresses is a routing table that picks one."
                    )
    return None


# PTP


def _ptp(
    context: _Context,
    machines: list[SurveyedMachine],
    names: dict[str, str],
    roles: dict[str, str],
    admin: dict[str, tuple[str | None, int | None, str | None]],
    links: dict[str, tuple[list[ProposedLink], Evidence]],
) -> dict[str, str]:
    lit = {
        (observation.address, observation.interface)
        for observation in context.data.links
        if observation.carrier
    }
    chosen: dict[str, str] = {}
    for machine in machines:
        address = machine.address
        if roles[address] != "hypervisor":
            continue
        taken = _administrative(machine, admin[address][0]) | {
            link.interface for link in links[address][0]
        }
        clocks = [name for name in machine.ptp_interfaces if name not in taken]
        if not clocks:
            context.note(
                Level.INFO,
                (
                    f"No free NIC of {names[address]} carries a PTP hardware "
                    "clock, so no ptp_interface is proposed. timemaster then "
                    "keeps the machine on NTP alone."
                ),
                address,
            )
            continue
        live = [name for name in clocks if (address, name) in lit]
        proposed = live[0] if len(live) == 1 else ""
        value = context.ask(
            Question(
                id=f"ptp_interface.{address}",
                section=Section.TIME,
                kind=Kind.CHOICE,
                label=f"PTP interface of {names[address]}",
                help=(
                    "The NIC receiving PTP from the substation's grandmaster. "
                    "Which one that is depends on the cabling: the NICs below "
                    "carry a hardware clock"
                    + (
                        f", and {proposed} is the only one with a carrier."
                        if proposed
                        else "."
                    )
                ),
                host=address,
                options=[Option(value="", label="None")]
                + [Option(value=name, label=name) for name in clocks],
                value=proposed,
                unsure=bool(proposed),
            )
        )
        if value and value not in clocks:
            # An answer the page keeps, given before the NIC became a cluster
            # port or left the machine.
            context.note(
                Level.ERROR,
                f"{value} cannot be the PTP interface of {names[address]}: it is "
                "no free NIC with a hardware clock. Choose it again.",
                address,
            )
        elif value:
            chosen[address] = str(value)
    return chosen


# Disks


def _disks(
    context: _Context,
    machines: list[SurveyedMachine],
    names: dict[str, str],
    roles: dict[str, str],
) -> dict[str, list[str]]:
    chosen: dict[str, list[str]] = {}
    for machine in machines:
        address = machine.address
        if roles[address] != "hypervisor":
            continue
        options = []
        for disk in machine.disks:
            device = disk.device
            if (
                not device.by_path
                or device.removable
                or device.read_only
                or device.claimed
            ):
                continue
            options.append(
                Option(
                    value=device.by_path,
                    label=f"{device.name}, {_size(device.size_bytes)}",
                    detail=", ".join(
                        part
                        for part in (
                            device.model,
                            (
                                "rotational"
                                if device.rotational
                                else (
                                    "solid state"
                                    if device.rotational is False
                                    else None
                                )
                            ),
                            device.by_path,
                        )
                        if part
                    ),
                    warning=None if disk.usable else disk.reason,
                )
            )
        proposed = [disk.device.by_path for disk in machine.disks if disk.usable]
        value = context.ask(
            Question(
                id=f"osd_disks.{address}",
                section=Section.CEPH,
                kind=Kind.DISKS,
                label=f"Ceph disks of {names[address]}",
                help=(
                    "One OSD per disk. The cephadm role wipes every disk listed "
                    "here that the cluster does not already hold, so only "
                    "disks with nothing on them are proposed."
                ),
                host=address,
                options=options,
                value=proposed,
                required=not proposed,
            )
        )
        disks = [str(item) for item in (value or []) if item]
        offered = {option.value: option for option in options}
        for item in disks:
            option = offered.get(item)
            if option is None:
                context.note(
                    Level.ERROR,
                    f"{item} is not a disk {names[address]} reported.",
                    address,
                )
            elif option.warning:
                context.note(
                    Level.WARNING,
                    f"{option.label} of {names[address]}: {option.warning}",
                    address,
                )
        if not disks:
            context.note(
                Level.ERROR,
                (
                    f"{names[address]} is a hypervisor with no Ceph disk. "
                    "seapath_setup_main deploys Ceph on every hypervisor, and "
                    "the pools keep one copy per hypervisor."
                ),
                address,
            )
        chosen[address] = disks
    return chosen


def _size(size: int | None) -> str:
    if not size:
        return "size unknown"
    for unit, factor in (("TB", 10**12), ("GB", 10**9)):
        if size >= factor:
            return f"{size / factor:.0f} {unit}"
    return f"{size} bytes"


# Real time


def _isolation(
    context: _Context,
    machines: list[SurveyedMachine],
    names: dict[str, str],
    roles: dict[str, str],
) -> dict[str, str]:
    chosen: dict[str, str] = {}
    for machine in machines:
        address = machine.address
        if roles[address] != "hypervisor":
            continue
        proposed = propose_isolation(machine.cpu.isolated, machine.cpu.online) or ""
        value = context.ask(
            Question(
                id=f"isolcpus.{address}",
                section=Section.REALTIME,
                kind=Kind.TEXT,
                label=f"Isolated CPUs of {names[address]}",
                help=(
                    "What the real time guests are pinned to, and what the "
                    "kernel keeps its own work off. "
                    + (
                        "Read from the machine, which is already isolating them."
                        if machine.cpu.isolated
                        else (
                            "Proposed from its "
                            f"{machine.cpu.online or 'unknown number of'} CPUs, "
                            "leaving the first four to the system."
                        )
                    )
                ),
                host=address,
                value=proposed,
            )
        )
        if value:
            chosen[address] = str(value).strip()
    return chosen


# What all three share


class _Shared(BaseModel):
    dns_servers: list[str] = Field(default_factory=list)
    ntp_servers: list[str] = Field(default_factory=list)
    ptp_domain: int = 0
    deploy_cephfs: bool = False
    conntrackd: bool = False
    iptables_rules_path: str = ""
    grub_password: str = ""
    conntrackd_ignore: list[str] = Field(default_factory=list)


def _shared(
    context: _Context,
    machines: list[SurveyedMachine],
    names: dict[str, str],
    cluster_ips: dict[str, str],
) -> _Shared:
    dns = context.ask(
        Question(
            id="dns_servers",
            section=Section.NETWORK,
            kind=Kind.LIST,
            label="DNS servers",
            help=(
                "Proposed as a resolver that answers from anywhere, so the "
                "machines reach a package mirror. Replace it with the site's."
            ),
            value=list(DEFAULT_DNS_SERVERS),
        )
    )
    ntp = context.ask(
        Question(
            id="ntp_servers",
            section=Section.TIME,
            kind=Kind.LIST,
            label="NTP servers",
            help=(
                "Optional. Without them timemaster configures no NTP source, "
                "and a machine without PTP either keeps whatever time it has. "
                "Ceph reports a clock skew past fifty milliseconds."
            ),
            value=[],
        )
    )
    domain = context.ask(
        Question(
            id="ptp_domain",
            section=Section.TIME,
            kind=Kind.NUMBER,
            label="PTP domain",
            help="The domain number of the substation's PTP, 0 to 255.",
            value=0,
        )
    )
    cephfs = context.ask(
        Question(
            id="deploy_cephfs",
            section=Section.CEPH,
            kind=Kind.BOOL,
            label="Deploy CephFS",
            help=(
                "A shared filesystem on top of the pool. Off in the reference "
                "inventory."
            ),
            value=False,
        )
    )
    conntrackd = context.ask(
        Question(
            id="conntrackd",
            section=Section.OPTIONS,
            kind=Kind.BOOL,
            label="Synchronise connection tracking with conntrackd",
            help=(
                "For a guest that routes or translates addresses and fails "
                "over between machines: its sessions survive the move. Off by "
                "default, which is the role's own default. When on, the "
                "machines' own addresses are left out of the synchronisation."
            ),
            value=False,
        )
    )
    iptables = context.ask(
        Question(
            id="iptables_rules_path",
            section=Section.OPTIONS,
            kind=Kind.TEXT,
            label="iptables rules file",
            help=(
                "Optional. A file in iptables-save format, in this folder, "
                "for example ../inventories_private/iptables.rules. Empty "
                "leaves the firewall to the roles' defaults."
            ),
            value="",
        )
    )
    grub = context.ask(
        Question(
            id="grub_password",
            section=Section.OPTIONS,
            kind=Kind.PASSWORD,
            label="GRUB password",
            help=(
                "Optional. Stored as a PBKDF2 hash, never in clear: the "
                "inventory is in git and replicated to every machine."
            ),
            value="",
        )
    )
    grub_hash = str(grub or "")
    if grub_hash and not grub_hash.startswith("grub.pbkdf2."):
        grub_hash = hash_password(grub_hash)
        # The page keeps the hash as the answer from here on, so the password
        # is sent once and never again.
        context.questions[-1].value = grub_hash

    ignore = ["127.0.0.1"]
    for machine in machines:
        ignore.append(machine.address)
    ignore.extend(cluster_ips[address] for address in names if address in cluster_ips)
    try:
        domain_number = int(domain)
    except (TypeError, ValueError):
        domain_number = -1
    if not 0 <= domain_number <= 255:
        context.note(Level.ERROR, f"{domain!r} is not a PTP domain, 0 to 255.")
        domain_number = 0
    return _Shared(
        dns_servers=_strings(dns),
        ntp_servers=_strings(ntp),
        ptp_domain=domain_number,
        deploy_cephfs=bool(cephfs),
        conntrackd=bool(conntrackd),
        iptables_rules_path=str(iptables or "").strip(),
        grub_password=grub_hash,
        conntrackd_ignore=list(dict.fromkeys(ignore)),
    )


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[\s,]+", value)
    return [str(item).strip() for item in value or [] if str(item).strip()]


# The file


def _render(
    context: _Context,
    machines: list[ProposedMachine],
    admin: dict[str, tuple[str | None, int | None, str | None]],
    network: ipaddress.IPv4Network,
    shared: _Shared,
) -> str:
    surveyed = {machine.address: machine for machine in context.data.machines}
    ordered = [machine.name for machine in machines]
    hypervisors = [machine for machine in machines if machine.role == "hypervisor"]
    observers = [machine for machine in machines if machine.role == "observer"]

    def common(values: dict[str, Any]) -> Any:
        distinct = {repr(value) for value in values.values()}
        return next(iter(values.values())) if len(distinct) == 1 else None

    gateways = {m.address: admin[m.address][2] for m in machines}
    prefixes = {m.address: admin[m.address][1] or 24 for m in machines}
    accounts = {
        m.address: surveyed[m.address].identity.admin_account or DEFAULT_ADMIN_USER
        for m in machines
    }
    images = {
        m.address: pinned_image(
            surveyed[m.address].identity.service_image,
            m.version or context.data.versions.get(m.address) or "latest",
        )
        for m in machines
    }
    isolated = {m.address: m.isolcpus for m in hypervisors}
    gateway = common(gateways)
    prefix = common(prefixes)
    account = common(accounts)
    image = common(images)
    isolation = common(isolated) if isolated else None

    for address in accounts:
        if not surveyed[address].identity.admin_account:
            context.note(
                Level.WARNING,
                (
                    f"No account holds UID 1000 on {_name_of(machines, address)}, "
                    f"so admin_user is {DEFAULT_ADMIN_USER!r}. Check it: the "
                    "prerequisites remove the account holding UID 1000 when "
                    "admin_user names another one."
                ),
                address,
            )

    hosts = CommentedMap()
    for machine in machines:
        entry = CommentedMap()
        comments = {"ansible_host": "Administration address, read on the machine"}
        entry["ansible_host"] = machine.address
        entry["network_interface"] = _scalar(machine.admin_interface or "")
        if machine.ptp_interface:
            entry["ptp_interface"] = _scalar(machine.ptp_interface)
            if f"ptp_interface.{machine.address}" not in context.answers:
                comments["ptp_interface"] = (
                    "The only free NIC with a PTP clock and a carrier. To confirm"
                )
        if gateway is None and gateways[machine.address]:
            entry["gateway_addr"] = gateways[machine.address]
        if prefix is None:
            entry["subnet"] = prefixes[machine.address]
        if account is None:
            entry["admin_user"] = _scalar(accounts[machine.address])
        if isolation is None and machine.isolcpus:
            entry["isolcpus"] = _scalar(machine.isolcpus)
        if image is None and images[machine.address]:
            entry[WEBUI_IMAGE_VARIABLE] = _scalar(images[machine.address])
        _annotate(entry, comments)
        hosts[_scalar(machine.name)] = entry

    shared_vars = CommentedMap()
    if account is not None:
        shared_vars["admin_user"] = _scalar(account)
    if gateway:
        shared_vars["gateway_addr"] = gateway
    if shared.dns_servers:
        shared_vars["dns_servers"] = _sequence(shared.dns_servers)
    if prefix is not None:
        shared_vars["subnet"] = prefix
    if shared.ntp_servers:
        shared_vars["ntp_servers"] = _sequence(shared.ntp_servers)
    shared_vars["ptp_domain_number"] = shared.ptp_domain
    for alias in PTP_DOMAIN_ALIASES:
        shared_vars[alias] = _scalar("{{ ptp_domain_number }}")
    for name in (
        "ansible_connection",
        "ansible_python_interpreter",
        "ansible_remote_tmp",
        "ansible_user",
        "ip_addr",
        "hostname",
        "apply_network_config",
    ):
        value = FIXED_HOST_VARS[name]
        shared_vars[name] = _scalar(value) if isinstance(value, str) else value
    if shared.grub_password:
        shared_vars["grub_password"] = _scalar(shared.grub_password)
    if image:
        shared_vars[WEBUI_IMAGE_VARIABLE] = _scalar(image)
    if shared.iptables_rules_path:
        shared_vars["iptables_rules_path"] = _scalar(shared.iptables_rules_path)

    document = CommentedMap()
    document["all"] = CommentedMap(hosts=hosts, vars=shared_vars)

    hypervisor_group = CommentedMap()
    hypervisor_group["hosts"] = CommentedMap(
        (_scalar(m.name), None) for m in hypervisors
    )
    hypervisor_vars = CommentedMap()
    if isolation:
        hypervisor_vars["isolcpus"] = _scalar(isolation)
    hypervisor_vars["livemigration_user"] = LIVEMIGRATION_USER
    hypervisor_group["vars"] = hypervisor_vars
    document["hypervisors"] = hypervisor_group
    document["observers"] = CommentedMap(
        hosts=(
            CommentedMap((_scalar(m.name), None) for m in observers)
            if observers
            else None
        )
    )

    members = CommentedMap()
    for index, machine in enumerate(machines):
        entry = CommentedMap()
        comments = {}
        following = machines[(index + 1) % MACHINES]
        previous = machines[(index - 1) % MACHINES]
        for link in machine.links:
            entry[link.variable] = _scalar(link.interface)
            comments[link.variable] = _link_comment(machine, link, following, previous)
        entry["cluster_ip_addr"] = machine.cluster_address
        entry["cluster_next_ip_addr"] = following.cluster_address
        entry["cluster_previous_ip_addr"] = previous.cluster_address
        if index == len(machines) - 1:
            entry["br_rstp_priority"] = RSTP_PRIORITY
            comments["br_rstp_priority"] = "Do not modify, used by RSTP"
        if machine.role == "hypervisor":
            entry["ceph_osd_disks"] = _sequence(machine.osd_disks)
        _annotate(entry, comments)
        members[_scalar(machine.name)] = entry

    member_vars = CommentedMap()
    member_vars["deploy_cephfs"] = shared.deploy_cephfs
    member_vars["cephadm_network"] = str(network)
    member_vars["ceph_conf_overrides"] = _mapping(CEPH_CONF_OVERRIDES)
    if shared.conntrackd:
        member_vars["conntrackd_ignore_ip_list"] = LiteralScalarString(
            "".join(f"IPv4_address {address}\n" for address in shared.conntrackd_ignore)
        )
    document["cluster_machines"] = CommentedMap(hosts=members, vars=member_vars)
    document["standalone_machine"] = None

    yaml = YAML()
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.explicit_start = True
    yaml.width = 4096
    buffer = io.StringIO()
    yaml.dump(document, buffer)
    header = "\n#\n".join(
        textwrap.fill(
            paragraph.format(names=_enumerate(ordered)),
            width=79,
            initial_indent="# ",
            subsequent_indent="# ",
            break_on_hyphens=False,
        )
        for paragraph in _HEADER
    )
    return header + "\n" + buffer.getvalue()


def _annotate(entry: CommentedMap, comments: dict[str, str]) -> None:
    """End of line comments, aligned in one column per entry."""
    if not comments:
        return
    width = max(len(f"{key}: {_shown(entry[key])}") for key in comments)
    for key, text in comments.items():
        entry.yaml_add_eol_comment(text, key, column=_HOST_INDENT + width + 2)


def _shown(value: Any) -> str:
    quoted = type(value).__name__ == "DoubleQuotedScalarString"
    return f'"{value}"' if quoted else str(value)


def _name_of(machines: list[ProposedMachine], address: str) -> str:
    return next((m.name for m in machines if m.address == address), address)


def _link_comment(
    machine: ProposedMachine,
    link: ProposedLink,
    following: ProposedMachine,
    previous: ProposedMachine,
) -> str:
    target = following if link.variable == "team0_0" else previous
    if machine.evidence is Evidence.PROBED:
        far = f" ({link.peer_interface})" if link.peer_interface else ""
        return f"Cabled to {target.name}{far}, seen by the link probe"
    if machine.evidence is Evidence.CONFIGURED:
        return "A port of the cluster bridge the machine already has"
    if machine.evidence is Evidence.CARRIER:
        return "Has a carrier; which machine it reaches was not seen"
    if machine.evidence is Evidence.ANSWERED:
        return f"Cluster interface towards {target.name}, as answered"
    return f"Cluster interface towards {target.name}. To confirm"


def _enumerate(names: list[str]) -> str:
    return ", ".join(names[:-1]) + f" and {names[-1]}" if len(names) > 1 else names[0]


def _scalar(value: str | None) -> Any:
    return _as_ansible(value)


def _sequence(values: list[str]) -> CommentedSeq:
    return CommentedSeq(_as_ansible(value) for value in values)


def _mapping(values: dict[str, Any]) -> CommentedMap:
    result = CommentedMap()
    for key, value in values.items():
        result[key] = _mapping(value) if isinstance(value, dict) else _as_ansible(value)
    return result


__all__ = [
    "DEFAULT_CLUSTER_NETWORK",
    "Evidence",
    "Kind",
    "Level",
    "Note",
    "Option",
    "Proposal",
    "ProposedLink",
    "ProposedMachine",
    "Question",
    "Section",
    "WizardInput",
    "admin_interface",
    "candidates",
    "propose",
]
