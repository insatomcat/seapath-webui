# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Reading an inventory back into the model.

The repository holds YAML, not a model, and that is deliberate: the file is the
product, and a second serialisation of the same state would be a second thing
to keep in sync. Parsing back is the price, and it has one rule that matters:
a variable this service does not know about is kept, not dropped.

Variables are read **resolved**, the way Ansible resolves them, so a value the
file holds on a group reaches the form that edits it. Reading host variables
alone was how a real cluster inventory arrived in the UI with an empty
administration interface: that file keeps `network_interface` on
`cluster_machines`, shared by three machines, which is where a hand written
inventory keeps almost everything.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

import yaml

from app.inventory.model import (
    CLUSTER_GUEST_GROUP,
    GUEST_GROUP,
    STANDALONE_GUEST_GROUP,
    Guest,
    Inventory,
    Mode,
    NodeConfig,
    Role,
)
from app.inventory.renderer import FIXED_HOST_VAR_NAMES, PTP_DOMAIN_ALIASES
from app.inventory.resolve import Group, resolve
from app.inventory.resolve import groups as declared_groups

# The variables the model owns. Anything else found on a host lands in `extra`
# and is written back out unchanged.
_MODELLED = frozenset(
    {
        "ansible_host",
        "network_interface",
        "subnet",
        "gateway_addr",
        "dns_servers",
        "ptp_interface",
        "ptp_domain_number",
        "ntp_servers",
        "admin_user",
        "grub_password",
        "isolcpus",
    }
)

# The same, for a guest. Everything else the `VMs` group carries lands in
# `extra`: `guest.xml.j2` alone reads some thirty variables, and modelling
# them here would be this service inventing an interface over a template a
# site is expected to replace.
_MODELLED_GUEST = frozenset(
    {
        "vm_disk",
        "vm_template",
        "xml_path",
        "force",
        "enable",
        "ansible_host",
        "bridges",
        "cloud_init",
    }
)


# What Ansible's own `boolean` takes for a no.
_NO = frozenset({"n", "no", "off", "0", "false", "f", "0.0"})


class InvalidInventory(Exception):
    """The file is not an inventory this service can work with."""


def parse(document: str) -> Inventory:
    """The typed model of one inventory file.

    Every reading of this service starts here, and drawing one page asks for it
    several times: the panels of a page are separate endpoints, each of them
    reads the desired state, and they all read the same file. The parse is a
    function of the text, so the answer is kept per text and handed out as a
    copy of its own, because a caller is free to change what it received: that
    is how a form builds the candidate it is about to commit.

    The copy costs a hundredth of the parse. Two texts are kept, which is the
    file as it stands and the candidate a form is being checked against.
    """
    return _parse(document).model_copy(deep=True)


@lru_cache(maxsize=2)
def _parse(document: str) -> Inventory:
    try:
        loaded = yaml.safe_load(document) or {}
    except yaml.YAMLError as error:
        raise InvalidInventory(f"The inventory is not valid YAML: {error}") from error
    if not isinstance(loaded, dict):
        raise InvalidInventory("The inventory must be a mapping of groups.")
    _check_names(loaded)

    resolved = resolve(loaded)
    if not resolved:
        raise InvalidInventory("The inventory declares no host.")

    # Group membership is read from the whole file, so a group declared under
    # `all.children` counts exactly as much as one declared at the top level.
    # Both shapes are valid Ansible and a hand written file uses either.
    table = declared_groups(loaded)
    cluster_members = _members(table, "cluster_machines")
    observers = _members(table, "observers")
    # A member of `VMs` is a guest, and the machines are everything else.
    # Reading a guest as a machine is how a standalone deployment running two
    # VMs arrived here as three machines, two of them without an administration
    # interface, refused by the rule that a standalone inventory describes
    # exactly one machine.
    guests = _members(table, GUEST_GROUP)
    # Which deployment each guest belongs to, when the file says. Read from the
    # groups rather than from a variable, the way a machine's hypervisor or
    # observer role is, because that is how the inventory expresses it and how
    # the playbooks read it.
    deployments = {
        name: Mode.CLUSTER for name in _members(table, CLUSTER_GUEST_GROUP)
    } | {name: Mode.STANDALONE for name in _members(table, STANDALONE_GUEST_GROUP)}

    parsed: dict[str, NodeConfig] = {
        name: _node(name, variables, observers)
        for name, variables in resolved.items()
        if name not in guests
    }
    defined: dict[str, Guest] = {
        name: _guest(variables, deployments.get(name))
        for name, variables in resolved.items()
        if name in guests
    }

    return Inventory(
        mode=Mode.CLUSTER if cluster_members else Mode.STANDALONE,
        hosts=parsed,
        guests=defined,
        cluster_members=sorted(cluster_members & set(parsed)),
    )


def _check_names(loaded: dict[Any, Any]) -> None:
    """Every group, host and variable is named by text.

    YAML reads `123:` as a number and `yes:` as a boolean, and Ansible refuses
    both, with the advice given here. Everything after this sorts and matches
    names, so this is also where a group that holds itself is stopped.
    """

    def named(kind: str, names: Any) -> None:
        for name in names if isinstance(names, dict) else ():
            if not isinstance(name, str):
                raise InvalidInventory(
                    f"{name!r} is the name of a {kind}, and YAML does not read "
                    "it as text. Write it between quotes."
                )

    def read(bodies: Any, above: tuple[int, ...]) -> None:
        named("group", bodies)
        for name, body in bodies.items() if isinstance(bodies, dict) else ():
            if not isinstance(body, dict):
                continue
            if id(body) in above:
                raise InvalidInventory(f"The group {name} holds itself.")
            named("variable", body.get("vars"))
            hosts = body.get("hosts")
            named("host", hosts)
            for variables in hosts.values() if isinstance(hosts, dict) else ():
                named("variable", variables)
            read(body.get("children"), (*above, id(body)))

    read(loaded, ())


