# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Finding the other SEAPATH machines on the administration network."""

from __future__ import annotations

import asyncio
import ipaddress
import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.hosts.neighbours import (
    CONCURRENCY,
    FakeProber,
    Neighbour,
    TlsProber,
    addresses,
    health_version,
    read_response,
    scan,
)


def test_a_small_network_is_asked_whole_nearest_first() -> None:
    own = ipaddress.IPv4Interface("192.168.200.121/24")

    asked, whole = addresses(own)

    assert whole
    assert len(asked) == 253
    assert own.ip not in asked
    assert [str(a) for a in asked[:4]] == [
        "192.168.200.120",
        "192.168.200.122",
        "192.168.200.119",
        "192.168.200.123",
    ]


def test_a_large_network_is_asked_about_the_addresses_nearest_this_node() -> None:
    own = ipaddress.IPv4Interface("10.20.30.40/8")

    asked, whole = addresses(own)

    assert not whole
    assert len(asked) == 254
    assert max(abs(int(a) - int(own.ip)) for a in asked) == 127


def test_the_scan_reports_what_answered_and_how_much_was_asked() -> None:
    own = ipaddress.IPv4Interface("192.168.200.121/24")
    prober = FakeProber(
        {
            "192.168.200.123": Neighbour(
                address="192.168.200.123", hostname="node3", version="0.3.244"
            ),
            "192.168.200.122": Neighbour(
                address="192.168.200.122", hostname="node2", version="0.3.244"
            ),
            "10.0.0.5": Neighbour(address="10.0.0.5", hostname="far", version="1"),
        }
    )

    result = asyncio.run(scan(own, prober, extra=["10.0.0.5", "192.168.200.121"]))

    assert result.network == "192.168.200.0/24"
    assert result.whole
    assert result.asked == 254
    assert [n.hostname for n in result.found] == ["far", "node2", "node3"]
    # This node's own address is never asked, even when typed.
    assert "192.168.200.121" not in prober.asked


def test_only_this_service_answering_healthz_counts() -> None:
    assert (
        health_version(
            b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n\r\n"
            b'{"status":"ok","version":"0.3.244"}'
        )
        == "0.3.244"
    )
    assert health_version(b"HTTP/1.1 404 Not Found\r\n\r\n{}") is None
    assert health_version(b"HTTP/1.1 200 OK\r\n\r\n<html>") is None
    assert health_version(b"SSH-2.0-OpenSSH_9.2\r\n") is None


def _certificate(directory: Path, name: str) -> tuple[Path, Path]:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(tz=UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    cert_file = directory / "cert.pem"
    key_file = directory / "key.pem"
    cert_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_file, key_file


async def _answer_healthz(reader, writer) -> None:
    await reader.readuntil(b"\r\n\r\n")
    body = b'{"status":"ok","version":"9.9.9"}'
    writer.write(
        b"HTTP/1.1 200 OK\r\ncontent-length: "
        + str(len(body)).encode()
        + b"\r\n\r\n"
        + body
    )
    await writer.drain()
    writer.close()


def test_the_prober_reads_the_name_and_the_version(tmp_path: Path) -> None:
    cert_file, key_file = _certificate(tmp_path, "node2")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)

    async def main() -> Neighbour | None:
        server = await asyncio.start_server(
            _answer_healthz, "127.0.0.1", 0, ssl=context
        )
        port = server.sockets[0].getsockname()[1]
        async with server:
            return await TlsProber(port=port).probe("127.0.0.1")

    found = asyncio.run(main())

    assert found is not None
    assert found.hostname == "node2"
    assert found.version == "9.9.9"
    assert found.fingerprint.startswith("SHA256:")


def test_a_body_sent_after_the_headers_is_still_read(tmp_path: Path) -> None:
    """This service writes its headers and its body as two TLS records. A read
    made between them returned the headers alone, and the machine looked like
    some other service. The connection is held open after the body, as a
    server that ignores `Connection: close` would: the length ends the read."""
    cert_file, key_file = _certificate(tmp_path, "node2")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)
    released = asyncio.Event()

    async def apart(reader, writer) -> None:
        await reader.readuntil(b"\r\n\r\n")
        body = b'{"status":"ok","version":"9.9.9"}'
        writer.write(b"HTTP/1.1 200 OK\r\ncontent-length: %d\r\n\r\n" % len(body))
        await writer.drain()
        await asyncio.sleep(0.2)
        writer.write(body)
        await writer.drain()
        await released.wait()
        writer.close()

    async def main() -> Neighbour | None:
        server = await asyncio.start_server(apart, "127.0.0.1", 0, ssl=context)
        port = server.sockets[0].getsockname()[1]
        async with server:
            try:
                return await TlsProber(port=port, timeout=1.5).probe("127.0.0.1")
            finally:
                released.set()

    found = asyncio.run(main())

    assert found is not None
    assert found.version == "9.9.9"


def test_a_response_without_a_length_is_read_until_the_connection_closes() -> None:
    async def main() -> bytes:
        reader = asyncio.StreamReader()
        reader.feed_data(b"HTTP/1.1 200 OK\r\n\r\n")
        reader.feed_data(b'{"status":"ok","version":"9.9.9"}')
        reader.feed_eof()
        return await read_response(reader)

    assert health_version(asyncio.run(main())) == "9.9.9"


def test_a_whole_wave_of_probes_loads_no_certificate_authority(
    tmp_path: Path, monkeypatch
) -> None:
    """The first wave is the addresses nearest this node, its cluster among
    them. Loading the system bundle once per probe, on the event loop, held the
    loop past the timeout of the connections that wave had opened."""
    cert_file, key_file = _certificate(tmp_path, "node2")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)
    prober = TlsProber()

    def refused(*args, **kwargs):
        raise AssertionError("a probe built or loaded a TLS context")

    monkeypatch.setattr(ssl, "create_default_context", refused)
    monkeypatch.setattr(ssl.SSLContext, "load_default_certs", refused)
    monkeypatch.setattr(ssl.SSLContext, "load_verify_locations", refused)

    async def main() -> list[Neighbour | None]:
        server = await asyncio.start_server(
            _answer_healthz, "127.0.0.1", 0, ssl=context
        )
        prober._port = server.sockets[0].getsockname()[1]
        async with server:
            return await asyncio.gather(
                *(prober.probe("127.0.0.1") for _ in range(CONCURRENCY))
            )

    found = asyncio.run(main())

    assert [item.version if item else None for item in found] == ["9.9.9"] * CONCURRENCY


def test_an_address_where_nothing_listens_is_no_answer() -> None:
    async def main() -> Neighbour | None:
        server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        server.close()
        await server.wait_closed()
        return await TlsProber(port=port, timeout=0.5).probe("127.0.0.1")

    assert asyncio.run(main()) is None
