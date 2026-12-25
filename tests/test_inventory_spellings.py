# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The ways a person writes an inventory by hand, and what is made of each.

YAML has several spellings for one value, and Ansible reads all of them. A form
has to save into every one, or say in words that it cannot, and a value this
service cannot read has to be named rather than take the pages down.
"""

from __future__ import annotations

import json
import subprocess
import textwrap

import pytest
import yaml

from app.inventory.editor import (
    Scope,
    UneditableInventory,
    add_guest,
    edit,
    guest_entries,
    remove_guest,
    set_variables,
)
from app.inventory.fidelity import unintended_changes
from app.inventory.model import Inventory
from app.inventory.parser import InvalidInventory, parse
from app.inventory.references import Roots, check, in_use, references
from app.inventory.resolve import resolve
from app.inventory.validation import Level, validate
from tests.conftest import ANSIBLE_INVENTORY

NODE = "all:\n  hosts:\n    node1:\n      ansible_host: 10.0.0.1\n"
REST = "      network_interface: eno1\n    node2:\n      ansible_host: 10.0.0.2\n"


def file(*lines: str) -> str:
    """Two machines, the first one carrying these lines."""
    return NODE + "".join(f"      {line}\n" for line in lines) + REST


def saved(document: str, **wanted: object) -> str:
    """The file after a form's save, held to what the save asked for."""
    changes = {"node1": wanted}
    after = edit(document, changes)
    assert set_variables(document, Scope("host", "node1"), wanted) == after
    assert unintended_changes(document, after, changes) == []
    return after


# Saving into each spelling


@pytest.mark.parametrize("value", [["10.0.0.7"], "10.0.0.7", None])
@pytest.mark.parametrize(
    "written",
    [
        ("dns_servers:", "- 10.0.0.8", "- 10.0.0.9"),
        ("dns_servers:", "", "- 10.0.0.8", "# the second", "- 10.0.0.9"),
        ("dns_servers:", "  - 10.0.0.8", "  - 10.0.0.9"),
        ("dns_servers: [10.0.0.8, 10.0.0.9]",),
        ("dns_servers: [", "  10.0.0.8,", "]"),
        ("dns_servers: [10.0.0.8,", "  10.0.0.9]"),
    ],
)
def test_a_list_is_replaced_whole_however_it_is_laid_out(written, value) -> None:
    document = file(*written)
    after = saved(document, dns_servers=value)
    assert "10.0.0.8" not in after
    assert after.startswith(NODE) and after.endswith(REST)


def test_a_comment_at_the_margin_does_not_cut_a_list_in_two() -> None:
    document = file("dns_servers:", "  - 10.0.0.8").replace(
        "- 10.0.0.8\n", "- 10.0.0.8\n# the second\n        - 10.0.0.9\n"
    )
    assert "10.0.0.9" not in saved(document, dns_servers=["10.0.0.7"])


@pytest.mark.parametrize(
    ("line", "wanted"),
    [
        ("subnet: 24 # mask", "subnet: 25 # mask"),
        ("subnet:  # mask", "subnet: 25  # mask"),
        ("subnet:", "subnet: 25"),
        ("subnet: ~", "subnet: 25"),
        ("subnet: it's one # mask", "subnet: 25 # mask"),
        ("subnet: 'it''s # one' # mask", "subnet: 25 # mask"),
        ("subnet: a#b", "subnet: 25"),
        ('"subnet": 24', '"subnet": 25'),
    ],
)
def test_a_value_is_replaced_and_its_comment_kept(line, wanted) -> None:
    assert saved(file(line), subnet=25) == file(wanted)


def test_a_value_left_empty_on_the_last_line_is_filled() -> None:
    assert saved(f"{NODE}      subnet:", subnet=25) == f"{NODE}      subnet: 25\n"


def test_a_comment_at_the_margin_does_not_cut_a_mapping_in_two() -> None:
    """Where a new variable goes, and where a guest taken out ends."""
    lines = ("dns_servers:", "  - 10.0.0.8", "  - 10.0.0.9", "motd: |", "  hello")
    document = file(*lines).replace("        - 10.0.0.9", "# old\n        - 10.0.0.9")
    assert "# old\n        - 10.0.0.9\n" in saved(document, subnet=25)

    guests = document.replace(REST, "") + "VMs:\n  hosts:\n    guest1:\n"
    guests += "      bridges:\n        - {name: br0}\n# old\n        - {name: br1}\n"
    guests += "      motd: |\n        hello\n\n    guest2:\n"
    after = remove_guest(guests, "guest1")
    assert after.endswith("VMs:\n  hosts:\n\n    guest2:\n")


