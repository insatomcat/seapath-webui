# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The quadlet and the image, checked for what a first deployment got wrong.

Nothing here can be caught by running the service: it is about what the
container is handed before Python starts. Each test corresponds to something
that had to be done by hand, or did not work, on a real machine.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.runs import catalogue

_ROOT = Path(__file__).resolve().parent.parent
# Unfolded, because systemd continues a line with a trailing backslash and the
# directories are created by one command spread over three lines.
_QUADLET = (_ROOT / "seapath-webui.container").read_text().replace("\\\n", " ")
_DOCKERFILE = (_ROOT / "Dockerfile").read_text()

_VOLUMES = [
    line.split("=", 1)[1]
    for line in _QUADLET.splitlines()
    if line.startswith("Volume=")
]
_SOURCES = {volume.split(":", 1)[0] for volume in _VOLUMES}
_PRE_START = " ".join(
    line for line in _QUADLET.splitlines() if line.startswith("ExecStartPre=")
)


@pytest.mark.parametrize(
    "directory",
    [
        # The service's own state, needed by hand on the first real deployment.
        "/etc/seapath/webui",
        "/etc/seapath/inventory",
        "/var/lib/seapath-webui",
        # Absent from a machine that has never converged, and a missing bind
        # mount source is a container that does not start.
        "/etc/corosync",
        "/etc/ceph",
        # Absent from a machine that never installed tuned. Created by a line
        # of its own, which the unit is allowed to fail on, so the assertion
        # below is about the path appearing at all.
        "/usr/lib/tuned",
    ],
)
def test_a_mount_source_that_may_be_absent_is_created_by_the_unit(
    directory: str,
) -> None:
    # Dropping the quadlet on a machine and starting the unit has to be enough.
    assert directory in _PRE_START
    assert directory in _SOURCES


@pytest.mark.parametrize(
    "absent",
    [
        # The bus and the private socket, which is what `systemctl` needs. Two
        # deployments were spent making that route work from a container, and
        # the reading it served is one prometheus-node-exporter already
        # publishes on every node.
        "/run/systemd",
        "/run/systemd/system",
        "/run/dbus",
        # The journal, and the machine-id journalctl needs to find it.
        "/var/log",
        "/run/log",
        "/etc/machine-id",
        # The tuned daemon's runtime directory, which is the profile it is
        # running. The real time page reads the profile that was *configured*,
        # out of the host's /etc that PAM already brought in, so neither of
        # these is needed for it. See test_the_tuned_profile_is_read_through...
        "/etc/tuned",
        "/run/tuned",
        "/var/lib/pacemaker",
    ],
)
def test_the_container_is_given_no_route_to_the_live_state(absent: str) -> None:
    # Live state is the exporter's job. Bringing one of these back is a design
    # decision, not a convenience, so it fails here first. See
    # docs/deployment.md.
    assert absent not in _SOURCES
    assert absent not in _PRE_START


def test_the_persistent_journal_is_never_created_by_this_service() -> None:
    # Creating /var/log/journal is precisely what switches journald from a
    # volatile journal to a persistent one. Changing how the machine logs is
    # not a side effect this service may have, and it no longer reads the
    # journal at all.
    assert "/var/log/journal" not in _SOURCES
    assert "/var/log/journal" not in _PRE_START


def test_the_host_accounts_are_read_through_a_directory_not_three_files() -> None:
    # `usermod` and `passwd` rename a new file over the old one, so a bind
    # mount of the file pins the inode the container started with: an operator
    # added to seapath-admin stayed locked out until the service was restarted.
    for pinned in ("/etc/passwd", "/etc/group", "/etc/shadow"):
        assert pinned not in _SOURCES
        assert f"ln -sf /run/host/etc/{Path(pinned).name} {pinned}" in _DOCKERFILE
    assert "/etc:/run/host/etc:ro" in _VOLUMES


def test_the_ansible_account_home_is_never_created_by_the_unit() -> None:
    # The service does not create the account, and inventing a home directory
    # for a user nobody created is a second problem, not a recovery. A machine
    # missing it was not installed from the SEAPATH ISO.
    assert "/home/ansible/.ssh" in _SOURCES
    assert "/home/ansible" not in _PRE_START


def test_every_stage_names_one_base_image_by_digest() -> None:
    # `python:3.11-slim` moves under a rebuild of the same Python, so two
    # builds of one commit here could carry different interpreters and
    # different Debian bases with nothing in the image to show it. The three
    # stages also have to agree: the venv the builder makes is copied into the
    # final stage and runs against its interpreter.
    stages = re.findall(r"^FROM (\S+)", _DOCKERFILE, re.MULTILINE)

    assert len(stages) == 3
    for stage in stages:
        assert "@sha256:" in stage, stage
    assert len({stage.split("@", 1)[1] for stage in stages}) == 1


def test_the_venv_the_image_ships_is_built_by_named_versions() -> None:
    # pip, setuptools and wheel end up in that venv, and `--upgrade` with no
    # version installs whatever PyPI serves on the day of the build.
    assert "pip==" in _DOCKERFILE
    assert "setuptools==" in _DOCKERFILE
    assert "wheel==" in _DOCKERFILE


