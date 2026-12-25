# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The real adapter against a real Ansible, with no machine involved.

Everything else in the suite runs against a fake event stream, which proves
this service reads events correctly but not that they are the events
`ansible-runner` actually emits. This file closes that gap: a trivial playbook
against `localhost` over the local connection, no SSH, no SEAPATH, no cluster.

It is skipped where `ansible-runner` is not installed, so the promise that the
suite runs on any laptop still holds.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.runs.adapter import AnsibleRunnerAdapter, RunRequest
from app.runs.models import RunProgress
from app.runs.progress import apply_event, summarise

pytest.importorskip("ansible_runner")

_PLAYBOOK = """\
---
- name: A play that changes nothing
  hosts: all
  gather_facts: false
  tasks:
    - name: Report something
      ansible.builtin.debug:
        msg: converged
    - name: Report a change
      ansible.builtin.set_fact:
        marker: true
      changed_when: true
"""

_INVENTORY = """\
all:
  hosts:
    testhost:
      ansible_connection: local
      ansible_python_interpreter: "{{ ansible_playbook_python }}"
"""


@pytest.fixture
def request_for(tmp_path: Path) -> RunRequest:
    directory = tmp_path / "run"
    (directory / "project").mkdir(parents=True)
    (directory / "project" / "trivial.yaml").write_text(_PLAYBOOK)
    inventory = directory / "inventory.yaml"
    inventory.write_text(_INVENTORY)
    return RunRequest(
        run_id="integration",
        playbook="trivial.yaml",
        inventory_file=inventory,
        private_data_dir=directory,
        collections_path=tmp_path / "collections",
        private_key_file=tmp_path / "key",
        known_hosts_file=tmp_path / "known_hosts",
    )


def test_the_event_stream_is_the_shape_this_service_reads(
    request_for: RunRequest,
) -> None:
    events: list[dict] = []
    outcome = AnsibleRunnerAdapter().execute(
        request_for,
        on_event=events.append,
        on_output=lambda _: None,
        should_cancel=lambda: False,
    )

    assert outcome.return_code == 0

    run_progress = RunProgress()
    for event in events:
        apply_event(run_progress, event)

    # The assertions that matter: the recap arrived, and the per host counts
    # this service derives from real events are the real ones.
    assert run_progress.final_status_seen is True
    assert run_progress.tasks_started >= 2
    host = run_progress.hosts["testhost"]
    assert host.ok >= 1
    assert host.changed >= 1
    assert host.failed == 0


def test_the_summaries_a_browser_receives_carry_no_task_payload(
    request_for: RunRequest,
) -> None:
    events: list[dict] = []
    AnsibleRunnerAdapter().execute(
        request_for,
        on_event=events.append,
        on_output=lambda _: None,
        should_cancel=lambda: False,
    )

    summaries = [summary for summary in map(summarise, events) if summary]
    keys = {key for summary in summaries for key in summary}

    assert {"play", "task", "result", "stats"} & {s["kind"] for s in summaries}
    # No `res`, no `stdout`, no module arguments. The raw stream is megabytes
    # nobody reads and a place for a secret to reach a browser. `seconds` is
    # the one number kept out of a host result, because the alternative is a
    # callback plugin printing the same thing into stdout.
    assert keys <= {
        "kind",
        "play",
        "task",
        "host",
        "outcome",
        "message",
        "seconds",
        "output",
        "stats",
    }
    # And it is a real reading, from a real playbook, rather than a field this
    # service invents.
    assert any(
        isinstance(summary.get("seconds"), int | float)
        for summary in summaries
        if summary["kind"] == "result"
    )


def test_the_log_is_written_while_the_run_goes(request_for: RunRequest) -> None:
    log: list[str] = []
    at_the_recap: list[str] = []

    def on_event(event: dict) -> None:
        if event.get("event") == "playbook_on_stats":
            at_the_recap.append("".join(log))

    AnsibleRunnerAdapter().execute(
        request_for,
        on_event=on_event,
        on_output=log.append,
        should_cancel=lambda: False,
    )

    # A run whose machine reboots never comes back here, and what it printed
    # until then is the log an operator opens to find out why.
    assert "TASK [Report something]" in at_the_recap[0]
    assert "TASK [Report a change]" in at_the_recap[0]
    # And it is the log Ansible printed, each line of it once.
    (printed,) = request_for.private_data_dir.glob("artifacts/*/stdout")
    assert "".join(log) == printed.read_text()


def test_what_ansible_says_before_any_task_reaches_the_log(tmp_path: Path) -> None:
    directory = tmp_path / "run"
    (directory / "project").mkdir(parents=True)
    inventory = directory / "inventory.yaml"
    inventory.write_text(_INVENTORY)
    log: list[str] = []

    outcome = AnsibleRunnerAdapter().execute(
        RunRequest(
            run_id="integration",
            playbook="absent.yaml",
            inventory_file=inventory,
            private_data_dir=directory,
            collections_path=tmp_path / "collections",
            private_key_file=tmp_path / "key",
            known_hosts_file=tmp_path / "known_hosts",
        ),
        on_event=lambda _: None,
        on_output=log.append,
        should_cancel=lambda: False,
    )

    assert outcome.return_code != 0
    assert "absent.yaml could not be found" in "".join(log)


def test_a_failing_task_is_reported_with_its_reason(tmp_path: Path) -> None:
    directory = tmp_path / "run"
    (directory / "project").mkdir(parents=True)
    (directory / "project" / "failing.yaml").write_text(
        "---\n"
        "- name: A play that fails\n"
        "  hosts: all\n"
        "  gather_facts: false\n"
        "  tasks:\n"
        "    - name: Fail on purpose\n"
        "      ansible.builtin.fail:\n"
        "        msg: eno1 does not exist\n"
    )
    inventory = directory / "inventory.yaml"
    inventory.write_text(_INVENTORY)

    events: list[dict] = []
    outcome = AnsibleRunnerAdapter().execute(
        RunRequest(
            run_id="integration",
            playbook="failing.yaml",
            inventory_file=inventory,
            private_data_dir=directory,
            collections_path=tmp_path / "collections",
            private_key_file=tmp_path / "key",
            known_hosts_file=tmp_path / "known_hosts",
        ),
        on_event=events.append,
        on_output=lambda _: None,
        should_cancel=lambda: False,
    )

    assert outcome.return_code != 0
    failures = [
        summary
        for summary in map(summarise, events)
        if summary and summary.get("outcome") == "failed"
    ]

    assert failures
    assert failures[0]["message"] == "eno1 does not exist"
    assert failures[0]["host"] == "testhost"


def test_a_signal_the_machine_refuses_leaves_the_playbook_to_its_end(
    request_for: RunRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    # What the service reads to tell it apart from a run that was stopped:
    # Runner says `canceled` in both cases, and only this one has a recap.
    def refused(*args) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("ansible_runner.runner.os.killpg", refused)
    events: list[dict] = []
    outcome = AnsibleRunnerAdapter().execute(
        request_for,
        on_event=events.append,
        on_output=lambda _: None,
        should_cancel=lambda: True,
    )

    assert outcome.cancelled is True
    assert outcome.return_code == 254
    assert "playbook_on_stats" in [event["event"] for event in events]