@pytest.mark.parametrize(
    "written",
    [("dns_servers: [10.0.0.8]  # site",), ("dns_servers:  # site", "- 10.0.0.8")],
)
def test_a_comment_beside_a_list_survives_the_list(written) -> None:
    after = saved(file(*written), dns_servers=["10.0.0.7"])
    assert "dns_servers:  # site\n" in after


def test_a_file_with_windows_line_ends_keeps_them() -> None:
    document = file("subnet: 24").replace("\n", "\r\n")
    after = saved(document, subnet=25, gateway_addr="10.0.0.254")
    assert after.count("\n") == after.count("\r\n") == document.count("\n") + 1


def test_a_variable_received_through_a_merge_key_is_overridden_beside_it() -> None:
    document = (
        "all:\n  hosts:\n    node0: &common\n      subnet: 24\n    node1:\n"
        "      <<: *common\n      ansible_host: 10.0.0.1\n"
    )
    assert "node0: &common\n      subnet: 24\n" in saved(document, subnet=25)
    with pytest.raises(UneditableInventory, match="subnet"):
        edit(document, {"node1": {"subnet": None}})


def test_the_keys_of_a_mapping_are_quoted_like_its_values() -> None:
    wanted = {"yes": 1, "52:54:00:00:00:01": 2}
    after = saved(file(), network_macs=wanted)
    assert resolve(after)["node1"]["network_macs"] == wanted


@pytest.mark.parametrize(
    "document",
    [
        "all:\n  hosts:\n    node1: {ansible_host: 10.0.0.1, subnet: 24}\n",
        "all:\n  hosts:\n    node1: {ansible_host: 10.0.0.1}\n",
        "all:\n  hosts: {node1: {ansible_host: 10.0.0.1}}\n",
        file("motd: a", "motd: b", "subnet: 24"),
        file("subnet: 24\t# mask"),
        file("subnet: &mask 24").replace("eno1\n", "eno1\n      other: *mask\n"),
    ],
)
def test_a_spelling_the_forms_cannot_save_into_is_refused_in_words(document) -> None:
    """The refusal a page shows, where the file was left to break the request."""
    with pytest.raises(UneditableInventory) as refused:
        edit(document, {"node1": {"subnet": 25}})
    assert "text editor" in str(refused.value)


def test_a_comment_the_forms_lose_track_of_is_refused_in_words() -> None:
    document = file("motd:  # hello", "  under", "")
    with pytest.raises(UneditableInventory, match="comments.*text editor"):
        edit(document, {"node1": {"subnet": 25}})
    assert guest_entries(document) == {}


def test_a_guest_goes_in_and_out_of_a_group_written_between_braces() -> None:
    document = file() + "VMs:\n  hosts: {}\n"
    after = add_guest(document, "guest1", {"vm_disk": "a.qcow2"})
    assert resolve(after)["guest1"] == {"vm_disk": "a.qcow2"}
    assert "guest1" not in resolve(remove_guest(after, "guest1"))

    full = file() + "VMs:\n  hosts: {guest1: {vm_disk: a.qcow2}}\n"
    for refused in (
        lambda: add_guest(full, "guest2", {"vm_disk": "b.qcow2"}),
        lambda: add_guest(full, "guest1", {"vm_disk": "b.qcow2"}, replace=True),
        lambda: remove_guest(full, "guest1"),
    ):
        with pytest.raises(UneditableInventory, match="text editor"):
            refused()


# What cannot be read is named


def findings(document: str, level: Level = Level.ERROR) -> dict[str, str]:
    found = validate(parse(document)).findings
    return {f.field or f.rule: f.message for f in found if f.level is level}


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("subnet", "255.255.255.0"),
        ("subnet", "/24"),
        ("subnet", "64"),
        ("subnet", "0"),
        ("subnet", "true"),
        ("ptp_domain_number", "300"),
        ("ptp_domain_number", "main"),
        ("dns_servers", "10"),
        ("dns_servers", "{first: 10.0.0.8}"),
        ("ntp_servers", "true"),
    ],
)
def test_a_value_of_the_wrong_kind_is_an_error_and_not_a_crash(variable, value) -> None:
    said = findings(file(f"{variable}: {value}"))[variable]
    assert str(yaml.safe_load(value)) in said


def test_a_template_this_service_cannot_evaluate_is_a_warning() -> None:
    document = file("subnet: '{{ mask }}'")
    assert "subnet" not in findings(document)
    assert "{{ mask }}" in findings(document, Level.WARNING)["subnet"]


def test_a_value_left_empty_is_read_as_absent() -> None:
    node = parse(file("subnet:", "dns_servers:", "ptp_domain_number:")).hosts["node1"]
    assert (node.subnet, node.dns_servers, node.ptp_domain_number) == (24, [], None)


