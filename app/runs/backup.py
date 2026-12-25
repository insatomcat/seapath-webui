# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The backup acts, as the plays that call the scripts the role installed.

`seapath-ansible` ships a `backup_restore` role, and the prerequisites
playbooks of Debian and Oracle Linux install it on every machine they
configure. It backs up the two kinds of workload a cluster runs on Ceph: the
guests of `vm_manager` and the container workloads of
`deploy_containers_cluster`. What it puts in `/usr/local/bin` is five programs
and a menu over them: `backup_full.sh` exports the RBD images of every guest
and container workload as qcow2, with their metadata and the container images,
and rsyncs them to a backup server, `backup_inc.sh` exports RBD diffs against
the latest snapshot into the same directory, `restore_vm.sh` brings one guest
back from a chosen date, `restore_container.sh` one container workload, and
`backup_du.py` estimates what a full backup would weigh.
`backup-restore.sh` is a whiptail menu that asks for the arguments and calls
them.

This service calls the four programs and leaves the menu alone, because the
menu is the part that has no place here. It reads and writes
`/etc/backup-restore.conf`, and writing a file on a host is the one thing this
service does not do. The scripts themselves take every value as an argument,
which is the interface a port can stand on: a run built here names the local
directory, the remote server, the remote shell and the two filters on the
command line, so the run record carries the whole of what was asked for and
nothing on the machine had to be edited first. The values come from the
inventory, which is where a site's desired state lives, and
`app/services/backup.py` is what reads and writes them.

The shape is D30's, the one the runtime actions already use: a play generated
into the run's own staged tree, one or two tasks, `argv` so no shell parses a
value, and everything else the ordinary run path with the same lock, the same
event stream and the same record. Two things are worth stating about it.

**The confirmation is answered here, once, by the page.** Each script pauses on
a bare `read -r` before it deletes anything, which is the whiptail menu's
confirmation and an operator's last chance at a terminal. A task's standard
input is `/dev/null`, so the read would return at once and the script would
carry on having asked nobody: the prompt would be answered by accident. The
plays below answer it on purpose, with `stdin`, and the question it was asking
is asked by the window on the page, which names the machines and what is about
to be erased. That is where this service puts ceremony everywhere else.

**A backup holds the run lock for as long as it takes.** One run at a time per
cluster is what keeps two operators from converging the same machines at once,
and a full backup of a dozen guests and workloads is an hour of `qemu-img
convert` and rsync under that same lock. It is not carved out. A backup reads
every image of the pool and pushes the result off the cluster, which is exactly
the kind of act that should not overlap a convergence, and an operator who
needs the cluster back has Cancel on the run.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

import yaml

from app.cluster.rbd import POOL
from app.runs.catalogue import (
    COLLECTION,
    COLLECTION_PLAYBOOKS,
    PlaybookEntry,
    Precondition,
    Preview,
    Reboots,
)

# The recorded playbook name, as `actions.py` records its own. Deliberately not
# `seapath.ansible.*`: the play was written here. What it calls belongs to the
# collection, and the command line in the record says so.
GENERATOR = "seapath-webui"

# The role whose files these are. Absent from the installed collection, the
# scripts are on no machine and every act below would fail on the first task.
ROLE = "backup_restore"

# Where the role's `synchronize` puts them.
SCRIPTS = "/usr/local/bin"

# The script a container restore calls, which the role gained after the
# others: a collection older than it would launch a run that fails on a file
# the machines do not have.
CONTAINER_RESTORE = "restore_container.sh"

# What deploys a container workload the inventory did not declare, imported
# after the restore in the same run: the workload is declared again from the
# definition its backup holds, and has nothing running until this does.
WORKLOAD_PLAYBOOK = "deploy_containers_cluster"
WORKLOAD_TARGETS = "cluster_machines:&hypervisors"

# What answers the `read -r` each script pauses on. A newline, which is what an
# operator types at that prompt.
CONFIRMATION = "\n"


class BackupAction(str, Enum):
    FULL = "full"
    INCREMENTAL = "incremental"
    RESTORE = "restore"
    RESTORE_CONTAINER = "restore_container"


