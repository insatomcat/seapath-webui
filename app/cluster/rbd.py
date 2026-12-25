# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""A guest's metadata, read and written where it lives, which is Ceph.

`vm_manager` stores what Pacemaker needs to know about a guest as metadata on
its system disk image: `_preferred_host`, `_priority`, `_live_migration`,
`_seapath_alloc` and the rest. It writes them at `create` and `enable_vm` reads
them all back; nothing upstream changes one on a guest that exists. D31 has the
search and the bounds.

This asks Ceph directly, with `rbd image-meta`, the way the Cluster page asks
`ha_cluster_exporter` for Pacemaker and the Ceph manager for the pool. The
state belongs to Ceph, so it is read over Ceph's own client rather than through
a machine that would be asked to read it on this service's behalf. The quadlet
has mounted `/etc/ceph` from the start for exactly this, and the container runs
on the host network, so the monitors are reachable.

Two rules keep it as narrow as it looks. Commands go through an injected
runner, so the list of things this service may execute stays short and
reviewable in one place and a test can replay recorded output. And every
invocation is `argv`, a list, so no shell parses it: a value holding a quote or
a newline is one argument either way.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Protocol

from pydantic import BaseModel

from app.hosts.reader import CommandRunner, SubprocessRunner

logger = logging.getLogger(__name__)

# `vm_manager` hardcodes both (`POOL_NAME = "rbd"`, `OS_DISK_PREFIX =
# "system_"`), so they are hardcoded here rather than guessed at, and named so
# the two can be compared when one of them moves.
POOL = "rbd"
IMAGE_PREFIX = "system_"

# What an RBD metadata key may be called. `rbd` itself takes almost anything,
# and this is narrower on purpose: the keys SEAPATH uses are `_preferred_host`
# and its family, and a site's own are letters and digits. A key outside this
# is refused rather than sent, so what lands on an image stays greppable.
KEY = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")

# Long enough for a pinning profile, which is the biggest value SEAPATH stores:
# a few lines of YAML under `_seapath_alloc`.
MAX_VALUE_BYTES = 64 * 1024

# Ceph answers or it does not. Long enough for a monitor election, short enough
# that a page waiting on it says so rather than hanging.
TIMEOUT = 10.0

# What `rbd du` is given instead, because it is a different kind of command.
# Every other call here asks a monitor a question and gets an answer; `du`
# walks the objects of every image in the pool and adds up what it finds. The
# SEAPATH Ceph setup turns exclusive-lock off, so no image has the fast-diff
# map that would spare that walk, and the upstream menu prints "Estimating
# backup volume, please wait" ahead of the same command for exactly this
# reason.
#
# So it is never on the path of a page being drawn. The Backup page asks for it
# when an operator presses the button, and this is the budget that reading is
# given.
DU_TIMEOUT = 600.0

# Run on a cluster member rather than here, and one image at a time. The walk
# is client side work, tens of CPU seconds over a whole pool, and this
# container holds half a CPU: the pool that answers in ten seconds at the
# member's shell took a minute here. Asked image by image, only the images a
# backup would export are walked at all, and a pool holding images nobody
# backs up stops paying for them.


def image_of(guest: str) -> str:
    """The RBD image holding a guest's system disk, and its metadata."""
    return f"{IMAGE_PREFIX}{guest}"


def export_volume(provisioned_bytes: int, rows: list[int]) -> int:
    """What exporting one image writes, at most, from its `rbd du` rows.

    Every block the image reads is allocated in exactly one row, the row of
    the snapshot it was last written before, so the sum is never short of what
    an export writes. It can be long: a block rewritten since a snapshot is
    counted in both rows, and a block discarded since one is counted in a row
    the image no longer reads. The provisioned size bounds both, because no
    export writes more than the disk holds.

    An exact figure is a `rbd diff --whole-object` per image, one walk of the
    head each. This bound costs nothing on top of the `du` already being paid
    for, and it errs on the side that matters when the question the operator
    is asking is whether the destination has room.
    """
    total = sum(rows)
    if provisioned_bytes:
        return min(total, provisioned_bytes)
    return total


class RbdUnavailable(Exception):
    """Ceph could not be asked, and the message says what it answered."""


class ImageUsage(BaseModel):
    """What one RBD image provisions, and what exporting it writes at most.

    `used_bytes` is a bound rather than a measurement, and `_export_volume`
    says why the rows `rbd du` answers cannot give an exact one.
    """

    image: str
    provisioned_bytes: int = 0
    used_bytes: int = 0


def parse_image_list(result: str) -> list[str]:
    """What `rbd ls --format json` answered: the names of the images."""
    try:
        document = json.loads(result or "[]")
    except ValueError as error:
        raise RbdUnavailable(
            f"rbd answered something that is not JSON: {error}"
        ) from error
    if not isinstance(document, list):
        raise RbdUnavailable("rbd ls answered something that is not a list.")
    return [str(name) for name in document]


