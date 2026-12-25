# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Which version of this service the inventory asks for.

The other half of D23. The collection is a file a node can be handed; this
service is an image, and replacing it is a change to the machine, so it is a
variable and an apply. What is tested here is the part that belongs to a node:
saying what the inventory names, what answers, and whether the two agree.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import __version__
from app.runs import catalogue
from app.runs.fake import FakeRunAdapter
from app.runs.models import RunRecord, RunState
from app.runs.store import RunStore
from app.services.registry import FakeTagSource
from app.services.update import UpdateService

_INVENTORY = """
all:
  vars:
    seapath_webui_image: {image}
  hosts:
    seapath-machine:
      ansible_host: 192.168.200.125
      network_interface: eno1
"""


# The same file with the variable taken out, which is what a site that removed
# it has, and what every inventory written before the seed carried it has.
_INVENTORY_WITHOUT_IMAGE = """
all:
  hosts:
    seapath-machine:
      ansible_host: 192.168.200.125
      network_interface: eno1
"""


def _with_image(client: TestClient, image: str) -> None:
    response = client.put(
        "/api/v1/inventory/raw", json={"document": _INVENTORY.format(image=image)}
    )
    assert response.status_code == 200, response.text


def _interrupted(
    root, playbook_id: str, ends_with_reboot: str | None = None
) -> RunRecord:
    store = RunStore(root)
    record = RunRecord(
        id="20260904-abcdef",
        playbook=f"seapath.ansible.{playbook_id}",
        playbook_id=playbook_id,
        launched_by="admin",
        state=RunState.RUNNING,
        started_at=datetime.now(tz=UTC),
        ends_with_reboot=ends_with_reboot,
    )
    store.create(record)
    store.save(record)
    return store.reconcile()[0]


def test_the_seeded_machine_already_names_the_version_that_answers(
    signed_in: TestClient,
) -> None:
    # The ordinary state of a machine nobody has edited. The seed reads the
    # image from the quadlet the machine boots on and resolves the moving tag
    # the ISO installs to the version answering, so the inventory says which
    # code this node is meant to run without anybody typing it.
    body = signed_in.get("/api/v1/node/update").json()

    assert body["running"] == __version__
    assert body["wanted"] == __version__
    assert body["pending"] is False


def test_an_inventory_naming_no_image_asks_for_nothing(signed_in: TestClient) -> None:
    # Saying "up to date" here would be inventing an answer.
    response = signed_in.put(
        "/api/v1/inventory/raw", json={"document": _INVENTORY_WITHOUT_IMAGE}
    )
    assert response.status_code == 200, response.text

    body = signed_in.get("/api/v1/node/update").json()

    assert body["running"] == __version__
    assert body["wanted"] is None
    assert body["pending"] is False
    assert "seapath_webui_image" in body["reason"]


def test_the_image_the_inventory_names_is_read_for_this_machine(
    signed_in: TestClient,
) -> None:
    # Set once under `all`, which is how a fleet pins a version. The resolver
    # applies group variables before host variables, the way Ansible does.
    _with_image(signed_in, "docker.io/insatomcat/seapath-webui:9.9.9")

    body = signed_in.get("/api/v1/node/update").json()

    assert body["wanted"] == "9.9.9"
    assert body["pending"] is True
    assert body["behind"] is False
    assert body["image"] == "docker.io/insatomcat/seapath-webui:9.9.9"


def test_the_version_that_answers_and_the_one_asked_for_can_agree(
    signed_in: TestClient,
) -> None:
    _with_image(signed_in, f"docker.io/insatomcat/seapath-webui:{__version__}")

    body = signed_in.get("/api/v1/node/update").json()

    assert body["wanted"] == __version__
    assert body["pending"] is False


def test_an_inventory_naming_an_older_version_says_an_apply_goes_back(
    signed_in: TestClient,
) -> None:
    # The ISO installs a moving tag, the seed pins the version that answered at
    # first boot, and a later pull of that tag brings a newer one. Applying the
    # inventory then takes this service back, and the page must not offer that
    # as an update.
    _with_image(signed_in, "docker.io/insatomcat/seapath-webui:0.0.1")

    body = signed_in.get("/api/v1/node/update").json()

    assert body["wanted"] == "0.0.1"
    assert body["pending"] is True
    assert body["behind"] is True


