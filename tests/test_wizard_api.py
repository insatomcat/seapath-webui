# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The cluster wizard over HTTP: find, read, probe, propose.

The machines are the reference cluster the proposal tests use, with this node,
which the fake reader puts at 192.168.200.125, standing as its first machine.
The link probe is a run like any other, and its adapter here answers what the
cables of that cluster would answer.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from app.core.settings import Settings
from app.hosts import fakecluster
from app.hosts.neighbours import FakeProber, Neighbour
from app.hosts.survey import SurveyRefused
from app.inventory.wizard import ClusterWizard
from app.runs import linkprobe
from app.runs.adapter import RunRequest
from app.runs.fake import FakeRunAdapter
from app.trust import known_hosts, site_key
from tests.conftest import sign_in

THIS_NODE = "192.168.200.125"
PEERS = ["192.168.200.122", "192.168.200.123"]
REFERENCE = "192.168.200.121"


def _here(address: str) -> str:
    return THIS_NODE if address == REFERENCE else address


class ProbeAnsweringAdapter(FakeRunAdapter):
    """A run adapter whose link probe answers what the reference ring sees."""

    def execute(self, request: RunRequest, on_event, on_output, should_cancel):
        outcome = super().execute(request, on_event, on_output, should_cancel)
        directory = request.extra_vars.get(linkprobe.RESULTS_VARIABLE)
        if directory:
            lines: dict[str, list[str]] = {}
            for seen in fakecluster.probe():
                text = lines.setdefault(_here(seen.address), [])
                text.append(f"L {seen.interface} 1 1000 1")
                text.extend(f"N {seen.interface} {mac}" for mac in seen.neighbours)
            for address, text in lines.items():
                (Path(directory) / f"{address}.txt").write_text("\n".join(text) + "\n")
        return outcome


@pytest.fixture
def run_adapter() -> FakeRunAdapter:
    return ProbeAnsweringAdapter()


def _read(address: str) -> object:
    machine = fakecluster.by_address().get(address)
    if machine is None and address == THIS_NODE:
        machine = fakecluster.machine(0, address=address)
    if machine is None:
        raise SurveyRefused(f"ssh: connect to host {address} port 22: No route to host")
    return machine


@pytest.fixture
def host_etc(tmp_path: Path) -> Path:
    """This node's /etc as the quadlet mounts it, before any cluster exists."""
    root = tmp_path / "host-etc"
    (root / "corosync").mkdir(parents=True)
    (root / "hosts").write_text("127.0.0.1 localhost\n")
    return root


@pytest.fixture
def wizard(
    signed_in: TestClient, settings: Settings, reader, host_etc: Path
) -> TestClient:
    application = signed_in.app
    neighbours = fakecluster.neighbours()
    # Closer to this node than either of its peers, and in no cluster of its.
    neighbours["192.168.200.124"] = Neighbour(
        address="192.168.200.124", hostname="elabo1", version="0.0.0"
    )
    application.state.cluster_wizard = ClusterWizard(
        reader=reader,
        hostname="node1",
        read_machine=_read,
        prober=FakeProber(neighbours),
        runs=application.state.run_service,
        ssh_dir=settings.ssh_dir,
        known_hosts_file=settings.known_hosts_file,
        etc_root=host_etc,
        corosync_dir=host_etc / "corosync",
    )
    return signed_in


def _form_a_cluster(host_etc: Path, *members: str) -> None:
    """The files `configure_ha` and `network_buildhosts` leave on a member."""
    (host_etc / "hosts").write_text(
        "127.0.0.1 localhost\n"
        + "".join(
            f"192.168.55.{index} {name} {name}\n"
            for index, name in enumerate(members, start=1)
        )
    )
    (host_etc / "corosync/corosync.conf").write_text(
        "nodelist {\n"
        + "".join(
            f"  node {{\n    ring0_addr: {name}\n    nodeid: {index}\n  }}\n"
            for index, name in enumerate(members, start=1)
        )
        + "}\n"
    )
    (host_etc / "corosync/authkey").write_bytes(b"\0")


