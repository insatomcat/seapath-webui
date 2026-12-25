# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Just enough of the Prometheus exposition format to read one exporter.

A parser rather than a client library, because what this service needs from
`node_exporter` is a handful of named series and their labels. Writing the
twenty lines is cheaper than an image dependency, and an unused dependency tree
in a substation image is only its CVEs.

What is deliberately not implemented: histograms, summaries, exemplars, the
`# TYPE` and `# HELP` metadata beyond skipping it, and timestamps. Every series
this reads is a gauge whose value is 1 and whose meaning is entirely in its
labels, which is how `seapath-alloc` publishes its pool.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping

# Prometheus escapes exactly three characters inside a label value.
_UNESCAPE = {"n": "\n", '"': '"', "\\": "\\"}


class Sample:
    """One series: its labels, and the number after them."""

    __slots__ = ("labels", "value")

    def __init__(self, labels: dict[str, str], value: float) -> None:
        self.labels = labels
        self.value = value

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Sample({self.labels!r}, {self.value!r})"


Series = Mapping[str, list[Sample]]
"""What an exposition holds, by metric name."""


class _Families(Series):
    """The lines of an exposition, each family parsed when it is asked for.

    `node_exporter` sends some five thousand lines for a hypervisor and the
    longest page reads a few hundred of them, so parsing them all is most of
    what a scrape costs this service. A family none of whose lines could be
    read is absent, as if the exporter had not published it.
    """

    __slots__ = ("_lines", "_read")

    def __init__(self, lines: dict[str, list[str]]) -> None:
        self._lines = lines
        self._read: dict[str, list[Sample]] = {}

    def __getitem__(self, name: str) -> list[Sample]:
        samples = self._read.get(name)
        if samples is None:
            parsed = (_sample(line) for line in self._lines[name])
            samples = [sample for sample in parsed if sample is not None]
            self._read[name] = samples
        if not samples:
            raise KeyError(name)
        return samples

    def __iter__(self) -> Iterator[str]:
        return (name for name in self._lines if name in self)

    def __len__(self) -> int:
        return sum(1 for _ in self)

    def __bool__(self) -> bool:
        return any(True for _ in self)


def parse(text: str) -> Series:
    """Every sample in an exposition, grouped by metric name.

    Unreadable lines are skipped rather than raised on. This reads a file
    another program wrote on another machine, and one malformed series must not
    cost the caller the rest of the exposition: a CPU map missing one core is
    worth more than no CPU map.
    """
    found: dict[str, list[str]] = {}
    # On the new line alone, which is what ends a line in this format. The
    # string method also cuts at a form feed or a Unicode separator, and a
    # label may hold one.
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        brace = line.find("{")
        name = line[:brace] if brace >= 0 else line.partition(" ")[0]
        found.setdefault(name, []).append(line)
    return _Families(found)


def _sample(line: str) -> Sample | None:
    """The labels and the number of one line, or None when it is unreadable."""
    brace = line.find("{")
    if brace < 0:
        value = _value(line.partition(" ")[2])
        return Sample({}, value) if value is not None else None

    end = _closing_brace(line, brace)
    if end < 0:
        return None
    labels = dict(_labels(line[brace + 1 : end]))
    value = _value(line[end + 1 :])
    return Sample(labels, value) if value is not None else None


def _closing_brace(line: str, start: int) -> int:
    """The brace that closes the label set, skipping any inside a value.

    `members="a, b"` puts commas in a value and a label value may legitimately
    hold a brace, so the end of the set is found by walking the string rather
    than by searching for the last `}`.
    """
    in_value = False
    escaped = False
    for index in range(start + 1, len(line)):
        char = line[index]
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == '"':
            in_value = not in_value
        elif char == "}" and not in_value:
            return index
    return -1


def _labels(raw: str) -> Iterator[tuple[str, str]]:
    index = 0
    length = len(raw)
    while index < length:
        equals = raw.find("=", index)
        if equals < 0:
            return
        key = raw[index:equals].strip().lstrip(",").strip()
        quote = raw.find('"', equals)
        if quote < 0:
            return
        value, index = _quoted(raw, quote + 1)
        if key:
            yield key, value


def _quoted(raw: str, start: int) -> tuple[str, int]:
    # Nearly every value holds no escape, and is then a slice.
    end = raw.find('"', start)
    if end >= 0 and raw.find("\\", start, end) < 0:
        return raw[start:end], end + 1
    out: list[str] = []
    index = start
    while index < len(raw):
        char = raw[index]
        if char == "\\" and index + 1 < len(raw):
            out.append(_UNESCAPE.get(raw[index + 1], raw[index + 1]))
            index += 2
            continue
        if char == '"':
            return "".join(out), index + 1
        out.append(char)
        index += 1
    return "".join(out), index


def _value(raw: str) -> float | None:
    """The number of a sample, or None when it carries none.

    `NaN` is what an exporter writes for a value it could not compute, so it is
    read as a series that was not published. An infinity is kept: Pacemaker
    reports a fail count in it.
    """
    parts = raw.split()
    if not parts:
        return None
    try:
        value = float(parts[0])
    except ValueError:
        return None
    return None if math.isnan(value) else value
