# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Run artefacts on disk.

Written as the run progresses and never buffered in memory, because a run will
die mid flight: `seapath_setup_hardening.yaml` reboots every host including the
one driving it, and the network roles can cut the connection under the process.
The design answer is not to prevent that but to make it harmless, and a trace
that survives the machine is most of it.

Each run is a directory holding the inventory it used, the exact command, the
event stream, the log and the status. That is also the whole persistence layer
of this service: there is no database anywhere.
"""

from __future__ import annotations

import builtins
import gzip
import json
import logging
import os
import shutil
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from app.runs import catalogue
from app.runs.models import RunRecord, RunState

logger = logging.getLogger(__name__)

_RECORD = "run.json"
_EVENTS = "events.jsonl"
_LOG = "stdout.log"
_INVENTORY = "inventory.yaml"
_SITE = "site"
LOCK_NAME = ".lock"
# Where a playbook that measures something fetches what it measured. Its own
# directory rather than the run root, which ansible-runner owns: `artifacts`,
# `env` and `inventory` are laid out there and a fetch landing among them is a
# file nobody can tell from runner's.
_RESULTS = "results"
# ansible-runner writes one JSON file per event under
# `artifacts/<ident>/job_events`, the only place a run keeps the full result
# of each task. Folded into one compressed file once the run has ended. See D75.
_ARTIFACTS = "artifacts"
_JOB_EVENTS = "job_events"
_JOB_EVENTS_ARCHIVE = "job_events.jsonl.gz"

# How many records of ended runs are held parsed. As many as a node keeps by
# default, and about ten megabytes when every one of them converged a cluster.
_HELD_RECORDS = 300


class RunLocked(Exception):
    """Another run holds the lock.

    One run at a time, so two operators on two browsers cannot converge the
    same machines concurrently. The message names the run that is already
    going, because "try again later" is not an answer.
    """


def rebooted_message(host: str) -> str:
    """Why a run that rebooted the machine driving it has no final status."""
    return (
        f"This run ended with the reboot of {host}, the machine serving this "
        "page, as it was meant to: the machine finishes its update itself once "
        "its new system is up. Do not relaunch it, which would update and "
        f"reboot {host} again. Check for updates to see that it finished: the "
        "kernel it booted, and nothing the update left undone."
    )


def _interrupted_message(record: RunRecord) -> str:
    """Why a run has no final status, said as what happened.

    A playbook that replaces this service ends every run of itself this way,
    on the machine it was launched from, and calling that an interruption
    without saying so reads as a failure of the update. What the operator
    checks instead is the version this page now reports.
    """
    if record.ends_with_reboot:
        return rebooted_message(record.ends_with_reboot)
    entry = catalogue.get(record.playbook_id)
    if entry is not None and entry.restarts_service:
        return (
            "This run replaced the service that was recording it, so it has no "
            "final status. That is what applying it looks like. The version "
            "answering now is on the node view."
        )
    return (
        "The service restarted while this run was going. The run is "
        "relaunchable: the playbooks are idempotent, so converging "
        "again is the recovery."
    )


class RunStore:
    def __init__(self, root: Path, kept: int = 0) -> None:
        self._root = Path(root)
        # How many runs the node keeps, the newest. 0 keeps every one. See D75.
        self._kept = kept
        # The records a full disk refused, as they are now. The file still says
        # what it said before, a run going most often, and is answered from
        # here until a write goes through.
        self._unwritten: dict[str, RunRecord] = {}
        # The records of ended runs, each with the file it was read from. Two
        # hundred are asked for by one page, and an ended run does not move.
        self._read: dict[str, tuple[tuple[int, int, int], RunRecord]] = {}
        self._reading = threading.Lock()

    @property
    def root(self) -> Path:
        return self._root

    def directory(self, run_id: str) -> Path:
        return self._root / run_id

    def directories(self) -> list[Path]:
        """The directory of every run still kept."""
        if not self._root.is_dir():
            return []
        return [entry for entry in self._root.iterdir() if entry.is_dir()]

    # Records

    def create(self, record: RunRecord) -> Path:
        directory = self.directory(record.id)
        directory.mkdir(parents=True, exist_ok=True)
        # The inventory folder the run actually used is copied in by
        # `app.runs.staging`, frozen there so the repository can move on
        # without making the trace a lie. The whole folder, since the files an
        # inventory names are as much a part of what a run pushed as the
        # variables that name them.
        (directory / _EVENTS).touch()
        (directory / _LOG).touch()
        (directory / _RESULTS).mkdir(exist_ok=True)
        self.save(record)
        self.prune()
        return directory

    def results_dir(self, run_id: str) -> Path:
        """Where a measuring playbook is told to fetch its results.

        Passed to the run as the variable the catalogue entry names, so the
        histogram of a cyclictest lands beside the event stream that produced
        it and is kept or deleted with it. A run is one directory, and that
        stays true of the ones that bring something back.
        """
        return self.directory(run_id) / _RESULTS

    def results(self, run_id: str) -> list[Path]:
        directory = self.results_dir(run_id)
        if not directory.is_dir():
            return []
        return sorted(path for path in directory.iterdir() if path.is_file())

    def save(self, record: RunRecord) -> None:
        path = self.directory(record.id) / _RECORD
        temporary = path.with_suffix(".json.tmp")
        try:
            temporary.write_text(record.model_dump_json(indent=2))
            os.replace(temporary, path)
        except OSError:
            self._unwritten[record.id] = record.model_copy(deep=True)
            temporary.unlink(missing_ok=True)
            raise
        self._unwritten.pop(record.id, None)

    def load(self, run_id: str) -> RunRecord | None:
        """The record of a run, for its reader to change as it likes.

        Its fields, that is: what they hold is shared with every other reader
        of a run that ended.
        """
        unwritten = self._unwritten.get(run_id)
        if unwritten is not None:
            return unwritten.model_copy(deep=True)
        path = self.directory(run_id) / _RECORD
        try:
            # Before the read: a file replaced in between is read again next
            # time, where the other order would hold the old one for good.
            found = path.stat()
            file = (found.st_ino, found.st_size, found.st_mtime_ns)
            held = self._read.get(run_id)
            if held is not None and held[0] == file:
                return held[1].model_copy()
            record = RunRecord.model_validate_json(path.read_text())
        except (OSError, ValueError):
            with self._reading:
                self._read.pop(run_id, None)
            return None
        if record.finished:
            with self._reading:
                self._read[run_id] = (file, record)
                if len(self._read) > _HELD_RECORDS:
                    # The oldest, since what every page asks for is the newest.
                    del self._read[min(self._read)]
        return record.model_copy()

    def list(self, limit: int = 50) -> builtins.list[RunRecord]:
        """The newest runs, most recent first.

        The directory names are the run ids, which are timestamps, so the newest
        are known before anything is opened: `limit` bounds the work rather than
        only the answer. It used to read and parse every run on the node and
        throw away all but the first few, which on a machine with a year of
        commissioning behind it is megabytes of JSON per request, three times
        over on the Real time page alone. See D47.
        """
        if not self._root.is_dir():
            return []
        newest = sorted(
            (entry.name for entry in self._root.iterdir() if entry.is_dir()),
            reverse=True,
        )
        records = []
        for name in newest:
            record = self.load(name)
            # A directory that holds no readable record is skipped rather than
            # counted, so a run whose write was interrupted does not cost the
            # caller one of the records it asked for.
            if record is not None:
                records.append(record)
            if len(records) >= limit:
                break
        return records

    def inventory_of(self, run_id: str) -> str:
        directory = self.directory(run_id)
        # The staged folder first, then the flat copy runs recorded before the
        # inventory became a folder. A node upgraded in place holds both.
        for path in (directory / _SITE / _INVENTORY, directory / _INVENTORY):
            try:
                return path.read_text()
            except OSError:
                continue
        return ""

    # Streams

    def append_event(self, run_id: str, event: dict) -> None:
        with (self.directory(run_id) / _EVENTS).open("a") as handle:
            handle.write(json.dumps(event, default=str) + "\n")
            handle.flush()
            # The trace has to survive the machine going away, and a buffered
            # line does not.
            os.fsync(handle.fileno())

    def append_log(self, run_id: str, text: str) -> None:
        with (self.directory(run_id) / _LOG).open("a") as handle:
            handle.write(text)

    def events(self, run_id: str, offset: int = 0) -> Iterator[dict]:
        """Events from a given index, for a client that reconnected."""
        path = self.directory(run_id) / _EVENTS
        try:
            with path.open() as handle:
                for index, line in enumerate(handle):
                    if index < offset or not line.strip():
                        continue
                    try:
                        yield json.loads(line)
                    except json.JSONDecodeError:
                        # A line half written when the machine went down.
                        continue
        except OSError:
            return

    def log(self, run_id: str) -> str:
        try:
            return (self.directory(run_id) / _LOG).read_text()
        except OSError:
            return ""

    def discard(self, run_id: str) -> None:
        """Forget a run refused after its directory was made."""
        self._unwritten.pop(run_id, None)
        shutil.rmtree(self.directory(run_id), ignore_errors=True)

    # The run lock

    def acquire(self, run_id: str, description: str | None = None) -> None:
        """Take the one lock, or say what is holding it.

        `description` is what the refusal calls the holder. A run is named by
        its id, and installing a collection takes this same lock, because
        replacing the tree a run is reading from is the one way to break a
        convergence that is already going.
        """
        self._root.mkdir(parents=True, exist_ok=True)
        path = self._root / LOCK_NAME
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            raise RunLocked(
                f"{self.lock_description()} is already going. Two operators "
                "must not converge the same machines at once."
            ) from None
        try:
            with os.fdopen(descriptor, "w") as handle:
                handle.write(f"{run_id}\n{description or f'Run {run_id}'}\n")
        except OSError:
            # Taken by nobody, since the caller is told it was not, and nothing
            # would ever give it back.
            path.unlink(missing_ok=True)
            raise

    def release(self, run_id: str) -> None:
        if self._lock_holder() in (run_id, None):
            (self._root / LOCK_NAME).unlink(missing_ok=True)

    def locked(self) -> bool:
        return (self._root / LOCK_NAME).exists()

    def lock_description(self) -> str:
        """What the lock holder calls itself, for a refusal to name it."""
        lines = self._lock_lines()
        if len(lines) > 1 and lines[1]:
            return lines[1]
        return f"Run {lines[0]}" if lines else "Another operation"

    def _lock_holder(self) -> str | None:
        lines = self._lock_lines()
        return lines[0] if lines and lines[0] else None

    def _lock_lines(self) -> builtins.list[str]:
        try:
            return (self._root / LOCK_NAME).read_text().splitlines()
        except OSError:
            return []

    # Recovery

    def reconcile(self) -> builtins.list[RunRecord]:
        """Close out runs that the service was in the middle of when it died.

        Called at every start. A record left saying `running` is a run whose
        process is gone: the machine rebooted, or the container restarted.
        Marking it `interrupted` is both true and actionable, where leaving it
        `running` forever would hold the lock and block every future run.
        """
        recovered = []
        for record in self.list(limit=1000):
            if record.followups:
                # The listeners died with the process, and nothing will say
                # they are done if this does not.
                record.followups = False
                self.save(record)
            if record.state is RunState.QUEUED:
                # The queue lives in memory and died with the process. Closed
                # as never started rather than started at boot, with nobody
                # watching a run somebody confirmed before the restart.
                record.state = RunState.CANCELLED
                record.finished_at = datetime.now(tz=UTC)
                record.message = (
                    "The service restarted while this run was waiting in the "
                    "queue, and a queue does not survive a restart. It reached "
                    "no machine. Launch it again if it is still wanted."
                )
                self.save(record)
                recovered.append(record)
                logger.warning("Dropped queued run %s after a restart", record.id)
                continue
            if record.state not in (RunState.PENDING, RunState.RUNNING):
                continue
            record.state = RunState.INTERRUPTED
            record.finished_at = datetime.now(tz=UTC)
            record.message = _interrupted_message(record)
            self.save(record)
            recovered.append(record)
            logger.warning("Marked run %s as interrupted after a restart", record.id)
        # Nothing can legitimately hold the lock at a start: a run does not
        # survive the process, and neither does a collection being installed.
        # A lock left behind by a service that died is a node that refuses
        # every run until someone deletes a file, which is a worse failure
        # than the concurrency it guards against.
        (self._root / LOCK_NAME).unlink(missing_ok=True)
        # A node upgraded to an image that keeps fewer runs than it holds gives
        # them back at once rather than one per run launched.
        self.prune()
        # Every run has ended by now, the ones a reboot cut short included,
        # which never reached the end of their own run to be compacted.
        for entry in self.directories():
            self.compact(entry.name)
        return recovered

    # Retention

    def compact(self, run_id: str) -> None:
        """Fold ansible-runner's event files into one compressed file.

        Five hundred files of a few hundred bytes each take two megabytes on
        disk, since each one fills a block of its own, and the same events
        compress to some sixty kilobytes as one stream. Ordered by runner's
        counter, one event per line, beside the directory it replaces. A file
        that is not JSON, half written when the machine went down, is left out.
        Called once a run has ended: runner writes there while it goes.
        """
        artifacts = self.directory(run_id) / _ARTIFACTS
        if not artifacts.is_dir():
            return
        for job_events in artifacts.glob(f"*/{_JOB_EVENTS}"):
            events = []
            for path in job_events.glob("*.json"):
                try:
                    events.append(json.loads(path.read_text()))
                except (OSError, ValueError):
                    continue
            events.sort(key=lambda event: event.get("counter", 0))
            archive = job_events.parent / _JOB_EVENTS_ARCHIVE
            temporary = archive.with_suffix(".tmp")
            try:
                with gzip.open(temporary, "wt") as handle:
                    for event in events:
                        handle.write(json.dumps(event) + "\n")
                os.replace(temporary, archive)
                shutil.rmtree(job_events)
            except OSError as error:
                logger.warning(
                    "The events of run %s could not be compacted: %s", run_id, error
                )
                temporary.unlink(missing_ok=True)

    def prune(self) -> builtins.list[str]:
        """Delete the runs older than the `kept` newest, and say which.

        Called when a run is created and at every start, so the history never
        holds more than `kept` runs plus the one being created. A run holds
        the event stream, the frozen inventory and ansible-runner's own
        artifacts, about three megabytes, and a mirror whose files overlay
        held a large archive holds that archive too: on a bench launching
        thirty runs a day the history was most of what filled `/`.

        The run holding the lock, a run still going and one waiting in the
        queue are never deleted, whatever their age: the directory is what the
        process is writing, or what it will play when the turn comes.
        """
        if self._kept <= 0 or not self._root.is_dir():
            return []
        newest = sorted(
            (entry.name for entry in self._root.iterdir() if entry.is_dir()),
            reverse=True,
        )
        holder = self._lock_holder()
        removed = []
        for name in newest[self._kept :]:
            if name == holder:
                continue
            record = self.load(name)
            if record is not None and not record.finished:
                continue
            try:
                shutil.rmtree(self.directory(name))
            except OSError as error:
                logger.warning("Run %s could not be deleted: %s", name, error)
                continue
            self._unwritten.pop(name, None)
            removed.append(name)
        if removed:
            logger.info(
                "Deleted %d runs beyond the %d kept, the newest of them %s",
                len(removed),
                self._kept,
                removed[0],
            )
        return removed
