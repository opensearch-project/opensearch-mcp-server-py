# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

import asyncio
import logging
import pytest
import socket
import uvicorn
from contextlib import asynccontextmanager, nullcontext
from mcp.client.client import Client
from mcp.client.extension import advertise
from mcp.server import Server
from mcp.server.apps import APP_MIME_TYPE, EXTENSION_ID
from mcp.shared.exceptions import MCPError
from mcp.types import (
    METHOD_NOT_FOUND,
    ClientCapabilities,
    DiscoverResult,
    ResourcesCapability,
    RootsCapability,
    SamplingCapability,
    ServerCapabilities,
    ToolsCapability,
)
from mcp_server_opensearch.mcp_handlers import (
    _gate_handshake,
    build_handlers,
    client_apps_support,
    configure_apps,
)
from tools.tool_annotations import read_only_annotations, write_annotations
from tools.ui_resources import STRUCTURED_CONTENT_MAX_BYTES
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch


ROWS = {'columns': ['host', 'n'], 'rows': [['h1', 1], ['h2', 2]]}
UI_CLIENT = [advertise(EXTENSION_ID, {'mimeTypes': [APP_MIME_TYPE]})]
UNKNOWN = SimpleNamespace(session=SimpleNamespace(client_capabilities=None), request=None)
VIEW_URI = 'ui://opensearch/test-rows'


def _tool(function, bound=True, category='core_tools', **extra):
    info = {
        'display_name': None,
        'description': 'd',
        'input_schema': {'type': 'object', 'properties': {'index': {'type': 'string'}}},
        'args_model': Mock(),
        'function': function,
        'category': category,
        'annotations': read_only_annotations('t'),
        **extra,
    }
    if bound:
        info.update(ui_resource_uri=VIEW_URI, ui_kind='test_rows')
    return info


def _registry():
    rows = AsyncMock(return_value=[{'type': 'text', 'text': 'rows', 'view_data': ROWS}])
    plain = AsyncMock(return_value=[{'type': 'text', 'text': 'indices'}])
    tools = {
        'RowsTool': _tool(rows, ui_app_callable=True),
        'ListIndexTool': _tool(plain, bound=False),
    }
    for name, info in tools.items():
        info['display_name'] = name
    return tools


def _server(tools):
    server = Server('opensearch-mcp-server', **build_handlers(tools))
    configure_apps(server, tools)
    return server


def _wire(result):
    dumped = result.model_dump(by_alias=True, exclude_none=True, mode='json')
    return {k: v for k, v in dumped.items() if k in ('content', 'isError', 'structuredContent')}


@pytest.fixture
def apps_on(monkeypatch):
    monkeypatch.setenv('OPENSEARCH_MCP_APPS_ENABLED', 'true')


@pytest.fixture
def apps_off(monkeypatch):
    monkeypatch.delenv('OPENSEARCH_MCP_APPS_ENABLED', raising=False)


@pytest.fixture(autouse=True)
def unknown_clients_default(monkeypatch):
    monkeypatch.delenv('OPENSEARCH_MCP_APPS_UNKNOWN_CLIENTS', raising=False)


@pytest.fixture
def unknown_on(monkeypatch):
    monkeypatch.setenv('OPENSEARCH_MCP_APPS_UNKNOWN_CLIENTS', 'true')


@pytest.fixture(autouse=True)
def single_mode(monkeypatch, rows_view):
    from mcp_server_opensearch import global_state

    # Set the mode itself: patching get_mode leaks a mock into modules first imported here.
    monkeypatch.setattr(global_state, '_current_mode', 'single')
    with (
        patch('tools.tool_params.get_mode', return_value='single'),
        patch('opensearch.client.is_serverless_connection', return_value=False),
        patch(
            'tools.tool_params.validate_args_for_mode',
            side_effect=lambda a, m: SimpleNamespace(**a),
        ),
    ):
        yield


class TestClientSupport:
    def _ctx(self, caps):
        return SimpleNamespace(session=SimpleNamespace(client_capabilities=caps))

    def test_unknown_when_capabilities_missing(self):
        assert client_apps_support(self._ctx(None)) is None

    def test_false_when_known_without_ui(self):
        assert client_apps_support(self._ctx(ClientCapabilities())) is False
        no_mime = ClientCapabilities(extensions={EXTENSION_ID: {}})
        assert client_apps_support(self._ctx(no_mime)) is False

    def test_true_when_ui_advertised(self):
        caps = ClientCapabilities(extensions={EXTENSION_ID: {'mimeTypes': [APP_MIME_TYPE]}})
        assert client_apps_support(self._ctx(caps)) is True