@dataclass(frozen=True)
class BackupTarget:
    """Everything the scripts are told, in the words the conf file uses.

    The names are `/etc/backup-restore.conf`'s own, prefixed in the inventory
    with `backup_restore_`, so the two descriptions of one site's backup can be read
    side by side. `app/services/backup.py` is what refuses a value before it
    gets here: a `local_dir` without its trailing slash makes `backup_full.sh`
    remove `/var/lib/seapath-backup*` rather than the contents of a directory,
    and that check belongs where the sentence explaining it can be written.
    """

    local_dir: str = ""
    local_tmp_dir: str = ""
    remote_serv: str = ""
    remote_dir: str = ""
    remote_shell: str = "ssh"
    include_vm: str = ".*"
    exclude_vm: str = ""

    @property
    def destination(self) -> str:
        """`<server>:<directory>`, which is the one argument the scripts take.

        They pass it to rsync as it stands, and `restore_vm.sh` glues the date
        directory onto it, which is why the directory keeps its trailing
        slash.
        """
        return f"{self.remote_serv}:{self.remote_dir}"

    @property
    def shell_argv(self) -> list[str]:
        """The remote shell as a command line.

        `ssh`, or `ssh` with the options a site needs. The scripts hand it to
        `rsync -e` and expand it unquoted, so it is several words there and it
        is several arguments here.
        """
        return shlex.split(self.remote_shell or "ssh")


# What each act is called, and what an operator has to be told before it runs.
# The sentences are long because they are the confirmation: an apply on these
# machines restarts services under running VMs, and a restore recreates a guest
# over the one that is there.
_TITLES = {
    BackupAction.FULL: "Back up every guest and container workload, in full",
    BackupAction.INCREMENTAL: "Back up what changed since the last full backup",
    BackupAction.RESTORE: "Restore {name} from {date}",
    BackupAction.RESTORE_CONTAINER: "Restore the state of {name} from {date}",
}

_DISRUPTIONS = {
    BackupAction.FULL: (
        "Exports from Ceph the disks of every selected guest and the RBD image "
        "of every selected container workload, with their metadata, saves the "
        "container images the workloads run, and sends it all to the backup "
        "server. On a guest's image it runs `rbd sparsify`, then removes every "
        "snapshot the image carries with `rbd snap purge`; on a workload's it "
        "removes only the snapshots of previous backups, keeping the ones "
        "taken before a new version. It then takes the base snapshot this "
        "backup and the incremental ones after it are made against. The "
        "guests and the workloads keep running throughout, and the deleted "
        "snapshots do not come back: an incremental backup taken against one "
        "of them can no longer be applied. It also empties the staging "
        "directory on the machine before it starts, which is where the "
        "previous full backup was kept. Expect an hour or more, and the "
        "cluster takes no other run until it ends."
    ),
    BackupAction.INCREMENTAL: (
        "Exports what each image changed since its latest snapshot, as an RBD "
        "diff beside the full backup it belongs to, and sends the directory to "
        "the backup server again, with the metadata of every guest and "
        "workload and the container images a new version brought. The guests "
        "and the workloads keep running. A disk or a workload added since the "
        "last full backup has no snapshot to diff against: it is skipped "
        "with a warning in the log and stays out of every incremental backup "
        "until a new full one is made."
    ),
    BackupAction.RESTORE: (
        "Recreates the guest from the backup and starts it. `vm-mgr create "
        "--force` replaces whatever is there under that name: the disks the "
        "guest has now, the Pacemaker resource and the metadata on its image "
        "are all overwritten by what the backup carries, and the data written "
        "since the chosen date is gone. The staging directory on the machine "
        "is emptied first. Restore over a guest that is running, and the "
        "running one is destroyed."
    ),
    BackupAction.RESTORE_CONTAINER: (
        "Stops the container workload, puts its RBD image aside as "
        "`<name>.<date>-restore`, recreates the image from the backup up to "
        "the chosen date, and starts the workload again unless it was stopped "
        "before. What the workload wrote since that date is on the image put "
        "aside, not on the one it restarts with. Its quadlets, images and "
        "configuration are not touched: it runs the version the inventory "
        "gives it, on the state the backup holds. The staging directory on the "
        "machine is emptied first."
    ),
}


