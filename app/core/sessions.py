# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Sessions and CSRF tokens.

Sessions live in memory. They are not persisted and not shared between nodes,
on purpose: a session is a browser tab, not desired state, and AGENTS.md says
there is no database here. A restart logs everyone out, which on a service with
`Restart=always` is a visible event rather than a silent one.

The cookie carries the session identifier signed with the node's session
secret, so a forged cookie is rejected before it reaches the store.
"""

from __future__ import annotations

import hmac
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256

from app.core.auth import Role, User

_ID_BYTES = 32

# How long a role read off the machine's groups is taken as still true. Every
# request asks, and the reading opens a file.
_ROLE_SECONDS = 10


@dataclass
class Session:
    id: str
    username: str
    role: Role
    csrf_token: str
    created_at: float
    expires_at: float
    role_read_at: float

    @property
    def user(self) -> User:
        return User(username=self.username, role=self.role)


class SessionStore:
    def __init__(
        self,
        secret: bytes,
        ttl_seconds: int,
        role_of: Callable[[str], Role | None] | None = None,
    ) -> None:
        self._secret = secret
        self._ttl = ttl_seconds
        self._role_of = role_of
        self._sessions: dict[str, Session] = {}

    def create(self, user: User) -> Session:
        now = time.time()
        session = Session(
            id=secrets.token_urlsafe(_ID_BYTES),
            username=user.username,
            role=user.role,
            csrf_token=secrets.token_urlsafe(_ID_BYTES),
            created_at=now,
            expires_at=now + self._ttl,
            role_read_at=now,
        )
        self._sessions[session.id] = session
        self._purge(now)
        return session

    def get(self, session_id: str) -> Session | None:
        """The session, with the role its account has now, or None once over.

        An account taken out of a group while signed in loses what the group
        gave it within seconds, rather than when the session expires. One that
        is in no group any more is signed out.
        """
        session = self._sessions.get(session_id)
        if session is None:
            return None
        now = time.time()
        if session.expires_at <= now:
            self.delete(session.id)
            return None
        if self._role_of is not None and now - session.role_read_at >= _ROLE_SECONDS:
            role = self._role_of(session.username)
            if role is None:
                self.delete(session.id)
                return None
            session.role = role
            session.role_read_at = now
        return session

    def delete(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    def _purge(self, now: float) -> None:
        for session_id, session in list(self._sessions.items()):
            if session.expires_at <= now:
                self.delete(session_id)

    # Cookie encoding

    def sign(self, session_id: str) -> str:
        return f"{session_id}.{self._signature(session_id)}"

    def unsign(self, cookie_value: str) -> str | None:
        session_id, separator, signature = cookie_value.partition(".")
        if not separator:
            return None
        # As bytes: `compare_digest` raises on a string that is not ASCII, and
        # this one is whatever a browser, or anybody, put in the cookie.
        if not hmac.compare_digest(
            signature.encode(), self._signature(session_id).encode()
        ):
            return None
        return session_id

    def _signature(self, session_id: str) -> str:
        return hmac.new(self._secret, session_id.encode(), sha256).hexdigest()

    def resolve(self, cookie_value: str | None) -> Session | None:
        if not cookie_value:
            return None
        session_id = self.unsign(cookie_value)
        if session_id is None:
            return None
        return self.get(session_id)
