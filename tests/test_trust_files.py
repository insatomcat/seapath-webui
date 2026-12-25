# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Two writers of the trust files at once, and a disk that refuses one."""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from app.trust import authorized_keys, known_hosts

SITE_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIsite site@control"


def together(module, reader: str, monkeypatch: pytest.MonkeyPatch, *writes) -> None:
    """Run these writes with every one of them past its reading at once.

    Where they take turns nobody arrives at the meeting, which then ends on its
    own.
    """
    read = getattr(module, reader)
    meeting = threading.Barrier(len(writes))

    def read_together(*args):
        answer = read(*args)
        try:
            meeting.wait(0.5)
        except threading.BrokenBarrierError:
            pass
        return answer

    monkeypatch.setattr(module, reader, read_together)
    threads = [threading.Thread(target=write) for write in writes]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    monkeypatch.setattr(module, reader, read)


def test_two_machines_accepted_at_once_are_both_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    live = tmp_path / "known_hosts"
    addresses = ["192.0.2.1", "192.0.2.2"]

    together(
        known_hosts,
        "read_peers",
        monkeypatch,
        *(
            lambda address=address: known_hosts.accept_peers(
                live, {address: [f"ssh-ed25519 AAAA{address[-1]}"]}
            )
            for address in addresses
        ),
    )

    assert sorted(known_hosts.read_peers(live)) == addresses
    assert known_hosts.recorded_names(live) == set(addresses)


@pytest.mark.parametrize("record", ["known_hosts", "known_hosts.peers"])
def test_a_refused_write_leaves_the_host_keys_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, record: str
) -> None:
    live = tmp_path / "known_hosts"
    known_hosts.accept_peers(live, {"192.0.2.1": ["ssh-ed25519 AAAA1"]})
    before = {path.name: path.read_text() for path in tmp_path.iterdir()}
    replace = os.replace

    def refused(source, target, **kwargs) -> None:
        if Path(target).name == record:
            raise OSError(28, "No space left on device")
        replace(source, target, **kwargs)

    monkeypatch.setattr(os, "replace", refused)
    with pytest.raises(OSError):
        known_hosts.accept_peers(live, {"192.0.2.2": ["ssh-ed25519 AAAA2"]})

    assert (tmp_path / record).read_text() == before[record]
    # And nothing half written beside it.
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(before)


def test_two_keys_installed_at_once_leave_both_and_the_sites(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "authorized_keys"
    path.write_text(SITE_KEY + "\n")
    keys = [
        authorized_keys.AuthorizedKey(
            public_key=f"ssh-ed25519 AAAA{name}",
            comment=f"{authorized_keys.COMMENT_PREFIX}{name}",
        )
        for name in ("one", "two")
    ]

    together(
        authorized_keys,
        "_read",
        monkeypatch,
        *(lambda key=key: authorized_keys.install(path, key) for key in keys),
    )

    lines = path.read_text().splitlines()
    assert lines[0] == SITE_KEY
    assert sorted(authorized_keys.installed(path)) == sorted(k.comment for k in keys)