def test_addresses_separated_by_spaces_are_several_servers() -> None:
    """`network_resolved` passes a string through to `DNS=`, which splits it."""
    node = parse(file("dns_servers: 10.0.0.8 10.0.0.9")).hosts["node1"]
    assert node.dns_servers == ["10.0.0.8", "10.0.0.9"]


@pytest.mark.parametrize(
    ("document", "named"),
    [
        ("all:\n  hosts:\n    123:\n      ansible_host: 10.0.0.1\n", "123"),
        ("all:\n  hosts:\n    yes:\n    node1:\n", "True"),
        (NODE + "1:\n  hosts:\n    node1:\n", "1"),
        (file("1: a", "b: c"), "1"),
    ],
)
def test_a_name_yaml_reads_as_something_else_is_refused_by_name(
    document, named
) -> None:
    with pytest.raises(InvalidInventory, match=rf"{named}.*quot"):
        parse(document)


def test_a_group_holding_itself_is_refused() -> None:
    with pytest.raises(InvalidInventory, match="itself"):
        parse("all: &a\n  hosts:\n    node1:\n  children:\n    inner: *a\n")


@pytest.mark.parametrize("value", ["4-7,8-x", "4-7,9-8", "domain,4-7,abc", "4-7,-9"])
def test_a_cpu_list_with_a_part_nobody_reads_is_refused(value) -> None:
    assert value in findings(file(f"isolcpus: '{value}'"))["isolcpus"]


@pytest.mark.parametrize("value", ["4-7", "4-7, 12", "nohz,domain,managed_irq,4-7", 4])
def test_a_cpu_list_the_kernel_reads_is_accepted(value) -> None:
    assert "isolcpus" not in findings(file(f"isolcpus: {json.dumps(value)}"))


@pytest.mark.parametrize("value", ["false", "no", "False", "off", "0"])
def test_a_quoted_no_on_force_is_refused_since_ansible_reads_a_yes(value) -> None:
    """`when: hostvars[item].force` is true for any text that is not empty."""
    document = file() + f"VMs:\n  hosts:\n    guest1:\n      force: '{value}'\n"
    assert parse(document).guests["guest1"].force is True
    assert "destroy" in findings(document)["force"]


@pytest.mark.parametrize(
    ("value", "read"), [("'no'", False), ("'False'", False), ("'yes'", True)]
)
def test_a_quoted_enable_is_read_the_way_the_module_reads_it(value, read) -> None:
    document = file() + f"VMs:\n  hosts:\n    guest1:\n      enable: {value}\n"
    assert parse(document).guests["guest1"].enable is read


# The pages, over a file somebody wrote


def test_a_value_nobody_can_read_leaves_the_pages_and_the_form_working(
    signed_in, settings
) -> None:
    refused = signed_in.post(
        "/api/v1/inventory/import", json={"document": file("subnet: 255.255.255.0")}
    )
    assert refused.status_code == 422
    assert "255.255.255.0" in json.dumps(refused.json())

    alone = NODE + "      network_interface: eno1\n      subnet: 255.255.255.0\n"
    path = settings.inventory_dir / "inventory.yaml"
    path.write_text(alone)
    for page in ("inventory", "vms", "containers", "playbooks", "realtime"):
        assert signed_in.get(f"/api/v1/{page}").status_code < 500, page

    fixed = signed_in.patch(
        "/api/v1/inventory/hosts/node1", json={"changes": {"subnet": 24}}
    )
    assert fixed.status_code == 200, fixed.text
    assert path.read_text() == alone.replace("255.255.255.0", "24")


@pytest.mark.parametrize(
    "changes",
    [
        {"subnet": "abc"},
        {"subnet": 99},
        {"ptp_domain_number": 999},
        {"dns_servers": "10.0.0.8"},
        {"dns_servers": 5},
        {"ansible_host": 5},
        {"isolcpus": [4]},
        {"admin_user": {"name": "ops"}},
        {"extra": 5},
    ],
)
def test_the_form_refuses_a_value_of_the_wrong_kind(
    signed_in, settings, changes
) -> None:
    path = settings.inventory_dir / "inventory.yaml"
    path.write_text(NODE + "      network_interface: eno1\n")
    before = path.read_text()
    answer = signed_in.patch("/api/v1/inventory/hosts/node1", json={"changes": changes})
    assert answer.status_code == 422
    assert next(iter(changes)) in answer.json()["error"]["message"]
    assert path.read_text() == before


