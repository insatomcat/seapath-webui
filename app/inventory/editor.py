# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Changing one variable in an inventory without rewriting the file.

The service used to save by rendering the whole model back to YAML. For a file
it wrote itself that is harmless. For a file an engineer wrote it is a
catastrophe with a clean exit code: the model holds a dozen fields, a real
inventory holds fifty, and the render keeps the dozen.

So a save is an edit, and an edit touches the lines it changes. Everything else
in the file survives byte for byte, comments and layout included, which is what
makes `git log` on this repository worth reading: one form submission is one
line of diff.

The mechanics come from `ruamel.yaml`, used here as a parser that reports
positions rather than as a writer. Every mapping it loads carries the line and
column of each key and each value, so a change becomes a splice into the
original text.

Two rules decide where a change lands:

- A variable already on the host is changed where it sits.
- A variable the host inherits from a group is written **on the host**, as an
  override. The form edits one machine, and rewriting the group would silently
  change the other two.

A variable holding a list or a mapping is changed the same way, entry by entry:
a container added to the uploads of a site is the lines of that container, and
the entries beside it keep their layout and their comments.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import yaml as pyyaml
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.error import YAMLError as RuamelYAMLError
from ruamel.yaml.scalarstring import DoubleQuotedScalarString, LiteralScalarString

from app.inventory.model import GUEST_GROUP
from app.inventory.resolve import ROOT, groups, load, resolve


class UneditableInventory(Exception):
    """The change cannot be expressed as an edit to this file.

    Raised rather than guessed at. A save that mangled a file it did not
    understand would be exactly the failure this module exists to prevent.
    """


class GuestDeclared(UneditableInventory):
    """The name belongs to a guest the file already declares.

    Told apart from a machine of the same name because it has a remedy: the
    declaration written over the entry, on request. A machine is refused
    either way.
    """


def edit(document: str, changes: dict[str, dict[str, Any]]) -> str:
    """Apply per host variable changes, touching only the lines they occupy."""
    if not changes:
        return document

    loaded = _load(document)
    if loaded is None:
        raise UneditableInventory("The inventory is empty.")

    lines = document.splitlines(keepends=True)
    inherited = _inherited(loaded)
    splices: list[_Splice] = []

    for host, variables in changes.items():
        entries = _host_entries(loaded, host)
        if not entries:
            raise UneditableInventory(
                f"{host} has no entry of its own in this inventory, so there is "
                "nowhere to write its variables."
            )
        for variable, value in sorted(variables.items()):
            mapping = _holding(entries, variable)
            splices.append(_change(lines, mapping, host, variable, value, inherited))

    return _apply(lines, splices)


@dataclass(frozen=True)
class Scope:
    """Where a variable is written: on one host, or on one group.

    The form that edits a machine writes on the host, always, because the
    alternative silently changes the other machines of its group. A container
    is the other case: a quadlet is uploaded to a group of machines by one
    entry, and splitting that entry across the hosts of the group would turn
    one line an operator can read into three that have to be kept equal.

    So the scope is asked rather than deduced, and it is written down: the page
    offers the groups and the machines, and what it writes lands exactly where
    the operator said.
    """

    kind: str
    """`host` or `group`."""
    name: str

    @property
    def is_group(self) -> bool:
        return self.kind == "group"


def set_variables(document: str, scope: Scope, variables: dict[str, Any]) -> str:
    """Write whole variables at one scope, touching only the lines they occupy.

    The same splice `edit` makes, with the group case added and the inheritance
    rule left to the caller. `edit` refuses to write what a host inherits,
    which is right for a form editing one machine: the value it holds is the
    group's, and overriding it silently is the failure. Here the caller has
    already resolved which scope carries the variable, because appending to a
    list means reading the list first, and the answer to "which list" is the
    same answer as "where does this write go".
    """
    if not variables:
        return document

    loaded = _load(document)
    if loaded is None:
        raise UneditableInventory("The inventory is empty.")
    if not isinstance(loaded, dict):
        raise UneditableInventory("The inventory is not a mapping of groups.")

    lines = document.splitlines(keepends=True)
    if scope.is_group:
        splices = _group_variables(lines, loaded, scope.name, variables)
    else:
        entries = _host_entries(loaded, scope.name)
        if entries:
            splices = [
                splice
                for variable, value in sorted(variables.items())
                for splice in _splices(
                    lines, _holding(entries, variable), {variable: value}
                )
            ]
        else:
            splices = _bare_host(lines, loaded, scope.name, variables)

    return _apply(lines, splices)