class TestHandshakeGate:
    RESULT = {
        'protocolVersion': '2025-11-25',
        'capabilities': {
            'tools': {'listChanged': False},
            'resources': {'subscribe': False, 'listChanged': False},
            'extensions': {EXTENSION_ID: {}, 'other.example/ext': {}},
        },
    }

    async def _run(self, method, params, caps=None):
        ctx = SimpleNamespace(
            method=method, params=params, session=SimpleNamespace(client_capabilities=caps)
        )
        return await _gate_handshake(ctx, AsyncMock(return_value=self.RESULT))

    @pytest.mark.asyncio
    async def test_legacy_initialize_without_ui_gets_flag_off_capabilities(self):
        result = await self._run('initialize', {'capabilities': {}})
        assert result['capabilities'] == {
            'tools': {'listChanged': False},
            'extensions': {'other.example/ext': {}},
        }

    @pytest.mark.asyncio
    async def test_legacy_initialize_with_ui_unchanged(self):
        ui = {'extensions': {EXTENSION_ID: {'mimeTypes': [APP_MIME_TYPE]}}}
        assert await self._run('initialize', {'capabilities': ui}) == self.RESULT

    FLAG_OFF_CAPS = {'tools': {'listChanged': False}, 'extensions': {'other.example/ext': {}}}

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        'method,params', [('initialize', {}), ('initialize', None), ('server/discover', {})]
    )
    async def test_unknown_capabilities_get_flag_off_by_default(self, method, params):
        result = await self._run(method, params)
        assert result['capabilities'] == self.FLAG_OFF_CAPS

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        'method,params', [('initialize', {}), ('initialize', None), ('server/discover', {})]
    )
    async def test_unknown_capabilities_unchanged_when_opted_in(self, unknown_on, method, params):
        assert await self._run(method, params) == self.RESULT

    @pytest.mark.asyncio
    async def test_known_ui_discover_unchanged(self):
        caps = ClientCapabilities(extensions={EXTENSION_ID: {'mimeTypes': [APP_MIME_TYPE]}})
        assert await self._run('server/discover', {}, caps) == self.RESULT

    @pytest.mark.asyncio
    async def test_known_non_ui_initialize_ignores_opt_in(self, unknown_on):
        result = await self._run('initialize', {'capabilities': {}})
        assert result['capabilities'] == self.FLAG_OFF_CAPS

    @pytest.mark.asyncio
    async def test_discover_with_known_non_ui_capabilities_gets_flag_off(self):
        caps = ClientCapabilities(
            roots=RootsCapability(list_changed=True),
            sampling=SamplingCapability(),
            extensions={'other.example/ext': {}},
        )
        result = await self._run('server/discover', {}, caps)
        assert result['capabilities'] == {
            'tools': {'listChanged': False},
            'extensions': {'other.example/ext': {}},
        }

    @pytest.mark.asyncio
    async def test_base_model_result_is_normalized_then_gated(self):
        model = DiscoverResult(
            supported_versions=['2026-07-28'],
            capabilities=ServerCapabilities(
                tools=ToolsCapability(list_changed=False),
                resources=ResourcesCapability(subscribe=False, list_changed=False),
                extensions={EXTENSION_ID: {}},
            ),
        )
        ctx = SimpleNamespace(
            method='server/discover',
            params={},
            session=SimpleNamespace(client_capabilities=ClientCapabilities()),
        )
        dumped = model.model_dump(by_alias=True, mode='json', exclude_none=True)
        result = await _gate_handshake(ctx, AsyncMock(return_value=model))
        assert result == {**dumped, 'capabilities': {'tools': {'listChanged': False}}}
        assert result['supportedVersions'] == ['2026-07-28']

    @pytest.mark.asyncio
    async def test_unexpected_result_type_logs_warning_and_passes_through(self, caplog):
        ctx = SimpleNamespace(method='initialize', params={}, session=None)
        sentinel = object()
        with caplog.at_level(logging.WARNING, logger='mcp_server_opensearch.mcp_handlers'):
            assert await _gate_handshake(ctx, AsyncMock(return_value=sentinel)) is sentinel
        assert 'MCP Apps gating skipped for initialize' in caplog.text

    @pytest.mark.asyncio
    async def test_other_methods_untouched(self):
        assert await self._run('tools/list', {}) == self.RESULT


