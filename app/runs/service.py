# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Launching runs, and being honest about how they end."""

from __future__ import annotations

import builtins
import logging
import random
import re
import shutil
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from app.core.errors import ApiError
from app.core.logging import audit_event
from app.hosts.local import parse_cpu_list
from app.inventory import quadlets
from app.inventory.model import Inventory, Mode
from app.inventory.service import Desired, InventoryService, one_write
from app.runs import (
    actions,
    catalogue,
    cyclictest,
    hwlatdetect,
    progress,
    seed,
    software,
    staging,
)
from app.runs import scope as scoping
from app.runs.adapter import RunAdapter, RunRequest, build_command
from app.runs.catalogue import (
    PlaybookEntry,
    Precondition,
    VariableSpec,
    VariableType,
)
from app.runs.elsewhere import Elsewhere, NoPeers, Peers
from app.runs.models import RunProgress, RunRecord, RunState
from app.runs.scope import RunScope, Scope, ScopeRefused
from app.runs.store import RunLocked, RunStore, rebooted_message
from app.trust import known_hosts
from app.trust.authorized_keys import MissingAccount
from app.trust.service import TrustService

logger = logging.getLogger(__name__)

# `ansible-playbook` colours its errors, and a colour code in the middle of a
# message rendered as text is noise an operator has to read around.
_ANSI = re.compile(r"\x1b\[[0-9;]*m")

# What a switch may be sent as, the words Ansible itself reads as a boolean.
_SWITCH_WORDS = {
    **dict.fromkeys(("true", "yes", "on", "1", "y", "t"), True),
    **dict.fromkeys(("false", "no", "off", "0", "n", "f"), False),
}

# How often the queue looks at the lock when no run ending has woken it, which
# is the case of a collection installation letting go.
_QUEUE_POLL_SECONDS = 2.0

# How long a run waits before the machine that held it back is asked again: a
# short while at first, since two nodes launching together both step back, then
# longer each time, since a convergence lasts minutes and each question is an
# SSH login on a machine that runs guests. See D84.
_ELSEWHERE_FIRST_SECONDS = 2.0
_ELSEWHERE_LONGEST_SECONDS = 15.0


def _pause(asked: int) -> float:
    """The wait after the `asked`th refusal, drawn so two nodes never agree."""
    longest = min(
        _ELSEWHERE_LONGEST_SECONDS, _ELSEWHERE_FIRST_SECONDS * 2 ** min(asked - 1, 10)
    )
    return random.uniform(longest / 2, longest)  # noqa: S311 - a delay


def _named(answers: dict[str, str]) -> str:
    """Machines and what each answered, as one sentence reads them."""
    return "; ".join(f"{name}: {answer}" for name, answer in answers.items())


# How often the record of a run going is written, at most. What the run did in
# between is in its event stream, where each event is written as it comes.
_RECORD_SECONDS = 1.0

# How long a run may go on after its cancellation before the page says so. Runner
# looks at the request every five seconds, and what Ansible had printed by then
# still arrives.
_CANCEL_SECONDS = 15.0

PLAYED_ON = "This run was cancelled, and Ansible played it to its end all the same."


class PlaybookAvailability(BaseModel):
    """A catalogue entry, and whether this node can run it right now."""

    entry: PlaybookEntry
    available: bool
    unmet: list[str] = []
    # The codes behind those sentences. A page showing thirteen entries that
    # are all unavailable for the same reason has to be able to say the reason
    # once, and it cannot do that by comparing thirteen sentences that each
    # name a different playbook.
    unmet_codes: list[str] = []
    # What the default scope resolves to against the current inventory: the
    # machines this entry would play, and the guests it leaves out. Computed
    # here rather than in the browser because the answer is Ansible's, read
    # from the file's groups, and the confirmation that names the machines has
    # to name the same ones the run will play.
    machines: list[str] | None = None
    excluded: list[str] = []


class RunPaths(BaseModel):
    # A callable, or the path itself in a test. Resolved at each access rather
    # than held, so a collection installed on the node takes effect on the next
    # run without a restart. Never during a run: installing takes the run lock,
    # and a mirror already staged is symlinks into the tree it would replace.
    collections_root: Callable[[], Path] | Path
    private_key_file: Path
    known_hosts_file: Path
    # Where the keys are declared for the ssh commands a run spawns itself,
    # which `ansible.posix.synchronize` is the reason to care about.
    ssh_config_file: Path
    # Resolved at launch rather than held: an operator can add or remove the
    # site key between two runs, and a run must use what is installed now.
    extra_key_files: Callable[[], tuple[Path, ...]] = tuple

    @property
    def collections_path(self) -> Path:
        root = self.collections_root
        return root() if callable(root) else root


@dataclass
class _Prepared:
    """A run accepted and staged, with what it needs to start.

    `seeded` is the staged inventory carrying the root password hashes, held
    in memory while the run waits and written to its copy when it starts.

    `behind` names the machines whose run it waits for, and `asked` how many
    times they said so.
    """

    record: RunRecord
    entry: PlaybookEntry
    extra_vars: dict[str, Any]
    limit: str | None
    directory: Path | None = None
    staged: staging.Staging | None = None
    playbook: str | None = None
    seeded: str | None = None
    behind: tuple[str, ...] = ()
    asked: int = 0


class _Recorder:
    """Writes the record of a run going, as often as it is worth reading.

    The record is one file, written whole, and an event moves one line of it: a
    convergence of three machines is five thousand events and wrote a hundred
    and fifty megabytes. So the events only say that it moved, and a thread
    writes it. A thread rather than the next event, because the next event can
    be minutes away, and the task that takes them is the one to show.
    """

    def __init__(self, store: RunStore, record: RunRecord) -> None:
        self._store = store
        self._record = record
        self._moved = False
        self._lock = threading.Lock()
        self._ended = threading.Event()
        self._thread = threading.Thread(
            target=self._write, name=f"record-{record.id}", daemon=True
        )

    def start(self) -> None:
        self._thread.start()

    @contextmanager
    def moving(self) -> Iterator[None]:
        """Around what changes the record, so it is never written half changed."""
        with self._lock:
            yield
            self._moved = True

    def stop(self) -> None:
        """Leave the record to the caller, whose own write is the last."""
        self._ended.set()
        if self._thread.is_alive():
            self._thread.join()

    def _write(self) -> None:
        while not self._ended.wait(_RECORD_SECONDS):
            with self._lock:
                if not self._moved:
                    continue
                self._moved = False
                try:
                    self._store.save(self._record)
                except OSError as error:
                    logger.warning(
                        "The progress of run %s was not kept: %s",
                        self._record.id,
                        error,
                    )


