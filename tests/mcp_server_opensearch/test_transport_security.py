# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for the streaming transport Host/Origin allow-list (DNS rebinding protection)."""

import logging
import pytest
import pytest_asyncio
import sys
from mcp_server_opensearch.streaming_server import MCPStarletteApp, create_mcp_server
from mcp_server_opensearch.transport_security import build_transport_security
from starlette.testclient import TestClient
from unittest.mock import AsyncMock, Mock, patch


INITIALIZE_BODY = {
    'jsonrpc': '2.0',
    'id': 1,
    'method': 'initialize',
    'params': {
        'protocolVersion': '2025-06-18',
        'capabilities': {},
        'clientInfo': {'name': 'transport-security-test', 'version': '1'},
    },
}


class TestBuildTransportSecurity:
    def test_loopback_defaults(self):
        settings = build_transport_security('127.0.0.1', 9900)
        assert settings.enable_dns_rebinding_protection is True
        assert settings.allowed_hosts == [
            '127.0.0.1',
            '127.0.0.1:*',
            'localhost',
            'localhost:*',
            '[::1]',
            '[::1]:*',
        ]
        assert settings.allowed_origins == [
            'http://127.0.0.1',
            'http://127.0.0.1:*',
            'http://localhost',
            'http://localhost:*',
            'http://[::1]',
            'http://[::1]:*',
        ]

    def test_concrete_bind_address_is_added(self):
        settings = build_transport_security('192.168.1.10', 9901)
        assert '192.168.1.10' in settings.allowed_hosts
        assert '192.168.1.10:*' in settings.allowed_hosts
        assert 'http://192.168.1.10' in settings.allowed_origins
        assert 'http://192.168.1.10:*' in settings.allowed_origins

    @pytest.mark.parametrize('host', ['0.0.0.0', '::'])
    def test_wildcard_bind_keeps_loopback_defaults_only(self, host):
        settings = build_transport_security(host, 9900)
        assert settings.allowed_hosts == [
            '127.0.0.1',
            '127.0.0.1:*',
            'localhost',
            'localhost:*',
            '[::1]',
            '[::1]:*',
        ]

    def test_defaults_accept_portless_host_and_origin(self):
        from mcp.server.transport_security import TransportSecurityMiddleware

        # The SDK's :* wildcard needs a port, so a server on port 80 (or behind
        # a proxy that drops the default port) receives portless Host/Origin.
        for host, name in (('127.0.0.1', '127.0.0.1'), ('192.168.1.10', '192.168.1.10')):
            security = TransportSecurityMiddleware(build_transport_security(host, 80))
            assert security._validate_host(name) is True
            assert security._validate_host(f'{name}:80') is True
            assert security._validate_origin(f'http://{name}') is True
            assert security._validate_origin(f'http://{name}:80') is True
        local = TransportSecurityMiddleware(build_transport_security('127.0.0.1', 80))
        assert local._validate_host('localhost') is True
        assert local._validate_host('localhost:9900') is True
        assert local._validate_origin('http://localhost') is True
        assert local._validate_origin('https://localhost') is False
        assert local._validate_host('evil.example') is False

    @pytest.mark.parametrize(
        'value',
        ['*', '*.example.com', 'https://mcp.example.com', 'mcp.example.com/path'],
    )
    def test_unmatchable_allowed_host_is_rejected(self, value):
        with pytest.raises(ValueError, match='allowed host'):
            build_transport_security('127.0.0.1', 9900, allowed_hosts=[value])

    @pytest.mark.parametrize(
        'value',
        [
            '*',
            'https://ui.example.com/path',
            'https://ui.example.com/?a=1',
            'ftp://ui.example.com',
            'ui.example.com/',
            '*.example.com',
        ],
    )
    def test_unmatchable_allowed_origin_is_rejected(self, value):
        with pytest.raises(ValueError, match='allowed origin'):
            build_transport_security('127.0.0.1', 9900, allowed_origins=[value])

    def test_trailing_slash_on_origin_url_is_normalized(self):
        from mcp.server.transport_security import TransportSecurityMiddleware

        settings = build_transport_security(
            '127.0.0.1', 9900, allowed_origins=['https://ui.example.com/']
        )
        assert 'https://ui.example.com' in settings.allowed_origins
        assert 'https://ui.example.com/' not in settings.allowed_origins
        security = TransportSecurityMiddleware(settings)
        assert security._validate_origin('https://ui.example.com') is True

    def test_extra_hosts_and_origins_are_normalized(self):
        settings = build_transport_security(
            '0.0.0.0',
            8080,
            allowed_hosts=['mcp.example.com', 'proxy.internal:443', 'mcp.example.com', 'fd00::10'],
            allowed_origins=['app.example.com', 'https://ui.example.com'],
        )
        assert settings.allowed_hosts == [
            '127.0.0.1',
            '127.0.0.1:*',
            'localhost',
            'localhost:*',
            '[::1]',
            '[::1]:*',
            'mcp.example.com',
            'mcp.example.com:8080',
            'proxy.internal:443',
            '[fd00::10]',
            '[fd00::10]:8080',
        ]
        assert settings.allowed_origins == [
            'http://127.0.0.1',
            'http://127.0.0.1:*',
            'http://localhost',
            'http://localhost:*',
            'http://[::1]',
            'http://[::1]:*',
            'http://app.example.com',
            'https://app.example.com',
            'http://app.example.com:8080',
            'https://app.example.com:8080',
            'https://ui.example.com',
        ]

    def test_allow_list_entries_are_lowercased(self):
        # Host names and origins are case-insensitive; the SDK compares literally,
        # so a mixed-case entry must be stored in lowercase to match a browser's
        # lowercase Host/Origin header.
        settings = build_transport_security(
            '0.0.0.0',
            8080,
            allowed_hosts=['Proxy.Example', 'MCP.Example:*', 'FD00::10'],
            allowed_origins=['https://UI.Example', 'App.Example'],
            resource_url='https://OAuth.Example:8443',
        )
        assert 'proxy.example' in settings.allowed_hosts
        assert 'proxy.example:8080' in settings.allowed_hosts
        assert 'mcp.example' in settings.allowed_hosts
        assert 'mcp.example:*' in settings.allowed_hosts
        assert '[fd00::10]' in settings.allowed_hosts
        assert 'https://ui.example' in settings.allowed_origins
        assert 'http://app.example' in settings.allowed_origins
        assert 'https://app.example:8080' in settings.allowed_origins
        assert 'oauth.example:8443' in settings.allowed_hosts
        assert 'https://oauth.example:8443' in settings.allowed_origins
        assert not any(h != h.lower() for h in settings.allowed_hosts)
        assert not any(o != o.lower() for o in settings.allowed_origins)

    def test_wildcard_port_entry_accepts_portless_host_and_origin(self):
        from mcp.server.transport_security import TransportSecurityMiddleware

        settings = build_transport_security(
            '0.0.0.0',
            9900,
            allowed_hosts=['proxy.example.com:*'],
            allowed_origins=['proxy.example.com:*'],
        )
        assert 'proxy.example.com' in settings.allowed_hosts
        assert 'https://proxy.example.com' in settings.allowed_origins
        security = TransportSecurityMiddleware(settings)
        # The SDK's :* pattern needs a port; the bare entry covers the portless
        # Host/Origin a TLS-terminating proxy forwards for its 443 endpoint.
        assert security._validate_host('proxy.example.com') is True
        assert security._validate_host('proxy.example.com:8443') is True
        assert security._validate_origin('https://proxy.example.com') is True
        assert security._validate_origin('https://proxy.example.com:8443') is True

    def test_oauth_resource_url_is_allowed(self):
        from mcp.server.transport_security import TransportSecurityMiddleware

        settings = build_transport_security(
            '0.0.0.0', 9900, resource_url='https://mcp.example.com:8443'
        )
        assert 'mcp.example.com:8443' in settings.allowed_hosts
        assert 'mcp.example.com' in settings.allowed_hosts
        assert 'https://mcp.example.com:8443' in settings.allowed_origins
        assert 'https://mcp.example.com' in settings.allowed_origins
        security = TransportSecurityMiddleware(settings)
        assert security._validate_host('mcp.example.com') is True
        assert security._validate_host('mcp.example.com:8443') is True
        assert security._validate_origin('https://mcp.example.com') is True

        bare = build_transport_security('0.0.0.0', 9900, resource_url='https://mcp.example.com')
        assert 'mcp.example.com' in bare.allowed_hosts
        assert 'https://mcp.example.com' in bare.allowed_origins