def _members(table: dict[str, Group], name: str) -> set[str]:
    """The hosts of a group and of every group below it."""
    seen: set[str] = set()
    hosts: set[str] = set()
    stack = [name]
    while stack:
        current = stack.pop()
        if current in seen or current not in table:
            continue
        seen.add(current)
        hosts.update(table[current].hosts)
        stack.extend(table[current].children)
    return hosts


def _node(name: str, variables: dict[str, Any], observers: set[str]) -> NodeConfig:
    known = {name: variables.get(name) for name in _MODELLED if name in variables}
    # The four the model holds as something else than text. A value this
    # service cannot read as that is left in `extra`, where the validation
    # finds it and names it: the arrangement `_guest` has, for its reason.
    subnet = _whole(known.get("subnet"), 1, 32)
    domain = _whole(known.get("ptp_domain_number"), 0, 255)
    dns = _servers(known.get("dns_servers"))
    ntp = _as_list(known.get("ntp_servers"))
    unread = {
        name
        for name, value in (
            ("subnet", subnet),
            ("ptp_domain_number", domain),
            ("dns_servers", dns),
            ("ntp_servers", ntp),
        )
        if value is None and known.get(name) is not None
    }
    extra = {
        name: value
        for name, value in variables.items()
        if (name not in _MODELLED or name in unread)
        and name not in FIXED_HOST_VAR_NAMES
        # The aliases are derived from ptp_domain_number by the renderer, so
        # keeping them would duplicate them on the next write.
        and name not in PTP_DOMAIN_ALIASES
    }

    return NodeConfig(
        # The role is a group membership, not a variable: that is how the
        # reference inventory expresses it, and how the playbooks read it.
        role=Role.OBSERVER if name in observers else Role.HYPERVISOR,
        ansible_host=str(known.get("ansible_host") or ""),
        network_interface=str(known.get("network_interface") or ""),
        subnet=subnet or 24,
        gateway_addr=_optional_str(known.get("gateway_addr")),
        dns_servers=dns or [],
        ptp_interface=_optional_str(known.get("ptp_interface")),
        ptp_domain_number=domain,
        ntp_servers=ntp or [],
        admin_user=_optional_str(known.get("admin_user")),
        grub_password=_optional_str(known.get("grub_password")),
        isolcpus=_optional_str(known.get("isolcpus")),
        extra=extra,
    )


def _guest(variables: dict[str, Any], deployment: Mode | None) -> Guest:
    """One VM entry, read the way the roles read it.

    Variables are taken resolved here too: the reference VM inventory keeps
    `ansible_user` on the group and a site keeps far more than that, and a
    guest read from its own lines alone would lose it on the way back out.
    """
    bridges = _bridges(variables.get("bridges"))
    cloud_init = variables.get("cloud_init")
    if not isinstance(cloud_init, dict):
        cloud_init = None

    # A modelled name whose value is not the shape the roles read stays in
    # `extra` instead, so the file loses nothing and `validation` can say what
    # is wrong with it out loud. Refusing to read the inventory over it would
    # take every page of this service down with it, and the shape is a site's
    # to write: this is the same arrangement `nics_affinity` has on a machine.
    modelled = set(_MODELLED_GUEST)
    for name, read in (("bridges", bridges), ("cloud_init", cloud_init)):
        if read is None and name in variables:
            modelled.discard(name)
    force = variables.get("force", False)
    if _says_no(force):
        # Read as Ansible reads it, and kept so the validation can say so.
        modelled.discard("force")
    enable = variables.get("enable", True)

    return Guest(
        deployment=deployment,
        vm_disk=_optional_str(variables.get("vm_disk")),
        vm_template=_optional_str(variables.get("vm_template")),
        xml_path=_optional_str(variables.get("xml_path")),
        force=bool(force),
        # The role hands it to a module that takes a boolean, and a module
        # reads one out of text.
        enable=bool(enable) and not _says_no(enable),
        ansible_host=_optional_str(variables.get("ansible_host")),
        bridges=bridges or [],
        cloud_init=cloud_init,
        extra={
            name: value for name, value in variables.items() if name not in modelled
        },
    )


def _bridges(value: Any) -> list[dict[str, Any]] | None:
    """The interface list `guest.xml.j2` reads, or None where it is not one."""
    if not isinstance(value, list) or not all(
        isinstance(entry, dict) for entry in value
    ):
        return None
    return [dict(entry) for entry in value]


def _group_hosts(group: Any) -> dict[str, Any]:
    if not isinstance(group, dict):
        return {}
    hosts = group.get("hosts")
    return hosts if isinstance(hosts, dict) else {}


def _says_no(value: Any) -> bool:
    """Text that spells a no, in the words Ansible takes for one."""
    return isinstance(value, str) and value.strip().lower() in _NO


def _servers(value: Any) -> list[str] | None:
    """Several addresses in one text are several servers.

    `network_resolved` passes a text to `DNS=` as it is, and that setting takes
    a list separated by spaces.
    """
    if isinstance(value, str) and "{{" not in value:
        return value.split()
    return _as_list(value)


def _as_list(value: Any) -> list[str] | None:
    """A list of texts, one text alone included, or None where it is neither."""
    if isinstance(value, str):
        return [value]
    return [str(item) for item in value] if isinstance(value, list) else None


def _optional_str(value: Any) -> str | None:
    return None if value is None else str(value)


def _whole(value: Any, lowest: int, highest: int) -> int | None:
    """A whole number within these bounds, or None where it is not one."""
    if not isinstance(value, int | str) or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except ValueError:
        return None
    return number if lowest <= number <= highest else None