class RunService:
    def __init__(
        self,
        store: RunStore,
        adapter: RunAdapter,
        inventory: InventoryService,
        trust: TrustService,
        paths: RunPaths,
        hostname: str,
        collection_version: str = "unknown",
        node_distribution: Callable[[], str | None] = lambda: None,
        seed_builder: Callable[[], str | None] = lambda: shutil.which(
            catalogue.SEED_TOOL
        ),
        before_launch: Callable[[], None] = lambda: None,
        peers: Peers | None = None,
    ) -> None:
        self._store = store
        self._adapter = adapter
        self._inventory = inventory
        self._trust = trust
        self._paths = paths
        self._hostname = hostname
        # What the image was built with. The collection actually installed is
        # read from disk at each launch, because a node can be pointed at
        # another one and a branch does not change the version in galaxy.yml.
        self._configured_version = collection_version
        # Which of the five SEAPATH distributions this machine runs, read from
        # /etc/os-release through the host adapter. A callable rather than a
        # value: the reader is the thing with a fake, and a service that cached
        # this at startup would keep answering Debian after a reinstall.
        self._node_distribution = node_distribution
        # Whether this node can build a guest's cloud-init seed, which is a
        # `cloud-localds` on the PATH of this container rather than anything
        # read off a machine. A callable for the same reason as the
        # distribution: the suite runs on a laptop that has no such tool, and
        # a precondition nobody can fake is a precondition nobody tests.
        self._seed_builder = seed_builder
        # Brings the trust this node has with itself up to its current
        # addresses, which the start alone cannot promise: an address that
        # came up after it, or changed since, is one no run could reach this
        # machine by. See `app.core.bootstrap.refresh_local_trust`.
        self._before_launch = before_launch
        # The other machines of the inventory, asked whether a run is going
        # there once this node holds its own lock. See `app.runs.elsewhere`.
        self._peers = peers or NoPeers()
        # When each cancellation was asked for, by the run it is about.
        self._cancelled: dict[str, float] = {}
        self._finished: list[Callable[[RunRecord], None]] = []
        # The runs whose own copy of the inventory was given a root password,
        # so that the copy is wiped when they end. Held here rather than on the
        # record, which is a file this service writes and a document the API
        # answers with. See `app.runs.seed`.
        self._seeded: set[str] = set()
        # The runs accepted while another was going, the next one first. In
        # memory and nowhere else: a restart drops them, so that nothing is
        # applied at boot with nobody watching. See D76.
        self._queue: deque[_Prepared] = deque()
        self._queue_lock = threading.Lock()
        self._dispatcher: threading.Thread | None = None
        # Set when a run lets the lock go, which is the queue's turn.
        self._turn = threading.Event()
        # The run this process is playing, so the one going is found among
        # the newer records of the runs queued behind it.
        self._current: str | None = None

    @property
    def paths(self) -> RunPaths:
        """The key, the record and the account every connection here uses.

        Read by the backup service, which asks a cluster member what the backup
        server holds over the same key and the same `known_hosts` a run
        connects with. Exposed rather than passed twice, so there is one answer
        to "what does this service connect as" and it moves in one place.
        """
        return self._paths

    def run_directory(self, run_id: str) -> Path:
        """Where a run's record, log and staged tree are kept."""
        return self._store.directory(run_id)

    def when_finished(self, callback: Callable[[RunRecord], None]) -> None:
        """Call this with the record of every run once it has ended.

        After the lock is released and the final state saved, in the run's own
        thread, so what a listener does is not part of the run and cannot hold
        up the next one. A listener that raises is logged and the others still
        hear.
        """
        self._finished.append(callback)

    # Catalogue

    def entries(self) -> tuple[PlaybookEntry, ...]:
        """The catalogue merged with what the installed collection holds.

        Resolved on every call and cached on the collection's fingerprint, so
        a collection reinstalled under a running service is read again and a
        page reload is not a walk of a few hundred YAML files.
        """
        return catalogue.resolve(
            self._paths.collections_path, self.collection_version()
        )

    def playbooks(self, ids: set[str] | None = None) -> list[PlaybookAvailability]:
        """The catalogue, with why each entry is or is not offered right now.

        `ids` narrows it to the entries a caller names. The Real time page needs
        three of them to draw its launch panels and was handed the whole
        catalogue, which is thirty three kilobytes over an ssh tunnel and a
        scoping plan computed per entry for the forty it ignores.
        """
        unmet_by_condition = self._unmet_preconditions()
        missing = self._missing_playbooks()
        # Parsed once for the whole catalogue: every entry asks the same file
        # the same question, and the list is a few hundred entries long.
        table = scoping.table(self._document())
        rows = []
        for entry in self.entries():
            if ids is not None and entry.id not in ids:
                continue
            blocking = self._blocking(entry, unmet_by_condition, missing)
            plan = scoping.plan(entry.targets, table)
            rows.append(
                PlaybookAvailability(
                    entry=entry,
                    available=not blocking,
                    unmet=[reason for _, reason in blocking],
                    unmet_codes=[code for code, _ in blocking],
                    machines=plan.hosts,
                    excluded=plan.excluded,
                )
            )
        return rows

    def _blocking(
        self,
        entry: PlaybookEntry,
        unmet: dict[Precondition, str],
        missing: set[str],
    ) -> list[tuple[str, str]]:
        """What stops this entry, each reason paired with the code behind it."""
        reasons = [(c.value, unmet[c]) for c in entry.requires if c in unmet]

        wrong = self._wrong_distribution(entry)
        if wrong:
            reasons.append((Precondition.DISTRIBUTION_MATCHES.value, wrong))

        # A variable the reader found in the playbook and this page has no
        # field for. Derived entries only: a reviewed entry types what it
        # accepts.
        unfillable = [
            spec.name
            for spec in entry.variables
            if spec.required and spec.type is VariableType.UNKNOWN
        ]
        if unfillable:
            reasons.append(
                (
                    Precondition.VARIABLES_SUPPORTED.value,
                    (
                        f"{entry.id} refuses to start without "
                        f"{', '.join(unfillable)}, and this page has no field "
                        "for it. Run it from a control machine, or give it a "
                        "reviewed catalogue entry that says what the variable "
                        "may hold."
                    ),
                )
            )

        if entry.id in missing:
            reasons.insert(
                0,
                (
                    Precondition.PLAYBOOK_PRESENT.value,
                    f"{entry.playbook} is not in the SEAPATH collection this "
                    f"image ships (version {self.collection_version()}). The "
                    "catalogue and the collection are released separately.",
                ),
            )
        return reasons

    def _unreachable(self, state) -> list[str]:
        """The machines in the inventory this node has no way of reaching.

        Reachability here is about credentials rather than about the network:
        whether a key would be offered and whether the host key is known. The
        network answer belongs to the run, which says it host by host.
        """
        if state.inventory is None:
            return []
        others = [name for name in state.inventory.hosts if name != state.this_host]
        if not others:
            return []
        if not self._paths.extra_key_files():
            return others

        known = known_hosts.read_peers(self._paths.known_hosts_file)
        return [
            name
            for name in others
            if state.inventory.hosts[name].ansible_host not in known
        ]

    def _addressable_guests(self) -> list[str]:
        """The guests a run could reach, from the inventory as it stands now."""
        state = self._inventory.desired()
        return [] if state.inventory is None else _addressable_guests(state.inventory)

    def collection_version(self) -> str:
        """What a run records as the code it ran.

        Read from the installed collection rather than from the build, because
        a site running a branch installs a collection whose `galaxy.yml` says
        the same version as every other branch. The fingerprint is what tells
        two branches apart, and it survives someone reinstalling.
        """
        observed = catalogue.identity(self._paths.collections_path)
        if observed is None:
            return self._configured_version
        build = self._configured_version
        if build and build != "unknown" and build not in observed:
            # A build label the fingerprint cannot carry, such as the branch
            # the image was built from. Dropped when it repeats the version.
            return f"{observed} (build {build})"
        return observed

    def _missing_playbooks(self) -> set[str]:
        return catalogue.missing_from(self._paths.collections_path)

    def _unmet_preconditions(
        self, played: list[str] | None = None
    ) -> dict[Precondition, str]:
        """Why an entry cannot be launched right now.

        `played` narrows the reachability question to the machines a scope
        actually selected. The catalogue listing passes none, because a listing
        is about the ordinary run: every machine the playbook plays.
        """
        unmet: dict[Precondition, str] = {}
        state = self._inventory.state()

        if not state.seeded or state.inventory is None:
            unmet[Precondition.INVENTORY_VALID] = (
                "There is no inventory yet. Fill in the machine's form first."
            )
        elif not state.validation.valid:
            failing = ", ".join(f.rule for f in state.validation.errors())
            unmet[Precondition.INVENTORY_VALID] = (
                f"The inventory does not validate: {failing}."
            )

        try:
            relations = self._trust.relations(self._hostname)
        except MissingAccount as error:
            # A machine with no `ansible` account has nowhere to install the
            # trust, which is one unmet precondition among the others here.
            # Reading the catalogue is still worth answering: every entry is
            # listed, dimmed, saying this. The sentence the exception carries
            # names the account and the directory, which is what fixes it.
            unmet[Precondition.SELF_TRUST] = str(error)
        else:
            if not relations or not relations[0].installed:
                unmet[Precondition.SELF_TRUST] = (
                    "This node has no SSH trust with itself, so it cannot "
                    "converge even its own configuration."
                )

        unreachable = self._unreachable(state)
        if played is not None:
            # A narrowed run is refused by the machines it plays and by no
            # others, which is half of what narrowing is for: a node whose
            # neighbour is down still converges itself.
            unreachable = [name for name in unreachable if name in played]
        if unreachable:
            unmet[Precondition.PEER_REACHABLE] = (
                f"{', '.join(unreachable)} cannot be reached from this node. A "
                "run plays every machine the playbook names, so it would die "
                "on those. Upload the site key, and accept their host keys, in "
                "Reaching the other machines. Narrowing the run to a group or "
                "a machine that answers is the other way out."
            )

        if state.inventory is not None and not _addressable_guests(state.inventory):
            declared = len(state.inventory.guests)
            unmet[Precondition.GUEST_ADDRESSABLE] = (
                (
                    "No guest of this inventory declares an address, so none "
                    f"of the {declared} can be reached over SSH. Measuring "
                    "inside a guest logs into it the way a convergence logs "
                    "into a machine: add `ansible_host` to the guest's entry, "
                    "and install this node's public key in the account Ansible "
                    "connects as."
                )
                if declared
                else (
                    "This inventory declares no guest, so there is nothing to "
                    "measure inside. A guest is declared on the VMs page."
                )
            )

        seeded = _seeded_guests(state.inventory) if state.inventory else []
        if seeded:
            refused = self._seed_refusal(
                seeded, _malformed_seeds(state.inventory) if state.inventory else []
            )
            if refused:
                unmet[Precondition.SEED_BUILDABLE] = refused

        # Which machines the inventory has, rather than which single mode it
        # is in. A file may describe a cluster and a standalone machine at
        # once, and then both kinds of playbook have somewhere to run: asking
        # the mode would refuse one of them on a file that has the machines
        # for it.
        clustered = list(state.inventory.cluster_members) if state.inventory else []
        alone = (
            sorted(set(state.inventory.hosts) - set(clustered))
            if state.inventory
            else []
        )
        if not clustered:
            unmet[Precondition.CLUSTER] = (
                "This inventory declares no cluster machine. Add a node first."
            )
        if not alone:
            unmet[Precondition.STANDALONE] = (
                "This inventory declares no machine outside a cluster."
            )

        return unmet

    def _seed_refusal(self, seeded: list[str], malformed: list[str]) -> str | None:
        """Why a guest asking for a cloud-init seed cannot be deployed yet.

        The mapping is asked about first, then the role, then the tool: a
        mapping the role cannot read fails whatever is installed, and where the
        role is missing nothing would call the tool at all.
        """
        guests = ", ".join(seeded)
        if malformed:
            return (
                f"The `cloud_init` of {', '.join(malformed)} is not a mapping "
                "of cloud-config keys. The role reads `hostname` and the rest "
                "off it, so the deployment would stop on the guest rather than "
                "skip it. The Inventory page says the same thing about the "
                "file."
            )
        if not catalogue.role_present(
            self._paths.collections_path, catalogue.SEED_ROLE
        ):
            return (
                f"{guests} carries a `cloud_init` mapping, and the SEAPATH "
                f"collection this image ships ({self.collection_version()}) "
                f"has no `{catalogue.SEED_ROLE}` role. The deployment would "
                "create the guest with no seed disk and report success, so it "
                "would come up with whatever its image was built with, its "
                "address included."
            )
        if self._seed_builder() is None:
            return (
                f"{guests} carries a `cloud_init` mapping, so the deployment "
                f"builds a NoCloud seed image with `{catalogue.SEED_TOOL}` on "
                "the control machine, which for a run launched here is this "
                "node. It is not installed: the package is "
                f"`{catalogue.SEED_PACKAGE}`, and a control machine running "
                "the same playbook from a checkout needs it just as much."
            )
        return None

    def _wrong_distribution(self, entry: PlaybookEntry) -> str | None:
        """Whether this node rules the playbook out, and why in one sentence.

        Only the five `prerequisites` entries ask. A run plays every machine
        the inventory declares, this node among them, so a playbook that
        configures a distribution this machine does not run is wrong for at
        least this machine, and none of the five checks before it writes.

        Two silences, both deliberate. An unreadable `/etc/os-release` blocks
        nothing: refusing every one of the five because the container was
        mounted wrong is worse than the risk. And an inventory that does not
        declare this node says nothing about what a run will reach, so this
        check has no standing over it.
        """
        if entry.distribution is None:
            return None

        running = self._node_distribution()
        if running is None or running == entry.distribution:
            return None

        state = self._inventory.desired()
        if state.inventory is None or state.this_host not in state.inventory.hosts:
            return None

        return (
            f"This machine runs {running}, and this playbook configures "
            f"{entry.distribution}. A run plays every machine the inventory "
            f"declares, {state.this_host} among them, and none of the five "
            "prerequisites playbooks checks the distribution it lands on. Use "
            "Configure every machine, which picks the right one per machine."
        )

    # Runs

    def list(self, limit: int = 50) -> builtins.list[RunRecord]:
        return self._store.list(limit)

    def get(self, run_id: str) -> RunRecord | None:
        return self._store.load(run_id)

    def going(self) -> RunRecord | None:
        """The run that is going at this moment, if there is one.

        The one this process started, when it did. Otherwise the newest record
        that is not waiting in the queue: a run takes the one lock before its
        directory is created, so only queued runs can be newer while it goes,
        and a record left unfinished by a service that died is closed at the
        next start. A few small file reads, which is what lets the top bar ask
        on every page.
        """
        current = self._current
        if current is not None:
            record = self._store.load(current)
            if record is not None and not record.finished:
                return record
        waiting = {record.id for record in self.queued()}
        for record in self._store.list(len(waiting) + 1):
            if record.id in waiting or record.state is RunState.QUEUED:
                continue
            return None if record.finished else record
        return None

    def events(self, run_id: str, offset: int = 0):
        return self._store.events(run_id, offset)

    def log(self, run_id: str) -> str:
        return self._store.log(run_id)

    def reconcile(self) -> builtins.list[RunRecord]:
        recovered = self._store.reconcile()
        # A run the machine went down under never reached its own end, which is
        # where the hashes of a root password are wiped. Every run is looked
        # at, since one cut short under an earlier version still holds its own.
        for directory in self._store.directories():
            seed.uproot(
                directory,
                directory / staging.SITE_DIRECTORY / staging.INVENTORY_FILENAME,
            )
        return recovered

    def latency_results(
        self, run_id: str
    ) -> builtins.list[cyclictest.CyclictestResult]:
        """The cyclictest histograms a run fetched, parsed.

        Read from the run directory at each request rather than folded into
        the record: the record is what the run did, and this is what the run
        brought back. A file removed to reclaim space then reads as a run with
        no results, which is exactly what it is.
        """
        return cyclictest.read(self._store.results_dir(run_id))

    def interruption_results(
        self, run_id: str
    ) -> builtins.list[hwlatdetect.HwlatdetectResult]:
        """The hwlatdetect reports a run fetched, parsed."""
        return hwlatdetect.read(self._store.results_dir(run_id))

    def results(self, run_id: str) -> builtins.list[Path]:
        """The files a run brought back, for a caller that parses its own.

        The two measurements are parsed here because their format is the
        role's and the run view draws them. A backup listing is the service
        that asked for it, so what it needs is the files and not a third
        parser in this module.
        """
        return self._store.results(run_id)

    def launch(
        self,
        playbook_id: str,
        launched_by: str,
        variables: dict[str, Any] | None = None,
        check: bool = False,
        scope: RunScope | None = None,
        root_passwords: dict[str, str] | None = None,
        queue: bool = True,
    ) -> RunRecord:
        """Launch a catalogue entry, or queue it when a run is going.

        `queue` asks for the wait rather than the refusal, and every page's
        gesture waits. `POST /runs` alone lets its caller choose the refusal.
        The run is checked and staged now either way, so a run that would be
        refused is refused to the operator who asked for it, and not found
        failed later.
        """
        entries = {item.id: item for item in self.entries()}
        entry = entries.get(catalogue.current_id(playbook_id))
        if entry is None:
            raise ApiError(
                "unknown_playbook",
                f"{playbook_id} is not in the catalogue.",
                404,
                {"available": sorted(entries)},
            )
        return self._launch(
            entry,
            launched_by,
            variables,
            check,
            scope=scope,
            root_passwords=root_passwords,
            queue=queue,
        )

    def launch_action(
        self,
        action: actions.Action,
        guest: str,
        launched_by: str,
        deployment: Mode | None = None,
        host: str = "",
        node: str = "",
        ban: str = "",
        ban_first: bool = False,
        queue: bool = True,
    ) -> RunRecord:
        """Start or stop one guest, as a run like any other.

        The play is generated rather than taken from the collection, which is
        the one exception D30 makes and its bounds: one task, one upstream
        module, one command value. Everything around it is the ordinary path,
        the lock included, so a start cannot slip in under a convergence.

        `host` names the machine when the act is one machine's: a quadlet is a
        systemd unit on each machine the inventory sends it to, so a start
        without a machine would be a start of something that has three.

        `node` is the machine an act *names*, which is a different thing: a
        move says where the resource is to go, and the play still runs on
        whichever cluster member answers. The caller has checked it against
        what the cluster reported.

        `ban` is the node a move has to ban so the deployment's own rule stops
        holding the resource, and `ban_first` says which of the two commands
        runs first, so the resource is placed once rather than twice.
        """
        # The guest's own deployment, so a Pacemaker guest is started through
        # `cluster_vm` and a libvirt one through `community.libvirt.virt`, in a
        # file that holds both.
        mode = deployment or self._mode()
        return self._launch(
            actions.entry(action, guest, mode, host, node),
            launched_by,
            variables=None,
            check=False,
            play=actions.play(action, guest, mode, host, node, ban, ban_first),
            guest=guest,
            queue=queue,
        )

    def launch_generated(
        self,
        entry: PlaybookEntry,
        launched_by: str,
        play: str,
        guest: str | None = None,
        scope: RunScope | None = None,
        writable: tuple[str, ...] = (),
        queue: bool = True,
    ) -> RunRecord:
        """A play this service wrote, launched as a run like any other.

        `launch_action` is this with the play built for it, and it stays as it
        is because a guest's runtime action is one shape with one caller. The
        backup acts are another: they name a directory on a backup server
        rather than a machine, and the service that owns them builds the entry
        and the play together. What is shared is everything around it, which is
        the part that matters: the same preconditions, the same lock, the same
        record, the same staged tree, and the play written into it so it is
        part of the trace afterwards.
        """
        return self._launch(
            entry,
            launched_by,
            variables=None,
            check=False,
            play=play,
            guest=guest,
            scope=scope,
            writable=writable,
            queue=queue,
        )

    def scopes(self) -> scoping.ScopeChoices:
        """The groups and hosts a run may be narrowed to, from the inventory.

        The machines this node cannot reach travel with them, because that is
        the one precondition a narrowing lifts and the chooser is where an
        operator lifts it.
        """
        return scoping.choices(
            scoping.table(self._document()),
            self._unreachable(self._inventory.desired()),
            self._addressable_guests(),
        )

    def _document(self) -> str:
        """The inventory as Ansible will read it, empty where there is none.

        A machine with no inventory yet has every entry blocked by
        INVENTORY_VALID, so an empty document here resolves to a scope with no
        machine in it rather than to an error with no sentence.
        """
        try:
            return self._inventory.raw()
        except OSError as error:
            logger.warning("Could not read the inventory to scope a run: %s", error)
            return ""

    def _scope(self, entry: PlaybookEntry, requested: RunScope | None) -> Scope:
        """What this run plays, checked against the inventory it will use.

        The default subtracts the guests from every playbook that names them,
        which is what keeps a convergence of the machines from dying on a VM
        nobody ever meant to reach with Ansible. See `app.runs.scope`.
        """
        try:
            return scoping.plan(
                entry.targets, scoping.table(self._document()), requested
            )
        except ScopeRefused as refused:
            raise ApiError(
                refused.code, refused.message, 400, refused.detail
            ) from refused

    def _mode(self) -> Mode:
        state = self._inventory.desired()
        return state.inventory.mode if state.inventory else Mode.STANDALONE

    def _launch(
        self,
        entry: PlaybookEntry,
        launched_by: str,
        variables: dict[str, Any] | None = None,
        check: bool = False,
        play: str | None = None,
        guest: str | None = None,
        scope: RunScope | None = None,
        root_passwords: dict[str, str] | None = None,
        writable: tuple[str, ...] = (),
        queue: bool = False,
    ) -> RunRecord:
        """Accept a run, and start it unless one is going on another machine.

        The other machines are asked once the run is accepted, outside the
        writer's turn that took, since what waits on a machine must not hold up
        every other write.
        """
        prepared = self._accept(
            entry,
            launched_by,
            variables,
            check,
            play,
            guest,
            scope,
            root_passwords,
            writable,
            queue,
        )
        record = prepared.record
        if record.state is RunState.QUEUED:
            return record
        elsewhere = self._elsewhere(record.id)
        if not elsewhere.going:
            self._start(prepared, elsewhere)
        elif queue:
            self._step_back(prepared, elsewhere)
        else:
            self._store.discard(record.id)
            self._cancelled.pop(record.id, None)
            self._give_back(record)
            raise ApiError(
                "run_in_progress",
                (
                    "A run is already going on another machine of this "
                    f"inventory. {_named(elsewhere.going)}. Two operators must "
                    "not converge the same machines at once."
                ),
                409,
                {"machines": list(elsewhere.going)},
            )
        return record

    @one_write()
    def _accept(
        self,
        entry: PlaybookEntry,
        launched_by: str,
        variables: dict[str, Any] | None = None,
        check: bool = False,
        play: str | None = None,
        guest: str | None = None,
        scope: RunScope | None = None,
        root_passwords: dict[str, str] | None = None,
        writable: tuple[str, ...] = (),
        queue: bool = False,
    ) -> _Prepared:
        """Check a run and stage it, holding the lock or queued behind it.

        A writer's turn although it writes nothing to the inventory: what is
        checked, the commit the record names and the tree the run is given are
        three readings, and a commit landing between them would leave a record
        naming a tree the run never played.
        """
        # The scope first: it decides which machines the preconditions are
        # about, and a scope naming a group the file does not declare is
        # refused before anything is locked or written.
        plan = self._scope(entry, scope)
        if entry.scope_required and not plan.requested.narrowed:
            # Named rather than widened. The one entry that carries this plays
            # every guest of the inventory, and measuring all of them at once
            # measures the contention between the measurements.
            raise ApiError(
                "scope_required",
                (
                    f"{entry.title} is launched against one guest at a time, "
                    "and this request named none. Choose the guest to measure."
                ),
                400,
                {"guests": plan.hosts or []},
            )
        ends_with_reboot = (
            self._check_controller(entry, plan) if entry.reboots_controller else None
        )
        blocking = self._blocking(
            entry,
            self._unmet_preconditions(plan.hosts),
            self._missing_playbooks(),
        )
        if blocking:
            # Named, never a bare 400: the operator has to know which condition
            # to satisfy.
            raise ApiError(
                "precondition_failed",
                blocking[0][1],
                409,
                {
                    "unmet": [reason for _, reason in blocking],
                    "codes": [code for code, _ in blocking],
                },
            )

        if root_passwords:
            # The same precondition the inventory raises for a guest whose
            # entry carries a seed, asked here because this guest's seed is not
            # in the entry: it is spliced into this run's copy below, and the
            # file the precondition read says nothing about it. Without the
            # tool the role creates the guest with no seed disk and reports
            # success, and the console still refuses.
            refused = self._seed_refusal(sorted(root_passwords), [])
            if refused:
                raise ApiError(
                    "precondition_failed",
                    refused,
                    409,
                    {"unmet": [refused], "codes": [Precondition.SEED_BUILDABLE.value]},
                )

        if check and not entry.previewable:
            raise ApiError(
                "not_previewable",
                (
                    f"{entry.title} is driven by commands rather than by file "
                    "templates, so check mode would report nothing meaningful."
                ),
                409,
            )

        state = self._inventory.desired()
        chosen = self._accepted_variables(entry, variables or {}, state)

        run_id = _new_run_id()
        extra_vars = dict(chosen)
        if entry.results_variable:
            # Where a measuring playbook fetches what it measured. The service
            # fills it, never the caller: it is a path inside this container,
            # and it names *this* run.
            #
            # It goes to the request and stays out of `record.variables`, which
            # is what a relaunch replays. Recording it made a relaunch send it
            # back as a caller supplied variable, which the API refuses because
            # no catalogue entry declares it, so a measurement could be
            # launched and never relaunched. Had it been accepted the outcome
            # was worse: the second run would have fetched its results into the
            # first run's directory. The exact invocation is still recorded, in
            # `command`, which is built from the request.
            extra_vars[entry.results_variable] = str(self._store.results_dir(run_id))
        record = RunRecord(
            id=run_id,
            playbook=entry.playbook,
            playbook_id=entry.id,
            check=check,
            launched_by=launched_by,
            inventory_commit=state.commit,
            collection_version=self.collection_version(),
            variables=chosen,
            guest=guest,
            scope=plan.requested,
            machines=plan.hosts,
            ends_with_reboot=ends_with_reboot,
        )

        prepared = _Prepared(
            record=record,
            entry=entry,
            extra_vars=extra_vars,
            limit=plan.limit,
        )
        if queue:
            with self._queue_lock:
                # Behind every run already waiting, so the order is the order
                # they were asked for, and straight away when nothing is.
                now = not self._queue and self._try_acquire(run_id)
            if not now:
                self._enqueue(prepared, play, writable, root_passwords)
                return prepared
        else:
            with self._queue_lock:
                waiting = len(self._queue)
            if waiting:
                raise ApiError(
                    "run_in_progress",
                    (
                        f"{waiting} run{'s are' if waiting > 1 else ' is'} "
                        "queued, and this one would go ahead of them. Queue "
                        "it behind them instead."
                    ),
                    409,
                    {"queued": waiting},
                )
            # The lock before the directory: two operators must not converge
            # the same machines concurrently, and the loser must be told which
            # run is already going.
            try:
                self._store.acquire(run_id)
            except RunLocked as error:
                raise ApiError("run_in_progress", str(error), 409) from error

        try:
            self._stage(prepared, play, writable, root_passwords)
        except Exception as error:
            self._abandon(prepared, error)
            raise
        return prepared

    def _elsewhere(self, run_id: str, only: tuple[str, ...] | None = None) -> Elsewhere:
        """What the other machines answer, whatever happens on the way.

        A launch that waited for every machine to answer could not take a dead
        one out of the cluster, so what could not be asked is said on the run
        and does not hold it back.
        """
        try:
            return self._peers.ask(run_id, only)
        except Exception as error:
            logger.exception("The other machines could not be asked")
            return Elsewhere(silent={"the other machines": str(error)})

    def _try_acquire(self, run_id: str) -> bool:
        try:
            self._store.acquire(run_id)
        except RunLocked:
            return False
        return True

    def _stage(
        self,
        prepared: _Prepared,
        play: str | None,
        writable: tuple[str, ...],
        root_passwords: dict[str, str] | None,
    ) -> None:
        """The run directory, the staged tree and the play, frozen now.

        Done when the run is accepted rather than when it starts, so a run
        that waits in the queue plays the inventory the operator confirmed and
        not whatever the repository holds by its turn. Done before any thread
        starts either way, so a failure to stage is reported to the operator
        who launched the run rather than found in a log afterwards.
        """
        record = prepared.record
        prepared.directory = self._store.create(record)
        # The inventory folder, its companion files and the artefacts, laid
        # out where Ansible looks for them.
        prepared.staged = staging.stage(
            directory=prepared.directory,
            inventory_dir=self._inventory.folder,
            collections_path=self._paths.collections_path,
            artefacts_dir=self._inventory.artefacts_root,
            writable=writable,
        )
        record.files = prepared.staged.files
        if root_passwords:
            # Hashed now and held in memory until the run starts, where it is
            # written into this run's own copy of the inventory, which is what
            # Ansible reads, and never into the repository: a hash the form
            # asked for is a hash git would keep for good. A run waiting in
            # the queue leaves no hash on disk for its wait. Wiped out of the
            # copy when the run ends. See `app.runs.seed`.
            try:
                prepared.seeded = seed.carrying_passwords(
                    prepared.staged.inventory_file.read_text(), root_passwords
                )
            except seed.SeedRefused as error:
                raise ApiError("invalid_seed", str(error), 400) from error
        if play is not None:
            # Into the mirror's own `playbooks/`, which is a real directory,
            # so the generated play sits where every other playbook of this
            # run sits and is part of the trace afterwards.
            target = (
                prepared.staged.site_root / "playbooks" / f"{prepared.entry.id}.yaml"
            )
            target.write_text(play)
            prepared.playbook = str(target)
        self._store.save(record)

    def _start(self, prepared: _Prepared, elsewhere: Elsewhere) -> None:
        """Start a staged run, holding the lock already.

        Raises when it could not start. The record then says so and the lock
        has been given back.
        """
        record = prepared.record
        staged = prepared.staged
        extra_vars = prepared.extra_vars
        try:
            # Under the lock, so the files it may rewrite are never moved
            # under a run that is reading them.
            self._before_launch()
            if prepared.directory is None or staged is None:
                raise RuntimeError("its files were never staged")
            if prepared.seeded is not None:
                self._seeded.add(record.id)
                extra_vars = {
                    **extra_vars,
                    **seed.plant(
                        prepared.directory, staged.inventory_file, prepared.seeded
                    ),
                }
            request = self._request(
                record,
                prepared.entry,
                prepared.directory,
                staged,
                extra_vars,
                prepared.playbook,
                prepared.limit,
            )
            record.state = RunState.RUNNING
            record.started_at = datetime.now(tz=UTC)
            # What it was waiting for, when it waited.
            record.message = None
            if elsewhere.silent:
                record.warnings = [
                    "Started without knowing whether a run is going on every "
                    "other machine of the inventory. Not known for "
                    f"{_named(elsewhere.silent)}."
                ]
            # Read again at the start: a run that waited may start on a
            # collection installed while it waited, and the mirror links to
            # whichever is installed when it plays.
            record.collection_version = self.collection_version()
            # Recorded before the thread starts, so the run view shows the
            # exact invocation while it is going, and still shows it on a run
            # that ends without ever coming back here.
            record.command = build_command(request)
            self._current = record.id
            self._store.save(record)
            audit_event(
                "run.launched",
                run=record.id,
                playbook=prepared.entry.id,
                user=record.launched_by,
                check=record.check,
                commit=record.inventory_commit,
                # The audit trail says what was played, not only what was asked
                # for: a convergence of one machine and a convergence of five
                # are different acts under the same playbook name.
                limit=prepared.limit or "",
                machines=",".join(record.machines or []),
                unasked=",".join(elsewhere.silent),
            )
            threading.Thread(
                target=self._execute,
                args=(record, request),
                name=f"run-{record.id}",
                daemon=True,
            ).start()
        except Exception as error:
            self._abandon(prepared, error)
            raise

    def _abandon(self, prepared: _Prepared, error: Exception) -> None:
        """End a run that holds the lock and never started."""
        record = prepared.record
        try:
            if prepared.staged is not None:
                # Nothing will read this copy and nothing else will wipe it.
                self._wipe_seed(record, prepared.staged.inventory_file)
            self._never_started(record, error)
        finally:
            self._give_back(record)
        audit_event("run.finished", run=record.id, state=record.state.value)

    def _never_started(self, record: RunRecord, error: Exception) -> None:
        """Say so on the record, which would otherwise read as a run going."""
        record.state = RunState.FAILED
        record.finished_at = datetime.now(tz=UTC)
        record.message = f"This run could not start: {error}"
        self._keep(record)

    def _give_back(self, record: RunRecord) -> None:
        """Let the lock go, and wake the queue whose turn it is."""
        self._store.release(record.id)
        if self._current == record.id:
            self._current = None
        self._turn.set()

    def _keep(self, record: RunRecord) -> None:
        """Save a record where a refusal must not stop what follows.

        What follows is giving the lock back. The store answers with the record
        as it is here until the disk takes it.
        """
        try:
            self._store.save(record)
        except OSError:
            logger.exception("The record of run %s could not be written", record.id)

    def _wipe_seed(self, record: RunRecord, inventory_file: Path) -> None:
        """Take the root password hashes out of this run's own files."""
        if record.id in self._seeded:
            seed.uproot(self._store.directory(record.id), inventory_file)
            self._seeded.discard(record.id)

    # The queue

    def _enqueue(
        self,
        prepared: _Prepared,
        play: str | None,
        writable: tuple[str, ...],
        root_passwords: dict[str, str] | None,
    ) -> RunRecord:
        record = prepared.record
        record.state = RunState.QUEUED
        try:
            self._stage(prepared, play, writable, root_passwords)
        except Exception as error:
            # The directory says queued by now, and nothing would ever take
            # the run out of the queue it is not in.
            self._never_started(record, error)
            raise
        with self._queue_lock:
            self._queue.append(prepared)
            position = len(self._queue)
            self._dispatching()
        self._audit_queued(prepared, position)
        return record

    def _step_back(self, prepared: _Prepared, elsewhere: Elsewhere) -> None:
        """Queue a run accepted here that another machine's run holds back.

        First in the queue: it held the lock, so whatever is queued was asked
        for after it.
        """
        record = prepared.record
        with self._queue_lock:
            record.state = RunState.QUEUED
            self._queue.appendleft(prepared)
            self._held_back(prepared, elsewhere)
            self._store.release(record.id)
            self._dispatching()
        self._audit_queued(prepared, 1)
        if record.id in self._cancelled:
            self._cancelled.pop(record.id, None)
            self.cancel(record.id)

    def _held_back(self, prepared: _Prepared, elsewhere: Elsewhere) -> None:
        """Say on a queued run which machine it waits for."""
        prepared.behind = tuple(elsewhere.going)
        prepared.asked += 1
        message = (
            "Waiting for the run going on another machine of this inventory. "
            f"{_named(elsewhere.going)}. This one starts on its own once that "
            "has ended."
        )
        if prepared.record.message != message:
            prepared.record.message = message
            self._keep(prepared.record)

    def _audit_queued(self, prepared: _Prepared, position: int) -> None:
        record = prepared.record
        audit_event(
            "run.queued",
            run=record.id,
            playbook=prepared.entry.id,
            user=record.launched_by,
            check=record.check,
            commit=record.inventory_commit,
            position=position,
            machines=",".join(record.machines or []),
            behind=",".join(prepared.behind),
        )

    def _dispatching(self) -> None:
        """Have the thread that starts the queued runs, holding their lock."""
        if self._dispatcher is None:
            self._dispatcher = threading.Thread(
                target=self._dispatch, name="run-queue", daemon=True
            )
            self._dispatcher.start()

    def _dispatch(self) -> None:
        """Start the queued runs one after the other, until none is left.

        The head of the queue starts the moment it can take the lock and no
        other machine has a run going. It is woken by the end of a run, and
        polls besides, since a collection installation takes the same lock and
        says nothing when it lets go, and neither does another machine. A run
        that fails does not stop the ones behind it, and neither does one that
        could not start: each was confirmed on its own, against its own frozen
        inventory.
        """
        while True:
            with self._queue_lock:
                if not self._queue:
                    self._dispatcher = None
                    return
                head = self._queue[0]
            wait = self._advance(head)
            if wait:
                self._turn.wait(wait)
                self._turn.clear()

    def _advance(self, head: _Prepared) -> float:
        """Start the head of the queue, or say how long to wait before again."""
        run_id = head.record.id
        if head.behind:
            # Asked before this node's lock is taken, so that a run waiting
            # here is never what holds back the next one there.
            elsewhere = self._elsewhere(run_id, head.behind)
            if elsewhere.going:
                return self._still_behind(head, elsewhere)
        with self._queue_lock:
            if not self._first(head):
                return 0
            try:
                taken = self._try_acquire(run_id)
            except OSError:
                # This thread is the whole queue, so it waits for the disk
                # rather than ending on it.
                logger.exception("The queue could not take the run lock")
                taken = False
            if not taken:
                return _QUEUE_POLL_SECONDS
            self._turn.clear()
        elsewhere = self._elsewhere(run_id)
        with self._queue_lock:
            # It may have been taken out while the machines were asked.
            starts = self._first(head) and not elsewhere.going
            if starts:
                self._queue.popleft()
            else:
                self._store.release(run_id)
        if elsewhere.going:
            return self._still_behind(head, elsewhere)
        if starts:
            try:
                self._start(head, elsewhere)
            except Exception:
                logger.exception("Queued run %s could not start", run_id)
        return 0

    def _first(self, prepared: _Prepared) -> bool:
        return bool(self._queue) and self._queue[0] is prepared

    def _still_behind(self, head: _Prepared, elsewhere: Elsewhere) -> float:
        with self._queue_lock:
            if not self._first(head):
                return 0
            self._held_back(head, elsewhere)
            return _pause(head.asked)

    def queued(self) -> builtins.list[RunRecord]:
        """The runs waiting for their turn, the next one first."""
        with self._queue_lock:
            return [item.record for item in self._queue]

    def cancel(self, run_id: str) -> RunRecord:
        with self._queue_lock:
            waiting = next(
                (item for item in self._queue if item.record.id == run_id), None
            )
            if waiting is not None:
                # Taken out under the queue's lock, so it cannot start between
                # the answer and the removal.
                self._queue.remove(waiting)
                record = waiting.record
                record.state = RunState.CANCELLED
                record.finished_at = datetime.now(tz=UTC)
                record.message = (
                    "Taken out of the queue before its turn came. It reached "
                    "no machine."
                )
                self._keep(record)
                # The next one may have nothing to wait for.
                self._turn.set()
                audit_event("run.dequeued", run=run_id)
                return record
        going = self._store.load(run_id)
        if going is None:
            raise ApiError("unknown_run", f"There is no run {run_id}.", 404)
        if going.finished:
            raise ApiError(
                "run_finished", f"Run {run_id} is already {going.state.value}.", 409
            )
        self._cancelled.setdefault(run_id, time.monotonic())
        audit_event("run.cancel_requested", run=run_id)
        return going

    def undeclared(self, playbook_id: str, names: builtins.list[str]) -> str | None:
        """Why the installed collection would ignore one of these variables.

        Asked at launch, and by a caller that commits before it launches, so
        that a gesture meant to act now is refused before it writes anything
        rather than ending on a green run that did nothing.
        """
        entry = catalogue.get(playbook_id)
        if entry is None:
            return None
        specs = {spec.name: spec for spec in entry.variables}
        ignored = [
            name
            for name in names
            if name in specs
            and (role := specs[name].role)
            and not catalogue.role_declares(self._paths.collections_path, role, name)
        ]
        if not ignored:
            return None
        return (
            f"The SEAPATH collection this image ships "
            f"({self.collection_version()}) has a {specs[ignored[0]].role} role "
            f"that does not read {', '.join(ignored)}. Ansible would take it "
            "and ignore it, and the run would end without doing what it was "
            "given for. Update the image to one whose collection reads it."
        )

    def _accepted_variables(
        self,
        entry: PlaybookEntry,
        supplied: dict[str, Any],
        state: Desired,
    ) -> dict[str, Any]:
        """Only what the catalogue entry declares.

        Anything else is refused, because a free form extra vars field is a tag
        selector wearing a different hat.
        """
        declared = {spec.name: spec for spec in entry.variables}
        unknown = sorted(set(supplied) - set(declared))
        if unknown:
            raise ApiError(
                "unknown_variable",
                (
                    f"{entry.title} accepts "
                    + (", ".join(sorted(declared)) or "no variables")
                    + f", not {', '.join(unknown)}."
                ),
                400,
                {"accepted": sorted(declared)},
            )
        missing = [
            name
            for name, spec in declared.items()
            if spec.required and name not in supplied
        ]
        if missing:
            raise ApiError(
                "missing_variable",
                f"{entry.title} requires {', '.join(missing)}.",
                400,
            )
        refused = self.undeclared(entry.id, list(supplied))
        if refused:
            raise ApiError(
                "precondition_failed",
                refused,
                409,
                {"unmet": [refused], "codes": [Precondition.PLAYBOOK_PRESENT.value]},
            )
        for name, value in supplied.items():
            spec = declared[name]
            if spec.type is VariableType.MACHINE:
                self._check_machine(entry, name, value, state)
            elif spec.type is VariableType.WORKLOAD:
                self._check_workload(name, value)
            else:
                supplied[name] = _checked_value(entry, spec, value)
        return dict(supplied)

    def _check_controller(self, entry: PlaybookEntry, plan: Scope) -> str | None:
        """Accept the machine driving the run last or alone, and only if it can be.

        Answers that machine when the run holds it, since the run may then end
        by rebooting it, scheduled so the run ends first. One at a time, a
        machine after it in the play would never be reached, and the
        playbook's order is the inventory's, so the others are named to be
        updated first. A play that updates it after the others, with a
        playbook that defers its reboot to the end of the run, accepts it
        beside them. A playbook that does not leave the machine to finish at
        boot refuses it outright: the controller would go down with the reboot
        and leave the rest of the update undone.
        """
        this_host = self._inventory.desired().this_host
        if this_host is None or plan.hosts is None or this_host not in plan.hosts:
            return None
        others = [host for host in plan.hosts if host != this_host]
        if not software.updates_itself(self._paths.collections_path):
            raise ApiError(
                "controller_in_scope",
                (
                    f"{entry.title} reboots each machine, and the playbook the "
                    "SEAPATH collection of this image ships finishes its work "
                    f"once the machine is back. {this_host} is the machine "
                    "driving this run, so it would go down with the reboot and "
                    "leave the rest undone. "
                    + (
                        f"Send it to {', '.join(others)}, and update {this_host} "
                        "from one of them."
                        if others
                        else "It has to be launched from another machine."
                    )
                ),
                409,
                {"this_host": this_host, "others": others},
            )
        if others and not (
            entry.controller_last
            and software.reboots_for_kernel(self._paths.collections_path)
        ):
            raise ApiError(
                "controller_not_alone",
                (
                    f"{entry.title} may end by rebooting {this_host}, the "
                    "machine driving this run, and the machines it had not "
                    f"reached by then would be left out. Update {', '.join(others)} "
                    f"first, then {this_host} on its own."
                ),
                409,
                {"this_host": this_host, "others": others},
            )
        return this_host

    def _check_workload(self, name: str, value: Any) -> None:
        """A workload variable names a workload the inventory declares present.

        The role refuses any other name too, but only once the run has started,
        and this one deletes data: it is refused before anything is launched.
        """
        document = self._inventory.raw()
        declared = sorted(
            {item.name for item in quadlets.workloads(document)}
            # The run that removes a workload is limited to it.
            | (
                set(quadlets.removed(document))
                if name == catalogue.ONLY_VARIABLE
                else set()
            )
        )
        if not isinstance(value, str) or value not in declared:
            raise ApiError(
                "invalid_variable",
                (
                    f"{value!r} is not a workload cluster_containers declares. "
                    + (f"It declares {', '.join(declared)}." if declared else "")
                ).strip(),
                400,
                {"variable": name, "workloads": declared},
            )

    def _check_machine(
        self,
        entry: PlaybookEntry,
        name: str,
        value: Any,
        state: Desired,
    ) -> None:
        """A machine variable names a machine of this inventory, not this one.

        The playbook behind this is `cluster_remove_machine`, which reads
        `hostvars[machine_to_remove]` and then sends the eviction to another
        member. A name the inventory does not carry fails on an undefined
        host halfway through, and this node's own name asks it to evict itself
        from the cluster it is driving.
        """
        hosts = list(state.inventory.hosts) if state.inventory else []
        if value not in hosts:
            raise ApiError(
                "invalid_variable",
                (
                    f"{value!r} is not a machine of this inventory. "
                    + (f"It declares {', '.join(hosts)}." if hosts else "")
                ).strip(),
                400,
                {"variable": name, "machines": hosts},
            )
        if value == state.this_host:
            raise ApiError(
                "invalid_variable",
                (
                    f"{value} is this machine, and it is the one driving the "
                    f"run. {entry.title} has to be launched from a machine "
                    "that stays in the cluster."
                ),
                400,
                {"variable": name, "machines": hosts},
            )

    def _request(
        self,
        record: RunRecord,
        entry: PlaybookEntry,
        directory: Path,
        staged: staging.Staging,
        extra_vars: dict[str, Any],
        playbook: str | None = None,
        limit: str | None = None,
    ) -> RunRequest:
        return RunRequest(
            run_id=record.id,
            playbook=playbook or entry.playbook,
            inventory_file=staged.inventory_file,
            private_data_dir=directory,
            collections_path=self._paths.collections_path,
            site_collections_path=staged.collections_paths[0],
            private_key_file=self._paths.private_key_file,
            known_hosts_file=self._paths.known_hosts_file,
            ssh_config_file=self._paths.ssh_config_file,
            extra_key_files=self._paths.extra_key_files(),
            extra_vars=extra_vars,
            check=record.check,
            limit=limit,
        )

    def _execute(self, record: RunRecord, request: RunRequest) -> None:
        run_progress = RunProgress()
        record.progress = run_progress
        recorder = _Recorder(self._store, record)
        told = threading.Event()

        # A trace the disk refuses is a hole in the trace. Raised from here it
        # would end the run, or record as failed one that converged everything.
        def on_event(event: dict) -> None:
            with recorder.moving():
                progress.apply_event(run_progress, event)
            summaries = [progress.summarise(event), self._still_going(record, told)]
            try:
                for summary in filter(None, summaries):
                    self._store.append_event(record.id, summary)
            except OSError as error:
                logger.warning("An event of run %s was not kept: %s", record.id, error)

        def on_output(text: str) -> None:
            try:
                self._store.append_log(record.id, text)
            except OSError as error:
                logger.warning("Output of run %s was not kept: %s", record.id, error)

        try:
            recorder.start()
            outcome = self._adapter.execute(
                request,
                on_event=on_event,
                on_output=on_output,
                should_cancel=lambda: record.id in self._cancelled,
            )
            played_on = outcome.cancelled and run_progress.final_status_seen
            # Runner's own code for a run it was asked to cancel says nothing of
            # how the playbook ended.
            record.return_code = None if played_on else outcome.return_code
            record.state = self._final_state(outcome, run_progress)
            record.message = self._final_message(record, outcome)
            if played_on:
                record.warnings = [*record.warnings, PLAYED_ON]
        except Exception as error:  # pragma: no cover - defensive
            logger.exception("Run %s raised", record.id)
            record.state = RunState.FAILED
            record.message = str(error)
        finally:
            # The record has one writer, which is this thread from here on.
            recorder.stop()
            # Before the record says the run ended. The record is what every
            # reader watches, this service's own listeners included, so anything
            # that sees a finished run has to find a copy already wiped. The
            # play has read the seed by now, whatever the run's state.
            self._wipe_seed(record, request.inventory_file)
            record.finished_at = datetime.now(tz=UTC)
            # Saved with the final state rather than after it, so no reader sees
            # a run ended with its listeners done before they have started.
            record.followups = bool(self._finished)
            self._keep(record)
            self._give_back(record)
            self._cancelled.pop(record.id, None)
            self._store.compact(record.id)
            audit_event("run.finished", run=record.id, state=record.state.value)
        for callback in self._finished:
            try:
                callback(record)
            except Exception:
                logger.exception("A listener of run %s raised", record.id)
        if record.followups:
            record.followups = False
            self._keep(record)

    def _still_going(
        self, record: RunRecord, told: threading.Event
    ) -> dict[str, Any] | None:
        """The line that says a cancellation did not stop this run, once.

        Runner sends one signal and ignores its refusal, so an event that comes
        this long after is the only sign that the machines are still being
        changed.
        """
        asked = self._cancelled.get(record.id)
        if asked is None or told.is_set():
            return None
        if time.monotonic() - asked < _CANCEL_SECONDS:
            return None
        told.set()
        logger.warning("Run %s goes on after its cancellation", record.id)
        return {
            "kind": "notice",
            "message": (
                "This run was cancelled and Ansible is still going. It plays to "
                "its end unless seapath-webui is restarted on "
                f"{self._hostname}, which stops it."
            ),
        }

    @staticmethod
    def _final_state(outcome, run_progress: RunProgress) -> RunState:
        if outcome.cancelled:
            if not run_progress.final_status_seen:
                return RunState.CANCELLED
            # It played to its end, so the recap says how it went.
            hosts = run_progress.hosts.values()
            if any(host.failed or host.unreachable for host in hosts):
                return RunState.FAILED
            return RunState.SUCCESS
        if outcome.error:
            return RunState.FAILED
        # The rule that matters. A run that ends without Ansible's recap did
        # not finish, it stopped existing, and that is almost always because
        # the playbook rebooted the machine it was running from. Calling it a
        # failure would send an operator looking for a fault that is not there.
        #
        # With one exception, found on a real node: a run that never started a
        # single task never reached a machine at all, so no reboot can explain
        # it. Ansible refused before it began, over a missing collection or a
        # playbook it could not parse, and the reason is in the log. Calling
        # that "interrupted, relaunching is safe" sends an operator to relaunch
        # something that will fail again in half a second.
        if not run_progress.final_status_seen:
            if run_progress.tasks_started == 0:
                return RunState.FAILED
            return RunState.INTERRUPTED
        return RunState.SUCCESS if outcome.return_code == 0 else RunState.FAILED

    def _final_message(self, record: RunRecord, outcome) -> str | None:
        if outcome.error:
            return outcome.error
        if record.state is RunState.FAILED and not record.progress.tasks_started:
            # Ansible said why before it stopped, and that sentence is worth
            # more than anything this service can infer.
            return (
                "Ansible stopped before it reached any machine, so nothing was "
                "changed. " + self._first_error(record.id)
            )
        if record.state is RunState.INTERRUPTED and record.ends_with_reboot:
            return rebooted_message(record.ends_with_reboot)
        if record.state is RunState.INTERRUPTED:
            reached = [
                host for host, state in record.progress.hosts.items() if state.reached
            ]
            return (
                "The run ended without a final status, which usually means the "
                "playbook rebooted the machine it was running from. Relaunching "
                "is safe: the playbooks are idempotent. Hosts reached: "
                + (", ".join(sorted(reached)) or "none")
                + "."
            )
        if record.state is RunState.CANCELLED:
            return (
                "Cancelled. A convergence stopped part way leaves the machine "
                "between two states, so relaunch or check it before relying "
                "on it."
            )
        if record.state is RunState.FAILED:
            return self._why_it_stopped(record)
        return None

    def _why_it_stopped(self, record: RunRecord) -> str:
        """What ended the run, from the per host counters Ansible recapped.

        A host that could not be reached and a task that failed are two
        different events with two different answers, and saying "a host failed
        and any_errors_fatal stopped everything" over an unreachable host sends
        an operator reading a role for a fault that is in the SSH path. The
        recap already separates them, so this reads it rather than assuming.
        """
        hosts = record.progress.hosts
        unreachable = sorted(name for name, state in hosts.items() if state.unreachable)
        failed = sorted(name for name, state in hosts.items() if state.failed)
        if not unreachable:
            return (
                "A host failed and any_errors_fatal stopped everything. The "
                "per host results below name which ones were reached."
            )
        names = ", ".join(unreachable)
        opening = (
            f"{names} could not be reached, so nothing ran there and nothing "
            "was changed on it. "
        )
        if failed:
            opening = (
                f"{', '.join(failed)} failed a task and {names} could not be "
                "reached at all. "
            )
        # What SSH answered, which is the sentence that names the cause. It is
        # in the event stream and was only ever in the log, so an operator read
        # this service's advice and downloaded a file to find out which half of
        # it applied.
        said = [
            f"{name}: {hosts[name].unreachable_message}"
            for name in unreachable
            if hosts[name].unreachable_message
        ]
        if said:
            opening += " ".join(said) + " "
        return opening + self._connection_advice(unreachable)

    def _connection_advice(self, unreachable: builtins.list[str]) -> str:
        """Where to look for a connection that never opened.

        A guest is worth its own sentence. The machines carry the trust this
        service provisions and their reachability is a precondition it checks
        before the run; a guest is reached over SSH like any other host and
        this service installs nothing in it, so an operator who has never had
        to think about that is exactly the one measuring the latency inside one
        for the first time.
        """
        state = self._inventory.desired()
        declared = state.inventory.guests if state.inventory else {}
        guests = [name for name in unreachable if name in declared]
        if guests and len(guests) == len(unreachable):
            return (
                "A guest is reached over SSH like any other host, and this "
                "service installs nothing inside one: its inventory entry "
                "needs an ansible_host this node can route to, and an account "
                "this node holds a key for, with sudo. The log below carries "
                "what SSH answered."
            )
        return (
            "Unreachable is the connection failing rather than a task: the "
            "address in the inventory, the host key, the key of the ansible "
            "account, or a machine that is down. The log below carries what "
            "SSH answered."
        )

    def _first_error(self, run_id: str) -> str:
        """The line in the log that names the cause, colours stripped."""
        try:
            log = self._store.log(run_id)
        except OSError:
            return "The log below has the reason."
        plain = _ANSI.sub("", log)
        for line in plain.splitlines():
            stripped = line.strip()
            if stripped.startswith("ERROR!") or stripped.startswith("fatal:"):
                return stripped
        for line in reversed(plain.splitlines()):
            if line.strip():
                return line.strip()
        return "The log below has the reason."