def _bare_host(
    lines: list[str], loaded: Any, host: str, variables: dict[str, Any]
) -> list[_Splice]:
    """The first variables of a host declared by its name alone.

    `ABBICT:` with nothing under it is how a guest that already runs is
    declared, and how most hand written files list their guests. Its line is
    replaced by the same key with the variables under it, the way an empty
    `vars:` is replaced above.
    """
    for group in _group_bodies(loaded):
        hosts = group.get("hosts")
        if not isinstance(hosts, CommentedMap):
            continue
        if host not in hosts or hosts[host]:
            continue
        _require_lines(hosts)
        written = {
            variable: value for variable, value in variables.items() if not _gone(value)
        }
        if not written:
            return []
        key_line, key_column = hosts.lc.key(host)
        replacement = [f"{' ' * key_column}{host}:\n"]
        for variable, value in sorted(written.items()):
            replacement.extend(_emit(variable, value, key_column + 2))
        return [_Splice(key_line, key_line + 1, replacement)]
    raise UneditableInventory(
        f"{host} has no entry of its own in this inventory, so there is "
        "nowhere to write its variables."
    )


def _group_variables(
    lines: list[str], loaded: Any, group: str, variables: dict[str, Any]
) -> list[_Splice]:
    """The variables into a group's `vars`, creating the block if it has none."""
    body = _named_group(loaded, group)
    if body is None:
        raise UneditableInventory(
            f"This inventory declares no group called {group}, so there is "
            "nowhere to write a variable for it."
        )

    mapping = body.get("vars")
    if isinstance(mapping, dict) and mapping:
        return _splices(lines, mapping, variables)

    written = {
        variable: value for variable, value in variables.items() if not _gone(value)
    }
    if not written:
        # Every variable of this write is one to remove, and the group carries
        # none of them. Removing what is not there changes nothing, and writing
        # an empty `vars:` block to say so would be a change nobody asked for.
        return []

    if "vars" in body:
        # `vars:` with nothing under it. Replaced whole, since there is no
        # first key to take an indentation from.
        key_line, key_column = body.lc.key("vars")
        end = _block_end(lines, key_line + 1, key_column)
        return [_Splice(key_line, end, _vars_lines(written, key_column))]

    column = _mapping_column(body)
    start = _mapping_end(lines, body)
    return [_Splice(start, start, _vars_lines(written, column))]


def _vars_lines(variables: dict[str, Any], column: int) -> list[str]:
    written = [f"{' ' * column}vars:\n"]
    for variable, value in sorted(variables.items()):
        written.extend(_emit(variable, value, column + 2))
    return written


def _splices(
    lines: list[str], mapping: Any, variables: dict[str, Any]
) -> list[_Splice]:
    """One splice per variable, leaving out the ones with nothing to do."""
    made = [
        _write(lines, mapping, variable, value)
        for variable, value in sorted(variables.items())
    ]
    return [splice for splice in made if splice is not None]


def _gone(value: Any) -> bool:
    """A value that asks for the variable to go, as `edit` reads one.

    `None`, an empty list and an empty string, which is what
    `fidelity.unintended_changes` calls wanted gone. The two have to agree: a
    write that put `exclude_vm: ''` in the file while the intent said the
    variable should be absent is refused as a change nobody asked for, and
    rightly, because an inventory carrying an empty pattern says something
    different from one that is silent.
    """
    return value is None or value == [] or value == ""


def _write(lines: list[str], mapping: Any, variable: str, value: Any) -> _Splice | None:
    if _gone(value):
        # Nothing to remove, so nothing to write. The caller's intent is that
        # the variable is absent, and it already is.
        return _delete(lines, mapping, variable) if variable in mapping else None
    if _written_in(mapping, variable):
        return _replace(lines, mapping, variable, value)
    return _insert(lines, mapping, variable, value)


class _Splice:
    def __init__(self, start: int, end: int, replacement: list[str]) -> None:
        self.start = start
        self.end = end
        self.replacement = replacement


def _apply(lines: list[str], splices: list[_Splice]) -> str:
    """The splices, applied bottom up so an earlier one cannot move a later one.

    A file whose last line has no newline often ends on the mapping a line is
    appended to. Written as is, the new line lands on the end of that one, and
    `debian13:` followed by a new guest becomes a single line YAML refuses. The
    newline is restored before anything is written after it.

    A file with Windows line ends keeps them, the new lines included: a mix
    would show every line of the file as changed in the next editor to open it.
    """
    windows = bool(lines) and lines[0].endswith("\r\n")
    text = "".join(_spliced(lines, splices))
    if windows:
        text = re.sub(r"(?<!\r)\n", "\r\n", text)
    try:
        load(text)
    except pyyaml.YAMLError as error:
        # A spelling none of the cases above provide for. The write is given up
        # here, in words, and the file is left as it was.
        raise UneditableInventory(
            f"This change cannot be written into the file as it is laid out. {_BY_HAND}"
        ) from error
    return text


def _spliced(lines: list[str], splices: list[_Splice]) -> list[str]:
    made = list(lines)
    for splice in sorted(splices, key=lambda s: s.start, reverse=True):
        if splice.replacement and splice.start > 0:
            before = made[splice.start - 1]
            if not before.endswith("\n"):
                made[splice.start - 1] = before + "\n"
        made[splice.start : splice.end] = splice.replacement
    return made


# What every refusal over a spelling ends on.
_BY_HAND = "Make it in the text editor of the Inventory page."