class TestFlagOff:
    def test_capabilities_unchanged(self, apps_off):
        caps = _server(_registry()).get_capabilities()
        assert caps.extensions is None
        assert caps.resources is None

    @pytest.mark.asyncio
    async def test_tools_list_unchanged(self, apps_off):
        async with Client(_server(_registry()), extensions=UI_CLIENT) as client:
            tools = (await client.list_tools()).tools
        assert [t.meta for t in tools] == [{'category': 'core_tools'}, {'category': 'core_tools'}]

    @pytest.mark.asyncio
    async def test_resources_not_served(self, apps_off):
        async with Client(_server(_registry()), extensions=UI_CLIENT) as client:
            with pytest.raises(MCPError):
                await client.list_resources()

    @pytest.mark.asyncio
    async def test_call_tool_has_no_structured_content(self, apps_off):
        async with Client(_server(_registry()), extensions=UI_CLIENT) as client:
            result = await client.call_tool('RowsTool', {})
        assert result.structured_content is None
        assert _wire(result) == {
            'content': [{'type': 'text', 'text': 'rows'}],
            'isError': False,
        }


class TestSharedHandlerParity:
    """The shared handler, flag off and flag on with a non-Apps client, behaves the same."""

    @pytest.fixture(params=['off', 'gated'])
    def mode(self, request, monkeypatch):
        if request.param == 'off':
            monkeypatch.delenv('OPENSEARCH_MCP_APPS_ENABLED', raising=False)
        else:
            monkeypatch.setenv('OPENSEARCH_MCP_APPS_ENABLED', 'true')
        return request.param

    @pytest.mark.asyncio
    async def test_tool_exception_becomes_error_text(self, mode):
        tools = _registry()
        tools['RowsTool']['function'].side_effect = RuntimeError('boom')
        async with Client(_server(tools)) as client:
            result = await client.call_tool('RowsTool', {})
        assert _wire(result) == {
            'content': [{'type': 'text', 'text': 'boom'}],
            'isError': True,
            'structuredContent': {'error': {'exception_type': 'RuntimeError', 'message': 'boom'}},
        }

    @pytest.mark.asyncio
    async def test_mcp_error_propagates(self, mode):
        tools = _registry()
        tools['RowsTool']['function'].side_effect = MCPError(code=-32001, message='nope')
        async with Client(_server(tools)) as client:
            with pytest.raises(MCPError, match='nope'):
                await client.call_tool('RowsTool', {})

    @pytest.mark.asyncio
    async def test_custom_display_name(self, mode):
        tools = _registry()
        tools['RowsTool']['display_name'] = 'FindRows'
        async with Client(_server(tools)) as client:
            names = [t.name for t in (await client.list_tools()).tools]
            result = await client.call_tool('FindRows', {'index': 'logs'})
        assert names == ['FindRows', 'ListIndexTool']
        assert _wire(result) == {'content': [{'type': 'text', 'text': 'rows'}], 'isError': False}

    @pytest.mark.asyncio
    async def test_unknown_tool(self, mode):
        async with Client(_server(_registry())) as client:
            result = await client.call_tool('NoSuchTool', {})
        assert _wire(result) == {
            'content': [{'type': 'text', 'text': 'Unknown or disabled tool: NoSuchTool'}],
            'isError': True,
            'structuredContent': {
                'error': {
                    'exception_type': 'UnknownToolError',
                    'message': 'Unknown or disabled tool: NoSuchTool',
                }
            },
        }

    @pytest.mark.asyncio
    async def test_tools_list_and_handshake_match_flag_off(self, mode, monkeypatch):
        async with Client(_server(_registry())) as client:
            tools = [t.model_dump() for t in (await client.list_tools()).tools]
            caps = client.server_capabilities.model_dump(exclude_none=True)
        monkeypatch.delenv('OPENSEARCH_MCP_APPS_ENABLED', raising=False)
        async with Client(_server(_registry())) as client:
            assert tools == [t.model_dump() for t in (await client.list_tools()).tools]
            assert caps == client.server_capabilities.model_dump(exclude_none=True)

    @pytest.mark.asyncio
    async def test_resources_method_not_found(self, mode):
        async with Client(_server(_registry())) as client:
            with pytest.raises(MCPError) as err:
                await client.list_resources()
            assert err.value.error.code == METHOD_NOT_FOUND
            with pytest.raises(MCPError) as err:
                await client.read_resource(VIEW_URI)
            assert err.value.error.code == METHOD_NOT_FOUND