# A workload the inventory does not declare: its entry and files are
# committed from the definition the backup holds, and the run deploys it once
# its state and its images are back.
_REDEPLOY_TITLE = "Restore {name} from {date} and deploy it again"
_REDEPLOY_DISRUPTION = (
    "{name} is declared again from the backup: its entry and the files it "
    "named, as they were on the chosen date, are committed to the inventory. "
    "The run recreates its RBD image from the backup up to that date, brings "
    "back the image archives the artefacts lack from the images the backup "
    f"saved, then runs {WORKLOAD_PLAYBOOK}, which puts its images and "
    "quadlets on every hypervisor, creates its Pacemaker resource on the "
    "restored image and starts it. A workload already running is not "
    "restarted. The restore staging directory on the machine is emptied "
    "first, and a restore that fails stops the run before anything is "
    "deployed."
)


def image_file(image: str) -> str:
    """The file `backup_full.sh` saves a container image to, under images/."""
    return re.sub(r"[/:@]", "_", image) + ".tar"


def ships_container_restore(collections_path: Path) -> bool:
    """Whether the installed collection's role carries `restore_container.sh`."""
    return (
        Path(collections_path)
        .joinpath(*COLLECTION_PLAYBOOKS[:-1], "roles", ROLE, "files", "scripts")
        .joinpath(CONTAINER_RESTORE)
        .is_file()
    )


def record(action: BackupAction) -> str:
    """What the run is filed under, which is also the generated play's name."""
    return f"backup_{action.value}"


def entry(
    action: BackupAction,
    name: str = "",
    date: str = "",
    host: str = "",
    deploy: bool = False,
) -> PlaybookEntry:
    """The catalogue shape of one backup act.

    Never in the catalogue and never offered on the Deployment page, for the
    reason `actions.entry` gives: these name a directory on a backup server
    rather than a machine of the inventory, and a run that plays every machine
    is a different act. What the shape is for is the preconditions, the lock
    and the record, which a backup wants exactly as a convergence does.
    """
    identifier = record(action)
    title = (_REDEPLOY_TITLE if deploy else _TITLES[action]).format(
        name=name, date=_readable(date)
    )
    requires = [
        Precondition.INVENTORY_VALID,
        Precondition.SELF_TRUST,
        # The backup tool works on RBD images, and there are none outside a
        # cluster: `backup_full.sh` opens with `rbd list`. The role's own
        # README says cluster mode only.
        Precondition.CLUSTER,
    ]
    if deploy:
        # What the deployment it imports requires beside the above: every
        # hypervisor receives the workload's files.
        requires.append(Precondition.PEER_REACHABLE)
    return PlaybookEntry(
        id=identifier,
        playbook=f"{GENERATOR}.{identifier}",
        title=title,
        targets=[host, WORKLOAD_TARGETS] if deploy else [host],
        # There is nothing to preview. The play runs a shell script, and what
        # it does is what the script does.
        preview=Preview.NONE,
        reboots=Reboots.NO,
        disruption=(
            _REDEPLOY_DISRUPTION.format(name=name) if deploy else _DISRUPTIONS[action]
        ),
        requires=requires,
        reviewed=True,
    )