def _load(document: str) -> Any:
    """The file with the position of everything it holds.

    Stricter than Ansible on one point: a key written twice in one mapping,
    where Ansible keeps the last one. Which of the two lines a form should write
    is not for this module to choose.
    """
    try:
        return _yaml().load(document)
    except NotImplementedError as error:
        # What ruamel answers to a comment beside a key whose value starts on
        # the next line, with a blank line after it.
        raise UneditableInventory(
            "The forms cannot write into this file: one of its comments sits "
            f"where they lose track of it. {_BY_HAND}"
        ) from error
    except RuamelYAMLError as error:
        problem = getattr(error, "problem", None) or "it is not valid YAML"
        raise UneditableInventory(
            f"The forms cannot write into this file: {problem}. {_BY_HAND}"
        ) from error


def _yaml() -> YAML:
    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.width = 4096
    yaml.indent(mapping=2, sequence=4, offset=2)
    return yaml


def _change(
    lines: list[str],
    mapping: Any,
    host: str,
    variable: str,
    value: Any,
    inherited: dict[str, dict[str, str]],
) -> _Splice:
    present = variable in mapping

    if value is None or value == [] or value == "":
        if not present:
            source = inherited.get(host, {}).get(variable)
            if source is not None:
                raise UneditableInventory(
                    f"{variable} comes from the group {source}, and removing it "
                    f"from {host} alone would need an override this service "
                    "does not write yet."
                )
            # Absent already, so the change is a change to nothing.
            return _Splice(0, 0, lines[0:0])
        return _delete(lines, mapping, variable)

    if _written_in(mapping, variable):
        return _replace(lines, mapping, variable, value)
    return _insert(lines, mapping, variable, value)


def _replace(lines: list[str], mapping: Any, variable: str, value: Any) -> _Splice:
    _require_lines(mapping)
    key_line, key_column = mapping.lc.key(variable)
    end = _value_end(lines, key_line, key_column)
    kept = _where_it_differs(lines, key_line, key_column, end, value)
    if kept is not None:
        return _Splice(key_line, end, kept)
    head, tail = _around(lines, key_line, key_column)

    # What could not be changed entry by entry goes whole, and the new value is
    # written in its place, with what the first line said beside the key.
    # A mapping or a list replacing a value written on the key's line, such
    # as `cluster_containers: {}` once its last workload has gone, is written
    # as a block in its place: put after the key, it would not be YAML.
    if isinstance(value, list | dict) or _multiline(value) or end > key_line + 1:
        first, *rest = _emit(variable, value, key_column)
        return _Splice(key_line, end, [f"{first.rstrip()}{tail}\n", *rest])

    return _Splice(key_line, end, [f"{head} {_scalar(value)}{tail}\n"])


def _where_it_differs(
    lines: list[str], key_line: int, key_column: int, end: int, value: Any
) -> list[str] | None:
    """The lines of a variable, changed only in the entries that differ.

    None where that cannot be done: the value holds nothing of the new one, or
    is written in a way whose entries have no lines of their own. The caller
    then writes it whole, which is right for any spelling and costs the layout.

    The result is read back before it is trusted, so a layout nobody foresaw
    ends in that second case rather than on a wrong value.
    """
    block = lines[key_line:end]
    held = _reread("".join(block))
    if not isinstance(held, dict) or len(held) != 1:
        # An alias to an anchor written elsewhere in the file is one way here.
        return None
    [(variable, current)] = held.items()
    if _same(current, value):
        return block

    found = _nodes("".join(block)).get((0, key_column))
    splices = _differences(block, found[1], current, value) if found else None
    if splices is None:
        return None
    made = _spliced(block, splices)
    return made if _same(_reread("".join(made)), {variable: value}) else None


def _same(one: Any, other: Any) -> bool:
    """Equal and of one kind all the way down: `1`, `'1'` and `true` are three."""
    if isinstance(one, dict) and isinstance(other, dict):
        return len(one) == len(other) and all(
            _same(a, b) and _same(one[a], other[b])
            for a, b in zip(sorted(one, key=repr), sorted(other, key=repr), strict=True)
        )
    if isinstance(one, list) and isinstance(other, list):
        return len(one) == len(other) and all(
            _same(a, b) for a, b in zip(one, other, strict=True)
        )
    if isinstance(one, str) and isinstance(other, str):
        # ruamel hands out strings of its own classes, which remember a quote.
        return str(one) == str(other)
    return type(one) is type(other) and bool(one == other)


def _differences(
    lines: list[str], node: Any, current: Any, value: Any
) -> list[_Splice] | None:
    """What takes the entries of `node` from one value to the other."""
    if not isinstance(node, pyyaml.CollectionNode) or node.flow_style:
        return None
    if not current or not value or len(node.value) != len(current):
        return None
    if isinstance(current, list) and isinstance(value, list):
        return _items(lines, node, current, value)
    if isinstance(current, dict) and isinstance(value, dict):
        return _keys(lines, node, current, value)
    return None


