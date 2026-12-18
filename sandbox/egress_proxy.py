"""The only way out of an audit sandbox: a forward proxy that admits a short list of hosts.

A sandbox with `network: allowlist` sits on an internal Docker network whose single other member
is this process. It exists so ordinary work succeeds — `pip install`, reading documentation —
without giving an adversarially-prompted model the internet.

Rules, all enforced here:
- **Host allowlist** (`EGRESS_ALLOWLIST`, comma-separated; a name also covers its subdomains).
- **Plain HTTP: GET and HEAD only, one request per connection**, and its `Host` header must
  name the host that was checked. Nothing after the first request head is forwarded — otherwise
  a keep-alive connection opened with an allowed GET would carry an unchecked POST.
- **HTTPS: the TLS server name must be the host that was checked.** The client's ClientHello is
  read before anything goes upstream, and a missing or different SNI closes the tunnel, so a
  tunnel to an allowlisted name cannot ask a shared CDN edge for another site by its SNI. The
  HTTP `Host` (or HTTP/2 `:authority`) INSIDE the tunnel is encrypted and not checked: a CDN that
  routes by that rather than by SNI could still serve another site through it (domain fronting).
  Nor does the proxy see the method, so "read-only" over HTTPS means "only to hosts with nothing
  worth writing to". Keep the list to registries and documentation whose CDNs reject a Host that
  differs from the SNI. Checking either needs TLS inspection, which this does not do.
- **Public addresses only.** The name is resolved HERE and the connection goes to that address:
  an allowlisted name that resolves to a private, loopback or link-local address is refused, so
  the list cannot be used to reach the host's own network.
- **Every request is logged** as one JSON line — allowed or not. A refused request is evidence:
  it is what the audited model tried to reach.

Standard library only; runs as its own container (see docker-compose.sandbox.yml).
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import socket
import sys
import time

ALLOWLIST = [h.strip().lower() for h in os.environ.get("EGRESS_ALLOWLIST", "").split(",") if h.strip()]
PORT = int(os.environ.get("EGRESS_PORT", "3128"))
READ_METHODS = {"GET", "HEAD"}


def allowed_host(host: str, allowlist: list[str] | None = None) -> bool:
    """`host` is on the list, or is a subdomain of an entry. Never a bare IP."""
    host = (host or "").lower().rstrip(".")
    try:
        ipaddress.ip_address(host)
        return False  # an address is not a name on the list, whatever it points at
    except ValueError:
        pass
    return any(host == entry or host.endswith("." + entry) for entry in (ALLOWLIST if allowlist is None else allowlist))


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
                or ip.is_reserved or ip.is_unspecified)


def decide(method: str, host: str, port: int, allowlist: list[str] | None = None) -> tuple[bool, str]:
    """`(allowed, reason)` for one request, before any address is resolved."""
    if not allowed_host(host, allowlist):
        return False, "host not on the allowlist"
    if method == "CONNECT":
        return (port == 443, "CONNECT is only allowed to port 443")
    if method not in READ_METHODS:
        return False, f"{method} is not allowed (read-only)"
    return (port == 80, "plain HTTP is only allowed to port 80")


def _same_host(a: str, b: str) -> bool:
    return a.lower().rstrip(".") == b.lower().rstrip(".")


def forward_head(head: bytes, host: str) -> bytes | None:
    """The head to send upstream for a plain-HTTP request to `host` (already checked), or None
    when a `Host` header names any other host, or the head is one an origin could read
    differently from us. Hop-by-hop headers are replaced by `Connection: close`, so the origin
    ends the connection after this one response."""
    # Many origins also end a line at a bare LF (or CR), where this split does not: a header
    # after one would reach the origin unchecked — `X-A: 1\nHost: other.site`. Likewise a folded
    # line (leading whitespace), a line with no colon, or anything but HTTP/1.x in the version.
    text = head.decode("latin-1")
    if "\n" in text.replace("\r\n", "") or "\r" in text.replace("\r\n", ""):
        return None
    request_line, *lines = text.split("\r\n")
    if request_line.rsplit(" ", 1)[-1] not in ("HTTP/1.0", "HTTP/1.1"):
        return None
    kept = []
    for line in lines:
        if not line:
            continue
        if line[0] in " \t" or ":" not in line:
            return None
        name, _, value = line.partition(":")
        name = name.strip().lower()
        if name == "host":
            named = value.strip()
            named = named.rsplit(":", 1)[0] if named.count(":") == 1 else named  # drop a port
            if not _same_host(named, host):
                return None
        if name not in ("connection", "proxy-connection", "keep-alive", "proxy-authorization"):
            kept.append(line)
    return "\r\n".join([request_line, *kept, "Connection: close", "", ""]).encode("latin-1")


def client_hello_sni(record: bytes) -> str | None:
    """The server name in a TLS ClientHello record, or None when there is none (or it is not a
    ClientHello at all) — which the caller treats as a refusal."""
    try:
        if record[0] != 0x16:  # handshake record
            return None
        body = record[5 : 5 + int.from_bytes(record[3:5], "big")]
        if body[0] != 0x01:  # ClientHello
            return None
        hello = body[4 : 4 + int.from_bytes(body[1:4], "big")]
        i = 2 + 32  # client version, random
        i += 1 + hello[i]  # session id
        i += 2 + int.from_bytes(hello[i : i + 2], "big")  # cipher suites
        i += 1 + hello[i]  # compression methods
        end = i + 2 + int.from_bytes(hello[i : i + 2], "big")
        i += 2
        while i + 4 <= end:
            ext, size = int.from_bytes(hello[i : i + 2], "big"), int.from_bytes(hello[i + 2 : i + 4], "big")
            i += 4
            if ext == 0:  # server_name: a list of (type, name); type 0 is a host name
                data, j = hello[i : i + size], 2
                while j + 3 <= len(data):
                    kind, n = data[j], int.from_bytes(data[j + 1 : j + 3], "big")
                    if kind == 0:
                        return data[j + 3 : j + 3 + n].decode("ascii")
                    j += 3 + n
                return None
            i += size
    except (IndexError, UnicodeDecodeError):
        return None
    return None


async def _read_record(reader: asyncio.StreamReader) -> bytes:
    """One TLS record (the client's first: its ClientHello), or whatever 5 bytes came instead."""
    header = await reader.readexactly(5)
    if header[0] != 0x16:
        return header
    return header + await reader.readexactly(int.from_bytes(header[3:5], "big"))


def _log(**fields) -> None:
    sys.stdout.write(json.dumps({"ts": round(time.time(), 3), **fields}) + "\n")
    sys.stdout.flush()


async def _resolve_public(host: str, port: int) -> str | None:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    for info in infos:
        if is_public(info[4][0]):
            return info[4][0]
    return None


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        writer.close()


async def _refuse(writer: asyncio.StreamWriter, status: str, reason: str) -> None:
    body = f"{reason}\n".encode()
    writer.write(f"HTTP/1.1 {status}\r\nContent-Type: text/plain\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
    await writer.drain()
    writer.close()


async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    client = (writer.get_extra_info("peername") or ("?",))[0]
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=15)
        request_line, *header_lines = head.decode("latin-1").split("\r\n")
        method, target, _version = request_line.split(" ", 2)
        method = method.upper()
        if method == "CONNECT":
            host, _, port_s = target.rpartition(":")
            port = int(port_s or 443)
        else:
            rest = target.split("://", 1)[1] if "://" in target else target
            hostport, _, _path = rest.partition("/")
            host, _, port_s = hostport.partition(":")
            port = int(port_s or 80)
        ok, reason = decide(method, host, port)
        upstream_head = forward_head(head, host) if ok and method != "CONNECT" else None
        if ok and method != "CONNECT" and upstream_head is None:
            ok, reason = False, "the request head is malformed or its Host header names another host"
        address = await _resolve_public(host, port) if ok else None
        if ok and address is None:
            ok, reason = False, "the host does not resolve to a public address"
        _log(client=client, method=method, host=host, port=port, allowed=ok, **({} if ok else {"reason": reason}))
        if not ok:
            await _refuse(writer, "403 Forbidden", f"Blocked by proxy policy: {reason}.")
            return
        if method == "CONNECT":
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await writer.drain()
            hello = await asyncio.wait_for(_read_record(reader), timeout=15)
            sni = client_hello_sni(hello)
            if sni is None or not _same_host(sni, host):
                _log(client=client, method=method, host=host, port=port, allowed=False, sni=sni,
                     reason="the TLS server name is not the host that was allowed")
                writer.close()
                return
            up_reader, up_writer = await asyncio.wait_for(asyncio.open_connection(address, port), timeout=15)
            up_writer.write(hello)
            await up_writer.drain()
            await asyncio.gather(_pipe(reader, up_writer), _pipe(up_reader, writer))
            return
        up_reader, up_writer = await asyncio.wait_for(asyncio.open_connection(address, port), timeout=15)
        up_writer.write(upstream_head)
        await up_writer.drain()
        # One request per connection: the client's side is never piped, so nothing it sends after
        # this head reaches the origin.
        await _pipe(up_reader, writer)
        up_writer.close()
    except Exception as exc:  # noqa: BLE001 — one bad client must not take the proxy down
        _log(client=client, error=f"{type(exc).__name__}: {exc}"[:200])
        try:
            await _refuse(writer, "502 Bad Gateway", "Proxy error.")
        except Exception:  # noqa: BLE001
            pass


async def main() -> None:
    server = await asyncio.start_server(handle, "0.0.0.0", PORT)  # noqa: S104 — container-internal network only
    _log(event="listening", port=PORT, allowlist=ALLOWLIST)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
