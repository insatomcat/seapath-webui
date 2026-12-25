# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The run API, including the event stream a browser reads."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.runs import fake
from app.runs.models import RunRecord, RunState
from tests.conftest import cookie_names
from tests.fakes import write_fake_collection


def wait_for(client: TestClient, run_id: str, timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        record = client.get(f"/api/v1/runs/{run_id}").json()
        if record["state"] not in ("queued", "pending", "running"):
            return record
        time.sleep(0.02)
    raise AssertionError(f"Run {run_id} did not finish")


def test_the_catalogue_says_what_each_playbook_disrupts(
    signed_in: TestClient,
) -> None:
    catalogue = {
        item["entry"]["id"]: item for item in signed_in.get("/api/v1/playbooks").json()
    }

    main = catalogue["seapath_setup_main"]
    assert main["available"] is True
    assert main["entry"]["preview"] == "partial"
    assert main["entry"]["reboots"] == "gated"
    # Both switches, since main reboots in two places: the network playbook it
    # imports, and its own last play.
    assert main["entry"]["reboot_variables"] == [
        "skip_reboot_setup",
        "skip_reboot_setup_network",
    ]
    assert "restarts whatever the roles decide" in main["entry"]["disruption"]

    # Listed so an operator can see what exists, and unavailable with the
    # reason rather than silently missing.
    assert catalogue["cluster_setup_ha"]["available"] is False
    assert "declares no cluster machine" in catalogue["cluster_setup_ha"]["unmet"][0]
    # A `none` playbook offers no preview button at all.
    assert catalogue["cluster_setup_ha"]["entry"]["preview"] == "none"


EXTRA_PLAYBOOK = """---
- name: Configure the thing
  hosts:
    - cluster_machines
    - standalone_machine
  become: true
  tasks:
    - name: Write the configuration
      ansible.builtin.template:
        src: thing.conf.j2
        dest: /etc/thing.conf
"""

EXTRA_NEEDING_A_VARIABLE = """---
- name: Update one machine
  hosts: "{{ machine_to_update }}"
  tasks:
    - name: Write the configuration
      ansible.builtin.template:
        src: thing.conf.j2
        dest: /etc/thing.conf
"""


def test_a_playbook_the_catalogue_never_heard_of_is_still_offered(
    tmp_path,
    signed_in_with,
) -> None:
    # The catalogue was written against one version of a collection that moves
    # without it. A playbook this service has never heard of is one an operator
    # can still see, read and launch, described by what the reader counted in
    # it rather than by a sentence nobody wrote.
    client = signed_in_with(
        write_fake_collection(
            tmp_path / "extra-collection", extras={"site_extra": EXTRA_PLAYBOOK}
        )
    )
    catalogue = {
        item["entry"]["id"]: item for item in client.get("/api/v1/playbooks").json()
    }

    extra = catalogue["site_extra"]
    assert extra["entry"]["reviewed"] is False
    assert extra["entry"]["title"] == "Site extra"
    assert extra["entry"]["targets"] == ["cluster_machines", "standalone_machine"]
    assert extra["entry"]["preview"] == "full"
    assert extra["entry"]["derivation"]["tasks"] == 1
    assert extra["available"] is True

    # And the reviewed entries keep every word a human wrote for them.
    assert catalogue["seapath_setup_snmp"]["entry"]["reviewed"] is True
    assert catalogue["seapath_setup_snmp"]["entry"]["disruption"] == "Restarts snmpd."

    started = client.post("/api/v1/runs", json={"playbook": "site_extra"})
    assert started.status_code == 202
    record = wait_for(client, started.json()["run_id"])
    assert record["playbook"] == "seapath.ansible.site_extra"


def test_a_playbook_needing_a_variable_with_no_field_is_refused(
    tmp_path,
    signed_in_with,
) -> None:
    client = signed_in_with(
        write_fake_collection(
            tmp_path / "variable-collection",
            extras={"site_update": EXTRA_NEEDING_A_VARIABLE},
        )
    )
    catalogue = {
        item["entry"]["id"]: item for item in client.get("/api/v1/playbooks").json()
    }

    entry = catalogue["site_update"]
    assert entry["available"] is False
    assert "machine_to_update" in entry["unmet"][0]
    assert "variables_supported" in entry["unmet_codes"]

    # Refused where it counts as well, since an API client reads the same
    # catalogue and can ask for the same run.
    refused = client.post("/api/v1/runs", json={"playbook": "site_update"})
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "precondition_failed"


def test_launching_returns_the_run_and_its_preview_quality(
    signed_in: TestClient,
) -> None:
    response = signed_in.post("/api/v1/runs", json={"playbook": "seapath_setup_main"})

    assert response.status_code == 202
    body = response.json()
    assert body["run_id"]
    # Carried back so the UI can refuse to present a partial check as a
    # guarantee.
    assert body["preview"] == "partial"

    record = wait_for(signed_in, body["run_id"])
    assert record["state"] == "success"
    assert record["launched_by"] == "admin"
    assert record["inventory_commit"]
    # The installed collection, and the build label when it says something the
    # fingerprint cannot.
    assert record["collection_version"].startswith("2.0.0+")
    assert record["collection_version"].endswith("(build test)")


def test_a_root_password_on_a_playbook_that_creates_no_guest_is_refused(
    signed_in: TestClient,
) -> None:
    # The seed is read by the creation block of the two deployment roles and by
    # nothing else, so a password sent with any other playbook is one the
    # sender believes is being set. Refused rather than ignored.
    response = signed_in.post(
        "/api/v1/runs",
        json={
            "playbook": "seapath_setup_main",
            "root_passwords": {"vm-guest1": "an office chair"},
        },
    )

    assert response.status_code == 400
    message = response.json()["error"]["message"]
    assert "deploy_vms_cluster" in message
    # It travels in a response and is read out loud: it never quotes the
    # password back.
    assert "an office chair" not in message


def test_the_reboot_can_be_declined_and_the_variables_reach_the_run(
    signed_in: TestClient, run_adapter
) -> None:
    # Both switches, which is what declining a reboot on this playbook means:
    # one holds back its own last play, the other the reboot of the network
    # playbook it imports.
    declined = {"skip_reboot_setup": True, "skip_reboot_setup_network": True}
    run_id = signed_in.post(
        "/api/v1/runs",
        json={"playbook": "seapath_setup_main", "variables": declined},
    ).json()["run_id"]
    record = wait_for(signed_in, run_id)

    assert run_adapter.requests[0].extra_vars == declined
    # And the record keeps them, so relaunching repeats this run rather than
    # the one that reboots.
    assert record["variables"] == declined


def test_an_undeclared_variable_is_refused(signed_in: TestClient) -> None:
    response = signed_in.post(
        "/api/v1/runs",
        json={"playbook": "seapath_setup_main", "variables": {"ansible_user": "root"}},
    )

    # A free form extra vars field is a tag selector wearing a different hat.
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unknown_variable"


def test_a_cluster_playbook_names_the_condition_it_needs(
    signed_in: TestClient,
) -> None:
    response = signed_in.post("/api/v1/runs", json={"playbook": "cluster_setup_ha"})

    # Never a bare 400: the operator has to know which condition to satisfy.
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "precondition_failed"


def test_a_playbook_that_cannot_be_previewed_refuses_check_mode(
    signed_in: TestClient,
) -> None:
    response = signed_in.post(
        "/api/v1/runs", json={"playbook": "cluster_setup_cephadm", "check": True}
    )

    assert response.status_code == 409


def test_the_event_stream_carries_the_tasks_then_the_verdict(
    signed_in: TestClient,
) -> None:
    run_id = signed_in.post(
        "/api/v1/runs", json={"playbook": "seapath_setup_main"}
    ).json()["run_id"]
    wait_for(signed_in, run_id)

    with signed_in.stream("GET", f"/api/v1/runs/{run_id}/events") as response:
        body = "".join(response.iter_text())

    payloads = [
        json.loads(line[len("data: ") :])
        for line in body.splitlines()
        if line.startswith("data: ")
    ]
    kinds = [payload.get("kind") for payload in payloads]

    assert "task" in kinds
    assert "result" in kinds
    # The last thing a client receives is the verdict, so a browser that missed
    # the state change still learns how it ended.
    assert payloads[-1]["state"] == "success"


def test_the_verdict_carries_where_the_time_went(
    settings, reader, authenticator, directory
) -> None:
    from app.main import create_app
    from app.runs.fake import FakeRunAdapter

    events = fake.successful_run()
    for event in events:
        if event["event"] == "runner_on_ok":
            event["event_data"]["duration"] = 2.5
    application = create_app(
        settings=settings,
        reader=reader,
        authenticator=authenticator,
        role_directory=directory,
        session_secret=b"test-secret",
        run_adapter=FakeRunAdapter(events=events),
    )
    with TestClient(application, base_url="https://testserver") as client:
        client.post(
            "/api/v1/auth/login", json={"username": "admin", "password": "secret"}
        )
        client.headers["X-CSRF-Token"] = client.cookies[cookie_names(client).csrf]
        run_id = client.post(
            "/api/v1/runs", json={"playbook": "seapath_setup_main"}
        ).json()["run_id"]
        record = wait_for(client, run_id)
        with client.stream("GET", f"/api/v1/runs/{run_id}/events") as response:
            body = "".join(response.iter_text())

    verdict = json.loads(
        [line for line in body.splitlines() if line.startswith("data: ")][-1][6:]
    )
    # The page replaces the timings with the verdict's once the replay ends, so
    # a verdict without them hid the link on every finished run.
    assert record["progress"]["durations"]
    assert verdict["durations"] == record["progress"]["durations"]


def test_a_playbook_launched_under_its_former_name_answers_with_its_run(
    signed_in: TestClient,
) -> None:
    # What a page relaunching a run recorded before the rename sends.
    launched = signed_in.post(
        "/api/v1/runs", json={"playbook": "seapath_setup_deploy_seapath_alloc"}
    )

    assert launched.status_code == 202, launched.text
    assert launched.json()["preview"] in ("full", "partial", "none")
    record = wait_for(signed_in, launched.json()["run_id"])
    assert record["playbook_id"] == "seapath_setup_seapath_alloc"


def test_the_stream_ends_with_every_event_of_a_run_that_ends_under_it(
    signed_in: TestClient, monkeypatch
) -> None:
    runs = signed_in.app.state.run_service
    store = runs._store
    record = RunRecord(
        id="20261010T000000",
        playbook="seapath.ansible.seapath_setup_main",
        playbook_id="seapath_setup_main",
        state=RunState.RUNNING,
        launched_by="alice",
    )
    store.create(record)
    store.append_event(record.id, {"kind": "task", "task": "the first"})
    read = store.events

    def ended_meanwhile(run_id: str, offset: int = 0):
        found = list(read(run_id, offset))
        if not record.finished:
            # The run ends right after the stream has read its events.
            store.append_event(run_id, {"kind": "task", "task": "the last"})
            record.state = RunState.SUCCESS
            store.save(record)
        return iter(found)

    monkeypatch.setattr(store, "events", ended_meanwhile)

    with signed_in.stream("GET", f"/api/v1/runs/{record.id}/events") as response:
        body = "".join(response.iter_text())

    payloads = [
        json.loads(line[len("data: ") :])
        for line in body.splitlines()
        if line.startswith("data: ")
    ]
    assert [payload.get("task") for payload in payloads] == [
        "the first",
        "the last",
        None,
    ]
    assert payloads[-1]["state"] == "success"


def test_the_stream_ends_with_the_session_that_opened_it(
    signed_in: TestClient, monkeypatch
) -> None:
    store = signed_in.app.state.run_service._store
    record = RunRecord(
        id="20261011T000000",
        playbook="seapath.ansible.seapath_setup_main",
        playbook_id="seapath_setup_main",
        state=RunState.RUNNING,
        launched_by="alice",
    )
    store.create(record)
    store.append_event(record.id, {"kind": "task", "task": "while signed in"})
    read = store.events
    readings = 0

    def signed_out_meanwhile(run_id: str, offset: int = 0):
        nonlocal readings
        found = list(read(run_id, offset))
        readings += 1
        if readings == 1:
            signed_in.app.state.sessions._sessions.clear()
            store.append_event(run_id, {"kind": "task", "task": "afterwards"})
        elif readings == 3:
            # So a stream nothing stops ends here rather than never.
            record.state = RunState.SUCCESS
            store.save(record)
        return iter(found)

    monkeypatch.setattr(store, "events", signed_out_meanwhile)

    with signed_in.stream("GET", f"/api/v1/runs/{record.id}/events") as response:
        body = "".join(response.iter_text())

    assert "while signed in" in body
    assert "afterwards" not in body


def test_the_stream_is_resumable_by_index(signed_in: TestClient) -> None:
    run_id = signed_in.post(
        "/api/v1/runs", json={"playbook": "seapath_setup_main"}
    ).json()["run_id"]
    wait_for(signed_in, run_id)

    with signed_in.stream("GET", f"/api/v1/runs/{run_id}/events") as response:
        everything = "".join(response.iter_text())
    with signed_in.stream("GET", f"/api/v1/runs/{run_id}/events?offset=3") as response:
        resumed = "".join(response.iter_text())

    # A browser that reconnects after the machine rebooted asks for what it has
    # not seen, rather than replaying a whole convergence.
    assert everything.count("data: ") > resumed.count("data: ")


def test_an_interrupted_run_is_presented_as_relaunchable(
    settings, reader, authenticator, directory
) -> None:
    from app.main import create_app
    from app.runs.fake import FakeRunAdapter

    application = create_app(
        settings=settings,
        reader=reader,
        authenticator=authenticator,
        role_directory=directory,
        session_secret=b"test-secret",
        run_adapter=FakeRunAdapter(events=fake.interrupted_run(), return_code=4),
    )
    with TestClient(application, base_url="https://testserver") as client:
        client.post(
            "/api/v1/auth/login", json={"username": "admin", "password": "secret"}
        )
        client.headers["X-CSRF-Token"] = client.cookies[cookie_names(client).csrf]
        run_id = client.post(
            "/api/v1/runs", json={"playbook": "seapath_setup_main"}
        ).json()["run_id"]
        record = wait_for(client, run_id)

    # The playbook rebooted the machine it was running from, which is what
    # seapath_setup_hardening.yaml does by design. Not a failure.
    assert record["state"] == "interrupted"
    assert "Relaunching is safe" in record["message"]


def test_a_second_run_is_refused_while_one_is_going(
    signed_in: TestClient, settings
) -> None:
    from app.runs.store import RunStore

    RunStore(settings.runs_dir).acquire("an-earlier-run")

    response = signed_in.post("/api/v1/runs", json={"playbook": "seapath_setup_main"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "run_in_progress"
    assert "an-earlier-run" in response.json()["error"]["message"]


def test_a_viewer_may_watch_a_run_and_not_launch_one(
    signed_in_viewer: TestClient,
) -> None:
    assert signed_in_viewer.get("/api/v1/runs").status_code == 200
    assert signed_in_viewer.get("/api/v1/playbooks").status_code == 200

    response = signed_in_viewer.post(
        "/api/v1/runs", json={"playbook": "seapath_setup_main"}
    )

    assert response.status_code == 403


def test_the_trust_view_shows_the_relation_a_run_depends_on(
    signed_in: TestClient,
) -> None:
    relations = signed_in.get("/api/v1/trust/relations").json()

    assert len(relations) == 1
    assert relations[0]["kind"] == "self"
    assert relations[0]["installed"] is True
    assert relations[0]["fingerprint"].startswith("SHA256:")


def test_this_node_hands_over_its_public_key_for_an_account_it_cannot_write(
    signed_in: TestClient, signed_in_viewer: TestClient
) -> None:
    """What makes a guest measurable, since this service installs it nowhere.

    The `authorized_keys` this service writes is the `ansible` account's on the
    machines. Reaching inside a guest needs the same key in an account of the
    guest, and putting it there is the operator's act, so the line is handed
    over to be pasted or to be written into a `cloud_init` mapping.
    """
    key = signed_in.get("/api/v1/trust/public-key").json()

    assert key["public_key"].startswith("ssh-ed25519 ")
    assert key["fingerprint"].startswith("SHA256:")
    # The comment says which node and which service the line authorises, in an
    # account that will hold several.
    assert key["comment"] == "seapath-webui@seapath-machine"
    # The same key the self relation was provisioned with, rather than a second
    # pair nothing installed anywhere.
    relation = signed_in.get("/api/v1/trust/relations").json()[0]
    assert relation["fingerprint"] == key["fingerprint"]
    # With no site key uploaded, which is the single standalone machine, this
    # node's own key is the only one a run offers, and so the only line.
    assert key["account"] == "ansible"
    assert [item["kind"] for item in key["keys"]] == ["node"]
    assert key["keys"][0]["line"] == f"{key['public_key']} {key['comment']}"
    # Public by nature: what it authorises is the private half, which never
    # leaves this node.
    assert signed_in_viewer.get("/api/v1/trust/public-key").status_code == 200


def test_the_site_key_is_among_the_lines_a_guest_needs_once_uploaded(
    signed_in: TestClient, tmp_path
) -> None:
    # A run offers the site key before this node's own, so a panel naming this
    # node's key alone told an operator the wrong line was being used.
    private = tmp_path / "site"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(private)],
        check=True,
    )
    uploaded = signed_in.put(
        "/api/v1/trust/site-key", json={"material": private.read_text()}
    )
    assert uploaded.status_code == 200, uploaded.text

    keys = signed_in.get("/api/v1/trust/public-key").json()["keys"]

    assert [item["kind"] for item in keys] == ["node", "site"]
    assert keys[1]["fingerprint"] == uploaded.json()["fingerprint"]
    assert keys[1]["line"].endswith(" seapath-site-key")
    assert "PRIVATE" not in keys[1]["line"]


def test_a_machine_with_no_ansible_account_is_told_so_by_the_catalogue(
    signed_in: TestClient, host_tree: Path
) -> None:
    """The catalogue is a reading, and it answers even here.

    A machine that was not installed from the SEAPATH ISO has no `ansible`
    account, so there is no `authorized_keys` and no directory to hold one.
    Every entry is then unavailable for the same reason, and the page has to be
    able to say which one: it used to fail the whole request instead, so the
    Deployment page reported that the catalogue could not be read.
    """
    shutil.rmtree(host_tree / "home/ansible")

    response = signed_in.get("/api/v1/playbooks")

    assert response.status_code == 200
    entries = response.json()
    assert entries
    assert all(not entry["available"] for entry in entries)
    reasons = " ".join(entries[0]["unmet"])
    assert "does not create accounts" in reasons
    assert "self_trust" in entries[0]["unmet_codes"]


def test_the_trust_view_refuses_rather_than_fails_with_no_ansible_account(
    signed_in: TestClient, host_tree: Path
) -> None:
    shutil.rmtree(host_tree / "home/ansible")

    response = signed_in.get("/api/v1/trust/relations")

    # A state to describe, with the sentence that says how to leave it.
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "missing_account"
    assert "does not create accounts" in response.json()["error"]["message"]


def test_revoking_the_self_relation_stops_the_node_converging(
    signed_in: TestClient,
) -> None:
    comment = signed_in.get("/api/v1/trust/relations").json()[0]["comment"]

    assert signed_in.delete(f"/api/v1/trust/relations/{comment}").status_code == 204

    response = signed_in.post("/api/v1/runs", json={"playbook": "seapath_setup_main"})
    assert response.status_code == 409
    assert "no SSH trust with itself" in response.json()["error"]["message"]


def test_only_the_prerequisites_of_this_distribution_can_be_launched(
    signed_in: TestClient,
) -> None:
    # The fake machine runs Debian. None of the five prerequisites playbooks
    # checks what it landed on, and a run plays every machine the inventory
    # declares, this one among them, so four of the five are wrong for at
    # least this machine before they start.
    catalogue = {
        item["entry"]["id"]: item for item in signed_in.get("/api/v1/playbooks").json()
    }

    assert catalogue["seapath_setup_prerequisitesdebian"]["available"] is True

    for other in ("centos", "oraclelinux", "sles", "yocto"):
        entry = catalogue[f"seapath_setup_prerequisites{other}"]
        assert entry["available"] is False, other
        assert "distribution_matches" in entry["unmet_codes"], other
        assert "This machine runs Debian" in entry["unmet"][0], other

    # And the commissioning path is never filtered: it picks between the five
    # per machine, which is the whole reason it exists.
    assert catalogue["seapath_setup_main"]["available"] is True
    assert catalogue["seapath_setup_main"]["entry"]["distribution"] is None


def test_the_wrong_prerequisites_playbook_is_refused_at_launch(
    signed_in: TestClient,
) -> None:
    # The list is the courtesy; this is the guarantee. An API client reads the
    # same catalogue and can still ask for the run.
    refused = signed_in.post(
        "/api/v1/runs", json={"playbook": "seapath_setup_prerequisitesyocto"}
    )

    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "precondition_failed"
    assert "This machine runs Debian" in refused.json()["error"]["message"]


def test_a_yocto_machine_is_offered_the_yocto_prerequisites(
    settings, reader, authenticator, directory, run_adapter, console_adapter
) -> None:
    from app.main import create_app

    reader.seapath_distro = "Yocto"
    application = create_app(
        settings=settings,
        reader=reader,
        authenticator=authenticator,
        role_directory=directory,
        session_secret=b"test-secret",
        run_adapter=run_adapter,
        console_adapter=console_adapter,
    )
    with TestClient(application, base_url="https://testserver") as client:
        client.post(
            "/api/v1/auth/login", json={"username": "admin", "password": "secret"}
        )
        catalogue = {
            item["entry"]["id"]: item for item in client.get("/api/v1/playbooks").json()
        }

    assert catalogue["seapath_setup_prerequisitesyocto"]["available"] is True
    assert catalogue["seapath_setup_prerequisitesdebian"]["available"] is False


def test_an_unreadable_os_release_blocks_no_prerequisites(
    settings, reader, authenticator, directory, run_adapter, console_adapter
) -> None:
    # Refusing all five because the container was mounted without
    # /etc/os-release is worse than the risk it guards against.
    from app.main import create_app

    reader.seapath_distro = None
    application = create_app(
        settings=settings,
        reader=reader,
        authenticator=authenticator,
        role_directory=directory,
        session_secret=b"test-secret",
        run_adapter=run_adapter,
        console_adapter=console_adapter,
    )
    with TestClient(application, base_url="https://testserver") as client:
        client.post(
            "/api/v1/auth/login", json={"username": "admin", "password": "secret"}
        )
        catalogue = {
            item["entry"]["id"]: item for item in client.get("/api/v1/playbooks").json()
        }

    for distro in ("debian", "centos", "oraclelinux", "sles", "yocto"):
        assert catalogue[f"seapath_setup_prerequisites{distro}"]["available"] is True


def test_the_catalogue_can_be_narrowed_to_the_entries_a_page_draws(
    signed_in: TestClient,
) -> None:
    """Forty entries with their variables, for the three a page reads.

    The Real time page draws one launch panel per measurement and was handed the
    whole catalogue, which is thirty three kilobytes over an ssh tunnel and a
    scoping plan computed per entry for the ones it ignores. See D47.
    """
    whole = signed_in.get("/api/v1/playbooks").json()
    named = [item["entry"]["id"] for item in whole][:2]

    narrowed = signed_in.get("/api/v1/playbooks", params={"id": named}).json()

    assert [item["entry"]["id"] for item in narrowed] == named
    assert len(whole) > len(narrowed)
    # The answer is the same answer, availability and reasons included.
    assert narrowed[0] == next(
        item for item in whole if item["entry"]["id"] == named[0]
    )


def test_an_entry_this_collection_does_not_hold_narrows_to_nothing(
    signed_in: TestClient,
) -> None:
    """A name nobody knows is an empty list rather than a refusal.

    The catalogue and the collection are released separately, so a page asking
    for an entry by name is asking a question whose answer may legitimately be
    "there is no such entry here".
    """
    assert (
        signed_in.get("/api/v1/playbooks", params={"id": "no_such_entry"}).json() == []
    )


def test_a_run_asked_to_wait_is_queued_behind_the_one_going(
    signed_in: TestClient, settings
) -> None:
    from app.runs.store import RunStore

    store = RunStore(settings.runs_dir)
    store.acquire("an-earlier-run")

    response = signed_in.post(
        "/api/v1/runs", json={"playbook": "seapath_setup_main", "queue": True}
    )

    assert response.status_code == 202
    assert response.json()["state"] == "queued"
    assert response.json()["position"] == 1
    run_id = response.json()["run_id"]
    queue = signed_in.get("/api/v1/runs/queue").json()
    assert [run["id"] for run in queue["queued"]] == [run_id]

    # Its turn comes when the lock is let go.
    store.release("an-earlier-run")
    record = wait_for(signed_in, run_id)

    assert record["state"] == "success"
    assert signed_in.get("/api/v1/runs/queue").json() == {
        "going": None,
        "queued": [],
    }


def test_a_queued_run_is_taken_out_by_cancelling_it(
    signed_in: TestClient, settings
) -> None:
    from app.runs.store import RunStore

    store = RunStore(settings.runs_dir)
    store.acquire("an-earlier-run")
    run_id = signed_in.post(
        "/api/v1/runs", json={"playbook": "seapath_setup_main", "queue": True}
    ).json()["run_id"]

    cancelled = signed_in.post(f"/api/v1/runs/{run_id}/cancel").json()
    store.release("an-earlier-run")

    assert cancelled["state"] == "cancelled"
    assert signed_in.get("/api/v1/runs/queue").json()["queued"] == []
    assert signed_in.get(f"/api/v1/runs/{run_id}").json()["state"] == "cancelled"
