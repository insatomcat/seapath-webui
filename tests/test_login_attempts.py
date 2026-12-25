# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""What guessing a password costs, and what it costs everybody else."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app.core.attempts import LoginAttempts, TooManyAttempts


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(client: TestClient) -> Clock:
    clock = Clock()
    client.app.state.login_attempts = LoginAttempts(clock=clock)
    return clock


def sign_in(client: TestClient, username: str, password: str):
    return client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )


def guess_until_refused(client: TestClient, username: str):
    """The first answer that is a refusal to check, within a few guesses."""
    for _ in range(20):
        answer = sign_in(client, username, "wrong")
        if answer.status_code == 429:
            return answer
        assert answer.status_code == 401
    pytest.fail("twenty wrong passwords in a row were all checked")


class SlowPam:
    """Holds every check until it is told to answer, as PAM does for two seconds."""

    def __init__(self) -> None:
        self.answer = threading.Event()
        self.asked = threading.Semaphore(0)

    def authenticate(self, username: str, password: str) -> bool:
        self.asked.release()
        self.answer.wait(20)
        return False


@pytest.fixture
def slow_pam(client: TestClient) -> Iterator[SlowPam]:
    pam = SlowPam()
    client.app.state.authenticator = pam
    yield pam
    pam.answer.set()


def test_a_flood_of_attempts_leaves_the_pages_answering(
    client: TestClient, slow_pam: SlowPam
) -> None:
    with ThreadPoolExecutor(61) as pool:
        flood = [
            pool.submit(sign_in, client, f"account{index}", "guess")
            for index in range(60)
        ]
        assert slow_pam.asked.acquire(timeout=10)
        try:
            # Served by the same threads the checks wait in.
            page = pool.submit(client.get, "/healthz").result(timeout=5)
        finally:
            slow_pam.answer.set()
        answers = {attempt.result(timeout=20).status_code for attempt in flood}

    assert page.status_code == 200
    assert answers == {401, 429}


def test_guessing_one_account_gets_slower_and_never_reaches_pam(
    client: TestClient, clock: Clock, authenticator
) -> None:
    asked: list[str] = []
    check = authenticator.authenticate
    authenticator.authenticate = lambda username, password: (
        asked.append(password) or check(username, password)
    )

    refused = guess_until_refused(client, "admin")

    assert len(asked) < 10
    error = refused.json()["error"]
    assert error["code"] == "too_many_attempts"
    # Said to a person, and to a script.
    assert str(error["detail"]["retry_after"]) in error["message"]
    assert refused.headers["Retry-After"] == str(error["detail"]["retry_after"])

    # The right password waits too: answering it would tell a guess that it
    # was the right one.
    before = len(asked)
    assert sign_in(client, "admin", "secret").status_code == 429
    assert len(asked) == before


def test_an_operator_gets_in_once_the_wait_is_over(
    client: TestClient, clock: Clock
) -> None:
    answer = guess_until_refused(client, "admin")
    clock.now += answer.json()["error"]["detail"]["retry_after"]

    assert sign_in(client, "admin", "secret").status_code == 200
    client.cookies.clear()
    # And a success wipes the slate.
    assert sign_in(client, "admin", "wrong").status_code == 401
    assert sign_in(client, "admin", "secret").status_code == 200


def test_the_wait_is_bounded_and_holds_for_one_account_alone(
    client: TestClient, clock: Clock
) -> None:
    longest = 0
    for _ in range(40):
        answer = sign_in(client, "admin", "wrong")
        if answer.status_code == 429:
            wait = answer.json()["error"]["detail"]["retry_after"]
            longest = max(longest, wait)
            clock.now += wait

    # An operator locked out of a substation by somebody else's guesses is the
    # worse failure, so the wait stops growing at a minute.
    assert 30 <= longest <= 60
    assert sign_in(client, "operator", "secret").status_code == 200


def test_the_audit_trail_says_an_account_is_being_guessed(
    client: TestClient, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level("INFO", logger="seapath.audit"):
        for _ in range(12):
            sign_in(client, "admin", "wrong")

    said = [line for line in caplog.messages if line.startswith("login.throttled")]
    # Once per wait, so a flood does not become a flood of the journal.
    assert len(said) == 1
    assert "user=admin" in said[0]
    assert "address=testclient" in said[0]


def test_names_nobody_has_do_not_fill_the_memory() -> None:
    attempts = LoginAttempts(clock=Clock())
    for index in range(5000):
        attempts.check(f"ghost{index}", "192.0.2.1", lambda: False)

    assert len(attempts._failures) <= 1024


def test_one_address_leaves_room_for_the_others() -> None:
    attempts = LoginAttempts()
    pam = SlowPam()

    def guess(index: int) -> None:
        attempts.check(f"ghost{index}", "192.0.2.1", lambda: pam.authenticate("", ""))

    with ThreadPoolExecutor(20) as pool:
        flood = [pool.submit(guess, index) for index in range(20)]
        refused = 0
        try:
            for attempt in flood:
                try:
                    attempt.result(timeout=0.2)
                except TooManyAttempts:
                    refused += 1
                except TimeoutError:
                    pass
            assert refused
            assert attempts.check("admin", "192.0.2.9", lambda: True)
        finally:
            pam.answer.set()
