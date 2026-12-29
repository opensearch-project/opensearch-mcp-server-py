# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""The shared handlers behave exactly like the per-transport handlers they replaced."""

import pytest
from contextlib import asynccontextmanager
from mcp.client.client import Client
from mcp.server import Server
from mcp.shared.exceptions import MCPError
from mcp.types import CallToolRequestParams, CallToolResult, ListToolsResult, TextContent, Tool
from mcp_server_opensearch.mcp_handlers import build_handlers
from tools.tool_annotations import read_only_annotations
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch


def _reference_handlers(enabled_tools: dict, require_http_request: bool = False) -> dict:
    """The handlers stdio_server and streaming_server defined inline before build_handlers."""
    from starlette.requests import Request

    async def _list_tools(ctx, params) -> ListToolsResult:
        tools = []
        for tool_name, tool_info in enabled_tools.items():
            tools.append(
                Tool(
                    name=tool_info.get('display_name', tool_name),
                    description=tool_info['description'],
                    input_schema=tool_info['input_schema'],
                    annotations=tool_info.get('annotations'),
                    meta={'category': tool_info['category']}
                    if tool_info.get('category')
                    else None,  # type: ignore[call-arg]
                )
            )
        return ListToolsResult(tools=tools)

    async def _call_tool(ctx, params: CallToolRequestParams) -> CallToolResult:
        from mcp_server_opensearch.client_context import request_context_var
        from mcp_server_opensearch.tool_executor import _build_call_tool_result, execute_tool

        token = request_context_var.set(ctx.request)
        try:
            if require_http_request and not isinstance(ctx.request, Request):
                raise ValueError('OAuth tool calls require an authenticated HTTP request')
            return await execute_tool(params.name, params.arguments or {}, enabled_tools)
        except MCPError:
            raise
        except Exception as e:
            return _build_call_tool_result([TextContent(type='text', text=str(e))], is_error=True)
        finally:
            request_context_var.reset(token)

    return {'on_list_tools': _list_tools, 'on_call_tool': _call_tool}


def _tool(function, category='core_tools', **extra):
    return {
        'description': 'd',
        'input_schema': {'type': 'object', 'properties': {'index': {'type': 'string'}}},
        'args_model': Mock(),
        'function': function,
        'category': category,
        'annotations': read_only_annotations('t'),
        **extra,
    }


def _registry():
    tools = {
        'SearchIndexTool': _tool(AsyncMock(return_value=[{'type': 'text', 'text': 'hits'}])),
        'ListIndexTool': _tool(AsyncMock(return_value=[{'type': 'text', 'text': 'indices'}])),
        'NoCategoryTool': _tool(
            AsyncMock(return_value=[{'type': 'text', 'text': 'x', 'is_error': True}]),
            category=None,
            annotations=None,
        ),
    }
    for name, info in tools.items():
        info['display_name'] = name
    return tools


def _wire(result):
    return result.model_dump(by_alias=True, exclude_none=True, mode='json')


def _without_error_data(out):
    """Drop the structured error (#361), which the inline handlers did not return."""
    stripped = []
    for item in out:
        if isinstance(item, dict) and set(item.get('structuredContent', {})) == {'error'}:
            item = {k: v for k, v in item.items() if k != 'structuredContent'}
        stripped.append(item)
    return stripped


@pytest.fixture(autouse=True)
def single_mode(monkeypatch):
    from mcp_server_opensearch import global_state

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


async def _exchange(handlers, tools, calls):
    """Run tools/list and each call through a client; return the wire results."""
    server = Server('opensearch-mcp-server', instructions='i', **handlers)
    out = []
    async with Client(server) as client:
        out.append([t.model_dump() for t in (await client.list_tools()).tools])
        out.append(client.server_capabilities.model_dump(exclude_none=True))
        for name, args in calls:
            try:
                out.append(_wire(await client.call_tool(name, args)))
            except MCPError as e:
                out.append(('MCPError', e.error.code, e.error.message))
    return out


CALLS = [
    ('SearchIndexTool', {'index': 'logs'}),
    ('ListIndexTool', {}),
    ('NoCategoryTool', {}),
    ('NoSuchTool', {}),
]


