# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Whether a run is going on another machine of the inventory.

The run lock is a file of the node that launched the run, and every node of a
cluster serves the same pages. So a node takes its own lock and then reads the
others', in that order: of two nodes that launch at the same moment, the last
to take its lock finds the other's, and at worst each finds the other's and
both wait. [D84](../../docs/decisions.md) has the reasoning.

It is a reading, over the connection `app/hosts/remote.py` makes for every
other one. Nothing is written on the other machine, which does not know it was
asked.
"""

from __future__ import annotations

import logging
import shlex
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from app.hosts.remote import RemoteRefused, RemoteRequest, RemoteRunner
from app.runs.install import LOCK_ID
from app.runs.store import LOCK_NAME
from app.trust import known_hosts

if TYPE_CHECKING:
    from app.inventory.service import InventoryService
    from app.runs.service import RunPaths

logger = logging.getLogger(__name__)

UNIT = "seapath-webui.service"

# What the command answers before anything else, so an account whose shell
# greets is told apart from a machine that answered.
_HELD = "seapath-webui-lock held"
_FREE = "seapath-webui-lock free"

# An operator waits on the launch, and a machine that is gone costs the whole
# of the first. A machine that is slow to log in is worth the wait, since
# passing it over is running beside whatever it is doing.
CONNECT_TIMEOUT_SECONDS = 5
TIMEOUT_SECONDS = 8.0

_MAX_WORKERS = 8
_LONGEST_ANSWER = 200


@dataclass(frozen=True)
class Elsewhere:
    """What the other machines answered."""

    going: dict[str, str] = field(default_factory=dict)
    """What holds the lock of each machine where one is held, by machine."""
    silent: dict[str, str] = field(default_factory=dict)
    """Why each machine that could not be asked could not, by machine."""


class Peers(Protocol):
    """The other machines, as the run service asks them."""

    def ask(self, run_id: str, only: Iterable[str] | None = None) -> Elsewhere: ...


class NoPeers:
    """A service that is told of no other machine."""

    def ask(self, run_id: str, only: Iterable[str] | None = None) -> Elsewhere:
        return Elsewhere()


def command(runs_dir: Path) -> str:
    """What the far end runs: whether its service is up, and its lock.

    A run does not survive the service that plays it, so the lock of a service
    that is down is what a run left behind. One being stopped may still be
    ending its run. `systemctl` answering nothing is a machine that cannot say,
    and that is an error rather than a free lock.

    Root because the runs are root's, through the one `sudo` rule the ISO
    grants. See `app/logs/journal.py`.
    """
    lock = shlex.quote(str(runs_dir / LOCK_NAME))
    script = (
        f'case "$(systemctl is-active {UNIT})" in '
        '"") exit 1 ;; '
        "active|reloading|deactivating) "
        f"if [ -e {lock} ]; then echo {_HELD}; cat {lock} 2>/dev/null || :; "
        f"else echo {_FREE}; fi ;; "
        f"*) echo {_FREE} ;; "
        "esac"
    )
    return f"sudo -n /bin/sh -c {shlex.quote(script)}"


class PeerRuns:
    """Reads the run lock of every other machine the inventory declares."""

    def __init__(
        self,
        inventory: InventoryService,
        remote: RemoteRunner,
        keys: RunPaths,
        ansible_user: str,
        runs_dir: Path,
    ) -> None:
        self._inventory = inventory
        self._remote = remote
        self._keys = keys
        self._ansible_user = ansible_user
        # The same on every machine: the role installs one quadlet.
        self._command = command(runs_dir)

    def ask(self, run_id: str, only: Iterable[str] | None = None) -> Elsewhere:
        """Every other machine at once, or the ones named.

        `run_id` is the run asking, whose own lock is met again when the
        inventory lists this machine under a name it does not recognise.
        """
        going: dict[str, str] = {}
        silent: dict[str, str] = {}
        targets: dict[str, str] = {}
        wanted = None if only is None else set(only)
        has_key = bool(self._keys.extra_key_files())
        accepted = known_hosts.read_peers(self._keys.known_hosts_file)
        for name, address in self._others().items():
            if wanted is not None and name not in wanted:
                continue
            if not has_key:
                silent[name] = "this node holds no site key"
            elif address not in accepted:
                silent[name] = "its host key was never accepted"
            else:
                targets[name] = address
        if targets:
            with ThreadPoolExecutor(min(_MAX_WORKERS, len(targets))) as pool:
                answers = pool.map(self._one, targets.values())
                for name, (holder, why) in zip(targets, answers, strict=True):
                    if why is not None:
                        silent[name] = why
                    elif holder is not None and holder[0] not in (run_id, LOCK_ID):
                        going[name] = holder[1]
        return Elsewhere(going, silent)

    def _others(self) -> dict[str, str]:
        state = self._inventory.desired()
        if state.inventory is None:
            return {}
        return {
            name: str(node.ansible_host or "")
            for name, node in state.inventory.hosts.items()
            if name != state.this_host
        }

    def _one(self, address: str) -> tuple[tuple[str, str] | None, str | None]:
        """The id and the name of what holds a machine's lock, or why not."""
        try:
            answer = self._remote.run(
                RemoteRequest(
                    address=address,
                    user=self._ansible_user,
                    command=self._command,
                    private_key_file=self._keys.private_key_file,
                    known_hosts_file=self._keys.known_hosts_file,
                    extra_key_files=self._keys.extra_key_files(),
                    timeout=TIMEOUT_SECONDS,
                    connect_timeout=CONNECT_TIMEOUT_SECONDS,
                )
            )
        except RemoteRefused as error:
            return None, _brief(str(error))
        except Exception as error:
            # One machine, one answer: the others were asked too.
            logger.exception("Reading the run lock of %s failed", address)
            return None, _brief(str(error))
        lines = [line.strip()[:_LONGEST_ANSWER] for line in answer.splitlines()]
        if _HELD in lines:
            holder = [*lines[lines.index(_HELD) + 1 :], "", ""]
            run_id, description = holder[0], holder[1]
            return (
                run_id,
                description or (f"Run {run_id}" if run_id else "Another operation"),
            ), None
        if _FREE in lines:
            return None, None
        return None, f"it answered {_brief(answer)!r}"


def _brief(text: str) -> str:
    """What a machine said, on the one line a warning has for it."""
    return " ".join(text.split())[:_LONGEST_ANSWER].rstrip(".")