def play(
    action: BackupAction,
    target: BackupTarget,
    host: str,
    name: str = "",
    full_date: str = "",
    incremental_date: str = "",
    deploy: bool = False,
    archives: dict[str, str] | None = None,
) -> str:
    """The play, as YAML.

    Dumped rather than templated, so no value a form carried can become YAML of
    its own. Every one of them has been checked by the service before it gets
    here, and this is the second lock on the same door.

    With `deploy`, the upstream deployment of the container workloads follows
    the restore, imported as it stands. The restore plays one member, and a
    failure there has to end the run rather than let the deployment go on
    over the others with an image that never came back: `any_errors_fatal`.

    `archives` maps the `archive` an entry names, as it names it, to the
    container image the backup saved for it. Each is pulled from the restore
    staging directory into the run's own tree, where the deployment reads it
    and where `BackupService` takes it into the artefacts afterwards.
    """
    restore: dict[str, Any] = {
        "name": entry(action, name, incremental_date or full_date).title,
        # The scripts read the pool from one member and answer for all of
        # it. Which one is named rather than left to
        # `groups['cluster_machines'][0]`, because that member is also where
        # the staging directory has to have room and where the key to the
        # backup server has to work, and the page says which one it is.
        "hosts": host,
        "gather_facts": False,
        "become": True,
        "tasks": _tasks(action, target, name, full_date, incremental_date),
    }
    # rsync rather than `fetch`: under `become`, `fetch` reads the file with
    # `slurp`, the whole of it base64 in one JSON answer, which took 155 s for
    # an archive of 134 MB. rsync compresses it on the way. The node's side
    # reads a staging directory only root reads, through `sudo`, and the
    # controller's side writes into the run's own tree as the service: the
    # module would otherwise run the local rsync under `become`.
    for archive, image in sorted((archives or {}).items()):
        restore["tasks"].append(
            {
                "name": f"Bring back {archive} from the backup",
                "become": False,
                "ansible.posix.synchronize": {
                    "mode": "pull",
                    "src": f"{target.local_tmp_dir}images/{image_file(image)}",
                    "dest": "{{ playbook_dir }}/" + archive,
                    "archive": False,
                    "compress": True,
                    "rsync_path": "sudo -n rsync",
                    "use_ssh_args": True,
                },
            }
        )
    document: list[dict] = [restore]
    if deploy:
        restore["any_errors_fatal"] = True
        document.append({"import_playbook": f"{COLLECTION}.{WORKLOAD_PLAYBOOK}"})
    return yaml.safe_dump(document, sort_keys=False, default_flow_style=False)


def _tasks(
    action: BackupAction,
    target: BackupTarget,
    name: str,
    full_date: str,
    incremental_date: str,
) -> list[dict]:
    if action in (BackupAction.RESTORE, BackupAction.RESTORE_CONTAINER):
        script = (
            "restore_vm.sh" if action is BackupAction.RESTORE else CONTAINER_RESTORE
        )
        argv = [
            f"{SCRIPTS}/{script}",
            target.local_tmp_dir,
            target.remote_shell,
            target.destination,
            full_date,
            name,
            incremental_date,
        ]
    else:
        script = "backup_full.sh" if action is BackupAction.FULL else "backup_inc.sh"
        argv = [
            f"{SCRIPTS}/{script}",
            target.local_dir,
            target.remote_shell,
            target.destination,
            target.include_vm,
            # The script matches it with `grep -E -v`, and an empty pattern
            # there excludes everything. The menu's own default is a name no
            # guest or workload has, and this keeps it rather than inventing another.
            target.exclude_vm or _NOTHING,
        ]
    return [
        {
            "name": entry(action, name, incremental_date or full_date).title,
            "ansible.builtin.command": {
                "argv": argv,
                # The `read -r` the script pauses on, answered here rather than
                # by the empty standard input a task would otherwise have. The
                # question it asks was asked by the window on the page.
                "stdin": CONFIRMATION,
            },
            # It writes to Ceph and to the backup server whatever the state
            # was, so there is nothing here for Ansible to call unchanged.
            "changed_when": True,
        }
    ]


# What a restore reads of one date of a workload: the metadata
# `backup_full.sh` exported, `rbd image-meta list --format json`, which holds
# the definition `deploy_containers_cluster` records on the image.
def metadata_command(
    target: BackupTarget, full_date: str, name: str, date: str
) -> list[str]:
    """The exact command that reads it on the backup server."""
    shell = target.shell_argv
    path = f"{target.remote_dir}{full_date}/containers/{name}/{date}.json"
    return [
        shell[0],
        *_LISTING_SSH_OPTIONS,
        *shell[1:],
        target.remote_serv,
        "cat " + shlex.quote(path),
    ]


def metadata_shell_command(
    target: BackupTarget, full_date: str, name: str, date: str
) -> str:
    """The same thing as one string, for the shell of a cluster member."""
    return "sudo -n /bin/sh -c " + shlex.quote(
        shlex.join(metadata_command(target, full_date, name, date))
    )


# What `backup-restore.sh` puts in `exclude_vm` when a site has set nothing: a
# name no guest or workload has, because the pattern is matched with
# `grep -E -v` and an empty one would exclude all of them.
_NOTHING = "NonExistingGuestNameForDefault"

