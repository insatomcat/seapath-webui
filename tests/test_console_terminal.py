# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""What crosses the pseudo terminal, with a real one and a real child.

The ssh is replaced by a program written here, and nothing else is: how much a
terminal takes at once, and what it does when nobody reads it, is the kernel's
to say.
"""

from __future__ import annotations

import asyncio
import hashlib
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.console import adapter
from app.console.adapter import ConsoleProcess, ConsoleRequest, SshConsoleAdapter
from app.console.fake import FakeConsoleAdapter, FakeConsoleProcess
from tests.test_console import closed_within, connect

# As ssh does to the terminal it is given. `ready` is said once that is done.
_RAW = "import os, sys, time, tty; tty.setraw(0); os.write(1, b'ready');"


@pytest.fixture
def talk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Run a program in a console, and a conversation with it."""

    def run(
        program: str, conversation: Callable[[ConsoleProcess], Awaitable[None]]
    ) -> None:
        monkeypatch.setattr(
            adapter, "ssh_command", lambda _: [sys.executable, "-c", _RAW + program]
        )

        async def session() -> None:
            process = await SshConsoleAdapter().open(
                ConsoleRequest("node", "ansible", tmp_path / "key", tmp_path / "hosts")
            )
            try:
                assert await process.read() == b"ready"
                await conversation(process)
            finally:
                await process.close()

        asyncio.run(asyncio.wait_for(session(), 30))

    return run


async def everything(process: ConsoleProcess) -> bytes:
    said = bytearray()
    while data := await process.read():
        said += data
    return bytes(said)


def test_a_long_paste_arrives_whole(talk) -> None:
    pasted = b"".join(b"line %06d\r" % index for index in range(5000))

    async def paste(process: ConsoleProcess) -> None:
        await process.write(pasted)
        assert await everything(process) == hashlib.sha256(pasted).hexdigest().encode()

    talk(
        f"""
import hashlib
got = b""
while len(got) < {len(pasted)}:
    got += os.read(0, 65536)
os.write(1, hashlib.sha256(got).hexdigest().encode())
""",
        paste,
    )


def test_a_browser_that_does_not_read_stops_the_far_end(talk, tmp_path: Path) -> None:
    total, progress = 4 * 1024 * 1024, tmp_path / "written"
    asked = tmp_path / "asked"

    async def look_away(process: ConsoleProcess) -> None:
        asked.touch()
        before = -1
        # Until the program has stopped getting anywhere.
        while (written := int(progress.read_text())) != before or not written:
            before = written
            await asyncio.sleep(0.5)
        assert written < 1024 * 1024

        # Nothing is lost for it: the rest comes once somebody reads.
        assert await everything(process) == b"0123456789abcdef" * (total // 16)

    progress.write_text("0")
    talk(
        f"""
while not os.path.exists({str(asked)!r}):
    time.sleep(0.01)
written = 0
while written < {total}:
    written += os.write(1, b"0123456789abcdef" * 256)
    with open({str(progress) + ".new"!r}, "w") as said:
        said.write(str(written))
    os.replace({str(progress) + ".new"!r}, {str(progress)!r})
""",
        look_away,
    )


def test_a_paste_the_far_end_leaves_does_not_hold_the_console(talk) -> None:
    async def paste(process: ConsoleProcess) -> None:
        await asyncio.wait_for(process.write(b"x" * 1_000_000), 10)
        assert await everything(process) == b""

    talk("os.read(0, 100)", paste)


def test_a_far_end_that_takes_nothing_is_given_up_on(
    talk, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(adapter, "_STALLED_SECONDS", 0.3)

    async def paste(process: ConsoleProcess) -> None:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(process.write(b"x" * 1_000_000), 10)

    talk("time.sleep(60)", paste)


def test_the_operator_is_told_the_terminal_stopped_taking_input(
    signed_in: TestClient,
    console_adapter: FakeConsoleAdapter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def stalled(self, data: bytes) -> None:
        raise TimeoutError

    with connect(signed_in) as socket:
        socket.receive_json()
        monkeypatch.setattr(FakeConsoleProcess, "write", stalled)
        socket.send_json({"type": "input", "data": "a paste"})
        closed = closed_within(socket)

    assert closed["code"] == 4500
    # Some of it may be missing, and the operator is the one who can check.
    assert "stopped taking input" in closed["reason"]