def test_the_playbook_engine_is_pinned_exactly() -> None:
    # The image runs the upstream playbooks, and the version of ansible-core
    # they are interpreted by is part of what a machine reports about itself.
    # The series is upstream's choice, and the exact version is this build's.
    requirements = (_ROOT / "requirements.txt").read_text()

    assert re.search(r"^ansible-core==2\.16\.\d+$", requirements, re.MULTILINE)


def test_the_controller_dependencies_are_all_in_one_file() -> None:
    # A service deployed from a source checkout installs requirements.txt and
    # nothing else. netaddr used to be a separate pip install in two Dockerfile
    # stages, so the image had it and a checkout did not, and
    # seapath_setup_network failed on the controller with no obvious cause.
    requirements = (_ROOT / "requirements.txt").read_text()
    dockerfile = (_ROOT / "Dockerfile").read_text()

    assert "netaddr==" in requirements
    assert "pip install --no-cache-dir netaddr" not in dockerfile

    # jmespath is the same kind of dependency, pulled in by the json_query
    # filter roles/cephadm uses to read the ceph-volume inventory.
    assert "jmespath==" in requirements
    assert "pip install --no-cache-dir jmespath" not in dockerfile


def test_the_package_the_seed_precondition_names_is_the_one_installed() -> None:
    # The precondition tells an operator which package is missing when a guest
    # asking for a cloud-init seed cannot be deployed. The name is in the
    # sentence, in this image and on a control machine, so the three have to be
    # the same string: a sentence naming a package the image never installs is
    # worse than no sentence.
    assert f"\n        {catalogue.SEED_PACKAGE} \\\n" in _DOCKERFILE
    assert catalogue.SEED_TOOL in _DOCKERFILE


def test_the_listen_socket_is_never_the_wildcard() -> None:
    # A hypervisor also sits on the networks carrying sampled values and the
    # storage traffic, and this UI has no business answering on those. The
    # quadlet ships the setting active so a fresh ISO resolves the
    # administration address instead of falling back to every address.
    setting = "Environment=SEAPATH_WEBUI_BIND_ADDRESS="
    active = [line for line in _QUADLET.splitlines() if line.startswith(setting)]
    assert active == [setting + "auto"]


def test_the_image_reference_is_pinned_to_this_version() -> None:
    # `latest` on a substation hypervisor means the machine cannot say which
    # code is answering on it, and a run identified by "inventory commit,
    # collection version" is only half an answer if the service itself is
    # unnamed. Releasing is then: bump __version__, build, install the quadlet.
    from app import __version__

    references = [
        line.split("=", 1)[1]
        for line in _QUADLET.splitlines()
        if line.startswith("Image=")
    ]
    assert len(references) == 1
    repository, _, tag = references[0].rpartition(":")
    assert repository and tag != "latest"
    assert tag == __version__

    # And the build publishes that tag, without it being written twice.
    buildpush = (_ROOT / "buildpush.sh").read_text()
    assert "app/__init__.py" in buildpush


def test_the_image_says_what_it_is_in_its_labels() -> None:
    # A machine has to recognise its own old versions in order to remove them,
    # and a pull that moves a floating tag leaves the image it replaced with no
    # name at all. The title label survives that untagging, so it is what the
    # retention step of seapath_webui matches on. Without it, an old
    # image is indistinguishable from any other service's leftovers and the
    # only safe action is to keep it forever.
    assert 'org.opencontainers.image.title="seapath-webui"' in _DOCKERFILE
    assert "ARG VERSION=unknown" in _DOCKERFILE
    assert 'org.opencontainers.image.version="${VERSION}"' in _DOCKERFILE

    # The version reaches the label only if every build path passes it. Both
    # of them are here, because a label filled on a laptop and empty in CI is
    # worse than no label: it reads as a version and names the wrong one.
    buildpush = (_ROOT / "buildpush.sh").read_text()
    workflow = (_ROOT / ".github/workflows/image.yml").read_text()
    assert '--build-arg "VERSION=${VERSION}"' in buildpush
    # CI builds twice, once to smoke test and once to push from the cache, and
    # the pushed image is the one whose label a machine reads.
    assert "VERSION=${{ steps.version.outputs.version }}" in workflow
    assert "VERSION=${{ needs.image.outputs.version }}" in workflow


def test_the_site_collection_rides_in_the_state_volume() -> None:
    # A collection installed on the node has to reach the container, and the
    # cheapest way to reach it is to need no new mount at all. D23 puts it
    # under the state volume for exactly that reason, so the day the installer
    # lands there is nothing to add to the quadlet and nothing new to review.
    from app.core.settings import Settings

    site = Settings().site_collections_dir
    assert str(site) not in _SOURCES
    assert any(
        site.is_relative_to(Path(source)) for source in _SOURCES
    ), f"{site} is under no mount the quadlet gives the container"


