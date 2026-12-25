# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Writing what a browser uploads, without holding up everybody else.

A write to a file returns at once until the kernel has too much of it waiting
for the disk, and then it blocks for as long as the disk needs. A VM image is
twenty gigabytes, so an upload gets there, and the event loop it would block
serves every console and every event stream.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable
from typing import BinaryIO

# A body arrives in pieces of 64 kilobytes at most, and going to a thread for
# each would cost more than writing it.
_WRITE_BYTES = 1024 * 1024


async def receive(handle: BinaryIO, chunks: AsyncIterable[bytes]) -> int:
    """Write an upload as it arrives, and say how many bytes it held."""
    received = 0
    held = bytearray()
    async for chunk in chunks:
        received += len(chunk)
        held += chunk
        if len(held) >= _WRITE_BYTES:
            await asyncio.to_thread(handle.write, held)
            held = bytearray()
    await asyncio.to_thread(handle.write, held)
    return received