class TestFlagOnUiClient:
    def test_extension_advertised(self, apps_on):
        caps = _server(_registry()).get_capabilities()
        assert caps.extensions == {EXTENSION_ID: {}}
        assert caps.resources is not None

    @pytest.mark.asyncio
    async def test_handshake_advertises_extension(self, apps_on):
        async with Client(_server(_registry()), extensions=UI_CLIENT) as client:
            caps = client.server_capabilities
        assert caps.extensions == {EXTENSION_ID: {}}
        assert caps.resources is not None

    @pytest.mark.asyncio
    async def test_ui_meta_and_visibility(self, apps_on):
        tools = _registry()
        extra = {
            'DeleteIndexTool': _tool(
                AsyncMock(),
                bound=False,
                annotations=write_annotations('t', destructive=True, idempotent=False),
            ),
            'GenericOpenSearchApiTool': _tool(AsyncMock(), ui_app_callable=True),
            'WriteViewTool': _tool(
                AsyncMock(),
                ui_app_callable=True,
                annotations=write_annotations('t', destructive=False, idempotent=False),
            ),
            'StaticViewTool': _tool(AsyncMock()),
        }
        for name, info in extra.items():
            info['display_name'] = name
        tools.update(extra)
        async with Client(_server(tools), extensions=UI_CLIENT) as client:
            listed = {t.name: t for t in (await client.list_tools()).tools}
        assert listed['RowsTool'].meta == {
            'category': 'core_tools',
            'ui': {'resourceUri': VIEW_URI, 'visibility': ['model', 'app']},
        }
        model_only = ['model']
        assert listed['ListIndexTool'].meta['ui'] == {'visibility': model_only}
        assert listed['DeleteIndexTool'].meta['ui'] == {'visibility': model_only}
        assert listed['GenericOpenSearchApiTool'].meta['ui']['visibility'] == model_only
        assert listed['WriteViewTool'].meta['ui']['visibility'] == model_only
        assert listed['StaticViewTool'].meta['ui'] == {
            'resourceUri': VIEW_URI,
            'visibility': model_only,
        }

    @pytest.mark.asyncio
    async def test_list_and_read_resource(self, apps_on):
        async with Client(_server(_registry()), extensions=UI_CLIENT) as client:
            resources = (await client.list_resources()).resources
            read = await client.read_resource(VIEW_URI)
        assert [str(r.uri) for r in resources] == [VIEW_URI]
        meta = {'ui': {'prefersBorder': True, 'permissions': {'clipboardWrite': {}}}}
        assert resources[0].mime_type == APP_MIME_TYPE
        assert resources[0].meta == meta
        content = read.contents[0]
        assert content.mime_type == APP_MIME_TYPE and content.meta == meta
        assert content.text.startswith('<!DOCTYPE html>')

    @pytest.mark.asyncio
    async def test_no_bound_tool_matches_flag_off(self, apps_on, monkeypatch):
        tools = _registry()
        del tools['RowsTool']
        server = _server(tools)
        assert server.extensions == {}
        assert len(server.middleware) == len(Server('x').middleware)
        async with Client(server, extensions=UI_CLIENT) as client:
            listed = [t.model_dump() for t in (await client.list_tools()).tools]
            caps = client.server_capabilities.model_dump(exclude_none=True)
            with pytest.raises(MCPError) as err:
                await client.list_resources()
            assert err.value.error.code == METHOD_NOT_FOUND
        assert 'resources' not in caps and 'extensions' not in caps
        monkeypatch.delenv('OPENSEARCH_MCP_APPS_ENABLED', raising=False)
        async with Client(_server(tools), extensions=UI_CLIENT) as client:
            assert listed == [t.model_dump() for t in (await client.list_tools()).tools]
            assert caps == client.server_capabilities.model_dump(exclude_none=True)

    @pytest.mark.asyncio
    async def test_unknown_uri_errors(self, apps_on):
        async with Client(_server(_registry()), extensions=UI_CLIENT) as client:
            with pytest.raises(MCPError, match='Resource not found'):
                await client.read_resource('ui://opensearch/unknown')

    @pytest.mark.asyncio
    async def test_call_tool_builds_payload_in_handler(self, apps_on):
        async with Client(_server(_registry()), extensions=UI_CLIENT) as client:
            result = await client.call_tool('RowsTool', {'index': 'logs'})
            plain = await client.call_tool('ListIndexTool', {})
        sc = result.structured_content
        assert sc['kind'] == 'test_rows' and sc['tool'] == 'RowsTool'
        assert sc['refreshable'] is True
        assert sc['rows'] == ROWS['rows']
        assert result.content[0].text == 'rows'
        assert 'view_data' not in str(_wire(result)['content'])
        assert plain.structured_content is None

    @pytest.mark.asyncio
    async def test_renamed_view_tool(self, apps_on):
        tools = _registry()
        tools['RowsTool']['display_name'] = 'FindRows'
        async with Client(_server(tools), extensions=UI_CLIENT) as client:
            listed = {t.name: t for t in (await client.list_tools()).tools}
            result = await client.call_tool('FindRows', {'index': 'logs'})
        assert listed['FindRows'].meta['ui']['resourceUri'] == VIEW_URI
        assert vars(tools['RowsTool']['function'].call_args.args[0]) == {'index': 'logs'}
        assert result.structured_content['tool'] == 'FindRows'
        assert result.content[0].text == 'rows'

    @pytest.mark.asyncio
    async def test_invalid_arguments_get_error_marker(self, apps_on):
        tools = _registry()
        with patch('tools.tool_params.validate_args_for_mode', side_effect=ValueError('bad')):
            async with Client(_server(tools), extensions=UI_CLIENT) as client:
                result = await client.call_tool('RowsTool', {'index': 1})
        assert result.is_error and result.content[0].text == 'bad'
        assert tools['RowsTool']['function'].call_count == 0
        assert result.structured_content == {
            'kind': 'test_rows',
            'version': 1,
            'omitted': 'error',
            'tool': 'RowsTool',
            'refreshable': True,
            'error': {'exception_type': 'ValidationError', 'message': 'bad'},
        }

    @pytest.mark.asyncio
    async def test_soft_error_marker(self, apps_on):
        tools = _registry()
        tools['RowsTool']['function'].return_value = [
            {'type': 'text', 'text': 'boom', 'is_error': True}
        ]
        async with Client(_server(tools), extensions=UI_CLIENT) as client:
            result = await client.call_tool('RowsTool', {})
        assert result.is_error
        assert result.structured_content['omitted'] == 'error'

    @pytest.mark.asyncio
    async def test_soft_error_marker_carries_structured_error(self, apps_on):
        tools = _registry()
        error = {'exception_type': 'RequestError', 'message': 'Error: bad', 'status_code': 400}
        tools['RowsTool']['function'].return_value = [
            {'type': 'text', 'text': 'Error: bad', 'is_error': True, 'json_data': {'error': error}}
        ]
        async with Client(_server(tools), extensions=UI_CLIENT) as client:
            result = await client.call_tool('RowsTool', {})
        assert result.structured_content['omitted'] == 'error'
        assert result.structured_content['error'] == error

    @pytest.mark.asyncio
    async def test_unsupported_format_marker(self, apps_on):
        tools = _registry()
        tools['RowsTool']['function'].return_value = [{'type': 'text', 'text': 'a|b'}]
        async with Client(_server(tools), extensions=UI_CLIENT) as client:
            result = await client.call_tool('RowsTool', {})
        assert result.structured_content['omitted'] == 'unsupported_format'

    @pytest.mark.asyncio
    async def test_builder_failure_keeps_query_result(self, apps_on):
        with patch.dict(
            'tools.ui_resources.VIEW_BUILDERS', {'test_rows': Mock(side_effect=KeyError('x'))}
        ):
            async with Client(_server(_registry()), extensions=UI_CLIENT) as client:
                result = await client.call_tool('RowsTool', {})
        assert not result.is_error
        assert result.content[0].text == 'rows'
        assert result.structured_content['omitted'] == 'unsupported_format'

    @pytest.mark.asyncio
    async def test_oversized_rows_are_halved_until_they_fit(self, apps_on):
        tools = _registry()
        big = {'columns': ['a'], 'rows': [['x' * 300_000] for _ in range(8)]}
        tools['RowsTool']['function'].return_value = [
            {'type': 'text', 'text': 't', 'view_data': big}
        ]
        async with Client(_server(tools), extensions=UI_CLIENT) as client:
            result = await client.call_tool('RowsTool', {})
        sc = result.structured_content
        assert len(sc['rows']) == 2
        assert sc['meta']['truncated'] is True and sc['meta']['row_count'] == 8

    @pytest.mark.asyncio
    async def test_too_large_marker(self, apps_on):
        tools = _registry()
        big = {'columns': ['k' * STRUCTURED_CONTENT_MAX_BYTES], 'rows': [[1]]}
        tools['RowsTool']['function'].return_value = [
            {'type': 'text', 'text': 't', 'view_data': big}
        ]
        async with Client(_server(tools), extensions=UI_CLIENT) as client:
            result = await client.call_tool('RowsTool', {})
        sc = result.structured_content
        assert sc['omitted'] == 'too_large' and sc['bytes'] > STRUCTURED_CONTENT_MAX_BYTES
        assert sc['tool'] == 'RowsTool' and sc['refreshable'] is True
        assert 'rows' not in sc
        assert result.content[0].text == 't'