def _addressable_guests(inventory: Inventory) -> list[str]:
    """The guests whose entry carries an address a run could connect to.

    Most guests carry none: the VM roles read the group to create domains, and
    creating a domain needs no route to the guest. An address is there because
    somebody put it there so that a play could reach inside, which is either an
    operator writing it or the network section of the VMs page writing it
    beside the address it gives the guest.
    """
    return [
        name
        for name, guest in inventory.guests.items()
        if (guest.ansible_host or "").strip()
    ]


def _seeded_guests(inventory: Inventory) -> list[str]:
    """The guests whose entry asks the deployment to build a cloud-init seed.

    Presence rather than shape, because presence is exactly what the roles
    test: `hostvars[item].cloud_init is defined`. A mapping the parser could
    not read stays in `extra` and is still a guest the deployment will try to
    seed, so it counts here too, and `validation` is what says the mapping is
    wrong.
    """
    return [
        name
        for name, guest in inventory.guests.items()
        if guest.cloud_init is not None or "cloud_init" in guest.extra
    ]


def _malformed_seeds(inventory: Inventory) -> list[str]:
    """The seeded guests whose mapping is not one the role could read.

    `extra` is where the parser keeps a modelled name whose value has the wrong
    shape, so a `cloud_init` found there is one that reached the file as
    something other than a mapping.
    """
    return [
        name for name, guest in inventory.guests.items() if "cloud_init" in guest.extra
    ]


