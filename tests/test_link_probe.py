# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The link probe: the play a machine receives, and what is read back.

The play is the whole of what reaches a machine, so it is held here line by
line where it matters: what it brings up, what it sends, and that it puts back
down what it brought up whatever happens in between.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from app.runs import linkprobe
from app.runs.catalogue import Precondition
from app.runs.linkprobe import ProbeRefused, ProbeTarget

TARGETS = [
    ProbeTarget(address="192.168.200.121", interfaces=["eno3", "eno2", "eno12419"]),
    ProbeTarget(address="192.168.200.122", interfaces=["eno2", "eno3"]),
]


def _plays() -> list[dict]:
    return yaml.safe_load(linkprobe.play(TARGETS))


def test_the_machines_are_named_by_address_with_the_account_runs_use() -> None:
    first = _plays()[0]

    assert first["hosts"] == "localhost"
    added = first["tasks"][1]
    assert [item["name"] for item in added["loop"]] == [
        "192.168.200.121",
        "192.168.200.122",
    ]
    assert added["loop"][0] == {
        "name": "192.168.200.121",
        "groups": "seapath_webui_link_probe",
        "ansible_host": "192.168.200.121",
        "ansible_user": "ansible",
        "ansible_connection": "ssh",
        "ansible_python_interpreter": "/usr/bin/python3",
        "ansible_remote_tmp": "/tmp/.ansible/tmp",
        "seapath_webui_links": "eno12419 eno2 eno3",
    }


def test_the_links_go_through_the_environment_and_never_the_command_line() -> None:
    second = _plays()[1]

    assert second["become"] is True
    assert second["environment"] == {"SEAPATH_WEBUI_LINKS": "{{ seapath_webui_links }}"}
    raise_task = second["tasks"][0]["block"][0]
    assert "eno2" not in raise_task["ansible.builtin.shell"]


def test_only_a_link_that_is_down_and_unconfigured_is_brought_up() -> None:
    script = _plays()[1]["tasks"][0]["block"][0]["ansible.builtin.shell"]

    assert "grep -q '[<,]UP[,>]' && continue" in script
    assert '[ -e "/sys/class/net/$i/master" ] && continue' in script
    assert '[ -n "$(ip -o addr show dev "$i")" ] && continue' in script
    assert 'ip link set dev "$i" up && echo "$i"' in script


def test_what_was_brought_up_is_brought_down_whatever_happens() -> None:
    probe = _plays()[1]["tasks"][0]
    restore = probe["always"][0]

    assert restore["ansible.builtin.command"]["argv"] == [
        "ip",
        "link",
        "set",
        "dev",
        "{{ item }}",
        "down",
    ]
    assert restore["loop"] == "{{ seapath_webui_raised.stdout_lines | default([]) }}"


def test_what_is_sent_is_three_echoes_to_the_link_s_all_nodes_address() -> None:
    script = _plays()[1]["tasks"][0]["block"][2]["ansible.builtin.shell"]

    assert 'ping -6 -c 3 -w 3 "ff02::1%$i"' in script


def test_nothing_is_sent_on_a_link_the_probe_did_not_bring_up() -> None:
    ask = _plays()[1]["tasks"][0]["block"][2]

    assert ask["environment"] == {
        "SEAPATH_WEBUI_RAISED": "{{ seapath_webui_raised.stdout_lines | join(' ') }}"
    }
    assert 'if [ "$v" = 1 ] && [ "$raised" = 1 ]; then' in ask["ansible.builtin.shell"]


def test_the_echo_goes_out_on_the_raised_links_alone(tmp_path: Path) -> None:
    # The script itself, under sh, with `ip` and `ping` replaced by stand-ins
    # that record what they were asked: eno2 was brought up by the run, eno3
    # was up already, and both have a link-local address.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    sent = tmp_path / "sent"
    (bin_dir / "ip").write_text(
        "#!/bin/sh\n"
        'case "$*" in *"addr show dev"*"scope link"*) '
        'echo "2: x inet6 fe80::1/64 scope link";; esac\n'
    )
    (bin_dir / "ping").write_text(f'#!/bin/sh\necho "$*" >> {sent}\n')
    for tool in ("ip", "ping"):
        (bin_dir / tool).chmod(0o755)
    sys_net = tmp_path / "sys"
    script = linkprobe._ASK.replace("/sys/class/net", str(sys_net))
    for name in ("eno2", "eno3"):
        (sys_net / name).mkdir(parents=True)
        (sys_net / name / "carrier").write_text("1\n")

    subprocess.run(
        ["sh", "-c", script],
        env={
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "SEAPATH_WEBUI_LINKS": "eno2 eno3",
            "SEAPATH_WEBUI_RAISED": "eno2",
        },
        check=True,
        capture_output=True,
    )

    assert sent.read_text().splitlines() == ["-6 -c 3 -w 3 ff02::1%eno2"]


def test_the_answer_comes_back_into_the_run_s_own_directory() -> None:
    back = _plays()[1]["tasks"][0]["block"][3]

    assert back["delegate_to"] == "localhost"
    assert back["ansible.builtin.copy"]["dest"] == (
        "{{ seapath_webui_link_probe_results }}/{{ inventory_hostname }}.txt"
    )


@pytest.mark.parametrize(
    "target",
    [
        ProbeTarget(address="192.168.200.121", interfaces=["eno2; reboot"]),
        ProbeTarget(address="192.168.200.121", interfaces=["$(id)"]),
        ProbeTarget(address="node1; reboot", interfaces=["eno2"]),
        ProbeTarget(address="192.168.200.121", interfaces=[]),
    ],
)
def test_a_name_no_interface_can_have_is_refused(target: ProbeTarget) -> None:
    with pytest.raises(ProbeRefused):
        linkprobe.play([target])


def test_the_entry_asks_only_for_the_self_trust_and_names_the_machines() -> None:
    entry = linkprobe.entry(TARGETS)

    assert entry.requires == [Precondition.SELF_TRUST]
    assert entry.targets == ["localhost"]
    assert "192.168.200.121, 192.168.200.122" in entry.title
    assert entry.results_variable == linkprobe.RESULTS_VARIABLE


def test_the_answers_are_read_back(tmp_path: Path) -> None:
    (tmp_path / "192.168.200.121.txt").write_text(
        "L eno2 1 1000 1\n"
        "N eno2 3C:EC:EF:00:02:30\n"
        "N eno2 3c:ec:ef:00:02:30\n"
        "L eno3 0 -1 1\n"
        "L eno12419 - - 0\n"
        "N unknown aa:bb:cc:dd:ee:ff\n"
    )
    (tmp_path / "notes.log").write_text("ignored")

    seen = {o.interface: o for o in linkprobe.read(sorted(tmp_path.iterdir()))}

    assert seen["eno2"].carrier is True
    assert seen["eno2"].speed_mbps == 1000
    assert seen["eno2"].neighbours == ["3c:ec:ef:00:02:30"]
    assert seen["eno2"].address == "192.168.200.121"
    assert seen["eno3"].carrier is False
    assert seen["eno3"].speed_mbps is None
    assert seen["eno12419"].carrier is None
    assert not seen["eno12419"].ipv6