class TestFlagOnUnknownCapabilities:
    """Capabilities unknown (stateless streamable HTTP before 2026-07-28): off unless opted in."""

    @pytest.mark.asyncio
    async def test_default_matches_flag_off(self, apps_on):
        handlers = build_handlers(_registry())
        listed = (await handlers['on_list_tools'](UNKNOWN, None)).tools
        assert [t.meta for t in listed] == [{'category': 'core_tools'}, {'category': 'core_tools'}]
        params = SimpleNamespace(name='RowsTool', arguments={})
        result = await handlers['on_call_tool'](UNKNOWN, params)
        assert _wire(result) == {'content': [{'type': 'text', 'text': 'rows'}], 'isError': False}
        for method in ('on_list_resources', 'on_read_resource'):
            with pytest.raises(MCPError) as err:
                await handlers[method](UNKNOWN, SimpleNamespace(uri=VIEW_URI))
            assert err.value.error.code == METHOD_NOT_FOUND

    @pytest.mark.asyncio
    async def test_default_error_has_no_marker(self, apps_on):
        handlers = build_handlers(_registry(), require_http_request=True)
        params = SimpleNamespace(name='RowsTool', arguments={})
        result = await handlers['on_call_tool'](UNKNOWN, params)
        assert result.is_error
        assert result.structured_content == {
            'error': {
                'exception_type': 'ValueError',
                'message': 'OAuth tool calls require an authenticated HTTP request',
            }
        }

    @pytest.mark.asyncio
    async def test_initialize_without_ui_then_stateless_requests(self, apps_on):
        # The handshake and every later stateless request agree: no Apps.
        tools = _registry()
        server = _server(tools)
        ctx = SimpleNamespace(
            method='initialize', params={'capabilities': {}}, session=UNKNOWN.session
        )
        init = {'capabilities': server.get_capabilities().model_dump(by_alias=True)}
        handshake = await _gate_handshake(ctx, AsyncMock(return_value=init))
        assert EXTENSION_ID not in (handshake['capabilities'].get('extensions') or {})
        assert 'resources' not in handshake['capabilities']
        handlers = build_handlers(tools)
        listed = (await handlers['on_list_tools'](UNKNOWN, None)).tools
        assert all('ui' not in (t.meta or {}) for t in listed)
        params = SimpleNamespace(name='RowsTool', arguments={})
        result = await handlers['on_call_tool'](UNKNOWN, params)
        assert result.structured_content is None

    @pytest.mark.asyncio
    async def test_opt_in_tools_list_has_ui(self, apps_on, unknown_on):
        handlers = build_handlers(_registry())
        listed = {t.name: t for t in (await handlers['on_list_tools'](UNKNOWN, None)).tools}
        assert listed['RowsTool'].meta['ui']['resourceUri'] == VIEW_URI
        assert listed['RowsTool'].input_schema == _registry()['RowsTool']['input_schema']

    @pytest.mark.asyncio
    async def test_opt_in_call_has_structured_content(self, apps_on, unknown_on):
        handlers = build_handlers(_registry())
        params = SimpleNamespace(name='RowsTool', arguments={})
        result = await handlers['on_call_tool'](UNKNOWN, params)
        assert result.structured_content['kind'] == 'test_rows'

    @pytest.mark.asyncio
    async def test_opt_in_error_marker_from_handler_exception(self, apps_on, unknown_on):
        handlers = build_handlers(_registry(), require_http_request=True)
        params = SimpleNamespace(name='RowsTool', arguments={})
        result = await handlers['on_call_tool'](UNKNOWN, params)
        assert result.is_error
        assert result.content[0].text == 'OAuth tool calls require an authenticated HTTP request'
        assert result.structured_content == {
            'kind': 'test_rows',
            'version': 1,
            'omitted': 'error',
            'tool': 'RowsTool',
            'refreshable': True,
            'error': {
                'exception_type': 'ValueError',
                'message': 'OAuth tool calls require an authenticated HTTP request',
            },
        }

    @pytest.mark.asyncio
    async def test_opt_in_resources_listed(self, apps_on, unknown_on):
        handlers = build_handlers(_registry())
        listed = await handlers['on_list_resources'](UNKNOWN, None)
        assert [str(r.uri) for r in listed.resources] == [VIEW_URI]

    @pytest.mark.asyncio
    async def test_opt_in_leaves_known_non_ui_client_off(self, apps_on, unknown_on):
        async with Client(_server(_registry())) as client:
            tools = (await client.list_tools()).tools
            result = await client.call_tool('RowsTool', {})
        assert all('ui' not in (t.meta or {}) for t in tools)
        assert result.structured_content is None


