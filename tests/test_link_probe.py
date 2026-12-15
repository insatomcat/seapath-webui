# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The link probe: the play a machine receives, and what is read back.

The play is the whole of what reaches a machine, so it is held here line by
line where it matters: what it brings up, what it sends, and that it puts back
down what it brought up whatever happens in between.
"""

from __future__ import annotations

import subprocess
import sys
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


def _listen() -> dict:
    return _plays()[1]["tasks"][0]["block"][2]


def test_the_listening_step_is_the_script_given_to_python_on_its_input() -> None:
    listen = _listen()

    assert listen["ansible.builtin.command"] == {
        "argv": ["/usr/bin/python3", "-I", "-"],
        "stdin": linkprobe._LISTEN,
    }
    assert listen["environment"] == {
        "SEAPATH_WEBUI_RAISED": "{{ seapath_webui_raised.stdout_lines | join(' ') }}"
    }
    assert "eno2" not in listen["ansible.builtin.command"]["stdin"]


class _Link:
    """One end of a simulated cable: what was sent on it, and what it hears."""

    def __init__(self, name: str, wire: _Wire) -> None:
        self.name = name
        self.wire = wire
        self.sent: list[tuple[float, bytes]] = []

    def send(self, data: bytes) -> int:
        if self.name in self.wire.down:
            raise OSError(100, "Network is down")
        self.sent.append((self.wire.now, data))
        return len(data)


class _Wire:
    """A clock that moves only when the script waits, and the frames due."""

    def __init__(self, incoming: list[tuple[float, str, bytes, int]]) -> None:
        self.now = 100.0
        self.incoming = sorted(incoming, key=lambda item: item[0])
        self.links: dict[str, _Link] = {}
        self.down: set[str] = set()
        self.unopenable: set[str] = set()

    def open(self, name: str) -> _Link:
        if name in self.unopenable:
            raise OSError(19, "No such device")
        self.links[name] = _Link(name, self)
        return self.links[name]

    def clock(self) -> float:
        return self.now

    def wait(self, sockets: dict, timeout: float) -> list:
        until = self.now + timeout
        due = [item for item in self.incoming if item[0] <= until]
        if not due:
            self.now = until
            return []
        first = due[0][0]
        now = [item for item in due if item[0] == first]
        self.incoming = [item for item in self.incoming if item not in now]
        self.now = max(self.now, first)
        return [(name, data, kind) for _, name, data, kind in now if name in sockets]


def _frame(source: str, marker: bytes = b"seapath-webui link probe") -> bytes:
    header = b"\xff" * 6 + bytes.fromhex(source.replace(":", "")) + b"\x88\xb5"
    return (header + marker).ljust(60, b"\0")


def _run(tmp_path: Path, wire: _Wire, links: list[str], raised: set[str]) -> list[str]:
    """The script the machines receive, with the simulated wire in place."""
    net = tmp_path / "net"
    for index, name in enumerate(["eno2", "eno3", "eno12419"]):
        (net / name).mkdir(parents=True)
        (net / name / "address").write_text(f"3c:ec:ef:00:01:{index:02x}\n")
        (net / name / "carrier").write_text("1\n")
        (net / name / "speed").write_text("1000\n")
    namespace: dict = {"__name__": "link_probe_under_test"}
    exec(compile(linkprobe._LISTEN, "listen", "exec"), namespace)
    namespace["NET"] = str(net)
    return namespace["probe"](links, raised, wire.open, wire.clock, wire.wait)


def test_three_frames_go_out_on_each_raised_link_and_none_elsewhere(
    tmp_path: Path,
) -> None:
    wire = _Wire([])

    _run(tmp_path, wire, ["eno2", "eno3"], {"eno2"})

    sent = wire.links["eno2"].sent
    assert [round(at - 100.0, 1) for at, _ in sent] == [1.5, 4.5, 7.5]
    assert {data for _, data in sent} == {_frame("3c:ec:ef:00:01:00")}
    assert len(sent[0][1]) == 60
    assert wire.links["eno3"].sent == []


def test_the_frames_heard_name_the_other_end(tmp_path: Path) -> None:
    wire = _Wire(
        [
            (101.0, "eno2", _frame("3c:ec:ef:00:02:30"), 0),
            (104.0, "eno2", _frame("3C:EC:EF:00:02:30"), 0),
            (102.0, "eno3", _frame("3c:ec:ef:00:03:31"), 0),
        ]
    )

    lines = _run(tmp_path, wire, ["eno2", "eno3"], {"eno2"})

    assert lines == [
        "L eno2 1 1000 1",
        "N eno2 3c:ec:ef:00:02:30",
        "L eno3 1 1000 0",
        "N eno3 3c:ec:ef:00:03:31",
    ]


def test_only_the_probe_s_own_frames_are_heard(tmp_path: Path) -> None:
    wire = _Wire(
        [
            (101.0, "eno2", _frame("aa:00:00:00:00:01", b"something else"), 0),
            (102.0, "eno2", _frame("aa:00:00:00:00:02"), 4),
            (103.0, "eno2", b"\xff" * 6 + bytes(6) + b"\x08\x00" + bytes(46), 0),
        ]
    )

    lines = _run(tmp_path, wire, ["eno2"], {"eno2"})

    assert lines == ["L eno2 1 1000 1"]


def test_a_frame_late_in_the_window_is_still_heard(tmp_path: Path) -> None:
    # A machine that started listening seven seconds after this one sends its
    # first frame at 8.5 seconds of this one's window, and is heard.
    wire = _Wire([(108.5, "eno2", _frame("3c:ec:ef:00:02:30"), 0)])

    lines = _run(tmp_path, wire, ["eno2"], {"eno2"})

    assert "N eno2 3c:ec:ef:00:02:30" in lines
    assert wire.now == pytest.approx(109.0)


def test_a_link_that_cannot_be_used_is_reported_and_not_sent_on(
    tmp_path: Path,
) -> None:
    wire = _Wire([])
    wire.unopenable.add("eno3")
    wire.down.add("eno12419")

    lines = _run(
        tmp_path, wire, ["eno2", "eno3", "eno12419", "eno9"], {"eno3", "eno12419"}
    )

    assert lines == ["L eno2 1 1000 0", "L eno3 1 1000 0", "L eno12419 1 1000 0"]
    assert wire.links["eno12419"].sent == []


def test_the_script_runs_as_the_machine_runs_it() -> None:
    # Under `python3 -I -`, with nothing listed: no socket is opened, the
    # window passes, and nothing is printed. What compiles and starts here is
    # what the machine receives.
    result = subprocess.run(
        [sys.executable, "-I", "-"],
        input=linkprobe._LISTEN.replace("WINDOW = 9.0", "WINDOW = 0.1"),
        env={"SEAPATH_WEBUI_LINKS": "", "SEAPATH_WEBUI_RAISED": ""},
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )

    assert result.stdout == ""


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
    assert seen["eno2"].sent
    assert not seen["eno12419"].sent
