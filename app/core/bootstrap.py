# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""What happens at every start, and what happened only at the first one.

None of this is guarded by an "is this the first boot" flag. Each step is
idempotent and is run every time, which is what makes them repairs rather than
one shot initialisations: re-provisioning the self trust is how the relation
survives an administration address change, and re-reading the host keys is how
`known_hosts` survives a host key rotation.

Nothing here is allowed to stop the service from starting. A node that cannot
provision its trust must still serve its UI, because the operator's next move
is to look at the UI and find out why.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from app.hosts.reader import HostReader
from app.hosts.remote import RemoteRequest, RemoteRunner
from app.inventory.service import InventoryService
from app.runs import catalogue
from app.runs.service import RunService
from app.trust import known_hosts
from app.trust.authorized_keys import MissingAccount
from app.trust.service import TrustService

logger = logging.getLogger(__name__)


def node_addresses(reader: HostReader, declared: str | None = None) -> list[str]:
    """The addresses a connection from this node to itself arrives from.

    Used for the `from=` restriction on the installed key, and as the names
    `known_hosts` records this machine's keys under. Two kinds qualify: the
    addresses of the interface carrying the default route, which is what the
    inventory form proposes as `ansible_host`, and `declared`, the
    `ansible_host` the inventory gives this node, when one of its interfaces
    carries it. The second is where a run connects, and on a machine whose
    administration network has no gateway it is the only one: with the first
    alone, every run into that machine ended on `Host key verification
    failed`, however often the service restarted.

    Adding every address on the machine would turn a restriction into a
    formality.
    """
    network = reader.network()
    addresses = [
        address.address
        for interface in network.interfaces
        if interface.name == network.default_route_interface
        for address in interface.addresses
        if address.family == "inet"
    ]
    carried = {
        address.address
        for interface in network.interfaces
        if interface.kind != "loopback"
        for address in interface.addresses
        if address.family == "inet"
    }
    if declared and declared in carried and declared not in addresses:
        addresses.append(declared)
    return addresses


def declared_address(inventory: InventoryService) -> str | None:
    """The `ansible_host` the inventory gives this node, if it names one.

    None when there is no inventory yet, or none of its entries is this node:
    the default route is then all there is to go by.
    """
    try:
        state = inventory.state()
    except Exception as error:  # pragma: no cover - defensive
        logger.error("Could not read this node's inventory entry: %s", error)
        return None
    if state.inventory is None or state.this_host is None:
        return None
    node = state.inventory.hosts.get(state.this_host)
    if node is None or not node.ansible_host:
        return None
    return node.ansible_host.strip() or None


# The image symlinks these into /run/host/etc, which the quadlet mounts from the
# host. They are what PAM authenticates against and what the role of an account
# is read from.
_ACCOUNT_FILES = ("/etc/passwd", "/etc/group", "/etc/shadow")


def check_account_files() -> list[str]:
    """Report the account files that cannot be read, and say so loudly.

    A symlink that leads nowhere means the host's `/etc` was not mounted. The
    only other symptom is every password being refused, which looks exactly
    like a machine whose operators have all forgotten theirs, so it is worth a
    line in the journal naming the cause.

    A file that is not a symlink at all is a real one, which is the shape these
    paths have outside the image, and there is nothing to complain about.
    """
    missing = [
        path
        for path in _ACCOUNT_FILES
        if Path(path).is_symlink() and not Path(path).exists()
    ]
    if missing:
        logger.error(
            "%s cannot be read, so no account can be authenticated. The host's "
            "/etc must be mounted read only at /run/host/etc, which the quadlet "
            "does.",
            ", ".join(missing),
        )
    return missing


def collections_root(settings) -> Path:
    """The collection root this service runs playbooks from.

    Resolved once at start rather than at every run: a collection installed in
    the volume while a convergence is going must not change what that run is
    halfway through executing, since a run is identified by the code it ran.
    """
    return catalogue.select_root(
        settings.site_collections_dir, settings.collections_path
    )


def check_collection(settings) -> bool:
    """Say in the journal when there is no collection to run playbooks from.

    The image carries one and a source checkout does not, and the symptom is an
    Apply section with no buttons, which reads as a broken page rather than as
    a missing directory. Reported here so the answer is in the log before
    anyone opens the page.

    Which of the two roots was chosen is said here too. A node running the
    site's collection rather than the image's is running code that arrived
    outside an image release, and that belongs in the log of the boot it
    started applying with.
    """
    collections_path = collections_root(settings)
    if collections_path == settings.site_collections_dir:
        logger.info(
            "Running the collection installed under %s (%s) rather than the "
            "one the image ships.",
            collections_path,
            catalogue.identity(collections_path),
        )

    derived = [
        entry for entry in catalogue.resolve(collections_path) if not entry.reviewed
    ]
    if derived:
        # The collection moved past the catalogue, which is the ordinary state
        # of affairs. Named in the journal so "why is there a button for that"
        # has an answer that does not need the source.
        logger.info(
            "%d playbooks of the collection under %s have no reviewed entry "
            "and are offered as read from the collection: %s",
            len(derived),
            collections_path,
            ", ".join(entry.id for entry in derived),
        )

    missing = catalogue.missing_from(collections_path)
    if not missing:
        return True
    if len(missing) == len(catalogue.CATALOGUE):
        logger.warning(
            "No SEAPATH playbook was found under %s, so nothing can be applied "
            "from this node. The image installs the collection there; a "
            "service started from a source checkout has to be pointed at one "
            "with SEAPATH_WEBUI_COLLECTIONS_PATH.",
            collections_path,
        )
    else:
        logger.warning(
            "%d of %d catalogue entries are missing from the collection under "
            "%s, and are offered as unavailable.",
            len(missing),
            len(catalogue.CATALOGUE),
            collections_path,
        )
    return False


