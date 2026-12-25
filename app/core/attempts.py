# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""What a wrong password costs, before PAM is asked again.

PAM holds a wrong password for two seconds, in one of the threads every page is
served from. Without a limit, a hundred attempts at once keep the pages waiting
behind them, and one account can be guessed at as fast as the threads turn.

Two limits, then. Only so many checks run at once, fewer from one address, and
the ones above that are refused on the spot. And an account that keeps being
refused from one address waits before the next try, twice as long each time.

The wait stops growing at a minute, and holds for that account from that
address only. Whoever guesses at `root` from one machine leaves the others
signing in, and an operator behind the same proxy waits a minute at worst: on a
substation, being locked out by somebody else's guesses is the worse failure.

In memory, like the sessions: a restart forgets it.
"""

from __future__ import annotations

import math
import threading
import time
from collections import Counter, OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

# Out of the forty threads every synchronous endpoint shares.
_AT_ONCE = 8
_AT_ONCE_PER_ADDRESS = 4

# Somebody mistyping a password is let alone.
_FREE_FAILURES = 5
_FIRST_WAIT = 4.0
_LONGEST_WAIT = 60.0

# After this long without a failure, an account starts from nothing again.
_FORGET_AFTER = 15 * 60.0

# A name nobody has costs an entry too, and a stranger can send any number of
# them.
_REMEMBERED = 1024


class TooManyAttempts(Exception):
    """The password was not checked. `wait` is in seconds, rounded up.

    `announce` is true once per wait, for the audit trail to say it once.
    """

    def __init__(self, wait: float, announce: bool = False) -> None:
        super().__init__(f"Too many attempts, {wait:.0f} s to wait")
        self.wait = max(1, math.ceil(wait))
        self.announce = announce


@dataclass
class _Failures:
    count: int = 0
    last: float = 0.0
    refused_until: float = 0.0
    announced: bool = False


class LoginAttempts:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._running: Counter[str] = Counter()
        self._failures: OrderedDict[tuple[str, str], _Failures] = OrderedDict()

    def check(self, username: str, address: str, verify: Callable[[], bool]) -> bool:
        """What `verify` answers, or `TooManyAttempts` without asking it."""
        key = (username, address)
        self._enter(key, address)
        try:
            accepted = verify()
        finally:
            with self._lock:
                self._running[address] -= 1
                if not self._running[address]:
                    del self._running[address]
        with self._lock:
            if accepted:
                self._failures.pop(key, None)
            else:
                self._failed(key)
        return accepted

    def _enter(self, key: tuple[str, str], address: str) -> None:
        with self._lock:
            now = self._clock()
            held = self._failures.get(key)
            if held is not None and now < held.refused_until:
                announce = not held.announced
                held.announced = True
                raise TooManyAttempts(held.refused_until - now, announce)
            if (
                self._running.total() >= _AT_ONCE
                or self._running[address] >= _AT_ONCE_PER_ADDRESS
            ):
                raise TooManyAttempts(_FIRST_WAIT)
            if held is not None and held.count >= _FREE_FAILURES:
                # Before the answer is known, so that several tries sent
                # together when a wait ends count as one.
                self._wait(held, now)
            self._running[address] += 1

    def _failed(self, key: tuple[str, str]) -> None:
        now = self._clock()
        held = self._failures.pop(key, None)
        if held is None or now - held.last > _FORGET_AFTER:
            held = _Failures()
        held.count += 1
        held.last = now
        if held.count >= _FREE_FAILURES:
            self._wait(held, now)
        # Back at the end, so the one dropped is the one quiet for longest.
        self._failures[key] = held
        while len(self._failures) > _REMEMBERED:
            self._failures.popitem(last=False)

    @staticmethod
    def _wait(held: _Failures, now: float) -> None:
        # The exponent is bounded, since a count is not.
        doubled = min(held.count - _FREE_FAILURES, 10)
        held.refused_until = now + min(_FIRST_WAIT * 2**doubled, _LONGEST_WAIT)
        held.announced = False
