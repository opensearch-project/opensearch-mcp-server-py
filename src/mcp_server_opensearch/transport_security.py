# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Host and Origin allow-list for the streaming (HTTP) transports.

Both HTTP transports served by MCPStarletteApp (SSE at /sse + /messages/ and
Streamable HTTP at /mcp) run behind the MCP SDK's DNS rebinding protection.
When that protection is enabled the SDK answers a request whose Host header
is not in ``allowed_hosts`` with 421 and one whose Origin header is not in
``allowed_origins`` with 403. The defaults here mirror the bind address so
that a loopback server only answers to loopback names.
"""

from mcp.server.transport_security import TransportSecuritySettings


# Names that reach a server bound to 127.0.0.1 / localhost / ::1 from the same host.
LOOPBACK_HOSTNAMES = ('127.0.0.1', 'localhost', '[::1]')

# Bind addresses that listen on every interface.
WILDCARD_HOSTS = ('0.0.0.0', '::', '[::]')


def _format_bind_host(host: str) -> str:
    """Return the Host-header form of a bind address (IPv6 literals in brackets)."""
    if ':' in host and not host.startswith('['):
        return f'[{host}]'
    return host


def _normalize_host(value: str, port: int) -> str:
    """Turn ``proxy.example.com`` into ``proxy.example.com:<port>``; keep explicit entries as given."""
    value = value.strip()
    if not value or value == '*' or value.endswith(':*'):
        return value
    if value.startswith('['):
        return value if ']:' in value else f'{value}:{port}'
    return value if ':' in value else f'{value}:{port}'


def _normalize_origin(value: str, port: int) -> str:
    """Turn ``proxy.example.com`` into ``http://proxy.example.com:<port>``; keep scheme://... as given."""
    value = value.strip()
    if not value or value == '*' or '://' in value:
        return value
    host = _normalize_host(value, port)
    return f'http://{host}'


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
) -> TransportSecuritySettings:
    """Build DNS rebinding settings for a server bound to ``host:port``.

    Defaults: the loopback names with the port (127.0.0.1, localhost, [::1]).
    A concrete non-wildcard bind address is also added. ``allowed_hosts`` and
    ``allowed_origins`` extend the lists (e.g. when running behind a proxy that
    preserves a public Host header); a bare host name gets ``:<port>`` and, for
    origins, an ``http://`` prefix.
    """
    bind = (host or '').strip()
    hosts = [f'{name}:{port}' for name in LOOPBACK_HOSTNAMES]
    origins = [f'http://{name}:{port}' for name in LOOPBACK_HOSTNAMES]

    if bind and bind not in LOOPBACK_HOSTNAMES and bind not in WILDCARD_HOSTS:
        formatted = _format_bind_host(bind)
        hosts.append(f'{formatted}:{port}')
        origins.append(f'http://{formatted}:{port}')

    hosts.extend(_normalize_host(h, port) for h in (allowed_hosts or []))
    origins.extend(_normalize_origin(o, port) for o in (allowed_origins or []))

    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=_dedupe(hosts),
        allowed_origins=_dedupe(origins),
    )