def _items(
    lines: list[str], node: Any, current: list[Any], value: list[Any]
) -> list[_Splice] | None:
    """The entries of a block list, those at both ends that agree left alone."""
    column = node.start_mark.column
    if not all(_opens(lines, item, column) for item in node.value):
        return None

    shortest = min(len(current), len(value))
    first = 0
    while first < shortest and _same(current[first], value[first]):
        first += 1
    last = 0
    while last < shortest - first and _same(current[-1 - last], value[-1 - last]):
        last += 1
    old = node.value[first : len(current) - last]
    was = current[first : len(current) - last]
    new = value[first : len(value) - last]

    if len(old) == len(new) and all(
        isinstance(a, dict) and isinstance(b, dict)
        for a, b in zip(was, new, strict=True)
    ):
        made: list[_Splice] = []
        for item, before, after in zip(old, was, new, strict=True):
            inside = _differences(lines, item, before, after)
            if inside is None:
                inside = [_Splice(*_extent(item), _entries([after], column))]
            made.extend(inside)
        return made

    if not first and not last:
        return None
    written = _entries(new, column)
    if old:
        # The first of the entries that go gives its place to the new ones.
        start, stop = _extent(old[0])
        return [
            _Splice(start, stop, written),
            *(_Splice(*_extent(item), []) for item in old[1:]),
        ]
    at = _extent(node.value[first - 1])[1] if first else _extent(node.value[0])[0]
    return [_Splice(at, at, written)]


def _keys(
    lines: list[str], node: Any, current: dict[Any, Any], value: dict[Any, Any]
) -> list[_Splice] | None:
    """The entries of a block mapping: changed, taken out, then added."""
    column = node.start_mark.column
    made: list[_Splice] = []
    for (key, held), name in zip(node.value, current, strict=True):
        line = key.start_mark.line
        before = lines[line][:column]
        if key.start_mark.column != column or before.strip(" -"):
            return None
        end = max(_last_line(held), line) + 1
        if name not in value:
            if before.strip():
                # The line also opens an entry of the list around this mapping.
                return None
            made.append(_Splice(line, end, []))
        elif not _same(current[name], value[name]):
            inside = _differences(lines, held, current[name], value[name])
            if inside is None:
                _, tail = _around(lines, line, column)
                opening, *rest = _pair(name, value[name], column)
                opening = f"{before}{opening.strip()}{tail}\n"
                inside = [_Splice(line, end, [opening, *rest])]
            made.extend(inside)
    if not any(name in value for name in current):
        return None

    bottom = max(max(_last_line(held), key.start_mark.line) for key, held in node.value)
    added = [name for name in value if name not in current]
    made.append(
        _Splice(
            bottom + 1,
            bottom + 1,
            [line for name in added for line in _pair(name, value[name], column)],
        )
    )
    return made


def _opens(lines: list[str], item: Any, column: int) -> bool:
    """Whether an entry of a list starts on the line of its dash, alone there."""
    mark = item.start_mark
    before = lines[mark.line][: mark.column]
    return before.startswith(" " * column + "-") and not before[column + 1 :].strip()


def _extent(item: Any) -> tuple[int, int]:
    """The lines of one entry, without the comments around it."""
    return item.start_mark.line, _last_line(item) + 1


def _entries(values: list[Any], column: int) -> list[str]:
    """Entries of a list as YAML, their dashes at `column`."""
    return _emit("items", values, column - 2)[1:] if values else []


def _pair(name: Any, value: Any, column: int) -> list[str]:
    """One entry of a mapping as YAML."""
    return _emit(_as_ansible(name), value, column)


def _insert(lines: list[str], mapping: Any, variable: str, value: Any) -> _Splice:
    _require_lines(mapping)
    column = _mapping_column(mapping)
    start = _mapping_end(lines, mapping)
    return _Splice(start, start, _emit(variable, value, column))


def _delete(lines: list[str], mapping: Any, variable: str) -> _Splice:
    _require_lines(mapping)
    if not _written_in(mapping, variable):
        raise UneditableInventory(
            f"{variable} comes from an entry this one repeats with `<<`, so "
            f"there is no line of its own to remove. {_BY_HAND}"
        )
    key_line, key_column = mapping.lc.key(variable)
    return _Splice(key_line, _value_end(lines, key_line, key_column), [])


def _multiline(value: Any) -> bool:
    return isinstance(value, str) and "\n" in value


def _emit(variable: str, value: Any, column: int) -> list[str]:
    """The variable as YAML, indented to sit where it is going."""
    buffer = io.StringIO()
    # A block scalar for anything with a newline in it. `extra_crm_cmd_to_run`
    # holds several `crm` lines, and dumped as an ordinary scalar it comes back
    # as one folded quoted string that nobody can read in a diff, which is the
    # thing this module exists to avoid.
    written = LiteralScalarString(value) if _multiline(value) else _as_ansible(value)
    _yaml().dump({variable: written}, buffer)
    pad = " " * column
    return [
        f"{pad}{line}\n" if line else "\n"
        for line in buffer.getvalue().rstrip("\n").splitlines()
    ]