@pytest.fixture
def trusted(wizard: TestClient, settings: Settings, tmp_path: Path) -> TestClient:
    """The site key uploaded and both peers' host keys accepted."""
    path = tmp_path / "site_key"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)], check=True
    )
    site_key.install(settings.ssh_dir, path.read_text())
    known_hosts.accept_peers(
        settings.known_hosts_file,
        {peer: ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIpeer"] for peer in PEERS},
    )
    return wizard


def _wait(client: TestClient, run_id: str) -> dict:
    deadline = time.time() + 5
    while time.time() < deadline:
        answer = client.get(f"/api/v1/inventory/wizard/probe/{run_id}").json()
        if answer["state"] not in ("queued", "pending", "running"):
            return answer
        time.sleep(0.02)
    raise AssertionError(f"Probe {run_id} did not finish")


def test_the_wizard_starts_from_this_node_s_administration_network(
    wizard: TestClient,
) -> None:
    state = wizard.get("/api/v1/inventory/wizard").json()

    assert state["address"] == THIS_NODE
    assert state["network"] == "192.168.200.0/24"
    assert state["site_key"] is False
    assert state["accepted"] == []


def test_the_scan_finds_the_others_and_says_which_can_be_read(
    wizard: TestClient,
) -> None:
    answer = wizard.post("/api/v1/inventory/wizard/scan", json={}).json()

    assert answer["network"] == "192.168.200.0/24"
    assert answer["whole"] is True
    assert answer["cluster"] is None
    found = {m["address"]: m for m in answer["machines"]}
    # In no cluster yet, so the nearest first, which is a hint and no more.
    assert list(found) == [
        THIS_NODE,
        "192.168.200.124",
        "192.168.200.123",
        "192.168.200.122",
    ]
    assert found[THIS_NODE]["this_node"] is True
    assert found[THIS_NODE]["host_key"] == "local"
    assert found["192.168.200.122"]["hostname"] == "node2"
    assert found["192.168.200.122"]["host_key"] == "unknown"
    assert not any(machine["member"] for machine in answer["machines"])


def test_the_cluster_this_node_is_in_outranks_the_nearest_addresses(
    wizard: TestClient, host_etc: Path
) -> None:
    _form_a_cluster(host_etc, "node1", "node2", "node3")

    answer = wizard.post("/api/v1/inventory/wizard/scan", json={}).json()

    assert answer["cluster"]["source"] == "corosync"
    # The members in the order the nodelist declares them, which is the ring,
    # and the nearest machine last.
    assert [m["address"] for m in answer["machines"]] == [
        THIS_NODE,
        "192.168.200.122",
        "192.168.200.123",
        "192.168.200.124",
    ]
    assert [m["member"] for m in answer["machines"]] == [True, True, True, False]
    assert answer["missing"] == []


def test_an_accepted_host_key_outranks_distance(
    wizard: TestClient, settings: Settings
) -> None:
    known_hosts.accept_peers(
        settings.known_hosts_file,
        {"192.168.200.122": ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIpeer"]},
    )

    answer = wizard.post("/api/v1/inventory/wizard/scan", json={}).json()

    assert [m["address"] for m in answer["machines"]][1] == "192.168.200.122"


def test_a_member_that_does_not_answer_is_named(
    wizard: TestClient, host_etc: Path
) -> None:
    _form_a_cluster(host_etc, "node1", "node2", "node4")

    answer = wizard.post("/api/v1/inventory/wizard/scan", json={}).json()

    assert answer["missing"] == ["node4"]
    assert [m["member"] for m in answer["machines"]][:3] == [True, True, False]


def test_only_an_administrator_looks_for_machines(
    client: TestClient, wizard: TestClient
) -> None:
    sign_in(client, "operator")

    response = client.post("/api/v1/inventory/wizard/scan", json={})

    assert response.status_code == 403


def test_a_machine_is_read_only_once_it_can_be_reached_as_a_run_reaches_it(
    wizard: TestClient,
) -> None:
    answer = wizard.post(
        "/api/v1/inventory/wizard/survey",
        json={"addresses": [THIS_NODE, *PEERS]},
    ).json()

    assert [m["address"] for m in answer["machines"]] == [THIS_NODE]
    assert "host key has not been accepted" in answer["refused"]["192.168.200.122"]


def test_three_machines_read_with_their_candidate_links(trusted: TestClient) -> None:
    answer = trusted.post(
        "/api/v1/inventory/wizard/survey",
        json={"addresses": [THIS_NODE, *PEERS]},
    ).json()

    assert answer["refused"] == {}
    assert [m["identity"]["hostname"] for m in answer["machines"]] == [
        "node1",
        "node2",
        "node3",
    ]
    assert answer["candidates"][THIS_NODE] == ["eno12419", "eno2", "eno3"]
    assert answer["this_address"] == THIS_NODE


def test_a_machine_that_cannot_be_reached_says_why(trusted: TestClient) -> None:
    known_hosts.accept_peers(
        trusted.app.state.cluster_wizard._known_hosts_file,
        {"192.168.200.124": ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIx"]},
    )

    answer = trusted.post(
        "/api/v1/inventory/wizard/survey",
        json={"addresses": [THIS_NODE, "192.168.200.124"]},
    ).json()

    assert "No route to host" in answer["refused"]["192.168.200.124"]


@pytest.mark.parametrize(
    ("addresses", "code"),
    [
        ([], "no_machine"),
        ([THIS_NODE, THIS_NODE], "duplicate"),
        ([THIS_NODE, *PEERS, "192.168.200.124"], "too_many"),
        (["node2"], "invalid_address"),
    ],
)
def test_a_choice_that_is_not_a_cluster_is_refused(
    wizard: TestClient, addresses: list[str], code: str
) -> None:
    response = wizard.post(
        "/api/v1/inventory/wizard/survey", json={"addresses": addresses}
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == code


def test_the_probe_is_refused_before_the_machines_can_be_reached(
    wizard: TestClient,
) -> None:
    response = wizard.post(
        "/api/v1/inventory/wizard/probe",
        json={"targets": [{"address": "192.168.200.122", "interfaces": ["eno2"]}]},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "unreachable"


def test_the_probe_runs_the_generated_play_and_reads_what_it_saw(
    trusted: TestClient, run_adapter: ProbeAnsweringAdapter
) -> None:
    targets = [
        {"address": THIS_NODE, "interfaces": ["eno2", "eno3", "eno12419"]},
        {"address": PEERS[0], "interfaces": ["eno2", "eno3"]},
        {"address": PEERS[1], "interfaces": ["enp2s0", "enp3s0"]},
    ]

    launched = trusted.post("/api/v1/inventory/wizard/probe", json={"targets": targets})

    assert launched.status_code == 202
    answer = _wait(trusted, launched.json()["run_id"])
    assert answer["state"] == "success"
    seen = {(o["address"], o["interface"]): o for o in answer["observations"]}
    assert seen[(THIS_NODE, "eno2")]["neighbours"] == [fakecluster.mac(1, "eno3")]
    request = run_adapter.requests[-1]
    assert request.extra_vars[linkprobe.RESULTS_VARIABLE]
    plays = yaml.safe_load(Path(request.playbook).read_text())
    assert plays[0]["tasks"][1]["loop"][2]["seapath_webui_links"] == "enp2s0 enp3s0"


def test_a_run_of_another_playbook_is_no_probe(trusted: TestClient) -> None:
    response = trusted.get("/api/v1/inventory/wizard/probe/not-a-run")

    assert response.status_code == 404


def test_the_whole_way_ends_on_a_cluster_inventory_ready_to_save(
    trusted: TestClient,
) -> None:
    survey = trusted.post(
        "/api/v1/inventory/wizard/survey",
        json={"addresses": [THIS_NODE, *PEERS]},
    ).json()
    targets = [
        {"address": address, "interfaces": names}
        for address, names in survey["candidates"].items()
    ]
    run_id = trusted.post(
        "/api/v1/inventory/wizard/probe", json={"targets": targets}
    ).json()["run_id"]
    probe = _wait(trusted, run_id)

    answer = trusted.post(
        "/api/v1/inventory/wizard/proposal",
        json={
            "machines": survey["machines"],
            "links": probe["observations"],
            "this_address": THIS_NODE,
            "answers": {},
        },
    ).json()

    assert answer["ready"], answer["notes"]
    assert [f for f in answer["findings"] if f["level"] == "error"] == []
    document = yaml.safe_load(answer["document"])
    node1 = document["cluster_machines"]["hosts"]["node1"]
    assert node1["team0_0"] == "eno2"
    assert node1["team0_1"] == "eno3"
    assert document["all"]["hosts"]["node1"]["ansible_host"] == THIS_NODE

    # The editor's own check, Ansible's opinion included, is what the page
    # runs before saving.
    check = trusted.post(
        "/api/v1/inventory/raw/check", json={"document": answer["document"]}
    )
    assert check.status_code == 200, check.text
    errors = [f for f in check.json()["findings"] if f["level"] == "error"]
    assert errors == []
