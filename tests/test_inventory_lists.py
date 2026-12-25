# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""A list or a mapping changed where it differs, and kept as it was elsewhere.

An act of a page often changes one entry of a value holding many: the quadlets
a site uploads, the workloads of `cluster_containers`. The entries it leaves
alone were written by somebody, in their layout and with their comments.
"""

from __future__ import annotations

import difflib
import textwrap
from pathlib import Path
from typing import Any

import pytest

from app.inventory.editor import Scope, edit, set_variables
from app.inventory.fidelity import unintended_changes
from app.inventory.resolve import load, resolve

ADOPTED = (Path(__file__).parent / "golden" / "adopted-cluster.yaml").read_text()
UPLOADS = "upload_extra_files_upload_files"
COMMANDS = "upload_extra_files_commands_to_run_after_upload"

HEAD = "all:\n  hosts:\n    node1:\n      ansible_host: 10.0.0.1\n"
TAIL = "      subnet: 24 # mask\n    node2:\n      ansible_host: 10.0.0.2\n"


def file(value: str) -> str:
    """A machine carrying `value`, a variable called `kept`, between two others."""
    return HEAD + textwrap.indent(textwrap.dedent(value), " " * 6) + TAIL


def saved(document: str, wanted: Any, variable: str = "kept") -> str:
    """The file after the write, by both ways in, held to what was asked."""
    changes = {"node1": {variable: wanted}}
    after = set_variables(document, Scope("host", "node1"), changes["node1"])
    assert edit(document, changes) == after
    assert unintended_changes(document, after, changes) == []
    assert resolve(after)["node1"][variable] == wanted
    return after


def changed(before: str, after: str) -> tuple[list[str], list[str]]:
    """The lines taken out and the lines put in, bare."""
    lines = list(difflib.ndiff(before.splitlines(), after.splitlines()))
    return (
        [line[2:].strip() for line in lines if line.startswith("- ")],
        [line[2:].strip() for line in lines if line.startswith("+ ")],
    )


def value(document: str) -> Any:
    return resolve(document)["node1"]["kept"]


SITE = """\
    kept: # what the site uploads
      # the exporter, asked for by the control room
      - { src: 'a.container', dest: "/etc/a", mode: "0644" }  # keep 0644

      - src: b.container
        dest: /etc/b  # beside a
      # the last one
      - 'c'
"""


# Lists


def test_an_entry_added_to_the_site_list_adds_its_lines_alone() -> None:
    """The case of the Containers page, on the inventory a site wrote."""
    variables = load(ADOPTED)["all"]["vars"]
    entry = {"src": "../files/probe.container", "dest": "/etc/probe", "mode": "0644"}
    wanted = {
        UPLOADS: [*variables[UPLOADS], entry],
        COMMANDS: list(variables[COMMANDS]),
    }
    after = set_variables(ADOPTED, Scope("group", "all"), wanted)
    assert changed(ADOPTED, after) == (
        [],
        ["- src: ../files/probe.container", "dest: /etc/probe", 'mode: "0644"'],
    )
    assert resolve(after)["node3"][UPLOADS] == wanted[UPLOADS]


def test_an_entry_added_leaves_the_others_and_their_comments() -> None:
    before = file(SITE)
    after = saved(before, [*value(before), {"src": "d", "dest": "/etc/d"}])
    assert changed(before, after) == ([], ["- src: d", "dest: /etc/d"])
    assert "- 'c'\n        - src: d\n          dest: /etc/d\n      subnet" in after


@pytest.mark.parametrize(("index", "line"), [(0, 0), (1, 1), (3, 3)])
def test_an_entry_goes_in_where_it_was_asked(index, line) -> None:
    before = file("kept:\n- 'a'\n- 'b' # second\n- 'c'\n")
    wanted = value(before)
    wanted.insert(index, "new")
    after = saved(before, wanted)
    assert changed(before, after) == ([], ["- new"])
    assert after.split("kept:\n")[1].splitlines()[line] == "      - new"


def test_an_entry_taken_out_leaves_the_others_and_their_comments() -> None:
    before = file(SITE)
    first, second, third = value(before)
    assert changed(before, saved(before, [second, third]))[1] == []
    assert changed(before, saved(before, [first, third])) == (
        ["- src: b.container", "dest: /etc/b  # beside a"],
        [],
    )
    assert changed(before, saved(before, [first, second])) == (["- 'c'"], [])


def test_a_value_changed_inside_an_entry_is_one_line() -> None:
    before = file(SITE)
    wanted = value(before)
    wanted[1]["dest"] = "/etc/other"
    assert changed(before, saved(before, wanted)) == (
        ["dest: /etc/b  # beside a"],
        ["dest: /etc/other  # beside a"],
    )
    wanted[1] = {"src": "other.container", "dest": "/etc/b"}
    after = saved(before, wanted)
    assert "      - src: other.container\n          dest: /etc/b  # beside a\n" in after


def test_an_entry_between_braces_is_written_again_and_no_other() -> None:
    before = file(SITE)
    wanted = value(before)
    wanted[0]["mode"] = "0600"
    after = saved(before, wanted)
    assert changed(before, after)[0] == [
        '- { src: \'a.container\', dest: "/etc/a", mode: "0644" }  # keep 0644'
    ]
    assert after.count("#") == before.count("#") - 1


def test_a_comment_goes_with_the_plain_value_it_was_beside() -> None:
    before = file("kept:\n  - 10.0.0.8 # the lab\n  - 10.0.0.9 # the site\n")
    after = saved(before, ["10.0.0.7", "10.0.0.9"])
    assert "- 10.0.0.7\n        - 10.0.0.9 # the site\n" in after


# Mappings


WORKLOADS = """\
    kept:
      # the supervision, asked for by the control room
      scada:
        quadlets: ['../files/scada.pod']  # one pod, three containers
        preferred_host: node3
      "p71":
        rbd: { size: 1G, mount: /data }
        quadlets:
          - ../files/p71.container # the image is delivered
          - ../files/p71.volume
      # the last one
      p72: {quadlets: [../files/p72.container]}