def _scalar(value: Any) -> str:
    buffer = io.StringIO()
    _yaml().dump({"v": _as_ansible(value)}, buffer)
    return buffer.getvalue().rstrip("\n").split(":", 1)[1].strip()


def _as_ansible(value: Any) -> Any:
    """The value with every string Ansible would read as something else quoted.

    This file is written by ruamel, which resolves YAML 1.2, and read by
    Ansible, whose loader is PyYAML and resolves YAML 1.1. The two disagree,
    and a MAC address is where it hurts: 1.1 reads `52:54:00:e4:ff:02` as a
    sexagesimal integer, so a bridge written unquoted here reaches
    `guest.xml.j2` as 41135080953 and the domain it renders has a MAC nobody
    typed. `yes`, `no`, `on` and `off` go the same way, as booleans. The
    reference inventories quote their MACs, and this is the reason.

    Asked of PyYAML rather than answered from a list of patterns: the authority
    on how Ansible will read a line is the parser Ansible uses. A string that
    comes back as itself is left exactly as it was, so the ordinary value is
    still written bare and the diff still reads like a file somebody wrote.
    """
    if isinstance(value, str):
        return value if _reread(value) == value else DoubleQuotedScalarString(value)
    if isinstance(value, list):
        return [_as_ansible(item) for item in value]
    if isinstance(value, dict):
        return {_as_ansible(key): _as_ansible(item) for key, item in value.items()}
    return value


def _reread(text: str) -> Any:
    try:
        return pyyaml.safe_load(text)
    except pyyaml.YAMLError:
        return None


def _around(lines: list[str], key_line: int, key_column: int) -> tuple[str, str]:
    """The key's line up to its colon, and the comment that ends it.

    The comment is returned with the spaces before it, so a file that lines its
    comments up keeps the ones this write does not touch lined up with it.
    """
    text = lines[key_line].rstrip("\r\n")
    found = _nodes("".join(lines)).get((key_line, key_column))
    if found is None:
        raise UneditableInventory(
            f"Line {key_line + 1} is written in a way the forms do not read. {_BY_HAND}"
        )
    key, value = found
    colon = text.index(":", key.end_mark.column)
    after = colon + 1
    if value.end_mark.line == key_line and value.end_mark.column > after:
        after = value.end_mark.column
    # Outside the value a hash starts a comment once a space precedes it.
    comment = re.search(r"\s+#.*$", text[after:])
    return text[: colon + 1], comment.group() if comment else ""


def _value_end(lines: list[str], key_line: int, key_column: int) -> int:
    """The line after the last one a value occupies.

    The indentation says most of it, and says too little for a list whose items
    sit at the column of their key, which is how many people write one, and for
    a bracket closed there. The parser knows where those end.
    """
    end = _block_end(lines, key_line + 1, key_column)
    found = _nodes("".join(lines)).get((key_line, key_column))
    if found:
        end = max(end, _last_line(found[1]) + 1)
    while end > key_line + 1 and not lines[end - 1].strip():
        end -= 1
    return end


@lru_cache(maxsize=2)
def _nodes(document: str) -> dict[tuple[int, int], tuple[Any, Any]]:
    """Every key and value of the file, by the position of the key."""
    found: dict[tuple[int, int], tuple[Any, Any]] = {}
    seen: set[int] = set()
    stack = [pyyaml.compose(document, Loader=pyyaml.SafeLoader)]
    while stack:
        node = stack.pop()
        if node is None or id(node) in seen:
            continue
        seen.add(id(node))
        if isinstance(node, pyyaml.MappingNode):
            for key, value in node.value:
                found[(key.start_mark.line, key.start_mark.column)] = (key, value)
                stack.append(value)
        elif isinstance(node, pyyaml.SequenceNode):
            stack.extend(node.value)
    return found


def _last_line(node: Any) -> int:
    """The last line a value is written on.

    A block list ends where the next thing starts, comments in between
    included, so its end is read from its last item. A text introduced by `|`
    or `>` ends at the start of the line that follows it.
    """
    if isinstance(node, pyyaml.ScalarNode):
        after = node.style in ("|", ">") and node.end_mark.column == 0
        return node.end_mark.line - (1 if after else 0)
    if node.flow_style or not node.value:
        return node.end_mark.line
    if isinstance(node, pyyaml.MappingNode):
        return max(_last_line(value) for _, value in node.value)
    return max(_last_line(item) for item in node.value)


def _written_in(mapping: Any, variable: str) -> bool:
    """Whether the mapping has a line for this variable.

    One received through `<<: *common` is in the mapping and on no line of it.
    A line of its own wins over it, so writing it is an insertion.
    """
    return variable in (mapping.lc.data or {})