def test_the_tuned_profile_is_read_through_the_mount_that_is_already_there() -> None:
    """The profile name costs the container no host surface of its own.

    The reading answers what the machine *is*: the profile
    `configure_hypervisor` selected, the preemption the kernel was built with,
    the pages that were reserved. The name comes from the host's /etc that PAM
    already needs, and the test above still refuses /etc/tuned and /run/tuned
    as mounts of their own: those two are the daemon's live state, which the
    exporter answers for.

    The latency measurement adds nothing either: cyclictest runs on the target
    over SSH, through an Ansible run, so this container never needs the real
    time privileges it would take to measure from the inside.
    """
    assert "/etc:/run/host/etc:ro" in _VOLUMES
    assert "SEAPATH_WEBUI_HOST_ETC_ROOT" not in _QUADLET


def test_the_profiles_the_distribution_ships_are_visible_to_the_reader() -> None:
    """Whether the selected profile exists is the half that needed a mount.

    `configure_hypervisor` writes its profile under /etc/tuned/profiles, which
    the mount above carries, and a profile shipped by the distribution lives
    under /usr/lib/tuned. Without it the container searched its own /usr, where
    tuned is not installed, and reported a tuned machine as untuned. It is read
    only and it holds profiles, never the daemon's state.
    """
    assert "/usr/lib/tuned:/usr/lib/tuned:ro" in _VOLUMES


def test_the_container_never_asks_for_the_privileges_a_measurement_needs() -> None:
    # rtperfui measured from inside its own container and paid for it with
    # `--privileged`, CAP_SYS_NICE and `rtprio=99`. This one keeps its Nice and
    # its CPUQuota, and sends the measurement out over SSH instead. A machine
    # whose management UI competes with its real time guests has the problem
    # this whole design exists to avoid. See D24 in docs/decisions.md.
    for forbidden in ("--privileged", "CAP_SYS_NICE", "rtprio", "AddCapability"):
        assert forbidden not in _QUADLET
    assert "Nice=" in _QUADLET
    assert "CPUQuota=" in _QUADLET


def test_the_service_is_bounded_in_memory() -> None:
    """A leak here stops at this service, and the guests keep their memory.

    The bound is on the unit, so it covers the runs as well: `ansible-playbook`
    and its workers live in the same control group. It stays far above what a
    convergence takes, since reaching it kills a process in the middle of one.
    See D86 in docs/decisions.md.
    """
    service = _QUADLET.split("[Service]", 1)[1].split("[Install]", 1)[0]
    assert "\nMemoryMax=3G\n" in service


def test_reading_the_cluster_pool_costs_the_container_no_mount() -> None:
    """The pool comes over the network, from a port the cluster already serves.

    This is what makes D26 a smaller thing than the observation plane D13
    removed. `seapath-alloc` publishes the pool through the exporter every node
    runs, so this service asks for it on port 9100 rather than reading the
    textfile through a bind mount or the host's `/proc` through a namespace it
    may not have. Adding either back here is a design decision, so it fails
    here first.
    """
    for absent in ("/var/lib/prometheus", "/run/seapath", "/proc"):
        assert absent not in _SOURCES
        assert absent not in _PRE_START

    # The request needs the host network namespace, which the quadlet already
    # uses so the service answers on the administration address.
    assert "Network=host" in _QUADLET


def test_an_account_with_no_password_cannot_sign_in() -> None:
    # Under `nullok`, and `nullok_secure` which today's PAM reads as the same
    # word, pam_unix takes any password at all for an account that has none.
    # Checked against the PAM of the base image: root with an empty field in
    # /etc/shadow was an administrator for whoever typed one character.
    stack = (_ROOT / "packaging/pam/seapath-webui").read_text()
    rules = [line for line in stack.splitlines() if line and line[0] != "#"]

    assert any("pam_unix.so" in rule for rule in rules)
    assert not any("nullok" in rule for rule in rules)


def test_the_container_is_not_handed_libvirt() -> None:
    # Writing to that socket is being root on the hypervisor, and nothing here
    # opens it: what libvirt says comes from its exporter, and what changes a
    # guest is a run.
    assert not any("libvirt" in source for source in _SOURCES)


def test_the_service_can_stop_what_it_starts() -> None:
    # Under `crun`, which a Debian 13 node gets with podman, this option leaves
    # the container under two AppArmor labels at once, and the profile of the
    # containers then refuses every signal the service sends. A cancelled run
    # went on converging the machines. 0.3.255 to 0.3.267 carried it.
    options = [line.split("=")[0] for line in _QUADLET.splitlines()]
    assert "NoNewPrivileges" not in options


def test_no_dependency_is_shipped_that_nothing_uses() -> None:
    # It parses what a stranger sends before the login, and only a form
    # endpoint needs it. There is none.
    requirements = (_ROOT / "requirements.txt").read_text()

    assert "multipart" not in requirements


def test_the_cryptography_pin_is_past_its_known_flaws() -> None:
    requirements = (_ROOT / "requirements.txt").read_text()
    pinned = re.search(r"^cryptography==(\d+)\.", requirements, re.MULTILINE)

    # PYSEC-2026-3552 is the last of them, fixed in 50.0.0.
    assert pinned is not None and int(pinned.group(1)) >= 50
