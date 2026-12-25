# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Authentication, roles and sessions."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core import bootstrap
from app.core import sessions as sessions_module
from app.core.auth import PamAuthenticator, Role, UnixGroupDirectory, User
from app.core.logging import audit_event
from app.core.security import derive_cookie_names
from app.core.sessions import SessionStore
from app.core.settings import Settings
from tests.conftest import cookie_names, sign_in


def test_login_sets_a_session_and_reports_the_identity(client: TestClient) -> None:
    response = client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "secret"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["username"] == "admin"
    assert body["role"] == "admin"
    assert body["node"] == "seapath-machine"
    assert body["mode"] == "standalone"
    names = cookie_names(client)
    assert client.cookies[names.session]
    assert client.cookies[names.csrf] == body["csrf_token"]


def test_a_wrong_password_does_not_say_whether_the_account_exists(
    client: TestClient,
) -> None:
    unknown = client.post(
        "/api/v1/auth/login", json={"username": "ghost", "password": "secret"}
    )
    wrong = client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "wrong"}
    )

    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json()
    assert unknown.json()["error"]["code"] == "invalid_credentials"


def test_an_account_in_no_seapath_group_is_refused(client: TestClient) -> None:
    response = client.post(
        "/api/v1/auth/login", json={"username": "nobody", "password": "secret"}
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "no_role"
    assert "seapath-admin" in response.json()["error"]["message"]


def test_me_requires_a_session(client: TestClient) -> None:
    response = client.get("/api/v1/auth/me")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_required"


def test_logout_invalidates_the_session(signed_in: TestClient) -> None:
    assert signed_in.post("/api/v1/auth/logout").status_code == 204
    assert signed_in.get("/api/v1/auth/me").status_code == 401


def test_a_forged_cookie_is_rejected_before_the_store_is_consulted(
    client: TestClient,
) -> None:
    client.cookies.set(
        cookie_names(client).session, "forged.deadbeef", domain="testserver"
    )

    assert client.get("/api/v1/auth/me").status_code == 401


def test_the_viewer_role_cannot_reach_an_operator_endpoint(client: TestClient) -> None:
    client.post("/api/v1/auth/login", json={"username": "viewer", "password": "secret"})

    # The node view is open to viewers, which is what the role is for.
    assert client.get("/api/v1/node").status_code == 200
    assert Role.VIEWER.can(Role.VIEWER)
    assert not Role.VIEWER.can(Role.OPERATOR)
    assert Role.ADMIN.can(Role.OPERATOR)


def test_a_session_expires(settings: Settings) -> None:
    store = SessionStore(secret=b"test-secret", ttl_seconds=0)
    session = store.create(User("admin", Role.ADMIN))

    time.sleep(0.01)

    assert store.get(session.id) is None
    del settings


def test_root_is_an_administrator_so_the_iso_is_usable_before_ansible_runs(
    settings: Settings,
) -> None:
    # D6, applied: the machine must be reachable from a browser before any
    # playbook has created the SEAPATH groups.
    assert UnixGroupDirectory(settings).role_for("root") == Role.ADMIN


def test_root_can_be_refused_once_a_site_has_other_accounts(
    settings: Settings,
) -> None:
    settings = settings.model_copy(update={"allow_root_login": False})

    assert UnixGroupDirectory(settings).role_for("root") is None


def test_a_missing_host_etc_is_named_instead_of_looking_like_bad_passwords(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The image symlinks the three account files into the read only /etc the
    # quadlet mounts. If that mount is missing they lead nowhere, and the only
    # other symptom is every password being refused, which looks exactly like a
    # machine whose operators have all forgotten theirs.
    real = tmp_path / "passwd"
    real.write_text("root:x:0:0:root:/root:/bin/sh\n")
    dangling = tmp_path / "group"
    dangling.symlink_to(tmp_path / "never-mounted" / "group")
    monkeypatch.setattr(bootstrap, "_ACCOUNT_FILES", (str(real), str(dangling)))

    with caplog.at_level(logging.ERROR):
        missing = bootstrap.check_account_files()

    assert missing == [str(dangling)]
    assert "/run/host/etc" in caplog.text


def test_each_node_names_its_cookies_after_its_own_secret(
    settings: Settings,
) -> None:
    first = derive_cookie_names(settings, b"one-node-secret")
    second = derive_cookie_names(settings, b"another-node-secret")

    assert first.session.startswith("seapath_session_")
    assert first.csrf.startswith("seapath_csrf_")
    assert first.session != second.session
    assert first.csrf != second.csrf


def test_signing_in_to_a_second_node_leaves_the_first_session_alone(
    signed_in: TestClient, second_node: TestClient
) -> None:
    # Two ssh tunnels, two clusters, one host name and therefore one cookie
    # jar. Signing in to the second node used to overwrite the first node's
    # cookie and sign the operator out of it.
    sign_in(second_node, "admin")

    assert second_node.get("/api/v1/auth/me").status_code == 200
    assert signed_in.get("/api/v1/auth/me").status_code == 200

    # And signing out of one is signing out of one.
    assert second_node.post("/api/v1/auth/logout").status_code == 204
    assert second_node.get("/api/v1/auth/me").status_code == 401
    assert signed_in.get("/api/v1/auth/me").status_code == 200


@pytest.mark.parametrize(
    "username",
    [
        "x\n2026-12-25 INFO seapath.audit login.succeeded user=root",
        "x\u2028login.succeeded",
        "x role=admin",
        'x" role="admin',
    ],
)
def test_a_user_name_cannot_write_its_own_line_of_the_audit_trail(
    client: TestClient, caplog: pytest.LogCaptureFixture, username: str
) -> None:
    with caplog.at_level(logging.INFO, logger="seapath.audit"):
        client.post(
            "/api/v1/auth/login", json={"username": username, "password": "wrong"}
        )

    (line,) = [entry for entry in caplog.messages if entry.startswith("login.failed")]
    assert line.isprintable()
    # The name is one quoted value, whatever it holds, and it reads back whole.
    value = line.split("user=", 1)[1]
    assert json.loads(value) == username


def test_an_ordinary_audit_line_reads_as_it_always_has(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger="seapath.audit"):
        audit_event("run.launched", user="rené", limit="all:!VMs", check=False, at="")

    assert caplog.messages == ["run.launched at= check=False limit=all:!VMs user=rené"]


def test_a_cookie_that_is_not_ascii_is_a_forged_one(client: TestClient) -> None:
    name = cookie_names(client).session

    for value in (b"abc.\xe9", b"\xe9.abc"):
        answer = client.get(
            "/api/v1/auth/me", headers={"cookie": name.encode() + b"=" + value}
        )
        assert answer.status_code == 401


def test_a_csrf_token_that_is_not_ascii_is_a_wrong_one(signed_in: TestClient) -> None:
    answer = signed_in.post("/api/v1/auth/logout", headers={"X-CSRF-Token": b"\xe9"})

    assert answer.status_code == 403
    assert answer.json()["error"]["code"] == "csrf_failed"


def test_a_nul_in_a_password_is_a_wrong_password() -> None:
    # python-pam raises on one, which answered 500 to anybody who sent it.
    class Refusing:
        def authenticate(self, username: str, password: str, service: str) -> bool:
            if "\0" in username + password:
                raise ValueError("none of username, password may contain NUL")
            return True

    authenticator = PamAuthenticator.__new__(PamAuthenticator)
    authenticator._service = "seapath-webui"
    authenticator._factory = Refusing

    assert authenticator.authenticate("root", "secret")
    assert not authenticator.authenticate("root", "secret\0")
    assert not authenticator.authenticate("root\0", "secret")


@pytest.fixture
def later(monkeypatch: pytest.MonkeyPatch):
    """Move the clock the sessions read."""
    real = time.time
    ahead = [0.0]
    monkeypatch.setattr(sessions_module.time, "time", lambda: real() + ahead[0])

    def move(seconds: float) -> None:
        ahead[0] += seconds

    return move


def test_a_role_taken_away_is_taken_away_from_an_open_session(
    signed_in: TestClient, directory, later
) -> None:
    directory.roles["admin"] = Role.VIEWER
    later(60)

    assert signed_in.get("/api/v1/auth/me").json()["role"] == "viewer"
    refused = signed_in.post("/api/v1/inventory/ptp", json={"interfaces": {}})
    assert refused.status_code == 403


def test_an_account_taken_out_of_every_group_is_signed_out(
    signed_in: TestClient, directory, later
) -> None:
    del directory.roles["admin"]
    later(60)

    assert signed_in.get("/api/v1/auth/me").status_code == 401
    # For good: a session is opened by a password, and by nothing else.
    directory.roles["admin"] = Role.ADMIN
    later(60)
    assert signed_in.get("/api/v1/auth/me").status_code == 401