def _require_lines(mapping: Any) -> None:
    """Refuse an entry written between braces, which has no line per variable."""
    if mapping and mapping.fa.flow_style():
        raise UneditableInventory(
            f"The entry on line {mapping.lc.line + 1} is written between braces, "
            f"and the forms write one variable per line. {_BY_HAND}"
        )


def _block_end(lines: list[str], start: int, column: int) -> int:
    """The first line at or before `column`, which is where this block stops."""
    index = start
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped and len(lines[index]) - len(lines[index].lstrip()) <= column:
            break
        index += 1
    # Blank lines at the end belong to whatever follows, the way they do in
    # `_mapping_end`. Taking them with the block would delete the empty line a
    # site put between two sections every time a variable next to it changes.
    while index > start and not lines[index - 1].strip():
        index -= 1
    return index


def _mapping_column(mapping: Any) -> int:
    keys = list(mapping.lc.data or {})
    if keys:
        return mapping.lc.key(keys[0])[1]
    return mapping.lc.col


def _mapping_end(lines: list[str], mapping: Any) -> int:
    """Where to append a new key, which is after everything the mapping holds."""
    _require_lines(mapping)
    keys = list(mapping.lc.data or {})
    if not keys:
        return mapping.lc.line + 1
    first_line, column = mapping.lc.key(keys[0])
    # The indentation alone would stop at a comment written at the margin, with
    # half of the mapping under it.
    end = max(
        _block_end(lines, first_line + 1, column - 1),
        *(_value_end(lines, *mapping.lc.key(key)) for key in keys),
    )
    # Blank lines at the end of a block belong to whatever follows it.
    while end > first_line + 1 and not lines[end - 1].strip():
        end -= 1
    return end


def _host_entries(loaded: Any, host: str) -> list[Any]:
    """The mappings holding this host's own variables, in the file's order.

    Usually one. A host may carry variables under several groups, and the last
    entry of the file is the one Ansible keeps: see `resolve.own_variables`.
    """
    found: list[Any] = []

    def read(body: Any) -> None:
        for section, value in body.items() if isinstance(body, dict) else ():
            if not isinstance(value, dict):
                continue
            if section == "hosts" and isinstance(value.get(host), dict):
                if value[host]:
                    found.append(value[host])
            elif section == "children":
                for child in value.values():
                    read(child)

    for body in loaded.values() if isinstance(loaded, dict) else ():
        read(body)
    return found


def _holding(entries: list[Any], variable: str) -> Any:
    """The entry a variable of this host is written in, or is to be written in."""
    holders = [entry for entry in entries if variable in entry]
    return (holders or entries)[-1]


def _group_bodies(loaded: Any) -> list[Any]:
    """Every group body in the file, in both declaration shapes."""
    found: list[Any] = []
    stack = [body for body in loaded.values() if isinstance(body, dict)]
    while stack:
        body = stack.pop()
        found.append(body)
        children = body.get("children")
        if isinstance(children, dict):
            stack.extend(
                child for child in children.values() if isinstance(child, dict)
            )
    return found


def _inherited(loaded: Any) -> dict[str, dict[str, str]]:
    """For each host, which group each inherited variable comes from."""
    table = groups(loaded)
    everywhere = {host for group in table.values() for host in group.hosts}
    sources: dict[str, dict[str, str]] = {host: {} for host in everywhere}
    for group in table.values():
        members = _members(table, group.name) if group.name != ROOT else everywhere
        for host in members:
            for variable in group.variables:
                sources.setdefault(host, {})[variable] = group.name
    return sources


def _members(table: dict, name: str) -> set[str]:
    seen: set[str] = set()
    hosts: set[str] = set()
    stack = [name]
    while stack:
        current = stack.pop()
        if current in seen or current not in table:
            continue
        seen.add(current)
        hosts.update(table[current].hosts)
        stack.extend(table[current].children)
    return hosts


def add_guest(
    document: str,
    name: str,
    variables: dict[str, Any],
    group: str = GUEST_GROUP,
    replace: bool = False,
) -> str:
    """Declare a guest in `VMs`, or in one of its two deployment children.

    The one write this module makes that adds a host rather than changing one.
    It is bounded to guests on purpose: adding a *machine* is cluster
    formation, which moves addresses, ring neighbours and group membership at
    once, and is refused here. A guest is an entry with a name and the files it
    is built from, and the group it goes in has no variables of its own in any
    reference inventory.

    The entry is spliced in like every other change, so the rest of the file
    survives byte for byte, and `fidelity` checks afterwards that exactly this
    host appeared and nothing else moved.

    `replace` writes the entry over a guest of that name the file already
    declares, in the group it sits in, which is what a second attempt at adding
    the same guest needs. The old entry goes whole, comments included, since
    the form describes the guest completely.
    """
    loaded = _load(document)
    if loaded is None:
        raise UneditableInventory("The inventory is empty.")
    if not isinstance(loaded, dict):
        raise UneditableInventory("The inventory is not a mapping of groups.")

    if name in resolve(document):
        declared = _declared_guest(loaded, name)
        taken = (
            f"{name} is already in this inventory. A guest is named after the "
            "libvirt domain it becomes, so two of them cannot share a name."
        )
        if declared is None:
            raise UneditableInventory(taken)
        if not replace:
            raise GuestDeclared(taken)
        return _replace_guest(document, declared, name, variables, group)

    lines = document.splitlines(keepends=True)
    body = _named_group(loaded, group)
    if body is not None:
        splice = _guest_into(lines, body, name, variables)
    elif group == GUEST_GROUP:
        splice = _guest_group(lines, loaded, name, variables)
    else:
        splice = _deployment_group(lines, loaded, group, name, variables)
    return _apply(lines, [splice])


