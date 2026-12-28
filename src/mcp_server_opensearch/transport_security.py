# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Host and Origin allow-list for the streaming (HTTP) transports.

Both HTTP transports served by MCPStarletteApp (SSE at /sse + /messages/ and
Streamable HTTP at /mcp) run behind the MCP SDK's DNS rebinding protection.
When that protection is enabled the SDK answers a request whose Host header
is not in ``allowed_hosts`` with 421 and one whose Origin header is not in
``allowed_origins`` with 403. The defaults here mirror the bind address so
that a loopback server only answers to loopback names.

Entries ending in ``:*`` match any port (the SDK compares the host name and
treats ``host:*`` as a port wildcard), so the defaults stay valid when the
server listens on an ephemeral port, for example under a test client. The
same ``:*`` entry also accepts the name without a port, which is the Host a
TLS-terminating proxy in front of the server forwards for its 443 endpoint.

``HostOriginGuardMiddleware`` applies the same allow-list at the ASGI edge,
before routing, the OAuth middleware or the stateless transport runs. The SDK
transports validate again (defense in depth), but their SSE transport answers
a rejected request by raising ``ValueError`` after sending the 421, which
uvicorn logs as an unhandled ASGI exception.
"""

import ipaddress
from mcp.server.transport_security import (
    TransportSecurityMiddleware,
    TransportSecuritySettings,
)
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send
from urllib.parse import urlsplit


# Names that reach a server bound to 127.0.0.1 / localhost / ::1 from the same host.
LOOPBACK_HOSTNAMES = ('127.0.0.1', 'localhost', '[::1]')

# Bind addresses that listen on every interface.
WILDCARD_HOSTS = ('0.0.0.0', '::', '[::]')

# Routes that make up the MCP surface and therefore sit behind the allow-list.
# /health is a plain probe and stays reachable with any Host header.
_GUARDED_PATHS = ('/sse', '/mcp')


def _format_bind_host(host: str) -> str:
    """Return the Host-header form of a bind address (IPv6 literals in brackets)."""
    if ':' in host and not host.startswith('['):
        return f'[{host}]'
    return host


def is_loopback_host(host: str) -> bool:
    """Return True when ``host`` only names the local machine."""
    value = (host or '').strip().strip('[]')
    if value == 'localhost':
        return True
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def _host_forms(value: str, port: int) -> list[str]:
    """Return the allow-list Host entries for one user-supplied value.

    * ``proxy.example.com`` -> ``proxy.example.com`` (exact; the portless Host a
      TLS-terminating proxy forwards) and ``proxy.example.com:<port>``.
    * ``proxy.example.com:*`` -> ``proxy.example.com`` and
      ``proxy.example.com:*`` (any port, or no port at all).
    * An explicit port (``proxy.example.com:443``), ``*`` or an empty value is
      kept as given.
    """
    value = value.strip()
    if not value:
        return []
    if value == '*':
        return [value]
    if value.endswith(':*'):
        return [value[:-2], value]
    host = value
    if host.startswith('['):
        has_port = ']:' in host
    elif host.count(':') > 1:
        # A bare IPv6 literal such as ``::1`` or ``fd00::10``.
        host = f'[{host}]'
        has_port = False
    else:
        has_port = ':' in host
    if has_port:
        return [host]
    return [host, f'{host}:{port}']


def _origin_forms(value: str, port: int) -> list[str]:
    """Return the allow-list Origin entries for one user-supplied value.

    A bare host name gets its ``http://`` and ``https://`` forms, both without
    a port and with ``:<port>``; an explicit ``scheme://...`` entry is kept as
    given.
    """
    value = value.strip()
    if not value:
        return []
    if value == '*' or '://' in value:
        return [value]
    forms = []
    for host in _host_forms(value, port):
        forms.append(f'http://{host}')
        forms.append(f'https://{host}')
    return forms


def _resource_url_forms(resource_url: str) -> tuple[list[str], list[str]]:
    """Return the Host and Origin entries for an OAuth resource URL.

    Clients are told to use this URL, so with OAuth on it is accepted without
    extra flags. Both the full authority (``host:port`` or ``[::1]:port``) and
    the portless name are added, since a TLS-terminating proxy forwards the
    latter.
    """
    parsed = urlsplit((resource_url or '').strip())
    if not parsed.hostname:
        return [], []
    hostname = parsed.hostname
    if ':' in hostname:
        hostname = f'[{hostname}]'
    netloc = parsed.netloc
    hosts = [netloc]
    if hostname != netloc:
        hosts.append(hostname)
    origins = [f'{parsed.scheme}://{host}' for host in hosts]
    return hosts, origins


def _dedupe(values: list[str]) -> list[str]:
    seen = set()
    result = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def build_transport_security(
    host: str = '127.0.0.1',
    port: int = 9900,
    allowed_hosts: list[str] | None = None,
    allowed_origins: list[str] | None = None,
    resource_url: str | None = None,
) -> TransportSecuritySettings:
    """Build DNS rebinding settings for a server bound to ``host:port``.

    Defaults: the loopback names on any port (127.0.0.1, localhost, [::1]).
    A concrete non-loopback bind address is also added. ``allowed_hosts`` and
    ``allowed_origins`` extend the lists (e.g. when running behind a proxy
    that preserves a public Host header); a bare host name is accepted both
    as given and with ``:<port>``, and for origins under both ``http://`` and
    ``https://``. An entry may end in ``:*`` to accept any port (or none) for
    that name. ``resource_url`` is the OAuth resource URL; when given, its
    host and origin are accepted as well.
    """
    bind = (host or '').strip()
    hosts = [f'{name}:*' for name in LOOPBACK_HOSTNAMES]
    origins = [f'http://{name}:*' for name in LOOPBACK_HOSTNAMES]

    if bind and bind not in LOOPBACK_HOSTNAMES and bind not in WILDCARD_HOSTS:
        formatted = _format_bind_host(bind)
        hosts.append(f'{formatted}:*')
        origins.append(f'http://{formatted}:*')

    for value in allowed_hosts or []:
        hosts.extend(_host_forms(value, port))
    for value in allowed_origins or []:
        origins.extend(_origin_forms(value, port))
    if resource_url:
        url_hosts, url_origins = _resource_url_forms(resource_url)
        hosts.extend(url_hosts)
        origins.extend(url_origins)

    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=_dedupe(hosts),
        allowed_origins=_dedupe(origins),
    )


class HostOriginGuardMiddleware:
    """Reject requests with a disallowed Host or Origin header before routing.

    Covers the MCP routes (``/sse``, ``/messages/``, ``/mcp``) and leaves the
    ``/health`` probe untouched. Uses the SDK validator so the accepted values
    and the 421/403 responses match the transport-level check exactly.
    """

    def __init__(self, app: ASGIApp, settings: TransportSecuritySettings):
        """Wrap ``app`` with the Host/Origin allow-list from ``settings``."""
        self.app = app
        self.security = TransportSecurityMiddleware(settings)

    @staticmethod
    def _is_guarded(path: str) -> bool:
        return path in _GUARDED_PATHS or path.startswith('/messages/') or path.startswith('/mcp/')

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """ASGI entry point: answer 421/403 for a disallowed Host/Origin, else pass through."""
        if scope['type'] == 'http' and self._is_guarded(scope.get('path', '')):
            request = Request(scope, receive)
            error_response = await self.security.validate_request(request, is_post=False)
            if error_response is not None:
                await error_response(scope, receive, send)
                return
        await self.app(scope, receive, send)