def parse_disk_usage(result: str) -> list[ImageUsage]:
    """What `rbd du --format json` answered, one entry per image.

    One document per line, which is what asking image by image prints, and
    what asking for the whole pool prints too: a single line.

    The upstream `backup_du.py` parses the human readable table and converts
    `GiB` and `MiB` back into bytes by hand. This asks for JSON instead, which
    the same `rbd` has emitted since Nautilus, so the arithmetic the estimate
    rests on is Ceph's rather than a regular expression's.

    What that arithmetic is, is the thing to get right. `rbd du` answers a row
    per snapshot and a row for the image, and every row is a delta: Ceph walks
    each snapshot from the one before it, so the image's own row carries what
    was written since the latest snapshot and nothing older. An image
    snapshotted an hour ago and untouched since reports `0 B`, while a full
    backup exports it whole, because the blocks its snapshot holds are the
    blocks the image still reads. Reading that row on its own put a thirty
    gigabyte guest on the page as three hundred megabytes.

    So an image is worth its rows added up, bounded by what it provisions,
    which is `export_volume`. A qcow2 is sparse, so that is what crosses the
    network rather than the provisioned size.
    """
    images: list = []
    for line in result.splitlines():
        if not line.strip():
            continue
        try:
            document = json.loads(line)
        except ValueError as error:
            raise RbdUnavailable(
                f"rbd answered something that is not JSON: {error}"
            ) from error
        listed = document.get("images") if isinstance(document, dict) else None
        if not isinstance(listed, list):
            raise RbdUnavailable("rbd du answered without a list of images.")
        images.extend(listed)
    # A snapshot is a row of its own, carrying the image name and a `snapshot`
    # key, and the image's row is the one without it. Both are collected under
    # the image name: the rows are deltas, so the sum is what an export writes
    # and the image's row alone is what it appended since the latest snapshot.
    rows: dict[str, list[int]] = {}
    provisioned: dict[str, int] = {}
    for image in images:
        if not isinstance(image, dict) or not image.get("name"):
            continue
        name = str(image["name"])
        rows.setdefault(name, []).append(int(image.get("used_size") or 0))
        if not image.get("snapshot"):
            # The image's own row, which is the size it reads today. A
            # snapshot carries the size the disk had when it was taken, and a
            # disk that has been grown since makes the two differ.
            provisioned[name] = int(image.get("provisioned_size") or 0)
    return [
        ImageUsage(
            image=name,
            provisioned_bytes=provisioned.get(name, 0),
            used_bytes=export_volume(provisioned.get(name, 0), sizes),
        )
        for name, sizes in rows.items()
    ]


class RbdClient(Protocol):
    """The metadata of one image, listed and changed."""

    def list_metadata(self, image: str) -> dict[str, str]: ...

    def set_metadata(self, image: str, key: str, value: str) -> None: ...

    def remove_metadata(self, image: str, key: str) -> None: ...

    def list_groups(self) -> list[str]: ...


class CommandRbdClient:
    """`rbd image-meta`, run against the Ceph configuration the quadlet mounts."""

    def __init__(self, runner: CommandRunner | None = None, pool: str = POOL) -> None:
        self._runner = runner or SubprocessRunner()
        self._pool = pool

    def list_metadata(self, image: str) -> dict[str, str]:
        result = self._run(["image-meta", "list", image, "--format", "json"])
        try:
            document = json.loads(result or "{}")
        except ValueError as error:
            raise RbdUnavailable(
                f"rbd answered something that is not JSON: {error}"
            ) from error
        if not isinstance(document, dict):
            raise RbdUnavailable("rbd answered something that is not a mapping.")
        return {str(key): str(value) for key, value in document.items()}

    def set_metadata(self, image: str, key: str, value: str) -> None:
        self._run(["image-meta", "set", image, key, value])
        logger.info("Set %s on %s", key, image)

    def remove_metadata(self, image: str, key: str) -> None:
        self._run(["image-meta", "remove", image, key])
        logger.info("Removed %s from %s", key, image)

    def list_groups(self) -> list[str]:
        """The guests Ceph holds, whatever Pacemaker is doing with them.

        `vm_manager` creates one RBD group per guest and names it after the
        guest, and its own `status` answers `Undefined` exactly when that group
        is missing. So the group is what separates a guest taken out of the
        cluster, which `enable` brings back, from one that was never deployed.
        """
        result = self._run(["group", "list", "--format", "json"])
        try:
            document = json.loads(result or "[]")
        except ValueError as error:
            raise RbdUnavailable(
                f"rbd answered something that is not JSON: {error}"
            ) from error
        if not isinstance(document, list):
            raise RbdUnavailable("rbd answered something that is not a list.")
        return [str(name) for name in document]

    def _run(self, arguments: list[str], timeout: float = TIMEOUT) -> str:
        result = self._runner.run(
            ["rbd", "-p", self._pool, *arguments], timeout=timeout
        )
        if not result.ok:
            # The operator reads this, so it carries what Ceph said rather than
            # a return code. A missing binary and an unreachable monitor look
            # nothing alike and are repaired differently.
            reason = (result.stderr or result.stdout).strip() or "no reason given"
            raise RbdUnavailable(reason)
        return result.stdout
