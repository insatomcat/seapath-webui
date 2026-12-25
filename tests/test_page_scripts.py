# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The scripts of the pages, run against the documents this service renders.

The tests themselves are in `tests/pages`, one file per subject, and Node runs
them. This module renders every page with the application the rest of the suite
uses, records what it answers to the readings those pages make, and hands both
over. `npm ci` in `tests/pages` installs the DOM they run in.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.cluster.ha import (
    Corosync,
    LocationConstraint,
    PacemakerCluster,
    PacemakerNode,
    PacemakerResource,
)
from app.cluster.libvirt import LibvirtDomain
from app.hosts.models import CpuReading, NetworkReading, NodeIdentity
from app.hosts.survey import SurveyedMachine
from app.inventory.clusterproposal import Question
from app.inventory.ptp import GroupChoice, MachinePtp, PtpSurvey
from app.inventory.replication import Replica
from app.inventory.wizard import (
    FoundMachine,
    ProbeAnswer,
    ProposalAnswer,
    ScanAnswer,
    SurveyAnswer,
    WizardState,
)
from app.runs.models import RunRecord
from app.services.containers import ContainersView, ContainerView, ScopeOption
from app.services.deliveries import StagedDelivery
from app.services.logs import MachineAnswer, Reading
from app.services.vms import GuestsView, GuestView
from tests.conftest import sign_in

HERE = Path(__file__).parent / "pages"

PAGES = (
    "backup",
    "bookmarks",
    "cluster",
    "containers",
    "deployment",
    "inventory",
    "logs",
    "node",
    "overview",
    "realtime",
    "runs",
    "updates",
    "vms",
)

ROLES = ("viewer", "operator", "admin")

READINGS = (
    "/backup",
    "/cluster",
    "/collection",
    "/containers",
    "/inventory",
    "/inventory/folder",
    "/inventory/history?limit=20",
    "/inventory/ptp",
    "/inventory/references",
    "/inventory/replicas",
    "/logs/sources",
    "/node",
    "/node/console",
    "/node/cpu",
    "/node/disks",
    "/node/network",
    "/node/update",
    "/playbooks",
    "/playbooks/scopes",
    "/realtime",
    "/realtime/pool",
    "/runs?limit=50",
    "/software",
    "/storage",
    "/trust/host-keys",
    "/trust/public-key",
    "/trust/site-key",
    "/usage",
    "/vms",
)

# One of each thing the pages draw, with every field the service sends. A test
# changes the fields it is about, and a renamed one is missing from its answer
# here as it would be from the real one.
SAMPLES: tuple[BaseModel, ...] = (
    GuestsView(),
    GuestView(name="guest"),
    LibvirtDomain(name="guest", host="machine", state="running", running=True),
    ContainersView(),
    ContainerView(name="workload", unit="workload.service", src="", dest=""),
    ScopeOption(kind="host", name="machine"),
    StagedDelivery(id="staged"),
    PacemakerCluster(corosync=Corosync()),
    PacemakerNode(name="machine"),
    PacemakerResource(id="resource"),
    LocationConstraint(id="constraint"),
    RunRecord(id="run", playbook="p.yaml", playbook_id="p", launched_by="admin"),
    Reading(),
    MachineAnswer(host="machine", address="10.0.0.1", answered=True),
    Replica(host="machine", address="10.0.0.1", status="behind"),
    PtpSurvey(),
    MachinePtp(host="machine"),
    GroupChoice(name="hypervisors", hosts=["machine"]),
    WizardState(hostname="machine", site_key=True),
    ScanAnswer(network="10.0.0.0/24", asked=3, whole=True, machines=[], site_key=True),
    FoundMachine(address="10.0.0.1", host_key="accepted"),
    SurveyAnswer(machines=[]),
    SurveyedMachine(
        address="10.0.0.1",
        identity=NodeIdentity(hostname="machine"),
        cpu=CpuReading(),
        network=NetworkReading(),
    ),
    ProbeAnswer(run_id="probe", state="running"),
    ProposalAnswer(),
    Question(id="question", section="network", kind="text", label="Question"),
)


@pytest.fixture
def rendered(client: TestClient, tmp_path: Path) -> Path:
    """Every page as each role is served it, and the answers it is drawn from."""
    held = tmp_path / "pages"
    held.mkdir()
    for role in ROLES:
        sign_in(client, role)
        for page in PAGES:
            response = client.get("/" if page == "overview" else f"/{page}")
            assert response.status_code == 200, page
            (held / f"{page}.{role}.html").write_text(response.text)
    answers = {}
    for reading in READINGS:
        response = client.get(f"/api/v1{reading}")
        assert response.status_code == 200, reading
        answers[reading] = response.json()
    (held / "answers.json").write_text(json.dumps(answers))
    samples = {type(item).__name__: item.model_dump(mode="json") for item in SAMPLES}
    (held / "samples.json").write_text(json.dumps(samples))
    return held


@pytest.mark.parametrize("name", sorted(item.name for item in HERE.glob("*.test.mjs")))
def test_the_scripts_of_the_pages(name: str, rendered: Path) -> None:
    node = shutil.which("node")
    if node is None or not (HERE / "node_modules" / "jsdom").is_dir():
        # Never on the runner, where a skip would read as a pass.
        missing = "Needs Node, and `npm ci` in tests/pages."
        if os.environ.get("CI"):
            pytest.fail(missing)
        pytest.skip(missing)

    done = subprocess.run(
        [
            node,
            # The graphic console imports its library when it is opened.
            "--experimental-vm-modules",
            "--test",
            "--test-reporter=spec",
            str(HERE / name),
        ],
        env={**os.environ, "SEAPATH_WEBUI_PAGES": str(rendered)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert done.returncode == 0, done.stdout + done.stderr
