# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The inventory repository.

A git repository per node, holding the inventory and the files it references.
The commit hash is the version of the desired state, `git log` is the
configuration audit trail, and `git revert` is the rollback. There is no
database anywhere in this service, and this is why one is not needed.

The repository is exportable and clonable as is. A site that decides it wants a
conventional Ansible control machine clones this and loses nothing, which is
the escape hatch that makes the whole design safe to adopt.

**The inventory is rarely alone.** `upload_extra_files`, `iptables`,
`syslog_ng_client`, `cephadm` and the VM roles all take a path to a file the
control machine holds, written in the inventory as an ordinary variable. A
repository holding `inventory.yaml` and nothing else could carry the desired
state of a machine that no playbook could actually converge, so this holds a
whole tree and versions all of it.
"""

from __future__ import annotations

import io
import logging
import os
import shutil
import subprocess
import tarfile
import tempfile
import threading
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.inventory import files as tree

logger = logging.getLogger(__name__)

INVENTORY_FILENAME = "inventory.yaml"

# The one branch this service writes, and the one a replication moves.
DEFAULT_BRANCH = "main"

# How a replication says it is a forced one, and why it takes two hooks to hear
# it. Git hands the push options to `pre-receive` and does not hand them to
# `push-to-checkout`, which is the hook that owns the working tree. So the
# first records the request for the commit it arrives with, and the second
# consumes it. Both run in the same `git-receive-pack`, in that order.
#
# `push-to-checkout` replaces git's own `updateInstead` behaviour entirely,
# which is why its ordinary path reproduces it exactly, refusal on an untracked
# file included. Only the forced path differs, and `read-tree --reset` is what
# makes it differ: it writes the incoming tree over whatever is there.
_FORCE_OPTION = "seapath-webui:force"
_FORCE_MARKER = "seapath-webui-force"

_PRE_RECEIVE_HOOK = rf"""#!/bin/sh
# Written by seapath-webui. Records a forced replication for push-to-checkout,
# which git does not hand the push options to.
dir="$(git rev-parse --git-dir)/{_FORCE_MARKER}"
rm -rf "$dir"
i=0
while [ "$i" -lt "${{GIT_PUSH_OPTION_COUNT:-0}}" ]; do
    eval "value=\$GIT_PUSH_OPTION_$i"
    if [ "$value" = "{_FORCE_OPTION}" ]; then
        mkdir -p "$dir"
        while read -r _old new _ref; do
            [ -n "$new" ] && : > "$dir/$new"
        done
    fi
    i=$((i + 1))
done
exit 0
"""

_PUSH_TO_CHECKOUT_HOOK = rf"""#!/bin/sh
# Written by seapath-webui. The checkout a replication performs on this
# machine, replacing git's own updateInstead behaviour.
commit="$1"
dir="$(git rev-parse --git-dir)/{_FORCE_MARKER}"
forced=0
[ -e "$dir/$commit" ] && forced=1
rm -rf "$dir"

if [ "$forced" -eq 1 ]; then
    # The operator asked for this node's copy to win, so the incoming tree is
    # written over whatever is here, a file nobody committed included.
    exec git read-tree -u --reset "$commit"
fi

# Git's own behaviour, reproduced: a file nobody committed is never overwritten
# by an ordinary replication.
if head=$(git rev-parse --verify --quiet HEAD); then
    exec git read-tree -u -m "$head" "$commit"
fi
exec git read-tree -u -m "$(git hash-object -t tree /dev/null)" "$commit"
"""

# A git command that waits on another machine. Long enough for a slow link,
# short enough that a page listing three nodes still renders when one is down.
_NETWORK_TIMEOUT_SECONDS = 30.0

_COMMITTER_NAME = "seapath-webui"
_LOG_FORMAT = "%H%x1f%an%x1f%ae%x1f%aI%x1f%s"


class RepositoryError(Exception):
    """A git operation failed. The message carries git's own words."""


def _is_hash(value: str) -> bool:
    """Whether this is a commit hash, which is what `.git` holds for a ref."""
    return len(value) in (40, 64) and all(c in "0123456789abcdef" for c in value)


def _packed(path: Path, ref: str) -> str | None:
    """The hash `packed-refs` holds for one ref, when it holds it.

    `git gc` moves a branch out of its own file and into this one, which every
    repository reaches on its own after enough commits.
    """
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        if line.startswith(("#", "^")):
            continue
        hash_, _, name = line.partition(" ")
        if name.strip() == ref and _is_hash(hash_):
            return hash_
    return None