class TestParityWithInlineHandlers:
    @pytest.mark.asyncio
    async def test_list_and_call_match(self):
        tools = _registry()
        new = await _exchange(build_handlers(tools), tools, CALLS)
        old = await _exchange(_reference_handlers(tools), tools, CALLS)
        assert _without_error_data(new) == old
        assert [t['meta'] for t in new[0]] == [
            {'category': 'core_tools'},
            {'category': 'core_tools'},
            None,
        ]
        assert new[-1]['content'][0]['text'] == 'Unknown or disabled tool: NoSuchTool'

    @pytest.mark.asyncio
    async def test_custom_display_name(self):
        tools = _registry()
        tools['SearchIndexTool']['display_name'] = 'FindDocs'
        calls = [('FindDocs', {'index': 'logs'}), ('SearchIndexTool', {})]
        new = await _exchange(build_handlers(tools), tools, calls)
        assert _without_error_data(new) == await _exchange(
            _reference_handlers(tools), tools, calls
        )
        assert [t['name'] for t in new[0]] == ['FindDocs', 'ListIndexTool', 'NoCategoryTool']
        assert new[2]['content'] == [{'type': 'text', 'text': 'hits'}]

    @pytest.mark.asyncio
    async def test_tool_exception_becomes_error_text(self):
        tools = _registry()
        tools['SearchIndexTool']['function'].side_effect = RuntimeError('boom')
        new = await _exchange(build_handlers(tools), tools, CALLS[:1])
        assert _without_error_data(new) == await _exchange(
            _reference_handlers(tools), tools, CALLS[:1]
        )
        assert new[2]['content'] == [{'type': 'text', 'text': 'boom'}]
        assert new[2]['isError'] is True

    @pytest.mark.asyncio
    async def test_executor_exception_becomes_error_text(self):
        tools = _registry()
        with patch(
            'mcp_server_opensearch.tool_executor.execute_tool',
            AsyncMock(side_effect=RuntimeError('executor')),
        ):
            new = await _exchange(build_handlers(tools), tools, CALLS[:1])
            assert _without_error_data(new) == await _exchange(
                _reference_handlers(tools), tools, CALLS[:1]
            )
        assert new[2]['content'] == [{'type': 'text', 'text': 'executor'}]
        assert new[2]['isError'] is True

    @pytest.mark.asyncio
    async def test_mcp_error_propagates(self):
        tools = _registry()
        tools['SearchIndexTool']['function'].side_effect = MCPError(code=-32001, message='nope')
        new = await _exchange(build_handlers(tools), tools, CALLS[:1])
        assert new == await _exchange(_reference_handlers(tools), tools, CALLS[:1])
        assert new[2] == ('MCPError', -32001, 'nope')

    @pytest.mark.asyncio
    @pytest.mark.parametrize('required', [True, False])
    async def test_http_request_requirement(self, required):
        tools = _registry()
        new = await _exchange(build_handlers(tools, required), tools, CALLS[:1])
        assert _without_error_data(new) == await _exchange(
            _reference_handlers(tools, required), tools, CALLS[:1]
        )
        text = new[2]['content'][0]['text']
        if required:
            assert text == 'OAuth tool calls require an authenticated HTTP request'
            tools['SearchIndexTool']['function'].assert_not_called()
        else:
            assert text == 'hits'

    @pytest.mark.asyncio
    async def test_request_context_is_set_during_the_call_and_reset_after(self):
        from mcp_server_opensearch.client_context import request_context_var

        seen = []

        async def record(args):
            seen.append(request_context_var.get())
            return [{'type': 'text', 'text': 'ok'}]

        tools = _registry()
        tools['SearchIndexTool']['function'] = record
        handlers = build_handlers(tools)
        request = object()
        ctx = SimpleNamespace(request=request)
        before = request_context_var.get()
        await handlers['on_call_tool'](ctx, CallToolRequestParams(name='SearchIndexTool'))
        assert seen == [request]
        assert request_context_var.get() is before


class TestTransports:
    @pytest.mark.asyncio
    @pytest.mark.parametrize('oauth_enabled', [True, False, None])
    @patch('mcp_server_opensearch.streaming_server.get_tools')
    @patch('mcp_server_opensearch.streaming_server.generate_tools_from_openapi')
    async def test_streaming_server_uses_shared_handlers(
        self, mock_generate, mock_get_tools, oauth_enabled
    ):
        from mcp_server_opensearch.streaming_server import create_mcp_server

        tools = _registry()
        mock_get_tools.return_value = tools
        oauth = None if oauth_enabled is None else SimpleNamespace(enabled=oauth_enabled)
        with patch(
            'mcp_server_opensearch.streaming_server.build_handlers', wraps=build_handlers
        ) as spy:
            server = await create_mcp_server(oauth_config=oauth)
        spy.assert_called_once_with(tools, require_http_request=bool(oauth_enabled))
        async with Client(server) as client:
            names = [t.name for t in (await client.list_tools()).tools]
        assert names == list(tools)

    @pytest.mark.asyncio
    async def test_stdio_server_uses_shared_handlers(self):
        tools = _registry()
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
            patch('mcp_server_opensearch.stdio_server.get_tools', AsyncMock(return_value=tools)),
            patch('mcp_server_opensearch.stdio_server.generate_tools_from_openapi', AsyncMock()),
            patch(
                'mcp_server_opensearch.stdio_server.build_handlers', wraps=build_handlers
            ) as spy,
        ):
            from mcp_server_opensearch.stdio_server import serve

            await serve()
        spy.assert_called_once_with(tools)
        async with Client(built['server']) as client:
            names = [t.name for t in (await client.list_tools()).tools]
        assert names == list(tools)
