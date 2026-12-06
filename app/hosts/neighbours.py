# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""The other SEAPATH machines on this node's administration network.

Every machine installed from the ISO runs this service on port 8006, with a
certificate issued to its own name. So a machine is found by asking each
address of the administration network whether it answers there, and the
certificate it presents says what it calls itself. `/healthz` confirms it is
this service and says which version, which is the one thing it answers
without a login.

What is asked, and what is not, is the part worth being careful about on a
substation network:

- **one TCP port, and nothing else.** No SSH connection is attempted on an
  address found here. A key offered to a machine that is not one of ours would
  be a failed login in somebody else's audit log, and the proposal has no use
  for a machine that does not run this service;
- **the administration network alone, and a bounded part of it.** A prefix of
  /24 or longer is asked whole. A larger one is asked about the addresses
  nearest this node's own, which is where the machines of one cluster are
  numbered in every site seen so far, and the answer says how many were asked;
- **an act an administrator asks for.** Nothing here runs on its own.

The certificate is read without being verified, since nothing could verify it
yet: what it carries is a name to propose, and the trust that follows is the
host key an operator compares, as for any other machine.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import ssl
from collections.abc import Iterable
from typing import Protocol

from cryptography import x509
from cryptography.x509.oid import NameOID
from pydantic import BaseModel

from app.core.tls import certificate_fingerprint

logger = logging.getLogger(__name__)

PORT = 8006

# How many addresses are asked when the network is larger than a /24, and how
# many at a time. An address that does not answer costs the timeout, so the
# concurrency is what keeps a /24 under a few seconds.
NEAREST = 254
CONCURRENCY = 64
TIMEOUT_SECONDS = 1.5

# A response larger than this is something other than `/healthz`.
_MAX_RESPONSE_BYTES = 4096


class Neighbour(BaseModel):
    address: str
    hostname: str | None = None
    """The name the certificate was issued to."""
    fingerprint: str | None = None
    """Of the certificate, in the form the console banner prints."""
    version: str | None = None
    """What `/healthz` answered."""


class ScanResult(BaseModel):
    network: str
    asked: int
    """How many addresses were asked, this node's own excluded."""
    whole: bool
    """Whether that was the whole network, or the addresses nearest this node."""
    found: list[Neighbour]


class Prober(Protocol):
    """Asks one address. Injected, so the suite reaches no network."""

    async def probe(self, address: str) -> Neighbour | None: ...


def addresses(
    own: ipaddress.IPv4Interface, nearest: int = NEAREST
) -> tuple[list[ipaddress.IPv4Address], bool]:
    """The addresses to ask, nearest first, and whether that is all of them.

    Nearest first, so a scan that is cut short has asked the addresses most
    likely to matter.
    """
    network = own.network
    origin = int(own.ip)
    size = network.num_addresses
    whole = size - 3 <= nearest if size > 2 else True
    if whole:
        hosts = [host for host in network.hosts() if host != own.ip]
    else:
        # Walked outwards from this node rather than listed whole: a /8 has
        # sixteen million addresses, and only a few hundred are wanted.
        low, high = int(network.network_address), int(network.broadcast_address)
        hosts = []
        step = 1
        while len(hosts) < nearest and (origin - step > low or origin + step < high):
            for candidate in (origin - step, origin + step):
                if low < candidate < high and len(hosts) < nearest:
                    hosts.append(ipaddress.IPv4Address(candidate))
            step += 1
    hosts.sort(key=lambda host: (abs(int(host) - origin), int(host)))
    return hosts, whole


async def scan(
    own: ipaddress.IPv4Interface,
    prober: Prober,
    extra: Iterable[str] = (),
    nearest: int = NEAREST,
    concurrency: int = CONCURRENCY,
) -> ScanResult:
    """Ask the administration network, and the addresses an operator typed."""
    asked, whole = addresses(own, nearest)
    targets = [str(address) for address in asked]
    for address in extra:
        if address not in targets and address != str(own.ip):
            targets.append(address)

    gate = asyncio.Semaphore(concurrency)

    async def one(address: str) -> Neighbour | None:
        async with gate:
            try:
                return await prober.probe(address)
            except Exception as error:  # noqa: BLE001 - one address, one answer
                logger.debug("No answer from %s: %s", address, error)
                return None

    answers = await asyncio.gather(*(one(address) for address in targets))
    found = [answer for answer in answers if answer is not None]
    logger.info(
        "Looked for SEAPATH machines at %d addresses of %s, found %d",
        len(targets),
        own.network,
        len(found),
    )
    return ScanResult(
        network=str(own.network),
        asked=len(targets),
        whole=whole,
        found=sorted(found, key=lambda item: ipaddress.ip_address(item.address)),
    )


