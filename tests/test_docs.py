# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The documents, held to what they describe.

A page that names an endpoint nobody answers, or a link that leads nowhere, is
found by the reader who needed it. What a program can compare is compared here.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest
from fastapi import FastAPI
from starlette.routing import WebSocketRoute

from app.api import v1
from app.api.v1 import console
from app.core.settings import Settings

ROOT = Path(__file__).resolve().parent.parent
DOCUMENTS = sorted([*ROOT.glob("*.md"), *(ROOT / "docs").glob("*.md")])

# Links


def _slug(title: str) -> str:
    """The anchor GitHub gives a heading."""
    title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title.strip())
    return re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")


def _anchors(document: Path) -> set[str]:
    found: set[str] = set()
    seen: Counter[str] = Counter()
    fenced = False
    for line in document.read_text().splitlines():
        if line.startswith("```"):
            fenced = not fenced
        heading = None if fenced else re.match(r"#{1,6} (.*)", line)
        if heading:
            slug = _slug(heading[1])
            found.add(f"{slug}-{seen[slug]}" if seen[slug] else slug)
            seen[slug] += 1
        found.update(re.findall(r'<a id="([^"]+)"', line))
    return found


@pytest.mark.parametrize("document", DOCUMENTS, ids=lambda path: path.name)
def test_every_link_leads_somewhere(document: Path) -> None:
    text = re.sub(r"```.*?```", "", document.read_text(), flags=re.DOTALL)
    broken = []
    for link in re.findall(r"\]\(([^)\s]+)\)", text):
        if re.match(r"[a-z]+:", link):
            continue
        name, _, anchor = link.partition("#")
        target = (document.parent / name).resolve() if name else document
        # A file beside this checkout is on one laptop and nowhere else.
        if (
            not target.is_relative_to(ROOT)
            or not target.exists()
            or (anchor and anchor not in _anchors(target))
        ):
            broken.append(link)
    assert broken == []


def test_every_decision_is_reached_by_its_number() -> None:
    lines = (ROOT / "docs/decisions.md").read_text().splitlines()
    for above, line in zip(lines, lines[1:], strict=False):
        if heading := re.match(r"## D(\d+) ", line):
            assert above == f'<a id="d{heading[1]}"></a>', line


# The API


def _shape(method: str, path: str) -> tuple[str, str]:
    """An endpoint whatever its parameters are called."""
    return method, re.sub(r"\{[^}]*\}", "{}", path.partition("?")[0])


def test_the_api_document_lists_what_the_service_answers() -> None:
    app = FastAPI()
    app.include_router(v1.router)
    answered = {
        _shape(method.upper(), path.removeprefix("/api/v1"))
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    } | {
        _shape("WS", route.path)
        for route in console.router.routes
        if isinstance(route, WebSocketRoute)
    }
    listed = {
        _shape(method, row[2])
        for row in re.finditer(
            r"^\| ((?:(?:GET|POST|PUT|PATCH|DELETE|WS)[, ]+)+)\| `(/[^`]*)`",
            (ROOT / "docs/api.md").read_text(),
            flags=re.MULTILINE,
        )
        for method in re.findall(r"[A-Z]+", row[1])
    }

    assert sorted(listed - answered) == [], "listed, and nothing answers"
    assert sorted(answered - listed) == [], "answered, and not listed"


def test_the_rows_of_a_table_are_in_one() -> None:
    """A row after a blank line is drawn as text, pipes included."""
    for document in DOCUMENTS:
        lines = ["", *document.read_text().splitlines()]
        for index, line in enumerate(lines):
            if line.startswith("|") and not lines[index - 1].startswith("|"):
                assert re.match(
                    r"\|[ :|-]+\|$", lines[index + 1]
                ), f"{document.name}: {line[:80]}"


# The settings


def _shown(default: object) -> str:
    if default is None or default == "":
        return "empty"
    if isinstance(default, bool):
        return f"`{str(default).lower()}`"
    return f"`{default}`"


def test_every_setting_is_documented_with_its_default() -> None:
    section = (ROOT / "docs/deployment.md").read_text()
    documented = dict(
        re.findall(r"^\| `SEAPATH_WEBUI_(\w+)` \| (.+?) \|", section, re.MULTILINE)
    )

    assert documented == {
        name.upper(): _shown(field.default)
        for name, field in Settings.model_fields.items()
    }


def test_a_setting_named_anywhere_exists() -> None:
    known = {f"SEAPATH_WEBUI_{name.upper()}" for name in Settings.model_fields}
    for path in [*DOCUMENTS, ROOT / "seapath-webui.container", ROOT / "Dockerfile"]:
        named = set(re.findall(r"SEAPATH_WEBUI_[A-Z_]*[A-Z]", path.read_text()))
        assert named <= known, path.name