def run_startup_tasks(
    hostname: str,
    reader: HostReader,
    trust: TrustService,
    inventory: InventoryService,
    runs: RunService,
    settings,
) -> None:
    check_account_files()

    addresses = node_addresses(reader, declared_address(inventory))
    _provision_self_trust(trust, hostname, addresses)

    try:
        known_hosts.ensure_local(
            settings.known_hosts_file,
            settings.ssh_config_dir,
            _local_names(hostname, addresses),
        )
    except OSError as error:
        logger.error("Could not record the local host keys: %s", error)

    try:
        inventory.ensure_seed()
        # A repository made by an earlier version gains the setting that lets a
        # peer's replication land in it, without anyone reinstalling. See D32.
        inventory.accept_replication()
    except Exception as error:  # pragma: no cover - defensive
        logger.error("Could not write the seed inventory: %s", error)

    check_collection(settings)

    # A record left saying `running` is a run whose process is gone, because
    # the machine rebooted or the container restarted. Leaving it would hold
    # the run lock forever and block every future convergence.
    for record in runs.reconcile():
        logger.warning(
            "Run %s was going when the service stopped, and is relaunchable",
            record.id,
        )


def refresh_local_trust(
    hostname: str,
    reader: HostReader,
    trust: TrustService,
    settings,
    inventory: InventoryService | None = None,
) -> None:
    """Bring the self trust and `known_hosts` up to this node's addresses now.

    Called before every run, and before an SSH reading into an address that
    `known_hosts` holds no key for (see `RefreshingRemoteRunner`). The start
    reads the addresses once, and a service that starts before the
    administration address is up, or outlives a change of it, records none:
    the connection into this very machine then ends on `Host key verification
    failed`, and the `from=` clause would refuse it right after. Both calls are
    idempotent and write nothing when nothing moved.

    Never raises. A launch goes ahead when the repair fails: the run then fails
    on the connection and says so, which is where the operator looks.
    """
    try:
        declared = declared_address(inventory) if inventory is not None else None
        addresses = node_addresses(reader, declared)
    except Exception as error:  # pragma: no cover - defensive
        logger.error("Could not read this node's addresses: %s", error)
        return
    _provision_self_trust(trust, hostname, addresses)
    try:
        known_hosts.add_local(
            settings.known_hosts_file,
            settings.ssh_config_dir,
            _local_names(hostname, addresses),
        )
    except OSError as error:
        logger.error("Could not record the local host keys: %s", error)


class RefreshingRemoteRunner:
    """The SSH readings, with the repair a run gets before it connects.

    A reading reaches this node at its administration address like any other
    machine of the inventory: the wizard reading it for the cluster proposal,
    its journal, its disks. On a node whose service started before that
    address was up, only a run repaired the trust, so this machine was the one
    every reading failed on with `Host key verification failed` until the
    first run, while the machines an operator had accepted answered.

    The repair is made only for an address `known_hosts` names no key for,
    which is what the steady state never meets, so a journal fanning out to
    every machine reads one small file per machine and writes nothing. A peer
    nobody accepted a key for gets a repair that changes nothing, and then the
    refusal it should get. The lock keeps the readings of one fan out from
    rewriting `authorized_keys` together.
    """

    def __init__(self, inner: RemoteRunner, refresh: Callable[[], None]) -> None:
        self._inner = inner
        self._refresh = refresh
        self._lock = threading.Lock()

    def run(self, request: RemoteRequest) -> str:
        if request.address not in known_hosts.recorded_names(request.known_hosts_file):
            with self._lock:
                self._refresh()
        return self._inner.run(request)


def _local_names(hostname: str, addresses: list[str]) -> list[str]:
    return [hostname, *addresses, "127.0.0.1", "localhost"]


def _provision_self_trust(
    trust: TrustService, hostname: str, addresses: list[str]
) -> None:
    try:
        _, changed = trust.ensure_self_trust(hostname, addresses)
        if changed:
            logger.info("The self trust relation was provisioned or repaired")
    except MissingAccount as error:
        # The service does not create the account. A machine where it is
        # missing was not installed from the SEAPATH ISO, and inventing a user
        # with privileges nobody reviewed would only add a second problem.
        logger.error(
            "Could not provision the self trust, so this node cannot converge "
            "anything: %s",
            error,
        )
    except OSError as error:
        logger.error("Could not provision the self trust: %s", error)