@pytest.mark.parametrize(
    "image",
    [
        # A registry port is a colon as well, and the tag is the one after the
        # last slash.
        "registry.substation.local:5000/seapath-webui",
        # A digest carries no version to compare against.
        "docker.io/insatomcat/seapath-webui@sha256:" + "a" * 64,
    ],
)
def test_a_reference_with_no_readable_tag_says_so(
    signed_in: TestClient, image: str
) -> None:
    _with_image(signed_in, image)

    body = signed_in.get("/api/v1/node/update").json()

    assert body["wanted"] is None
    assert body["pending"] is False
    assert body["image"] == image


def test_reading_the_update_needs_a_session(client: TestClient) -> None:
    assert client.get("/api/v1/node/update").status_code == 401


def test_a_viewer_reads_it(signed_in_viewer: TestClient) -> None:
    # Which version is answering is a reading, like the rest of the node view.
    assert signed_in_viewer.get("/api/v1/node/update").status_code == 200


def test_the_catalogue_entry_that_applies_it_says_what_it_costs() -> None:
    # The run that replaces this service is recorded by the service being
    # replaced, so it ends without a final status. The entry says so before an
    # operator confirms, rather than after.
    entry = catalogue.get("seapath_setup_seapath_webui")

    assert entry is not None
    assert entry.restarts_service is True
    assert "without a final status" in entry.disruption
    assert "seapath_webui_image" in entry.notes


def test_a_run_that_replaced_this_service_is_reported_as_that(tmp_path) -> None:
    recovered = _interrupted(tmp_path / "runs", "seapath_setup_seapath_webui")

    assert recovered.state is RunState.INTERRUPTED
    assert "That is what applying it looks like" in recovered.message


def test_a_run_recorded_before_the_playbook_was_renamed_is_still_recognised(
    tmp_path,
) -> None:
    recovered = _interrupted(tmp_path / "runs", "seapath_setup_deploy_seapath_webui")

    assert "That is what applying it looks like" in recovered.message


def test_an_update_of_this_machine_cut_by_its_reboot_is_reported_as_that(
    tmp_path,
) -> None:
    recovered = _interrupted(
        tmp_path / "runs", "seapath_update_debian", ends_with_reboot="seapath-machine"
    )

    assert recovered.state is RunState.INTERRUPTED
    assert "as it was meant to" in recovered.message
    assert "Do not relaunch it" in recovered.message
    assert "relaunchable" not in recovered.message


def test_an_update_of_other_machines_cut_short_still_says_relaunch(tmp_path) -> None:
    recovered = _interrupted(tmp_path / "runs", "seapath_update_debian")

    assert "relaunchable" in recovered.message


def test_any_other_run_that_never_came_back_still_says_relaunch(tmp_path) -> None:
    recovered = _interrupted(tmp_path / "runs", "seapath_setup_main")

    assert recovered.state is RunState.INTERRUPTED
    assert "relaunchable" in recovered.message


# Two machines naming two repositories, which is the case that decides what a
# pin may touch: a site mirroring the image on its own registry keeps its
# mirror, and only the tag moves.
_TWO_MACHINES = """
all:
  hosts:
    seapath-machine:
      ansible_host: 192.168.200.125
      network_interface: eno1
      seapath_webui_image: docker.io/insatomcat/seapath-webui:0.3.0
    seapath-second:
      ansible_host: 192.168.200.126
      network_interface: eno1
      seapath_webui_image: registry.substation.local:5000/seapath-webui:0.3.0
cluster_machines:
  hosts:
    seapath-machine:
    seapath-second:
"""


def _with_document(client: TestClient, document: str) -> None:
    response = client.put("/api/v1/inventory/raw", json={"document": document})
    assert response.status_code == 200, response.text


def _image_of(client: TestClient, machine: str) -> str:
    payload = client.get("/api/v1/inventory").json()
    return payload["inventory"]["hosts"][machine]["extra"]["seapath_webui_image"]