class StaleWrite(Exception):
    """HEAD moved since the caller read it.

    Two operators editing the same inventory from two browsers is the ordinary
    case this prevents, and it prevents it by refusing rather than by merging:
    a silently merged desired state is one nobody reviewed.
    """


@dataclass(frozen=True)
class Commit:
    hash: str
    author: str
    email: str
    timestamp: datetime
    message: str


class InventoryRepository:
    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._writer = threading.RLock()
        # What `messages` found, by subject, and the commit it was read at.
        self._messages: dict[str, tuple[str, list[tuple[str, str]]]] = {}

    @contextmanager
    def writing(self) -> Iterator[None]:
        """The one writer's turn, which every write here takes.

        Git has a single index, so two writes at once either fail on its lock
        or commit each other's files under one author. The API answers its
        requests in several threads and a run's listeners commit from the run's
        own, so nothing else makes them take turns.

        A caller that computes a change from what it reads holds this from the
        reading to the commit. Taking it again inside is allowed.
        """
        with self._writer:
            yield

    @property
    def path(self) -> Path:
        return self._path

    @property
    def inventory_file(self) -> Path:
        return self._path / INVENTORY_FILENAME

    # Lifecycle

    def exists(self) -> bool:
        return (self._path / ".git").is_dir()

    def initialise(self) -> None:
        """Create the repository if this is the first boot. Idempotent."""
        if self.exists():
            return
        self._path.mkdir(parents=True, exist_ok=True)
        self._git("init", "--initial-branch=main")
        self.accept_replication()
        logger.info("Initialised the inventory repository at %s", self._path)

    def accept_replication(self) -> None:
        """Let a peer's push land in this checkout. Idempotent, and a repair.

        Two things have to be true, and a repository made by an earlier version
        of this service has neither, so both are applied at every start rather
        than at creation only.

        **The setting.** This repository has a worktree, and git refuses by
        default to push into the branch a worktree has checked out.
        `updateInstead` is the setting for exactly this shape: the files move
        with the push, and the push is refused when the worktree carries
        changes nobody committed. That refusal is the safety, so it is
        configured rather than worked around.

        **The branch.** A push lands in the worktree only when it targets the
        branch that worktree has checked out. A repository sitting on `master`
        therefore takes the commit into a branch nobody serves and leaves its
        files exactly as they were, which is a replication that reports success
        and changes nothing. Every node serves `main`, so a repository found on
        another branch is moved to it.

        **The hooks.** They are what makes a forced replication reach the files
        of this machine, and `_FORCE_OPTION` says why they are a pair.
        """
        for name, value in (
            ("receive.denyCurrentBranch", "updateInstead"),
            # What lets a peer say that its replication is a forced one. Git
            # carries a push option to `pre-receive` and nowhere else, which is
            # the whole reason there are two hooks below.
            ("receive.advertisePushOptions", "true"),
        ):
            try:
                self._git("config", name, value)
            except RepositoryError as error:  # pragma: no cover - defensive
                logger.warning("Could not set %s on the repository: %s", name, error)
        self._install_hooks()
        self._serve_default_branch()

    def _install_hooks(self) -> None:
        """Write the two hooks a replication lands through.

        This service owns this repository outright, so the hooks are written
        rather than merged, and rewritten at every start so a node that was
        updated gains them.
        """
        directory = self._path / ".git" / "hooks"
        try:
            directory.mkdir(parents=True, exist_ok=True)
            for name, script in (
                ("pre-receive", _PRE_RECEIVE_HOOK),
                ("push-to-checkout", _PUSH_TO_CHECKOUT_HOOK),
            ):
                target = directory / name
                target.write_text(script)
                target.chmod(0o755)
        except OSError as error:  # pragma: no cover - defensive
            logger.warning("Could not install the replication hooks: %s", error)

    def _serve_default_branch(self) -> None:
        try:
            current = self._git("symbolic-ref", "--quiet", "HEAD").strip()
        except RepositoryError:  # pragma: no cover - a detached HEAD
            logger.warning("This repository has no branch checked out")
            return
        if current == f"refs/heads/{DEFAULT_BRANCH}":
            return
        try:
            if self.head() is None:
                # Nothing committed yet, so the branch is a name and moving it
                # loses nothing.
                self._git("symbolic-ref", "HEAD", f"refs/heads/{DEFAULT_BRANCH}")
            elif self._holds_its_own_commits(DEFAULT_BRANCH):
                logger.warning(
                    "This repository serves %s, and %s holds commits of its own, "
                    "so neither was touched. A replication is sent to the branch "
                    "this machine serves.",
                    current,
                    DEFAULT_BRANCH,
                )
                return
            else:
                # Forced over a `main` that is an ancestor of what is served,
                # which an early push left beside it. Git moves the name and
                # every commit it held is still in the history.
                self._git("branch", "--move", "--force", DEFAULT_BRANCH)
        except RepositoryError as error:
            logger.warning(
                "This repository serves %s and could not be moved to %s: %s",
                current,
                DEFAULT_BRANCH,
                error,
            )
            return
        logger.info("Moved the inventory repository from %s to main", current)

    def _holds_its_own_commits(self, branch: str) -> bool:
        """Whether a branch exists with commits the one served does not have."""
        ref = f"refs/heads/{branch}"
        if not self._git("for-each-ref", "--format=%(refname)", ref).strip():
            return False
        return bool(self._git("rev-list", "--max-count=1", ref, "^HEAD").strip())

    # Reading

    def head(self) -> str | None:
        """The current commit, or None on a repository with no commit yet.

        Read out of `.git` rather than by running `git rev-parse`, because this
        is the most asked question in the service and the answer used to cost a
        process. Every panel of every page carries the commit it was drawn at,
        which is what lets an operator tell a reading of the desired state from
        a reading of an older one, so drawing one page asked this eight times
        and paid eight forks for it, on housekeeping CPUs beside real time
        guests. It is also on the write path, where a browser saving against a
        commit another has moved past has to be told.

        `.git/HEAD` holds either a hash, when HEAD is detached, or `ref: <path>`
        naming the branch, and the branch holds the hash loose or in
        `packed-refs`. Anything this does not recognise falls through to git
        itself, which is the authority: a repository this cannot read is a
        repository that still answers, one fork slower.
        """
        if not self._path.is_dir():
            # Before the first boot has made the folder.
            return None
        direct = self._head_from_files()
        if direct is not None:
            return direct
        try:
            return self._git("rev-parse", "HEAD").strip()
        except RepositoryError:
            return None

    def _head_from_files(self) -> str | None:
        """The hash `.git` holds, or None when this could not work it out."""
        git_dir = self._path / ".git"
        try:
            head = (git_dir / "HEAD").read_text().strip()
        except OSError:
            return None
        if _is_hash(head):
            # A detached HEAD, which a revert leaves behind on a repository
            # somebody has been working in by hand.
            return head
        if not head.startswith("ref: "):
            return None
        ref = head[len("ref: ") :].strip()
        try:
            loose = (git_dir / ref).read_text().strip()
        except OSError:
            loose = ""
        if _is_hash(loose):
            return loose
        return _packed(git_dir / "packed-refs", ref)

    def read(self) -> str:
        try:
            return self.inventory_file.read_text()
        except FileNotFoundError:
            return ""

    def _commit_hash(self, name: str) -> str:
        """The hash of the commit a caller names, or a refusal.

        Every name that comes from outside goes through here before another
        git command sees it, because git reads far more than commits in that
        place: `--output=<path>` writes a file, and two paths, one of them
        outside the working tree, are compared and their content printed. This
        service runs as root beside its own private keys, and the diff is
        answered to a viewer. What leaves here is hexadecimal or nothing.
        """
        refused = f"{name!r} is not a commit of this inventory."
        if "\0" in name:
            # No argument of a command can carry one.
            raise RepositoryError(refused)
        try:
            found = self._git(
                "rev-parse",
                "--verify",
                "--quiet",
                "--end-of-options",
                f"{name}^{{commit}}",
            ).strip()
        except RepositoryError as error:
            raise RepositoryError(refused) from error
        if not _is_hash(found):
            raise RepositoryError(refused)
        return found

    def read_at(self, commit: str) -> str:
        return self._git("show", f"{self._commit_hash(commit)}:{INVENTORY_FILENAME}")

    def changed_since(self, read_at: str, paths: Iterable[str]) -> bool:
        """Whether one of these files is not what it was at the commit read.

        The files rather than the commit: the head moves with every file of the
        folder, so comparing heads refuses the save of an inventory because a
        quadlet beside it was written, by the same operator included. What
        cannot be compared counts as changed.
        """
        current = self.head()
        if current == read_at:
            return False
        try:
            if current is None or self._commit_hash(read_at) != read_at:
                return True
            return bool(
                self._git(
                    "--literal-pathspecs",
                    "diff",
                    "--name-only",
                    read_at,
                    current,
                    "--",
                    *paths,
                )
            )
        except RepositoryError:
            return True

    def history(self, limit: int = 50) -> list[Commit]:
        try:
            output = self._git(
                "log", f"--max-count={limit}", f"--pretty=format:{_LOG_FORMAT}"
            )
        except RepositoryError:
            return []
        return [_parse_commit(line) for line in output.splitlines() if line]

    def messages(self, subject_prefix: str) -> list[tuple[str, str]]:
        """The whole message of every commit whose subject starts with this.

        Newest first, as (hash, message). For the few acts of this service
        that leave something in a commit body to be read back later, which
        `history` does not carry since it keeps the subject only.

        The whole history is searched for it and the list of guests asks at
        every reading, so the answer is kept until another commit is served.
        """
        # Read before the history. A commit landing in between is then kept
        # under the older one, and searched for again at the next reading.
        head = self.head()
        kept = self._messages.get(subject_prefix)
        if kept is not None and head is not None and kept[0] == head:
            return list(kept[1])
        found = self._search_messages(subject_prefix)
        if head is not None and found is not None:
            self._messages[subject_prefix] = (head, found)
        return list(found or [])

    def _search_messages(self, subject_prefix: str) -> list[tuple[str, str]] | None:
        try:
            output = self._git(
                "log",
                "--fixed-strings",
                f"--grep={subject_prefix}",
                "--pretty=format:%H%x1f%B%x1e",
            )
        except RepositoryError:
            return None
        found: list[tuple[str, str]] = []
        for record in output.split("\x1e"):
            if "\x1f" not in record:
                continue
            commit_hash, message = record.strip("\n").split("\x1f", 1)
            if message.startswith(subject_prefix):
                found.append((commit_hash, message))
        return found

    def diff(self, from_ref: str | None = None, to_ref: str | None = None) -> str:
        """A unified diff of the whole folder, defaulting to HEAD.

        The whole folder rather than the inventory alone: a commit that
        replaced the quadlet a machine runs is a change to what the next
        convergence pushes, and a history that showed only `inventory.yaml`
        would not say so.
        """
        named = [self._commit_hash(ref) for ref in (from_ref, to_ref) if ref]
        if not from_ref:
            named = ["HEAD"]
        return self._git("diff", *named, "--")

    def diff_against(self, candidate: str) -> str:
        """What committing this content would change, without writing it.

        The preview an operator sees before an apply. Produced with
        `git diff --no-index` against a file of its own outside this folder,
        so a question never touches what a run copies, nor another question
        asked at the same time.
        """
        with tempfile.TemporaryDirectory() as directory:
            proposed = Path(directory) / INVENTORY_FILENAME
            proposed.write_text(candidate)
            # --no-index exits 1 when the files differ, which is not an error.
            result = self._run(
                [
                    "git",
                    "diff",
                    "--no-index",
                    "--",
                    INVENTORY_FILENAME if self.inventory_file.exists() else "/dev/null",
                    str(proposed),
                ],
                allowed_returncodes=(0, 1),
            )
        # Git names a file by its whole path behind `a` or `b`.
        return result.replace(str(proposed), f"/{INVENTORY_FILENAME}")

    # The files beside the inventory

    def files(self) -> list[tree.StoredFile]:
        """Every file the folder holds, the inventory included."""
        return [tree.describe(self._path, path) for path in tree.walk(self._path)]

    def file_path(self, path: str) -> Path:
        """Where a named file sits, refusing anything outside the folder."""
        return tree.resolve_within(self._path, path)

    def read_file(self, path: str) -> bytes:
        return self.file_path(path).read_bytes()

    def write_file(
        self,
        path: str,
        content: bytes,
        message: str,
        author: str,
        expected_head: str | None = None,
    ) -> Commit | None:
        """Write one file and commit it. Returns None when nothing changed.

        `expected_head` is the commit this file was read at, as in `commit`.
        """
        target = self.file_path(path)
        with self.writing():
            self.initialise()
            changes: dict[Path, bytes | None] = {target: content}
            self._refuse_unseen(expected_head, changes)
            return self._commit_files(changes, message, author)

    def delete_file(self, path: str, message: str, author: str) -> Commit | None:
        """Delete one file and commit it. Returns None when git never held it."""
        target = self.file_path(path)
        with self.writing():
            if not target.exists():
                return None
            return self._commit_files({target: None}, message, author)

    # Writing

    def commit(
        self,
        content: str,
        message: str,
        author: str,
        expected_head: str | None = None,
        files: dict[str, bytes] | None = None,
        removed: list[str] | None = None,
    ) -> Commit | None:
        """Write the inventory and commit it. Returns None when nothing changed.

        `expected_head` is the `If-Match` of the API: a caller that read the
        inventory at one commit and writes back over a later version of it, or
        of a file this commit writes, is told rather than allowed to overwrite
        a change it never saw.

        `files` and `removed` are companion files written or deleted in the same
        commit, for a change the inventory and its files make together: a
        container delivery is its entry and its quadlets, and a commit holding
        one without the other would be a state no run can use.
        """
        with self.writing():
            self.initialise()
            changes: dict[Path, bytes | None] = {
                self.file_path(path): held for path, held in (files or {}).items()
            }
            changes.update({self.file_path(path): None for path in (removed or [])})
            changes[self.inventory_file] = content.encode()
            self._refuse_unseen(expected_head, changes)
            return self._commit_files(changes, message, author)

    def _refuse_unseen(self, read_at: str | None, changes: Iterable[Path]) -> None:
        """Refuse a write over a version of these files its author never saw."""
        paths = [target.relative_to(self._path).as_posix() for target in changes]
        if read_at is not None and self.changed_since(read_at, paths):
            raise StaleWrite(
                f"What this writes changed since you read it. The inventory is "
                f"now at {self.head() or 'no commit'}, you sent {read_at}."
            )

    def _commit_files(
        self, changes: dict[Path, bytes | None], message: str, author: str
    ) -> Commit | None:
        """Write these files and commit them, or leave the folder as it was.

        None as a content deletes the file. The commit names its files, so one
        somebody staged and never committed stays out of it: the author of a
        commit answers for everything in it.
        """
        before = {
            target: target.read_bytes() if target.is_file() else None
            for target in changes
        }
        paths = [target.relative_to(self._path).as_posix() for target in changes]
        try:
            for target, content in changes.items():
                if content is None:
                    target.unlink(missing_ok=True)
                    self._drop_empty_directories(target.parent)
                elif content != before[target]:
                    self._replace(target, content)
            # Git refuses to stage the deletion of a file it never held, which
            # is what one put here by hand is.
            held = [
                path
                for path, target in zip(paths, changes, strict=True)
                if target.exists() or self._git("ls-files", "--", path)
            ]
            if not held:
                return None
            self._git("add", "--all", "--", *held)
            # Staged against HEAD rather than compared on disk, so that files
            # written with the content they already had count as no change, and
            # one that is on disk and in no commit counts as one. A file moved
            # is two names here, and both have to reach the commit.
            changed = self._git(
                "diff", "--cached", "--name-only", "--no-renames", "-z", "--", *held
            )
            if not changed:
                return None
            # The authenticated operator is the author, the service is the
            # committer. `git log` then answers "who changed the desired state"
            # without anyone having to trust a separate audit log.
            self._git(
                "commit",
                "--message",
                message,
                "--author",
                f"{author} <{author}@{_COMMITTER_NAME}>",
                "--",
                *changed.rstrip("\0").split("\0"),
            )
        except Exception:
            self._put_back(before, paths)
            raise
        commit = self.history(limit=1)[0]
        logger.info(
            "Inventory commit %s by %s: %s", commit.hash[:12], author, commit.message
        )
        return commit

    def _replace(self, target: Path, content: bytes) -> None:
        """Put a file in place whole, so no reader ever finds half of one.

        Written inside `.git`, which is on the same file system and which
        neither a run nor the folder's listing looks into.
        """
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path / ".git" / f"{_COMMITTER_NAME}-{uuid.uuid4().hex}"
        try:
            with temporary.open("wb") as handle:
                handle.write(content)
                handle.flush()
                # A node that loses its power keeps the old file or the new
                # one, and a rename can reach the disk before the bytes do.
                os.fsync(handle.fileno())
            if target.exists():
                shutil.copymode(target, temporary)
            os.replace(temporary, target)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise

    def _put_back(self, before: dict[Path, bytes | None], paths: list[str]) -> None:
        """Undo a write that reached no commit, in the files and in the index.

        What the folder holds is what the next run plays, so a refused write
        left in it would be applied with no commit saying who asked for it.
        Never raises: the caller is about to say what went wrong first.
        """
        try:
            for target, content in before.items():
                if content is None:
                    if target.is_file():
                        target.unlink()
                    self._drop_empty_directories(target.parent)
                elif not target.is_file() or target.read_bytes() != content:
                    self._replace(target, content)
            self._git("reset", "--quiet", "--", *paths)
        except (OSError, RepositoryError):
            logger.exception("Could not put %s back as it was", ", ".join(paths))

    def _drop_empty_directories(self, directory: Path) -> None:
        """Delete a directory a file left empty, and those above it.

        Git records no empty directory, so leaving one behind would make the
        folder on disk and the folder in a fresh clone differ.
        """
        while (
            directory != self._path
            and directory.is_dir()
            and not any(directory.iterdir())
        ):
            directory.rmdir()
            directory = directory.parent

    def record(self, message: str, author: str) -> Commit:
        """Write an event that changed no file into the audit trail.

        A commit with no diff, which is exactly what it describes: the desired
        state did not move, and something else did. Installing a collection is
        the case it exists for. That changes the code the next apply runs
        without touching a single variable, and the repository is where this
        service already answers "who changed what, and when", so it is where an
        operator will look for it.
        """
        with self.writing():
            self.initialise()
            self._git(
                "commit",
                "--allow-empty",
                # Of no file: something left staged has no part in the event.
                "--only",
                "--message",
                message,
                "--author",
                f"{author} <{author}@{_COMMITTER_NAME}>",
            )
            commit = self.history(limit=1)[0]
        logger.info("Inventory event %s by %s: %s", commit.hash[:12], author, message)
        return commit

    def revert(self, commit: str, author: str) -> Commit:
        """Create a revert commit. Applying it is a separate act.

        Refused when what the commit changed was changed again since. Git
        stops half way there, with its conflict markers written in the
        inventory, so the attempt is taken back before the refusal.
        """
        reverted = self._commit_hash(commit)
        with self.writing():
            try:
                self._git(
                    "-c",
                    f"user.name={author}",
                    "-c",
                    f"user.email={author}@{_COMMITTER_NAME}",
                    "revert",
                    "--no-edit",
                    reverted,
                )
            except RepositoryError as error:
                if not (self._path / ".git" / "REVERT_HEAD").exists():
                    raise
                self._git("revert", "--abort")
                raise RepositoryError(
                    f"What {reverted[:12]} changed was changed again since, so "
                    "it cannot be reverted on its own. Nothing was written: "
                    "revert the later commits first, or edit the file."
                ) from error
            return self.history(limit=1)[0]

    def export(self) -> bytes:
        """The whole repository as a tarball, git directory included.

        Git directory included on purpose: what a site wants when it takes the
        inventory to a conventional control machine is the history, not just
        the current file.
        """
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            archive.add(self._path, arcname="seapath-inventory")
        return buffer.getvalue()

    # Replication

    def contains(self, commit: str) -> bool:
        """Whether this repository already holds that commit.

        What tells "the peer is behind us" from "the peer carries work we have
        never seen", which is the difference between a push that will land and
        one git is about to refuse.
        """
        try:
            self._git("cat-file", "-e", f"{commit}^{{commit}}")
        except RepositoryError:
            return False
        return True

    def remote_state(
        self,
        url: str,
        *,
        ssh_command: str | None = None,
        upload_pack: str | None = None,
        timeout: float = _NETWORK_TIMEOUT_SECONDS,
    ) -> RemoteState:
        """What that machine serves: the branch its worktree is on, and where.

        `HEAD` rather than a branch name of our choosing, because what the
        machine's own service reads is its worktree, and the worktree is
        whatever `HEAD` points at. Asking for `refs/heads/main` instead would
        answer for a branch that machine may hold without serving, which reads
        as a copy that is up to date while its files are something else.

        Both halves come back empty on a repository with no commit, since a
        `HEAD` pointing at a branch nobody created is advertised by nothing. A
        machine that cannot be reached, or that holds no repository at all,
        raises with git's own words.
        """
        argv = ["git", "ls-remote", "--symref"]
        if upload_pack is not None:
            argv.append(f"--upload-pack={upload_pack}")
        argv += [url, "HEAD"]
        output = self._run(argv, environment=_with_ssh(ssh_command), timeout=timeout)
        return _parse_remote_state(output)

    def push(
        self,
        url: str,
        *,
        ssh_command: str | None = None,
        receive_pack: str | None = None,
        target: str = f"refs/heads/{DEFAULT_BRANCH}",
        force: bool = False,
        timeout: float = _NETWORK_TIMEOUT_SECONDS,
    ) -> None:
        """Send this branch to that machine, or raise with git's refusal.

        The target is the ref that machine serves rather than a name assumed
        here: a push into any other branch updates a ref nobody reads and
        leaves the machine's files untouched.

        Git accepts a fast forward only, so a machine carrying commits this one
        has never seen ends the push with an error naming it, and its history
        is still there afterwards. `force` is the operator overriding exactly
        that: the machine's branch is moved to this node's commit whatever it
        held, and what it held is reachable there only through its reflog. It
        carries a push option the receiving hooks read, so a forced replication
        writes that machine's files over whatever is in them.
        """
        argv = ["git", "push"]
        if force:
            argv += ["--force", f"--push-option={_FORCE_OPTION}"]
        if receive_pack is not None:
            argv.append(f"--receive-pack={receive_pack}")
        # `HEAD` as the source rather than a branch name: this node commits to
        # whatever it has checked out, and a repository adopted from a site may
        # be on any branch. What it is called here has no bearing on what the
        # machine receiving it serves.
        argv += [url, f"HEAD:{target}"]
        self._run(argv, environment=_with_ssh(ssh_command), timeout=timeout)

    # Plumbing

    def _git(self, *arguments: str) -> str:
        return self._run(["git", *arguments])

    def _run(
        self,
        argv: list[str],
        allowed_returncodes: tuple[int, ...] = (0,),
        environment: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> str:
        try:
            completed = subprocess.run(  # noqa: S603 - fixed argv, never a shell
                argv,
                cwd=self._path,
                capture_output=True,
                text=True,
                check=False,
                env=self._environment(environment),
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as error:
            # Only the replication passes a timeout, and it is the one git
            # command that waits on another machine.
            raise RepositoryError(
                f"no answer after {error.timeout:.0f} seconds"
            ) from error
        if completed.returncode not in allowed_returncodes:
            raise RepositoryError(
                (completed.stderr or completed.stdout).strip()
                or f"{' '.join(argv)} failed with {completed.returncode}"
            )
        return completed.stdout

    def _environment(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        environment = dict(os.environ)
        environment.update(
            {
                "GIT_COMMITTER_NAME": _COMMITTER_NAME,
                "GIT_COMMITTER_EMAIL": f"{_COMMITTER_NAME}@localhost",
                # A path is the name of one file. Git reads `*` and `[` in one
                # as a pattern, which would commit the files it matches.
                "GIT_LITERAL_PATHSPECS": "1",
                # The repository is root owned inside the container and the
                # process is root, but a bind mount can still look dubious to
                # git. This is a repository the service owns outright.
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "safe.directory",
                "GIT_CONFIG_VALUE_0": str(self._path),
            }
        )
        environment.update(extra or {})
        return environment


@dataclass(frozen=True)
class RemoteState:
    """What one machine answers about the repository it serves."""

    branch: str | None = None
    """The ref its worktree is on, as `refs/heads/main`. None when unborn."""

    commit: str | None = None
    """The commit that ref points at, which is what its files are."""


def _parse_remote_state(output: str) -> RemoteState:
    branch = None
    commit = None
    for line in output.splitlines():
        value, _, name = line.partition("\t")
        if name.strip() != "HEAD":
            continue
        if value.startswith("ref: "):
            branch = value[len("ref: ") :].strip()
        else:
            commit = value.strip()
    return RemoteState(branch=branch, commit=commit)


def _with_ssh(ssh_command: str | None) -> dict[str, str]:
    """How git is told which ssh to run, and with which key.

    The connection credentials are a fact about this control machine rather
    than about the desired state, which is why they travel in the environment
    of one command and are written nowhere.
    """
    return {} if ssh_command is None else {"GIT_SSH_COMMAND": ssh_command}


def _parse_commit(line: str) -> Commit:
    commit_hash, author, email, timestamp, message = line.split("\x1f", 4)
    return Commit(
        hash=commit_hash,
        author=author,
        email=email,
        timestamp=datetime.fromisoformat(timestamp),
        message=message,
    )