# What the backup server is asked, in one POSIX shell command. The directory
# layout is the scripts' own: one directory per full backup, named for the
# minute it started, holding the qcow2 of every image, the libvirt XML and the
# metadata of each guest, and the diffs of the incremental backups made since.
#
# The container workloads sit one level further down, in
# `containers/<name>/`, where nothing matches the patterns a guest's restore
# downloads with.
#
# It prints one line per file rather than a recursive listing, because that is
# what a remote shell can be relied on to have: `find -printf` is GNU's, and a
# backup server is whatever the site already had.
_LISTING_SCRIPT = (
    "cd {directory} || exit 1; "
    "for d in */; do "
    '[ -d "$d" ] || continue; '
    "printf 'dir %s\\n' \"${{d%/}}\"; "
    'for f in "$d"* "$d"containers/*/*; do '
    '[ -f "$f" ] || continue; '
    "printf 'file %s\\n' \"$f\"; "
    "done; "
    "done"
)

# What the second hop is given, whatever the site wrote in `remote_shell`.
#
# Neither is a preference. Without `BatchMode` a refused key or an unaccepted
# host key ends in a prompt on a connection with no terminal behind it, and the
# read sits there for good: that is what the first version of this did, and an
# operator watched a page say nothing. Without `ConnectTimeout` a backup server
# that has gone away costs whatever the operating system's TCP timeout is.
#
# They are added to the site's own `remote_shell` rather than replacing it, so
# the port and the options a site needs still apply, and they are added here
# alone: the backups themselves are pushed by the scripts with the shell the
# site wrote, unchanged.
_LISTING_SSH_OPTIONS = (
    "-o",
    "BatchMode=yes",
    "-o",
    "ConnectTimeout=10",
)


def listing_command(target: BackupTarget) -> list[str]:
    """The exact command that asks the backup server, which a test asserts."""
    shell = target.shell_argv
    return [
        shell[0],
        *_LISTING_SSH_OPTIONS,
        *shell[1:],
        target.remote_serv,
        _LISTING_SCRIPT.format(directory=shlex.quote(target.remote_dir)),
    ]


def listing_shell_command(target: BackupTarget) -> str:
    """The same thing as one string, for the shell of a cluster member.

    The member is reached over SSH and runs this as root, because the trust to
    the backup server is root's own key. `shlex.join` rather than a format
    string: every value in it has been checked, and this is the second lock on
    the same door.
    """
    return "sudo -n /bin/sh -c " + shlex.quote(shlex.join(listing_command(target)))


# What the member the backups run on is asked about its two staging
# directories: whether each one is there, and the file system that holds it or,
# for one that is not there yet, the file system it would be created on. One
# line of each per directory, so a directory on a volume of its own and one on
# the root file system read differently.
#
# `df -B1 --output` rather than `stat -f`, because the mount point is what an
# operator recognises and `stat -f` does not print it. The values have been
# checked against `_PATH` before they get here, and they are quoted all the
# same.
_STAGING_SCRIPT = (
    "for d in {directories}; do "
    'if [ -d "$d" ]; then s=present; else s=absent; fi; '
    'printf \'dir %s %s\\n\' "$s" "$d"; '
    'p="$d"; while [ ! -e "$p" ]; do p=$(dirname "$p"); done; '
    'df -B1 --output=target,size,avail "$p" | tail -n 1 | '
    "while read -r t z a; do "
    'printf \'df %s %s %s %s\\n\' "$d" "$t" "$z" "$a"; '
    "done; "
    "done; "
    "for m in {mountpoints}; do "
    'if mountpoint -q "$m"; then s=yes; else s=no; fi; '
    'printf \'mnt %s %s\\n\' "$s" "$m"; '
    "done; "
    "findmnt -rn -b -o SOURCE,TARGET,SIZE,AVAIL -t ext4,xfs,btrfs 2>/dev/null | "
    "while read -r s t z a; do "
    'printf \'fs %s %s %s %s\\n\' "$s" "$t" "$z" "$a"; '
    "done; "
    # Whether the role installed there backs up the container workloads,
    # asked here because it is the same machine and the same connection.
    "if [ -e {get_containers} ]; then echo 'tool {get_containers}'; fi"
)