"""


def test_a_workload_added_leaves_the_others_and_their_comments() -> None:
    before = file(WORKLOADS)
    wanted = {**value(before), "yes": {"quadlets": ["../files/new.container"]}}
    assert changed(before, saved(before, wanted)) == (
        [],
        ['"yes":', "quadlets:", "- ../files/new.container"],
    )


def test_a_workload_changed_is_changed_where_it_differs() -> None:
    before = file(WORKLOADS)
    wanted = value(before)
    wanted["scada"]["preferred_host"] = "node1"
    wanted["p71"]["quadlets"].append("../files/p71.network")
    assert changed(before, saved(before, wanted)) == (
        ["preferred_host: node3"],
        ["preferred_host: node1", "- ../files/p71.network"],
    )
    wanted = value(before)
    del wanted["scada"]["preferred_host"]
    wanted["p72"]["pinned_host"] = "node2"
    removed, added = changed(before, saved(before, wanted))
    assert removed == [
        "preferred_host: node3",
        "p72: {quadlets: [../files/p72.container]}",
    ]
    assert added[0] == "p72:"


def test_a_workload_taken_out_leaves_the_others_and_their_comments() -> None:
    before = file(WORKLOADS)
    wanted = value(before)
    del wanted["p71"]
    after = saved(before, wanted)
    assert changed(before, after)[1] == []
    assert "node3\n        # the last one\n        p72: {quadlets" in after


def test_the_last_workload_taken_out_leaves_an_empty_mapping() -> None:
    assert "      kept: {}\n      subnet" in saved(file("kept:\n  a:\n    b: 1\n"), {})


# What is not changed, and what cannot be kept


@pytest.mark.parametrize(
    "written",
    [
        SITE,
        WORKLOADS,
        "kept: [ 'a',  b ] # two\n",
        "kept: 'plain' # said so\n",
        "kept: >-\n  folded\n  text\n",
        "kept: 0x10\n",
    ],
)
def test_a_value_the_file_already_holds_is_not_written_again(written) -> None:
    before = file(written)
    assert saved(before, value(before)) == before


@pytest.mark.parametrize(
    ("written", "wanted"),
    [("kept: '1'\n", 1), ("kept: 1\n", True), ("kept:\n  - 1\n", ["1"])],
)
def test_a_value_of_another_kind_is_written(written, wanted) -> None:
    got = value(saved(file(written), wanted))
    assert got == wanted and [*map(type, [got])] == [type(wanted)]
    assert repr(got) == repr(wanted)


@pytest.mark.parametrize(
    "written",
    [
        "kept:\n  -\n    a: 1\n  - b: 2\n",
        "kept:\n  - - 1\n    - 2\n  - 3\n",
        "kept:\n  - ? a\n    : 1\n  - b: 2\n",
        "kept:\n  - &one {a: 1}\n  - *one\n  - b: 2\n",
        "kept:\n  - &one\n    a: 1\n  - <<: *one\n    b: 2\n",
        "kept:\n  - |\n    text\n\n  - b: 2\n",
        "kept: !!seq\n  - a: 1\n  - b: 2\n",
        "kept: &all\n  - a: 1\n  - b: 2\n",
    ],
)
@pytest.mark.parametrize("act", ["add", "drop", "change"])
def test_a_layout_nobody_foresaw_still_ends_on_the_value_asked(written, act) -> None:
    """Whole if need be, and right in every case: `saved` compares the value."""
    before = file(written)
    wanted = value(before)
    if act == "add":
        wanted.append({"new": "yes"})
    elif act == "drop":
        wanted.pop()
    else:
        wanted[-1] = {"b": [3, {"c": None}]}
    after = saved(before, wanted)
    assert after.startswith(HEAD) and after.endswith(TAIL)


def test_a_file_with_windows_line_ends_keeps_them_in_a_list() -> None:
    before = file(SITE).replace("\n", "\r\n")
    after = saved(before, [*value(before), "d"])
    assert after.count("\n") == after.count("\r\n") == before.count("\n") + 1


def test_a_list_ending_the_file_with_no_newline_takes_an_entry() -> None:
    before = f"{HEAD}      kept:\n        - 'a' # first"
    assert saved(before, ["a", "b"]) == f"{before}\n        - b\n"