def _new_run_id() -> str:
    # Sortable, readable, and unique on a node: the store lists runs by
    # sorting on it, and an operator reads it in a directory listing.
    return datetime.now(tz=UTC).strftime("%Y%m%dT%H%M%S.%f")


def _checked_value(entry: PlaybookEntry, spec: VariableSpec, value: Any) -> Any:
    """One measurement parameter, checked before it reaches a command line.

    These are the first variables here that carry a number an operator picks,
    and they end up inside a shell command on every machine of the inventory.
    Each one is checked against the bound that makes it safe.
    """
    if spec.type is VariableType.BOOLEAN:
        word = str(value).strip().lower()
        if isinstance(value, bool | int | str) and word in _SWITCH_WORDS:
            return _SWITCH_WORDS[word]
        # Asked again rather than guessed: two of these decide whether a
        # hypervisor reboots, and `bool("false")` is true.
        raise ApiError(
            "invalid_variable",
            f"{spec.name} takes true or false. {value!r} is neither.",
            400,
            {"variable": spec.name},
        )

    if spec.type is VariableType.SECONDS:
        return _bounded(entry, spec, value, 1, 24 * 3600, "seconds")

    if spec.type is VariableType.MICROSECONDS:
        # A second is the ceiling: hwlatdetect's width is an interval during
        # which the machine's interrupts are held off, and a window is the
        # period one sits in. Beyond a second either is a machine taken away
        # from its guests rather than measured.
        return _bounded(entry, spec, value, 1, 1_000_000, "microseconds")

    if spec.type is VariableType.PRIORITY:
        # SCHED_FIFO's own range, minus its two ends. 0 leaves the measurement
        # outside real time scheduling altogether, and 99 puts it above the
        # kernel's own threads on a PREEMPT_RT machine, which is how a
        # measurement wedges the host it was measuring.
        return _bounded(entry, spec, value, 1, 98, "a SCHED_FIFO priority")

    if spec.type is VariableType.CPU_LIST:
        text = str(value).strip()
        if text == "smp":
            return text
        if not parse_cpu_list(text):
            raise ApiError(
                "invalid_variable",
                (
                    f"{spec.name} takes `smp` or a CPU list such as 4-7. "
                    f"{value!r} is neither."
                ),
                400,
                {"variable": spec.name},
            )
        return text

    return value


def _bounded(
    entry: PlaybookEntry,
    spec: VariableSpec,
    value: Any,
    low: int,
    high: int,
    unit: str,
) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ApiError(
            "invalid_variable",
            f"{spec.name} takes a whole number of {unit}. {value!r} is not one.",
            400,
            {"variable": spec.name},
        ) from None
    if not low <= number <= high:
        raise ApiError(
            "invalid_variable",
            (
                f"{spec.name} takes {unit} between {low} and {high}. "
                f"{entry.title} was asked for {number}."
            ),
            400,
            {"variable": spec.name},
        )
    return number