@pytest.mark.parametrize(("value", "written"), [("16", "16"), (16, "16"), (None, "24")])
def test_the_form_reads_a_prefix_length_and_an_empty_one(
    signed_in, settings, value, written
) -> None:
    path = settings.inventory_dir / "inventory.yaml"
    path.write_text(NODE + "      network_interface: eno1\n      subnet: 20\n")
    answer = signed_in.patch(
        "/api/v1/inventory/hosts/node1", json={"changes": {"subnet": value}}
    )
    assert answer.status_code == 200, answer.text
    assert f"subnet: {written}\n" in path.read_text()


def test_a_file_the_forms_cannot_save_into_answers_with_the_reason(
    signed_in, settings
) -> None:
    (settings.inventory_dir / "inventory.yaml").write_text(
        "all:\n  hosts:\n"
        "    node1: {ansible_host: 10.0.0.1, network_interface: eno1, subnet: 24}\n"
    )
    answer = signed_in.patch(
        "/api/v1/inventory/hosts/node1", json={"changes": {"subnet": 25}}
    )
    assert 400 <= answer.status_code < 500
    assert "text editor" in answer.text


# The files an inventory names


@pytest.mark.parametrize(
    "spec", ["{quadlets: 5}", "{quadlets: web.container}", "{quadlets: {a: b}}"]
)
def test_quadlets_that_are_no_list_name_no_file(spec) -> None:
    document = f"all:\n  vars:\n    cluster_containers:\n      web: {spec}\n" + NODE[5:]
    assert references(document) == []
    assert in_use(document) == set()


@pytest.mark.parametrize("path", ["a**b", "**", "a[1", "../../x"])
def test_a_path_is_looked_for_as_it_is_written(path, tmp_path) -> None:
    """Under the roles too, where a star is a character of a name like another."""
    held = tmp_path / "roles" / "some_role" / "files"
    held.mkdir(parents=True)
    (held / "other").write_text("")
    guest = f"VMs:\n  hosts:\n    guest1:\n      vm_disk: '{path}'\n"
    roots = Roots(inventory=tmp_path / "folder", collection=tmp_path)
    assert [found.found for found in check(NODE + guest, roots)] == [False]


def test_a_path_this_service_may_not_open_is_missing(tmp_path, monkeypatch) -> None:
    """The scan is part of every reading of the inventory, so it answers."""

    def refused(self, **_) -> bool:
        raise PermissionError(13, "Permission denied", str(self))

    guest = "VMs:\n  hosts:\n    guest1:\n      vm_disk: /shut/disk.qcow2\n"
    guest += "    guest2:\n      vm_disk: disk.qcow2\n"
    with monkeypatch.context() as patched:
        patched.setattr("pathlib.Path.exists", refused)
        found = check(NODE + guest, Roots(inventory=tmp_path))
    assert [reference.found for reference in found] == [False, False]


# The order Ansible applies


@pytest.mark.parametrize(
    "document",
    [
        """
        zeta:
          hosts:
            node1: {a: first, b: kept}
        alpha:
          hosts:
            node1: {a: last}
        """,
        """
        zeta:
          hosts:
            node1: {a: first}
          children:
            inner:
              hosts:
                node1: {a: last}
        alpha: {}
        """,
        """
        zeta:
          children:
            inner:
              hosts:
                node1: {a: first}
          hosts:
            node1: {a: last}
        """,
        """
        alpha:
          vars: {a: wins, ansible_group_priority: 10}
          hosts: {node1: }
        zeta:
          vars: {a: loses}
          hosts: {node1: }
        """,
        """
        alpha:
          hosts: node1
          vars: {a: 1}
        """,
    ],
)
def test_a_host_written_in_several_places_receives_what_ansible_gives_it(
    document, tmp_path
) -> None:
    text = textwrap.dedent(document)
    path = tmp_path / "inventory.yaml"
    path.write_text(text)
    asked = subprocess.run(
        [ANSIBLE_INVENTORY, "-i", str(path), "--host", "node1"],
        capture_output=True,
        text=True,
        check=True,
    )
    ours = resolve(text)["node1"]
    ours.pop("ansible_group_priority", None)
    assert ours == json.loads(asked.stdout)


def test_two_machines_on_one_address_spelt_twice_are_told_apart() -> None:
    document = (
        file().replace("10.0.0.1", "'fd00::1'").replace("10.0.0.2", "'FD00:0::1'")
    )
    rules = {f.rule for f in validate(parse(document)).errors()}
    assert "addresses_are_unique" in rules


def test_the_model_handed_out_is_the_callers_own() -> None:
    document = file("dns_servers: [10.0.0.8]")
    first: Inventory = parse(document)
    first.hosts["node1"].dns_servers.append("10.0.0.9")
    assert parse(document).hosts["node1"].dns_servers == ["10.0.0.8"]