class TestTransportSecurityEnforcement:
    @pytest_asyncio.fixture
    async def server(self):
        with (
            patch(
                'mcp_server_opensearch.streaming_server.get_tools',
                new_callable=AsyncMock,
                return_value={},
            ),
            patch(
                'mcp_server_opensearch.streaming_server.generate_tools_from_openapi',
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch(
                'mcp_server_opensearch.streaming_server.load_clusters_from_yaml',
                new_callable=AsyncMock,
                return_value=None,
            ),
        ):
            return await create_mcp_server()

    @staticmethod
    def _client(server, **kwargs):
        settings = build_transport_security(
            kwargs.pop('host', '127.0.0.1'), kwargs.pop('port', 9900), **kwargs
        )
        app = MCPStarletteApp(server, security_settings=settings).create_app()
        return TestClient(app, base_url='http://127.0.0.1:9900', raise_server_exceptions=False)

    def test_bad_host_is_rejected_on_all_streaming_routes(self, server):
        with self._client(server) as client:
            headers = {'host': 'evil.example'}
            assert client.post('/mcp', headers=headers, json=INITIALIZE_BODY).status_code == 421
            assert client.get('/mcp', headers=headers).status_code == 421
            assert (
                client.post('/messages/?session_id=abc', headers=headers, json={}).status_code
                == 421
            )
            response = client.get('/sse', headers=headers)
            assert response.status_code == 421
            assert response.text == 'Invalid Host header'
            # The health probe is not part of the MCP surface and stays reachable.
            assert client.get('/health', headers=headers).status_code == 200

    def test_bad_origin_is_rejected_on_all_streaming_routes(self, server):
        with self._client(server) as client:
            headers = {'origin': 'http://evil.example', 'content-type': 'application/json'}
            assert client.post('/mcp', headers=headers, json=INITIALIZE_BODY).status_code == 403
            assert client.post('/messages/', headers=headers, json={}).status_code == 403
            assert client.get('/sse', headers=headers).status_code == 403

    def test_allowed_host_and_origin_are_served(self, server):
        with self._client(server) as client:
            response = client.post(
                '/mcp', headers={'origin': 'http://localhost:9900'}, json=INITIALIZE_BODY
            )
            assert response.status_code == 200
            assert 'text/event-stream' in response.headers.get('content-type', '')
            # A request without Origin (non-browser client) passes with an allowed Host.
            assert client.post('/mcp', json=INITIALIZE_BODY).status_code == 200

    def test_extra_allowed_host_answers(self, server):
        with self._client(server, host='0.0.0.0', allowed_hosts=['mcp.example.com']) as client:
            headers = {'host': 'mcp.example.com:9900'}
            assert client.post('/mcp', headers=headers, json=INITIALIZE_BODY).status_code == 200
        with self._client(server, host='0.0.0.0') as client:
            assert (
                client.post(
                    '/mcp', headers={'host': 'mcp.example.com:9900'}, json=INITIALIZE_BODY
                ).status_code
                == 421
            )

    def test_bare_allowed_host_answers_portless_host_from_tls_proxy(self, server):
        settings = build_transport_security(
            '0.0.0.0',
            9900,
            allowed_hosts=['proxy.example.com'],
            allowed_origins=['proxy.example.com'],
        )
        app = MCPStarletteApp(server, security_settings=settings).create_app()
        with TestClient(
            app, base_url='https://proxy.example.com', raise_server_exceptions=False
        ) as client:
            # Portless Host and Origin, as sent through a TLS-terminating proxy.
            response = client.post(
                '/mcp',
                headers={'origin': 'https://proxy.example.com'},
                json=INITIALIZE_BODY,
            )
            assert response.status_code == 200
            # The same name with the server port is still accepted.
            assert (
                client.post(
                    '/mcp',
                    headers={
                        'host': 'proxy.example.com:9900',
                        'origin': 'https://proxy.example.com:9900',
                    },
                    json=INITIALIZE_BODY,
                ).status_code
                == 200
            )

    def test_bad_host_on_sse_is_rejected_without_asgi_exception(self, server):
        # The SDK SSE transport raises after answering; the guard middleware
        # must reject first so uvicorn never logs an ASGI traceback.
        settings = build_transport_security('127.0.0.1', 9900)
        app = MCPStarletteApp(server, security_settings=settings).create_app()
        with TestClient(
            app, base_url='http://127.0.0.1:9900', raise_server_exceptions=True
        ) as client:
            response = client.get('/sse', headers={'host': 'evil.example'})
            assert response.status_code == 421
            assert response.text == 'Invalid Host header'
            assert client.get('/sse', headers={'origin': 'http://evil.example'}).status_code == 403

    def test_loopback_defaults_cover_ephemeral_port(self, server):
        # Settings built for the default port also accept the same loopback name on
        # another port, e.g. a uvicorn server bound to port 0.
        settings = build_transport_security()
        app = MCPStarletteApp(server, security_settings=settings).create_app()
        with TestClient(
            app, base_url='http://127.0.0.1:54321', raise_server_exceptions=False
        ) as c:
            assert c.post('/mcp', json=INITIALIZE_BODY).status_code == 200
            # A non-loopback name on the same app is still refused.
            bad = c.post('/mcp', headers={'host': 'evil.example'}, json=INITIALIZE_BODY)
            assert bad.status_code == 421

    def test_loopback_defaults_cover_portless_host_on_port_80(self, server):
        # With --port 80 browsers and proxies send a portless Host and Origin.
        settings = build_transport_security('127.0.0.1', 80)
        app = MCPStarletteApp(server, security_settings=settings).create_app()
        with TestClient(app, base_url='http://localhost', raise_server_exceptions=False) as client:
            response = client.post(
                '/mcp',
                headers={'host': 'localhost', 'origin': 'http://localhost'},
                json=INITIALIZE_BODY,
            )
            assert response.status_code == 200
            assert (
                client.post(
                    '/mcp', headers={'host': 'evil.example'}, json=INITIALIZE_BODY
                ).status_code
                == 421
            )

    def test_host_and_origin_match_case_insensitively(self, server):
        # RFC 9110: scheme and host are case-insensitive. A mixed-case
        # --allowed-host/--allowed-origin entry must match the lowercase header
        # a browser sends, and an uppercase incoming header must match too.
        with self._client(
            server,
            host='0.0.0.0',
            allowed_hosts=['Proxy.Example'],
            allowed_origins=['https://UI.Example'],
        ) as client:
            response = client.post(
                '/mcp',
                headers={'host': 'proxy.example:9900', 'origin': 'https://ui.example'},
                json=INITIALIZE_BODY,
            )
            assert response.status_code == 200
            response = client.post(
                '/mcp',
                headers={'host': 'PROXY.EXAMPLE:9900', 'origin': 'https://Ui.Example'},
                json=INITIALIZE_BODY,
            )
            assert response.status_code == 200
        # Loopback defaults accept an uppercase header as well...
        with self._client(server) as client:
            response = client.post(
                '/mcp',
                headers={'host': 'LOCALHOST:9900', 'origin': 'HTTP://LocalHost:9900'},
                json=INITIALIZE_BODY,
            )
            assert response.status_code == 200
            # ...and a disallowed name is still rejected whatever its case.
            assert (
                client.post(
                    '/mcp', headers={'host': 'EVIL.EXAMPLE:9900'}, json=INITIALIZE_BODY
                ).status_code
                == 421
            )
            assert (
                client.post(
                    '/mcp',
                    headers={'origin': 'HTTP://EVIL.EXAMPLE'},
                    json=INITIALIZE_BODY,
                ).status_code
                == 403
            )

    def test_host_origin_guard_is_outermost_middleware(self, server):
        settings = build_transport_security('127.0.0.1', 9900)
        app = MCPStarletteApp(server, security_settings=settings).create_app()
        names = [middleware.cls.__name__ for middleware in app.user_middleware]
        assert names.index('HostOriginGuardMiddleware') < names.index('ClientNameMiddleware')


@pytest.mark.asyncio
@pytest.mark.parametrize('host', ['0.0.0.0', '::', '10.0.0.5'])
async def test_serve_warns_on_non_loopback_bind_without_auth(caplog, host):
    from mcp_server_opensearch.streaming_server import serve

    mock_server = AsyncMock()
    with (
        patch('uvicorn.Server', return_value=mock_server),
        patch('uvicorn.Config', return_value=Mock()),
        patch('mcp_server_opensearch.streaming_server.load_oauth_config', return_value=None),
        patch('mcp_server_opensearch.streaming_server.get_tools', return_value={}),
        patch(
            'mcp_server_opensearch.streaming_server.generate_tools_from_openapi', return_value=None
        ),
        patch('mcp_server_opensearch.streaming_server.load_clusters_from_yaml', return_value=None),
        caplog.at_level(logging.WARNING, logger='mcp_server_opensearch.streaming_server'),
    ):
        await serve(host=host, port=9900)
    assert any('no inbound authentication' in record.getMessage() for record in caplog.records)


@pytest.mark.asyncio
@pytest.mark.parametrize('host', ['127.0.0.1', 'localhost', '::1', '[::1]'])
async def test_serve_does_not_warn_on_loopback(caplog, host):
    from mcp_server_opensearch.streaming_server import serve

    mock_server = AsyncMock()
    with (
        patch('uvicorn.Server', return_value=mock_server),
        patch('uvicorn.Config', return_value=Mock()),
        patch('mcp_server_opensearch.streaming_server.load_oauth_config', return_value=None),
        patch('mcp_server_opensearch.streaming_server.get_tools', return_value={}),
        patch(
            'mcp_server_opensearch.streaming_server.generate_tools_from_openapi', return_value=None
        ),
        patch('mcp_server_opensearch.streaming_server.load_clusters_from_yaml', return_value=None),
        caplog.at_level(logging.WARNING, logger='mcp_server_opensearch.streaming_server'),
    ):
        await serve(host=host, port=9900)
    assert not any('no inbound authentication' in record.getMessage() for record in caplog.records)


@pytest.mark.asyncio
async def test_serve_adds_oauth_resource_url_to_allow_list(caplog, monkeypatch):
    from mcp_server_opensearch.streaming_server import serve

    monkeypatch.setenv('OPENSEARCH_URL', 'https://localhost:9200')
    captured = {}

    class FakeApp:
        def __init__(self, mcp_server, stateless=True, oauth_config=None, security_settings=None):
            captured['settings'] = security_settings

        def create_app(self):
            return Mock()

    oauth = Mock(enabled=True, resource_url='https://mcp.example.com')
    mock_server = AsyncMock()
    with (
        patch('uvicorn.Server', return_value=mock_server),
        patch('uvicorn.Config', return_value=Mock()),
        patch('mcp_server_opensearch.streaming_server.load_oauth_config', return_value=oauth),
        patch('mcp_server_opensearch.streaming_server.MCPStarletteApp', FakeApp),
        patch('mcp_server_opensearch.streaming_server.create_mcp_server', new=AsyncMock()),
        caplog.at_level(logging.WARNING, logger='mcp_server_opensearch.streaming_server'),
    ):
        await serve(host='0.0.0.0', port=9900)
    assert 'mcp.example.com' in captured['settings'].allowed_hosts
    assert 'https://mcp.example.com' in captured['settings'].allowed_origins
    assert any('with OAuth enabled' in record.getMessage() for record in caplog.records)


def test_cli_rejects_unmatchable_allow_list_entry(monkeypatch):
    from mcp_server_opensearch import main

    monkeypatch.setattr(
        sys,
        'argv',
        ['opensearch-mcp-server', '--transport', 'stream', '--allowed-origin', '*'],
    )
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