def staging_shell_command(
    directories: list[str], mountpoints: list[str] | None = None
) -> str:
    """The reading of the staging directories, as one command for a member.

    Run as root, like the listing: the role creates both directories readable
    by root only, and the parents of one may be too.

    `mountpoints` are the local volumes the inventory declares on that member,
    each asked whether it is mounted. A staging directory moved under one that
    is not would be created on the file system below it, and the role would
    then refuse to mount over a directory that is not empty.

    Every ext4, xfs and btrfs file system mounted there is listed too, with
    the device it comes from and its room: a machine whose `/data` was made by
    hand already has the place a staging directory needs, and nothing has to
    be partitioned to use it. The device is what tells a local disk from an
    RBD image a guest or a quadlet mapped there.
    """
    script = _STAGING_SCRIPT.format(
        get_containers=GET_CONTAINERS,
        directories=" ".join(shlex.quote(item) for item in directories),
        mountpoints=" ".join(shlex.quote(item) for item in mountpoints or []),
    )
    return "sudo -n /bin/sh -c " + shlex.quote(script)


def images_shell_command() -> str:
    """`rbd ls`, as one command for the member the backups run on.

    Run as root, which is how the member's own shell reaches the Ceph admin
    keyring, and through `/bin/sh` like every command sent to a member: the
    ISO grants the `ansible` account `/bin/sh` and `rsync` without a password
    and nothing else, so `sudo -n rbd` is refused. A question for a monitor,
    answered at once.
    """
    return "sudo -n /bin/sh -c " + shlex.quote(
        shlex.join(["rbd", "-p", POOL, "ls", "--format", "json"])
    )


# What the scripts back up besides the guests: the RBD images of the container
# workloads, which `get_containers.py` recognises by the `seapath.images` key
# `deploy_containers_cluster` records on them. A role installed before it
# existed backs up no workload, and the answer is then rightly empty.
GET_CONTAINERS = f"{SCRIPTS}/get_containers.py"


# What the member answers in place of the workloads when it has no
# `get_containers.py`. A dash, which no workload name starts with.
NO_CONTAINER_TOOL = "-"


def containers_shell_command() -> str:
    """The workloads a backup would export, as one command for a member.

    The scripts' own answer, asked of the script they call, rather than read
    off the inventory: a workload removed from the inventory keeps its image
    unless the run was told to delete it, and the backups go on exporting it.
    A member without the script answers `NO_CONTAINER_TOOL`, which the page
    turns into the run that installs it.
    """
    return "sudo -n /bin/sh -c " + shlex.quote(
        f"if [ -e {GET_CONTAINERS} ]; then python3 {GET_CONTAINERS}; "
        f"else echo {NO_CONTAINER_TOOL}; fi"
    )


def du_shell_command(images: list[str]) -> str:
    """`rbd du` of each image a backup would export, as one command.

    One image at a time, each answer on its own line, so only the images the
    filters select are walked. The first image Ceph cannot measure stops the
    loop and fails the command, with what Ceph said: an estimate missing a
    guest is a ceiling that is not one.
    """
    script = (
        "for image in "
        + " ".join(shlex.quote(image) for image in images)
        + f'; do rbd -p {POOL} du --format json "$image" || exit 1; echo; done'
    )
    return "sudo -n /bin/sh -c " + shlex.quote(script)


def _readable(date: str) -> str:
    """`202203110836` as `2022-03-11 08:36`, which is what a title carries.

    The scripts name everything after the minute a backup started, and the menu
    reformats it for the same reason: twelve digits is a string an operator has
    to decode before deciding whether it is the right one.
    """
    if len(date) != 12 or not date.isdigit():
        return date
    return f"{date[0:4]}-{date[4:6]}-{date[6:8]} {date[8:10]}:{date[10:12]}"


__all__ = [
    "CONFIRMATION",
    "CONTAINER_RESTORE",
    "GENERATOR",
    "ROLE",
    "SCRIPTS",
    "BackupAction",
    "BackupTarget",
    "containers_shell_command",
    "image_file",
    "metadata_shell_command",
    "du_shell_command",
    "entry",
    "images_shell_command",
    "listing_command",
    "listing_shell_command",
    "play",
    "record",
    "ships_container_restore",
]