@asynccontextmanager
async def _serve_http(server):
    from mcp_server_opensearch.streaming_server import MCPStarletteApp

    ready = asyncio.Event()

    class _Uvicorn(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            ready.set()

        def capture_signals(self):
            # sse_starlette finds a server through its signal handler and, once it stops, ends
            # every later SSE stream in the process, which hangs later tests.
            return nullcontext()

    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        app = MCPStarletteApp(server).create_app()
        http = _Uvicorn(uvicorn.Config(app, log_level='warning'))
        task = asyncio.create_task(http.serve(sockets=[listener]))
        try:
            await asyncio.wait_for(ready.wait(), 10)
            yield f'http://127.0.0.1:{listener.getsockname()[1]}/mcp'
        finally:
            http.should_exit = True
            await asyncio.wait_for(task, 10)


class TestStatelessHttp:
    """End to end over the default stateless streamable HTTP transport on 127.0.0.1."""

    async def _observe(self, ui, mode):
        return await asyncio.wait_for(self._run(ui, mode), 30)

    async def _run(self, ui, mode):
        async with _serve_http(_server(_registry())) as url:
            async with Client(url, extensions=UI_CLIENT if ui else None, mode=mode) as client:
                handshake = client.server_capabilities.resources is not None
                tools = {t.name: t for t in (await client.list_tools()).tools}
                result = await client.call_tool('RowsTool', {})
                try:
                    resources = len((await client.list_resources()).resources)
                except MCPError:
                    resources = None
        return {
            'handshake': handshake,
            'ui': 'ui' in (tools['RowsTool'].meta or {}),
            'structured': result.structured_content is not None,
            'resources': resources,
            'text': result.content[0].text,
        }

    OFF = {'handshake': False, 'ui': False, 'structured': False, 'resources': None}
    ON = {'ui': True, 'structured': True, 'resources': 1}

    @pytest.mark.asyncio
    @pytest.mark.parametrize('ui', [True, False])
    async def test_legacy_clients_get_no_apps_by_default(self, apps_on, ui):
        seen = await self._observe(ui, 'legacy')
        # The handshake sees a UI client's declaration; later stateless requests do not.
        assert {**seen, 'handshake': False} == {**self.OFF, 'text': 'rows'}
        assert seen['handshake'] is ui

    @pytest.mark.asyncio
    async def test_legacy_ui_client_gets_apps_when_opted_in(self, apps_on, unknown_on):
        seen = await self._observe(True, 'legacy')
        assert seen == {**self.ON, 'handshake': True, 'text': 'rows'}

    @pytest.mark.asyncio
    async def test_legacy_non_ui_client_gets_apps_after_handshake_when_opted_in(
        self, apps_on, unknown_on
    ):
        # Only the handshake sees the declaration; later requests are unknown, so opted in.
        seen = await self._observe(False, 'legacy')
        assert seen == {**self.ON, 'handshake': False, 'text': 'rows'}

    @pytest.mark.asyncio
    async def test_per_request_capabilities_gate_each_request(self, apps_on):
        ui = await self._observe(True, 'auto')
        plain = await self._observe(False, 'auto')
        assert {k: ui[k] for k in self.ON} == self.ON
        assert {k: plain[k] for k in self.ON} == {k: self.OFF[k] for k in self.ON}


BASE_INSTRUCTIONS = 'Base instructions.'


class TestInstructionsAndDescriptions:
    """Apps leave the instructions and tool descriptions as configured for every client."""

    def _server(self):
        tools = _registry()
        server = Server(
            'opensearch-mcp-server', instructions=BASE_INSTRUCTIONS, **build_handlers(tools)
        )
        configure_apps(server, tools)
        return server

    async def _session(self, mode, ui):
        async with Client(
            self._server(), extensions=UI_CLIENT if ui else None, mode=mode
        ) as client:
            tools = [t.model_dump() for t in (await client.list_tools()).tools]
            return client.protocol_version, client.instructions, tools

    @pytest.mark.asyncio
    @pytest.mark.parametrize('mode,protocol', [('legacy', '2025-11-25'), ('auto', '2026-07-28')])
    @pytest.mark.parametrize('ui', [True, False])
    async def test_unchanged_for_every_client(self, monkeypatch, mode, protocol, ui):
        monkeypatch.setenv('OPENSEARCH_MCP_APPS_ENABLED', 'true')
        version, instructions, tools = await self._session(mode, ui)
        assert version == protocol
        assert instructions == BASE_INSTRUCTIONS
        assert [t['description'] for t in tools] == ['d', 'd']
        assert [t['input_schema'] for t in tools] == [
            info['input_schema'] for info in _registry().values()
        ]

    @pytest.mark.asyncio
    @pytest.mark.parametrize('mode', ['legacy', 'auto'])
    async def test_known_non_ui_client_matches_flag_off(self, monkeypatch, mode):
        monkeypatch.setenv('OPENSEARCH_MCP_APPS_ENABLED', 'true')
        on = await self._session(mode, ui=False)
        monkeypatch.delenv('OPENSEARCH_MCP_APPS_ENABLED')
        assert on == await self._session(mode, ui=False)


class TestTransports:
    @pytest.mark.asyncio
    @patch('mcp_server_opensearch.streaming_server.get_tools')
    @patch('mcp_server_opensearch.streaming_server.generate_tools_from_openapi')
    async def test_streaming_server_apps(self, mock_generate, mock_get_tools, apps_on):
        from mcp_server_opensearch.streaming_server import create_mcp_server

        mock_get_tools.return_value = _registry()
        server = await create_mcp_server()
        assert server.get_capabilities().extensions == {EXTENSION_ID: {}}
        async with Client(server, extensions=UI_CLIENT) as client:
            assert len((await client.list_resources()).resources) == 1

    @pytest.mark.asyncio
    @patch('mcp_server_opensearch.streaming_server.get_tools')
    @patch('mcp_server_opensearch.streaming_server.generate_tools_from_openapi')
    async def test_streaming_server_flag_off(self, mock_generate, mock_get_tools, apps_off):
        from mcp_server_opensearch.streaming_server import create_mcp_server

        mock_get_tools.return_value = _registry()
        server = await create_mcp_server()
        assert server.get_capabilities().extensions is None
        assert server.get_capabilities().resources is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize('enabled', [True, False])
    async def test_stdio_server_apps(self, monkeypatch, enabled):
        from contextlib import asynccontextmanager

        if enabled:
            monkeypatch.setenv('OPENSEARCH_MCP_APPS_ENABLED', 'true')
        else:
            monkeypatch.delenv('OPENSEARCH_MCP_APPS_ENABLED', raising=False)
        built = {}

        def fake_server(*args, **kwargs):
            built['server'] = Server(*args, **kwargs)
            built['server'].run = AsyncMock()
            return built['server']

        @asynccontextmanager
        async def fake_stdio():
            yield AsyncMock(), AsyncMock()

        with (
            patch('mcp_server_opensearch.stdio_server.Server', side_effect=fake_server),
            patch('mcp_server_opensearch.stdio_server.stdio_server', fake_stdio),
            patch(
                'mcp_server_opensearch.stdio_server.get_tools', AsyncMock(return_value=_registry())
            ),
            patch('mcp_server_opensearch.stdio_server.generate_tools_from_openapi', AsyncMock()),
        ):
            from mcp_server_opensearch.stdio_server import serve

            await serve()
        caps = built['server'].get_capabilities()
        assert (caps.extensions == {EXTENSION_ID: {}}) is enabled
        assert (caps.resources is not None) is enabled