class TlsProber:
    """Port 8006, its certificate, and `/healthz`."""

    def __init__(self, port: int = PORT, timeout: float = TIMEOUT_SECONDS) -> None:
        self._port = port
        self._timeout = timeout
        # One context for every address, holding no certificate authority. A
        # default context loads the system bundle, synchronously, on the event
        # loop: built once per address, a wave of them held the loop past the
        # timeout of the connections it had just opened, and the first wave is
        # the addresses nearest this node, which is where its cluster is. The
        # certificate is read, never verified (see the module docstring), so
        # there is nothing to load.
        self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self._context.check_hostname = False
        self._context.verify_mode = ssl.CERT_NONE

    async def probe(self, address: str) -> Neighbour | None:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(address, self._port, ssl=self._context),
                self._timeout,
            )
        except (TimeoutError, OSError, ssl.SSLError):
            return None
        try:
            ssl_object = writer.get_extra_info("ssl_object")
            der = ssl_object.getpeercert(binary_form=True) if ssl_object else None
            hostname, fingerprint = _certificate(der)
            writer.write(
                (
                    f"GET /healthz HTTP/1.1\r\nHost: {address}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("ascii")
            )
            await writer.drain()
            raw = await asyncio.wait_for(read_response(reader), self._timeout)
        except (TimeoutError, OSError, ssl.SSLError):
            return None
        finally:
            writer.close()
        version = health_version(raw)
        if version is None:
            # Whatever answers TLS on 8006 here speaks some other protocol. It
            # is left out: the proposal reads machines through this service's
            # own conventions, and an appliance has none of them.
            return None
        return Neighbour(
            address=address, hostname=hostname, fingerprint=fingerprint, version=version
        )


async def read_response(reader: asyncio.StreamReader) -> bytes:
    """The response, read until its body is whole, the connection closes, or
    the bound is reached.

    One read returns whatever has arrived. This service sends its headers and
    its body as two TLS records, and a read made between the two returns the
    headers alone: the machine then looked like some other service and was left
    out, at random, more often the less busy this node was.
    """
    raw = b""
    while len(raw) < _MAX_RESPONSE_BYTES:
        chunk = await reader.read(_MAX_RESPONSE_BYTES - len(raw))
        if not chunk:
            break
        raw += chunk
        if _whole(raw):
            break
    return raw


def _whole(raw: bytes) -> bool:
    """Whether the body announced by `Content-Length` has all arrived."""
    head, separator, body = raw.partition(b"\r\n\r\n")
    if not separator:
        return False
    for line in head.split(b"\r\n")[1:]:
        name, _, value = line.partition(b":")
        if name.strip().lower() == b"content-length":
            try:
                return len(body) >= int(value.strip())
            except ValueError:
                return False
    # No length: the body ends where the connection does, which `Connection:
    # close` asked for.
    return False


def health_version(raw: bytes) -> str | None:
    """The version `/healthz` answered, or None when another service answered."""
    head, _, body = raw.partition(b"\r\n\r\n")
    if not head.startswith(b"HTTP/1.1 200"):
        return None
    try:
        payload = json.loads(body.decode("utf-8", "replace").strip() or "null")
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        return None
    version = payload.get("version")
    return str(version) if version else None


def _certificate(der: bytes | None) -> tuple[str | None, str | None]:
    if not der:
        return None, None
    try:
        certificate = x509.load_der_x509_certificate(der)
    except ValueError:
        return None, None
    names = certificate.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    hostname = str(names[0].value) if names else None
    return hostname, certificate_fingerprint(certificate)


class FakeProber:
    """Answers from a table, and records what it was asked."""

    def __init__(self, table: dict[str, Neighbour] | None = None) -> None:
        self.table = table or {}
        self.asked: list[str] = []

    async def probe(self, address: str) -> Neighbour | None:
        self.asked.append(address)
        return self.table.get(address)


__all__ = [
    "FakeProber",
    "Neighbour",
    "Prober",
    "ScanResult",
    "TlsProber",
    "addresses",
    "health_version",
    "scan",
]