def remove_guest(document: str, name: str) -> str:
    """Take a guest's entry out of `VMs`, and nothing else.

    The entry goes whole, its variables and the comments under it included,
    and the rest of the file survives byte for byte. The group it sat in stays
    even when it is left holding nobody: `hosts:` with nothing under it is what
    `add_guest` writes into next time, and a group a site created is the site's
    to take away.

    Bounded to guests like `add_guest`: a machine leaves the cluster through
    `cluster_remove_machine`, and a name found anywhere but `VMs` is refused.
    """
    loaded = _load(document)
    if not isinstance(loaded, dict):
        raise UneditableInventory("The inventory is not a mapping of groups.")
    declared = _declared_guest(loaded, name)
    if declared is None:
        raise UneditableInventory(f"{name} is not a guest this inventory declares.")
    _, hosts = declared
    lines = document.splitlines(keepends=True)
    _require_lines(hosts)
    key_line, column = hosts.lc.key(name)
    return _apply(lines, [_Splice(key_line, _value_end(lines, key_line, column), [])])


def guest_entry(document: str, name: str) -> dict[str, Any] | None:
    """The variables a declared guest's own entry carries.

    None when the file declares no guest of that name. Group variables are left
    out, because a replacement writes the entry and never the group.
    """
    loaded = _load(document)
    if not isinstance(loaded, dict):
        return None
    declared = _declared_guest(loaded, name)
    if declared is None:
        return None
    _, hosts = declared
    return dict(hosts[name] or {})


def guest_entries(document: str) -> dict[str, dict[str, Any]]:
    """The variables each declared guest's own entry carries, from one parse.

    `guest_entry` for every guest at once, which is what a page listing them
    needs: what an entry carries itself is what a removal from that entry can
    take away, and a variable it inherits from `VMs` is the group's.

    Empty for a file this parser refuses and Ansible reads, a duplicate key
    being the usual one: nothing can be spliced out of it, so there is nothing
    to offer, and the page reading it still lists its guests.
    """
    try:
        loaded = _load(document) if document.strip() else None
    except UneditableInventory:
        return {}
    if not isinstance(loaded, dict):
        return {}
    top = _named_group(loaded, GUEST_GROUP)
    stack = [top] if isinstance(top, dict) else []
    found: dict[str, dict[str, Any]] = {}
    while stack:
        body = stack.pop()
        hosts = body.get("hosts")
        if isinstance(hosts, dict):
            for name, entry in hosts.items():
                found.setdefault(str(name), dict(entry or {}))
        children = body.get("children")
        if isinstance(children, dict):
            stack.extend(
                value for value in children.values() if isinstance(value, dict)
            )
    return found


def _declared_guest(loaded: Any, name: str) -> tuple[str, Any] | None:
    """The group a guest is declared in, and the `hosts` mapping holding it.

    Searched in `VMs` and its deployment children alone, which is where a guest
    lives and a machine never does.
    """
    top = _named_group(loaded, GUEST_GROUP)
    stack = [(GUEST_GROUP, top)] if isinstance(top, dict) else []
    while stack:
        group, body = stack.pop()
        hosts = body.get("hosts")
        if isinstance(hosts, dict) and name in hosts:
            return group, hosts
        children = body.get("children")
        if isinstance(children, dict):
            stack.extend(
                (child, value)
                for child, value in children.items()
                if isinstance(value, dict)
            )
    return None


def _replace_guest(
    document: str,
    declared: tuple[str, Any],
    name: str,
    variables: dict[str, Any],
    group: str,
) -> str:
    sits, hosts = declared
    if GUEST_GROUP not in (sits, group) and sits != group:
        raise UneditableInventory(
            f"{name} is declared in {sits}, so its declaration is replaced "
            "there. Moving a guest to the other deployment is an edit of the "
            "inventory itself, where the move shows in the diff."
        )
    lines = document.splitlines(keepends=True)
    _require_lines(hosts)
    key_line, column = hosts.lc.key(name)
    end = _value_end(lines, key_line, column)
    written = _guest_lines(name, variables, column)
    return _apply(lines, [_Splice(key_line, end, written)])