def test_the_registry_is_asked_about_the_repository_the_inventory_names(
    signed_in: TestClient, tag_source: FakeTagSource
) -> None:
    # The repository comes from the inventory, because a site builds and hosts
    # its own image. "Is there a newer one" is a question about the repository
    # the machines actually pull from.
    _with_image(signed_in, "registry.substation.local:5000/seapath-webui:0.3.0")
    tag_source.tags_returned = ["latest", "0.3.0", "0.4.0"]

    body = signed_in.get("/api/v1/node/update/latest").json()

    assert tag_source.asked == ["registry.substation.local:5000/seapath-webui"]
    assert body["repository"] == "registry.substation.local:5000/seapath-webui"
    assert body["latest"] == "0.4.0"
    assert body["pinned"] == "0.3.0"
    assert body["newer"] is True


def test_versions_are_compared_as_numbers_and_not_as_text(
    signed_in: TestClient, tag_source: FakeTagSource
) -> None:
    _with_image(signed_in, "docker.io/insatomcat/seapath-webui:0.3.9")
    tag_source.tags_returned = ["0.3.9", "0.3.10"]

    assert signed_in.get("/api/v1/node/update/latest").json()["latest"] == "0.3.10"


def test_a_version_below_the_one_answering_is_never_offered_as_newer(
    signed_in: TestClient, tag_source: FakeTagSource
) -> None:
    # A mirror that lags behind the image this machine pulled holds versions
    # above the pinned one and below the one running. Pinning one of them
    # would go back as surely as applying the inventory would.
    _with_image(signed_in, "docker.io/insatomcat/seapath-webui:0.0.1")
    tag_source.tags_returned = ["0.0.1", "0.0.2"]

    body = signed_in.get("/api/v1/node/update/latest").json()

    assert body["latest"] == "0.0.2"
    assert body["pinned"] == "0.0.1"
    assert body["newer"] is False


def test_a_moving_tag_is_never_offered_as_a_version(
    signed_in: TestClient, tag_source: FakeTagSource
) -> None:
    # `latest` is in every repository and names no version. Pinning a machine
    # to it is what the seed already refuses to do.
    _with_image(signed_in, "docker.io/insatomcat/seapath-webui:0.3.0")
    tag_source.tags_returned = ["latest", "stable", "main"]

    body = signed_in.get("/api/v1/node/update/latest").json()

    assert body["latest"] is None
    assert body["newer"] is False
    assert "no tag naming a version" in body["reason"]


def test_a_registry_that_cannot_be_reached_says_so_and_breaks_nothing(
    signed_in: TestClient, tag_source: FakeTagSource
) -> None:
    # A substation hypervisor may have no route off its administration
    # network. That deployment is supported, and this page keeps working.
    _with_image(signed_in, "docker.io/insatomcat/seapath-webui:0.3.0")
    tag_source.failure = "registry-1.docker.io could not be reached: timed out."

    response = signed_in.get("/api/v1/node/update/latest")

    assert response.status_code == 200
    assert response.json()["reason"] == tag_source.failure
    assert response.json()["newer"] is False


_PROXIED = """
all:
  vars:
    seapath_webui_image: docker.io/insatomcat/seapath-webui:0.3.0
    seapath_webui_http_proxy: http://10.0.0.1:3128
  hosts:
    seapath-machine:
      ansible_host: 192.168.200.125
      network_interface: eno1
"""


