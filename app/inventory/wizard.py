# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The cluster wizard: find the machines, read them, probe their links, propose.

Four steps, each one an act the operator asks for, and none of them writing
anything this service does not already write:

1. **Find** the other SEAPATH machines on the administration network, by the
   port this service answers on, and say which of them this node's own files
   already name as members of its cluster. See `app/hosts/neighbours.py` and
   `app/hosts/membership.py`.
2. **Read** the three chosen machines over the connection a run makes, with
   the reader this node uses on itself. See `app/hosts/survey.py`. A machine
   other than this one is read only once its host key has been accepted and a
   key reaches it, which is what a run needs too, so a wizard that reads all
   three is a wizard whose proposal can be applied.
3. **Probe** the candidate cluster links, when reading them was not enough: a
   run, opt-in, that brings them up for a few seconds and asks who is at the
   other end. See `app/runs/linkprobe.py` and D83.
4. **Propose** the inventory, from the three readings, the probe and the
   answers. See `app/inventory/clusterproposal.py`. The document goes to the
   editor, and committing it is the operator's act.

Nothing here keeps state between the steps. The page holds the readings and
the answers and sends them back with each request, which is what lets a
proposal be asked for again after every answer, by whichever node serves the
page, without a session on the server to expire or to disagree with.
"""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pydantic import BaseModel, Field

from app import __version__
from app.hosts import membership, neighbours
from app.hosts.membership import Membership
from app.hosts.neighbours import Neighbour, Prober
from app.hosts.reader import HostReader
from app.hosts.survey import SurveyedMachine, SurveyRefused
from app.inventory.clusterproposal import (
    Proposal,
    WizardInput,
    admin_interface,
    candidates,
    propose,
)
from app.inventory.parser import InvalidInventory, parse
from app.inventory.validation import Finding, Level, validate
from app.runs import linkprobe
from app.runs.linkprobe import LinkObservation, ProbeRefused, ProbeTarget
from app.runs.models import RunRecord, RunState
from app.trust import known_hosts, site_key

logger = logging.getLogger(__name__)


class WizardRefused(Exception):
    """A step cannot be taken, and the message says what to do first."""

    def __init__(self, code: str, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class WizardState(BaseModel):
    """What the first step needs to know before anything is asked."""

    hostname: str
    address: str | None = None
    network: str | None = None
    site_key: bool = Field(
        description="Whether a key that reaches the other machines is installed"
    )
    accepted: list[str] = Field(
        default_factory=list,
        description="The addresses whose host keys an operator has accepted",
    )


class FoundMachine(Neighbour):
    this_node: bool = False
    member: bool = Field(
        default=False,
        description="Named by this node's corosync nodelist or cluster network",
    )
    host_key: str = Field(
        description=(
            "`local` for this node, whose keys are read off its filesystem, "
            "`accepted` once an operator compared them, `unknown` before"
        )
    )


class ScanAnswer(BaseModel):
    network: str
    asked: int
    whole: bool
    machines: list[FoundMachine] = Field(
        description=(
            "This node first, then the members of its cluster, then the "
            "machines whose host key is accepted, then the others, nearest "
            "address first"
        )
    )
    site_key: bool
    cluster: Membership | None = Field(
        default=None, description="The cluster this node already belongs to"
    )
    missing: list[str] = Field(
        default_factory=list,
        description="Members of that cluster that did not answer on 8006",
    )


class SurveyAnswer(BaseModel):
    machines: list[SurveyedMachine]
    refused: dict[str, str] = Field(
        default_factory=dict, description="Each address that could not be read"
    )
    candidates: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Per address, the NICs that could be cluster ports",
    )
    this_address: str | None = None


class ProbeAnswer(BaseModel):
    run_id: str
    state: RunState
    observations: list[LinkObservation] = Field(default_factory=list)


class ProposalAnswer(Proposal):
    findings: list[Finding] = Field(
        default_factory=list,
        description="What the inventory rules say about the proposed file",
    )


class ClusterWizard:
    def __init__(
        self,
        reader: HostReader,
        hostname: str,
        read_machine: Callable[[str], SurveyedMachine],
        prober: Prober,
        runs,
        ssh_dir: Path,
        known_hosts_file: Path,
        ansible_user: str = "ansible",
        etc_root: Path | None = None,
        corosync_dir: Path | None = None,
    ) -> None:
        self._reader = reader
        self._hostname = hostname
        self._read_machine = read_machine
        self._prober = prober
        self._runs = runs
        self._ssh_dir = ssh_dir
        self._known_hosts_file = known_hosts_file
        self._ansible_user = ansible_user
        self._etc_root = etc_root
        self._corosync_dir = corosync_dir

    # What this node is

    def own_interface(self) -> ipaddress.IPv4Interface | None:
        """This node's administration address, with its prefix."""
        network = self._reader.network()
        for interface in network.interfaces:
            if interface.name != network.default_route_interface:
                continue
            for address in interface.addresses:
                if ":" not in address.address and address.prefix_length:
                    return ipaddress.IPv4Interface(
                        f"{address.address}/{address.prefix_length}"
                    )
        return None

    def membership(self) -> Membership | None:
        """The cluster this node already belongs to, from its own files."""
        if self._etc_root is None or self._corosync_dir is None:
            return None
        return membership.read(
            self._etc_root, self._corosync_dir, self._reader.network()
        )

    def own_address(self) -> str | None:
        own = self.own_interface()
        return str(own.ip) if own else None

    def state(self) -> WizardState:
        own = self.own_interface()
        return WizardState(
            hostname=self._hostname,
            address=str(own.ip) if own else None,
            network=str(own.network) if own else None,
            site_key=self._site_key(),
            accepted=sorted(known_hosts.read_peers(self._known_hosts_file)),
        )

    # 1. Find

    async def scan(self, extra: list[str]) -> ScanAnswer:
        own = self._required_interface()
        typed = [_address(item) for item in extra]
        result = await neighbours.scan(own, self._prober, typed)
        accepted = set(known_hosts.read_peers(self._known_hosts_file))
        cluster = self.membership()

        def member(hostname: str | None) -> bool:
            return bool(cluster and hostname and cluster.includes(hostname))

        others = [
            FoundMachine(
                **neighbour.model_dump(),
                member=member(neighbour.hostname),
                host_key="accepted" if neighbour.address in accepted else "unknown",
            )
            for neighbour in result.found
        ]

        def position(found: FoundMachine) -> int:
            """Where the nodelist puts a member, which is the ring's order."""
            if cluster is None or not found.member:
                return 0
            return next(
                index
                for index, item in enumerate(cluster.members)
                if item.is_called(found.hostname or "")
            )

        # What settles the choice comes first: the cluster this node is in, in
        # the order it declares its members, then the machines an operator
        # already trusts, then distance, which is only a hint.
        others.sort(
            key=lambda found: (
                not found.member,
                position(found),
                found.host_key != "accepted",
                abs(int(ipaddress.ip_address(found.address)) - int(own.ip)),
            )
        )
        found = [
            FoundMachine(
                address=str(own.ip),
                hostname=self._hostname,
                version=__version__,
                this_node=True,
                member=cluster is not None,
                host_key="local",
            ),
            *others,
        ]
        missing = []
        if cluster is not None:
            answered = [self._hostname, *(item.hostname or "" for item in others)]
            missing = [
                item.shown
                for item in cluster.members
                if not any(item.is_called(name) for name in answered if name)
            ]
        return ScanAnswer(
            network=result.network,
            asked=result.asked,
            whole=result.whole,
            machines=found,
            site_key=self._site_key(),
            cluster=cluster,
            missing=missing,
        )

    # 2. Read

    def survey(self, addresses: list[str]) -> SurveyAnswer:
        chosen = self._chosen(addresses)
        own = str(self._required_interface().ip)
        refused = self._unreachable(chosen, own)
        reachable = [address for address in chosen if address not in refused]

        def one(address: str) -> tuple[str, SurveyedMachine | str]:
            try:
                return address, self._read_machine(address)
            except SurveyRefused as error:
                return address, str(error)

        with ThreadPoolExecutor(max_workers=max(1, len(reachable))) as pool:
            results = dict(pool.map(one, reachable))

        machines: list[SurveyedMachine] = []
        for address in chosen:
            result = results.get(address)
            if isinstance(result, SurveyedMachine):
                machines.append(result)
            elif isinstance(result, str):
                refused[address] = result
        logger.info(
            "Read %d machine%s for the cluster proposal, %d refused",
            len(machines),
            "" if len(machines) == 1 else "s",
            len(refused),
        )
        return SurveyAnswer(
            machines=machines,
            refused=refused,
            candidates={
                machine.address: [
                    item.name for item in candidates(machine, admin_interface(machine))
                ]
                for machine in machines
            },
            this_address=own,
        )

    # 3. Probe

    def launch_probe(self, targets: list[ProbeTarget], user: str) -> RunRecord:
        if not targets:
            raise WizardRefused("no_target", "Choose the links to probe.", 400)
        own = str(self._required_interface().ip)
        chosen = self._chosen([target.address for target in targets])
        refused = self._unreachable(chosen, own)
        if refused:
            address, reason = next(iter(refused.items()))
            raise WizardRefused("unreachable", f"{address}: {reason}")
        try:
            play = linkprobe.play(targets, self._ansible_user)
        except ProbeRefused as error:
            raise WizardRefused("invalid_probe", str(error), 400) from error
        return self._runs.launch_generated(
            linkprobe.entry(targets), user, play, queue=True
        )

    def probe(self, run_id: str) -> ProbeAnswer:
        record = self._runs.get(run_id)
        if record is None or record.playbook_id != linkprobe.ENTRY_ID:
            raise WizardRefused("unknown_probe", f"No link probe {run_id}.", 404)
        # Read once the run has ended, whichever way: a machine that failed
        # half way leaves the answers of the others, and they still say
        # something about the cables between them.
        going = (RunState.QUEUED, RunState.PENDING, RunState.RUNNING)
        observations = (
            [] if record.state in going else linkprobe.read(self._runs.results(run_id))
        )
        return ProbeAnswer(run_id=run_id, state=record.state, observations=observations)

    # 4. Propose

    def propose(self, data: WizardInput) -> ProposalAnswer:
        proposal = propose(data)
        findings: list[Finding] = []
        if proposal.document is not None:
            try:
                findings = validate(parse(proposal.document)).findings
            except InvalidInventory as error:
                # A proposal the parser refuses is a bug here, and saying so
                # beats an editor opening on a file that cannot be saved.
                findings = [
                    Finding(
                        level=Level.ERROR,
                        rule="proposal_parses",
                        message=f"The proposed file cannot be read back: {error}",
                    )
                ]
        answer = ProposalAnswer(**proposal.model_dump(), findings=findings)
        if any(finding.level is Level.ERROR for finding in findings):
            answer.ready = False
        return answer

    # Shared checks

    def _site_key(self) -> bool:
        return site_key.describe(self._ssh_dir) is not None

    def _required_interface(self) -> ipaddress.IPv4Interface:
        own = self.own_interface()
        if own is None:
            raise WizardRefused(
                "no_administration_address",
                (
                    "No interface of this node carries the default route, so "
                    "it has no administration network to look for the others "
                    "on."
                ),
            )
        return own

    def _chosen(self, addresses: list[str]) -> list[str]:
        chosen = [_address(item) for item in addresses]
        if not chosen:
            raise WizardRefused("no_machine", "Choose the machines to read.", 400)
        if len(set(chosen)) != len(chosen):
            raise WizardRefused("duplicate", "A machine was chosen twice.", 400)
        if len(chosen) > 3:
            raise WizardRefused(
                "too_many",
                "A SEAPATH cluster is three machines. Choose three.",
                400,
            )
        return chosen

    def _unreachable(self, addresses: list[str], own: str) -> dict[str, str]:
        """Why a run, and therefore a reading, could not reach each address."""
        accepted = set(known_hosts.read_peers(self._known_hosts_file))
        has_key = self._site_key()
        refused: dict[str, str] = {}
        for address in addresses:
            if address == own:
                continue
            if address not in accepted:
                refused[address] = (
                    "Its host key has not been accepted on this node. Compare "
                    "the fingerprint with the machine's console, then accept it."
                )
            elif not has_key:
                refused[address] = (
                    "No key on this node reaches it. Upload the site key, the "
                    "private half of the key the ISO installed on every machine."
                )
        return refused


def _address(value: str) -> str:
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError as error:
        raise WizardRefused(
            "invalid_address", f"{value!r} is not an address.", 400
        ) from error


__all__ = [
    "ClusterWizard",
    "FoundMachine",
    "ProbeAnswer",
    "ProposalAnswer",
    "ScanAnswer",
    "SurveyAnswer",
    "WizardRefused",
    "WizardState",
]