def _guest_into(
    lines: list[str], group: Any, name: str, variables: dict[str, Any]
) -> _Splice:
    """The entry, into a `VMs` group the file already has."""
    hosts = group.get("hosts")
    if isinstance(hosts, dict) and hosts:
        column = _mapping_column(hosts)
        start = _mapping_end(lines, hosts)
        return _Splice(start, start, _guest_lines(name, variables, column))

    if "hosts" in group:
        # The key is there and holds nothing, which is `hosts:` on its own or
        # `hosts: {}`. Both are replaced whole rather than appended to: there
        # is no first key to take an indentation from.
        key_line, key_column = group.lc.key("hosts")
        end = _block_end(lines, key_line + 1, key_column)
        return _Splice(key_line, end, _hosts_lines(name, variables, key_column))

    column = _mapping_column(group)
    start = _mapping_end(lines, group)
    return _Splice(start, start, _hosts_lines(name, variables, column))


def _deployment_group(
    lines: list[str], loaded: Any, group: str, name: str, variables: dict[str, Any]
) -> _Splice:
    """`cluster_VMs` or `standalone_VMs`, as a child of `VMs`.

    A group carries `hosts` and `children` at once, so a file whose `VMs` is
    flat gains the first of the two deployment groups beside its loose guests
    rather than being restructured. Validation then names those loose guests,
    since both playbooks would claim them.
    """
    parent = _named_group(loaded, GUEST_GROUP)
    if parent is None:
        # No `VMs` at all: the whole nest goes in at once, wherever the file
        # keeps its groups.
        return _guest_group(lines, loaded, name, variables, child=group)

    children = parent.get("children")
    if isinstance(children, dict) and children:
        column = _mapping_column(children)
        start = _mapping_end(lines, children)
        return _Splice(start, start, _group_lines(name, variables, column, group))

    if "children" in parent:
        key_line, key_column = parent.lc.key("children")
        end = _block_end(lines, key_line + 1, key_column)
        return _Splice(
            key_line, end, _children_lines(name, variables, key_column, group)
        )

    column = _mapping_column(parent)
    start = _mapping_end(lines, parent)
    return _Splice(start, start, _children_lines(name, variables, column, group))


def _guest_group(
    lines: list[str],
    loaded: Any,
    name: str,
    variables: dict[str, Any],
    child: str = "",
) -> _Splice:
    """The whole group, for an inventory that declares no guest yet.

    It goes where the other groups are. Both shapes are valid Ansible and a
    hand written file uses either, so a file keeping its groups under
    `all.children` gets one more child rather than a top level group beside a
    file that has none.
    """
    root = loaded.get("all")
    children = root.get("children") if isinstance(root, dict) else None
    if isinstance(children, dict) and children:
        column = _mapping_column(children)
        start = _mapping_end(lines, children)
        return _Splice(start, start, _group_lines(name, variables, column, child=child))

    end = len(lines)
    while end > 0 and not lines[end - 1].strip():
        end -= 1
    block = _group_lines(name, variables, 0, child=child)
    if end > 0 and not lines[end - 1].endswith("\n"):
        lines[end - 1] += "\n"
    return _Splice(end, end, ["\n", *block])


def _guest_lines(name: str, variables: dict[str, Any], column: int) -> list[str]:
    """The guest: its name on a line, and the variables it carries under it.

    Written key by key rather than dumped as one mapping, so a guest with no
    variables is `name:` and not `name: {}`. Adopting a VM that is already
    running is exactly that entry, because the deployment role skips every
    task that would read a file when the guest exists and carries no `force`.
    """
    written = [f"{' ' * column}{name}:\n"]
    for variable, value in variables.items():
        written.extend(_emit(variable, value, column + 2))
    return written


def _hosts_lines(name: str, variables: dict[str, Any], column: int) -> list[str]:
    return [f"{' ' * column}hosts:\n", *_guest_lines(name, variables, column + 2)]


def _group_lines(
    name: str,
    variables: dict[str, Any],
    column: int,
    group: str = GUEST_GROUP,
    child: str = "",
) -> list[str]:
    """One group, holding the guest directly or through a deployment child."""
    if group == GUEST_GROUP and child:
        return [
            f"{' ' * column}{GUEST_GROUP}:\n",
            *_children_lines(name, variables, column + 2, child),
        ]
    return [
        f"{' ' * column}{group}:\n",
        *_hosts_lines(name, variables, column + 2),
    ]


def _children_lines(
    name: str, variables: dict[str, Any], column: int, group: str
) -> list[str]:
    return [
        f"{' ' * column}children:\n",
        *_group_lines(name, variables, column + 2, group),
    ]


def _named_group(loaded: Any, name: str) -> Any | None:
    """One group by name, declared at the top level or under `all.children`."""
    if isinstance(loaded.get(name), dict):
        return loaded[name]
    stack = [body for body in loaded.values() if isinstance(body, dict)]
    while stack:
        body = stack.pop()
        children = body.get("children")
        if not isinstance(children, dict):
            continue
        if isinstance(children.get(name), dict):
            return children[name]
        stack.extend(child for child in children.values() if isinstance(child, dict))
    return None