def test_a_proxy_saved_and_never_applied_is_named_when_the_registry_fails(
    signed_in: TestClient, tag_source: FakeTagSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Saving the variable reaches no container: the quadlet carries the proxy
    # once the role has run. Until then the registry fails exactly as it did
    # before the proxy was written, and the operator who just wrote it needs
    # to hear why.
    monkeypatch.delenv("https_proxy", raising=False)
    _with_document(signed_in, _PROXIED)
    tag_source.failure = "registry-1.docker.io could not be reached: timed out."

    reason = signed_in.get("/api/v1/node/update/latest").json()["reason"]

    assert reason.startswith(tag_source.failure + " ")
    assert "seapath_webui_http_proxy" in reason
    assert "seapath_setup_seapath_webui" in reason
    assert "10.0.0.1" not in reason


def test_a_proxy_the_container_runs_with_adds_nothing_to_the_failure(
    signed_in: TestClient, tag_source: FakeTagSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("https_proxy", "http://10.0.0.1:3128")
    _with_document(signed_in, _PROXIED)
    tag_source.failure = "registry-1.docker.io could not be reached: timed out."

    reason = signed_in.get("/api/v1/node/update/latest").json()["reason"]

    assert reason == tag_source.failure


def test_an_image_pinned_by_digest_has_no_repository_to_ask_about(
    signed_in: TestClient, tag_source: FakeTagSource
) -> None:
    _with_image(signed_in, "docker.io/insatomcat/seapath-webui@sha256:" + "a" * 64)

    body = signed_in.get("/api/v1/node/update/latest").json()

    assert tag_source.asked == []
    assert body["repository"] is None
    assert body["newer"] is False


def test_pinning_moves_the_tag_on_every_machine_and_keeps_each_repository(
    signed_in: TestClient,
) -> None:
    # A run plays the whole inventory and the role templates each machine's
    # quadlet from its own variable, so pinning this node alone would converge
    # a cluster onto two versions of this service.
    _with_document(signed_in, _TWO_MACHINES)

    response = signed_in.post("/api/v1/node/update", json={"version": "0.4.0"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["machines"] == ["seapath-machine", "seapath-second"]
    assert body["playbook"] == "seapath_setup_seapath_webui"
    assert (
        _image_of(signed_in, "seapath-machine")
        == "docker.io/insatomcat/seapath-webui:0.4.0"
    )
    assert (
        _image_of(signed_in, "seapath-second")
        == "registry.substation.local:5000/seapath-webui:0.4.0"
    )


def test_pinning_the_inventory_this_node_seeded_moves_its_tag(
    signed_in: TestClient,
) -> None:
    # The ordinary first boot: one machine, the variable on its own entry
    # because that is where discovery wrote it, and no group carrying it.
    response = signed_in.post("/api/v1/node/update", json={"version": "0.4.0"})

    assert response.status_code == 200, response.text
    assert _image_of(signed_in, "seapath-machine").endswith(":0.4.0")
    assert signed_in.get("/api/v1/node/update").json()["wanted"] == "0.4.0"


def test_pinning_changes_no_machine(
    signed_in: TestClient, run_adapter: FakeRunAdapter
) -> None:
    # The rule the whole service is built on. A pin is a commit, and a machine
    # changes when a playbook changes it, which is a second act an operator
    # confirms.
    _with_document(signed_in, _TWO_MACHINES)

    signed_in.post("/api/v1/node/update", json={"version": "0.4.0"})

    assert run_adapter.requests == []


def test_the_commit_a_pin_writes_names_the_version_and_the_machines(
    signed_in: TestClient,
) -> None:
    # The inventory is the audit trail, and "update inventory" forty times over
    # is not one.
    _with_document(signed_in, _TWO_MACHINES)

    signed_in.post("/api/v1/node/update", json={"version": "0.4.0"})

    latest = signed_in.get("/api/v1/inventory/history").json()[0]
    assert latest["message"] == "webui: run 0.4.0 on seapath-machine, seapath-second"
    assert latest["author"] == "admin"


def test_a_machine_pinned_by_digest_is_left_as_it_is(signed_in: TestClient) -> None:
    # Somebody decided on an exact image for that machine. A tag written over
    # it would undo that decision silently.
    digest = "docker.io/insatomcat/seapath-webui@sha256:" + "a" * 64
    _with_document(
        signed_in,
        _TWO_MACHINES.replace(
            "registry.substation.local:5000/seapath-webui:0.3.0", digest
        ),
    )

    body = signed_in.post("/api/v1/node/update", json={"version": "0.4.0"}).json()

    assert body["machines"] == ["seapath-machine"]
    assert _image_of(signed_in, "seapath-second") == digest


# The shape the first real inventory this service met has: the version written
# once on the group that holds every hypervisor, under machines that repeat it
# because earlier pins wrote them there.
_A_GROUP_HOLDS_IT = """
all:
  hosts:
    ccv-admin:
      ansible_host: 192.168.200.124
      network_interface: eno1
      seapath_webui_image: docker.io/insatomcat/seapath-webui:0.3.28
    seapath-machine:
      ansible_host: 192.168.200.125
      network_interface: eno1
      seapath_webui_image: docker.io/insatomcat/seapath-webui:0.3.28
  children:
    standalone_machine:
      hosts:
        ccv-admin:
    cluster_machines:
      hosts:
        seapath-machine:
    hypervisors:
      children:
        cluster_machines:
        standalone_machine:
      vars:
        isolcpus: "4-23"
        seapath_webui_image: docker.io/insatomcat/seapath-webui:0.3.27
    VMs:
      hosts:
        guest1:
"""


def test_a_version_a_group_already_carries_is_moved_on_the_group(
    signed_in: TestClient,
) -> None:
    # The pin writes every machine of the inventory, so the group is where the
    # tag belongs. Writing the machines instead leaves the group naming a
    # version nobody runs, and the file then says two things.
    _with_document(signed_in, _A_GROUP_HOLDS_IT)

    response = signed_in.post("/api/v1/node/update", json={"version": "0.4.0"})

    assert response.status_code == 200, response.text
    document = signed_in.get("/api/v1/inventory/raw").text
    assert document.count("seapath_webui_image") == 1
    assert "seapath_webui_image: docker.io/insatomcat/seapath-webui:0.4.0" in document
    # And what each machine receives is what was asked, which is the only
    # thing the removal is allowed to leave unchanged.
    assert (
        _image_of(signed_in, "seapath-machine")
        == "docker.io/insatomcat/seapath-webui:0.4.0"
    )
    assert (
        _image_of(signed_in, "ccv-admin") == "docker.io/insatomcat/seapath-webui:0.4.0"
    )


def test_the_group_is_left_alone_when_it_reaches_a_machine_the_pin_does_not_write(
    signed_in: TestClient,
) -> None:
    # A machine pinned by digest is a decision about an exact image. The group
    # covering it cannot be moved without undoing that decision, so every
    # machine is written on its own, the way it was before groups were read.
    digest = "docker.io/insatomcat/seapath-webui@sha256:" + "a" * 64
    _with_document(
        signed_in,
        _A_GROUP_HOLDS_IT.replace(
            "      seapath_webui_image: docker.io/insatomcat/seapath-webui:0.3.28\n"
            "    seapath-machine:",
            f"      seapath_webui_image: {digest}\n    seapath-machine:",
        ),
    )

    body = signed_in.post("/api/v1/node/update", json={"version": "0.4.0"}).json()

    assert body["machines"] == ["seapath-machine"]
    document = signed_in.get("/api/v1/inventory/raw").text
    assert "seapath-webui:0.3.27" in document
    assert _image_of(signed_in, "ccv-admin") == digest
    assert (
        _image_of(signed_in, "seapath-machine")
        == "docker.io/insatomcat/seapath-webui:0.4.0"
    )


def test_a_group_whose_machines_pull_from_two_registries_is_left_alone(
    signed_in: TestClient,
) -> None:
    # One line cannot name two repositories, and a site mirroring the image on
    # its own registry keeps its mirror.
    _with_document(
        signed_in,
        _A_GROUP_HOLDS_IT.replace(
            "      seapath_webui_image: docker.io/insatomcat/seapath-webui:0.3.28\n"
            "    seapath-machine:",
            "      seapath_webui_image: registry.substation.local:5000/"
            "seapath-webui:0.3.28\n    seapath-machine:",
        ),
    )

    signed_in.post("/api/v1/node/update", json={"version": "0.4.0"})

    assert (
        _image_of(signed_in, "ccv-admin")
        == "registry.substation.local:5000/seapath-webui:0.4.0"
    )
    assert (
        _image_of(signed_in, "seapath-machine")
        == "docker.io/insatomcat/seapath-webui:0.4.0"
    )
    assert "seapath-webui:0.3.27" in signed_in.get("/api/v1/inventory/raw").text


# The same file with the version written on `all`, which reaches the guests of
# the VMs group as well as the machines.
_ALL_HOLDS_IT = """
all:
  vars:
    seapath_webui_image: docker.io/insatomcat/seapath-webui:0.3.27
  hosts:
    seapath-machine:
      ansible_host: 192.168.200.125
      network_interface: eno1
      seapath_webui_image: docker.io/insatomcat/seapath-webui:0.3.28
  children:
    cluster_machines:
      hosts:
        seapath-machine:
    VMs:
      hosts:
        guest1:
"""


def test_a_group_holding_the_variable_for_a_guest_is_left_alone(
    signed_in: TestClient,
) -> None:
    # `all` reaches the members of the VMs group too, and a guest is never a
    # machine this service pins. Moving that line would hand a version to
    # something that is not a machine, so the tag stays on the machines.
    _with_document(signed_in, _ALL_HOLDS_IT)

    signed_in.post("/api/v1/node/update", json={"version": "0.4.0"})

    document = signed_in.get("/api/v1/inventory/raw").text
    assert "seapath-webui:0.3.27" in document
    assert (
        _image_of(signed_in, "seapath-machine")
        == "docker.io/insatomcat/seapath-webui:0.4.0"
    )


def test_an_inventory_naming_no_image_has_nothing_to_pin(
    signed_in: TestClient,
) -> None:
    _with_document(signed_in, _INVENTORY_WITHOUT_IMAGE)

    response = signed_in.post("/api/v1/node/update", json={"version": "0.4.0"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "no_image_variable"


@pytest.mark.parametrize("version", ["", "../../etc/passwd", "0.4.0 && reboot"])
def test_a_version_that_is_not_a_tag_is_refused(
    signed_in: TestClient, version: str
) -> None:
    # What goes into the variable is a reference a machine will pull. Anything
    # else is refused here rather than discovered by a role.
    _with_document(signed_in, _TWO_MACHINES)

    response = signed_in.post("/api/v1/node/update", json={"version": version})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_version"


def test_pinning_is_an_administrators_act(signed_in_viewer: TestClient) -> None:
    # A viewer reads which versions exist and writes none of them.
    assert signed_in_viewer.get("/api/v1/node/update/latest").status_code == 200
    assert (
        signed_in_viewer.post(
            "/api/v1/node/update", json={"version": "0.4.0"}
        ).status_code
        == 403
    )


def _role(root: Path, template: str = "", defaults: str = "quota: 50%\n") -> str:
    """A collection whose role signs the unit, and the signature it writes."""
    role = root / "ansible_collections/seapath/ansible/roles/seapath_webui"
    files = {
        "defaults/main.yml": defaults,
        "templates/seapath-webui.container.j2": template
        or "Environment=SEAPATH_WEBUI_UNIT_ROLE={{ seapath_webui_role_signature }}\n",
        "vars/main.yml": "proxy: {}\n",
    }
    for name, content in files.items():
        (role / name).parent.mkdir(parents=True, exist_ok=True)
        (role / name).write_text(content)
    return hashlib.sha256("".join(files.values()).encode()).hexdigest()


def _said(signed_in: TestClient, unit_role: str, collections: Path) -> bool:
    service: UpdateService = signed_in.app.state.update_service
    service._unit_role = unit_role
    service._collections = lambda: collections
    return signed_in.get("/api/v1/node/update").json()["unit_outdated"]


def test_a_unit_an_older_role_wrote_asks_for_one_more_apply(
    signed_in: TestClient, tmp_path: Path
) -> None:
    # The run that installs a version is played by the version before it, with
    # the role of that one. 0.3.267 was answering for two hours under the quota
    # of 0.3.266, with nothing on any page to say so.
    before = _role(tmp_path / "before")
    after = _role(tmp_path / "after", defaults="quota: 100%\n")
    assert before != after

    assert _said(signed_in, before, tmp_path / "after") is True
    assert _said(signed_in, after, tmp_path / "after") is False


def test_a_unit_that_names_no_role_is_not_called_outdated(
    signed_in: TestClient, tmp_path: Path
) -> None:
    # The one the ISO drops, and the one a site wrote by hand.
    _role(tmp_path)

    assert _said(signed_in, "", tmp_path) is False


@pytest.mark.parametrize("template", ["Image={{ seapath_webui_image }}\n", None])
def test_a_role_that_signs_nothing_has_nothing_to_compare(
    signed_in: TestClient, tmp_path: Path, template: str | None
) -> None:
    # An older collection installed on the node, or none at all. Applying it
    # would leave the unit without a signature, so asking for it never ends.
    if template is not None:
        _role(tmp_path, template=template)

    assert _said(signed_in, "0" * 64, tmp_path) is False
