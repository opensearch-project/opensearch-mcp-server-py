# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

import logging
import pytest
from contextlib import asynccontextmanager
from mcp.types import Annotations, CallToolResult, TextContent
from mcp_server_opensearch.client_context import client_name_var
from mcp_server_opensearch.tool_executor import _build_call_tool_result, execute_tool
from tools.tool_generator import generate_tool_from_group
from tools.tool_logging import log_tool_error
from tools.tool_params import SearchIndexArgs
from tools.tools import search_index_tool
from unittest.mock import AsyncMock, Mock, patch


class TestBuildCallToolResult:
    def test_dict_item_becomes_text_content(self):
        result = _build_call_tool_result([{'type': 'text', 'text': 'hello'}], is_error=False)
        assert isinstance(result, CallToolResult)
        assert result.is_error is False
        assert len(result.content) == 1
        assert isinstance(result.content[0], TextContent)
        assert result.content[0].text == 'hello'

    def test_text_content_instance_passed_through(self):
        item = TextContent(type='text', text='direct 中文 😀')
        result = _build_call_tool_result([item], is_error=False)
        assert result.content[0] is item

    def test_exception_text_preserves_content_metadata_and_error_status(self):
        item = TextContent(
            type='text',
            text=str(ValueError('invalid text: café \udcff')),
            annotations=Annotations(audience=['assistant']),
        )

        result = _build_call_tool_result([item], is_error=True)

        assert result.is_error is True
        assert result.content[0].text == r'invalid text: café \udcff'
        assert result.content[0].annotations == item.annotations
        assert item.text == 'invalid text: café \udcff'
        assert CallToolResult.model_validate_json(result.model_dump_json()) == result

    def test_is_error_true_propagates(self):
        result = _build_call_tool_result([{'type': 'text', 'text': 'boom'}], is_error=True)
        assert result.is_error is True

    def test_empty_list_produces_empty_content(self):
        result = _build_call_tool_result([], is_error=False)
        assert result.content == []

    def test_none_list_produces_empty_content(self):
        result = _build_call_tool_result(None, is_error=False)
        assert result.content == []

    def test_dict_missing_text_key_defaults_to_empty_string(self):
        result = _build_call_tool_result([{'type': 'text'}], is_error=False)
        assert result.content[0].text == ''

    def test_dict_missing_type_key_defaults_to_text(self):
        result = _build_call_tool_result([{'text': 'hi'}], is_error=False)
        assert isinstance(result.content[0], TextContent)

    def test_multiple_items_preserved_in_order(self):
        items = [
            {'type': 'text', 'text': 'first'},
            TextContent(type='text', text='second'),
        ]
        result = _build_call_tool_result(items, is_error=False)
        assert len(result.content) == 2
        assert result.content[0].text == 'first'
        assert result.content[1].text == 'second'

    def test_surrogates_in_text_and_structured_content(self):
        data = [{'key\ud800': '東京\udfff'}]
        result = _build_call_tool_result(
            [{'text': '東京\udfff', 'json_data': data}], is_error=False
        )
        assert result.content[0].text == '東京\\udfff'
        assert result.structured_content == {'result': [{'key\\ud800': '東京\\udfff'}]}
        assert data == [{'key\ud800': '東京\udfff'}]
        result.model_dump_json().encode('utf-8')

    def test_json_data_list_is_wrapped_in_result_envelope(self):
        """Lists are wrapped in {"result": [...]} because structured_content must be a dict."""
        data = ['index-a', 'index-b']
        result = _build_call_tool_result(
            [{'type': 'text', 'text': 'Indices:\n["index-a","index-b"]', 'json_data': data}],
            is_error=False,
        )
        assert result.structured_content == {'result': data}
        assert result.content[0].text == 'Indices:\n["index-a","index-b"]'

    def test_json_data_dict_is_passed_through_unchanged(self):
        data = {'hits': {'total': 1, 'hits': []}}
        result = _build_call_tool_result(
            [{'type': 'text', 'text': 'Search results:\n{}', 'json_data': data}],
            is_error=False,
        )
        assert result.structured_content == data

    def test_no_json_data_leaves_structured_content_none(self):
        result = _build_call_tool_result([{'type': 'text', 'text': 'plain text'}], is_error=False)
        assert result.structured_content is None

    def test_json_data_not_leaked_into_text_content(self):
        """json_data must not appear as an attribute on the TextContent block."""
        result = _build_call_tool_result(
            [{'type': 'text', 'text': 'hi', 'json_data': [1, 2]}],
            is_error=False,
        )
        assert not hasattr(result.content[0], 'json_data')

    def test_text_content_instance_does_not_set_structured_content(self):
        """Passing a TextContent object directly (not a dict) never sets structured_content."""
        item = TextContent(type='text', text='direct')
        result = _build_call_tool_result([item], is_error=False)
        assert result.structured_content is None


def make_enabled_tools(tool_key='TestTool', display_name=None, return_value=None):
    """Helper to create a mock enabled_tools dict."""
    if return_value is None:
        return_value = [{'type': 'text', 'text': 'Success'}]
    return {
        tool_key: {
            'display_name': display_name or tool_key,
            'description': 'A test tool',
            'input_schema': {'type': 'object', 'properties': {}},
            'args_model': Mock(),
            'function': AsyncMock(return_value=return_value),
        }
    }


class TestExecuteTool:
    @pytest.fixture(autouse=True)
    def _non_serverless(self):
        # These tests exercise non-serverless execution paths. The serverless guard
        # is covered in test_serverless_filtering.py; pin it off here so the mocked
        # args (a bare Mock) don't read as a serverless connection.
        with patch('opensearch.client.is_serverless_connection', return_value=False):
            yield

    @pytest.mark.asyncio
    async def test_search_csv_result_escapes_non_utf8_text(self):
        args = SearchIndexArgs(
            opensearch_cluster_name='fixture', index='fixture', query_dsl={}, format='csv'
        )
        tools = make_enabled_tools('SearchIndexTool')
        tools['SearchIndexTool']['function'] = search_index_tool
        response = {'hits': {'hits': [{'_source': {'message': '中文 😀 \udcff'}}]}}

        with (
            patch('tools.tool_params.validate_args_for_mode', return_value=args),
            patch('tools.tools.check_tool_compatibility', new_callable=AsyncMock),
            patch('tools.tools.search_index', new_callable=AsyncMock, return_value=response),
        ):
            result = await execute_tool('SearchIndexTool', {}, tools)

        assert result.is_error is False
        assert 'CSV format' in result.content[0].text
        assert r'中文 😀 \udcff' in result.content[0].text
        assert CallToolResult.model_validate_json(result.model_dump_json()) == result

    @pytest.mark.asyncio
    async def test_generated_tool_string_result_escapes_non_utf8_text(self):
        generated = generate_tool_from_group(
            'Fixture',
            [{'path': '/_count', 'method': 'get', 'details': {'x-operation-group': 'count'}}],
        )
        args = generated['args_model'](opensearch_cluster_name='fixture')
        client = Mock()
        client.transport.perform_request = AsyncMock(return_value='café 😀 \udcff')

        @asynccontextmanager
        async def fixture_client(_args):
            yield client

        with (
            patch('tools.tool_params.validate_args_for_mode', return_value=args),
            patch('opensearch.client.get_opensearch_client', fixture_client),
            patch('tools.tool_generator.check_tool_compatibility', new_callable=AsyncMock),
        ):
            result = await execute_tool(generated['display_name'], {}, {'FixtureTool': generated})

        client.transport.perform_request.assert_awaited_once()
        assert result.is_error is False
        assert result.content[0].text == r'café 😀 \udcff'
        assert CallToolResult.model_validate_json(result.model_dump_json()) == result

    @pytest.mark.asyncio
    async def test_tool_error_dict_escapes_non_utf8_text(self):
        async def tool_error(_args):
            return log_tool_error('FixtureTool', ValueError('invalid text: 中文 \udcff'))

        tools = make_enabled_tools('FixtureTool')
        tools['FixtureTool']['function'] = tool_error
        with patch('tools.tool_params.validate_args_for_mode', return_value=Mock()):
            result = await execute_tool('FixtureTool', {}, tools)

        assert result.is_error is True
        assert result.content[0].text == r'Error: invalid text: 中文 \udcff'
        assert CallToolResult.model_validate_json(result.model_dump_json()) == result

    @pytest.mark.asyncio
    @patch('tools.tool_params.validate_args_for_mode')
    async def test_successful_execution_logs_success(self, mock_validate, caplog):
        mock_validate.return_value = Mock()
        enabled_tools = make_enabled_tools()

        with caplog.at_level(logging.INFO):
            result = await execute_tool('TestTool', {}, enabled_tools)

        # Success is returned as a CallToolResult with isError=False.
        assert isinstance(result, CallToolResult)
        assert result.is_error is False
        assert result.content[0].text == 'Success'
        # Check structured log was emitted
        assert any('Tool executed: TestTool' in r.message for r in caplog.records)
        # Check extra fields
        success_records = [
            r
            for r in caplog.records
            if hasattr(r, 'event_type') and r.event_type == 'tool_execution'
        ]
        assert len(success_records) == 1
        assert success_records[0].status == 'success'
        assert hasattr(success_records[0], 'duration_ms')

    @pytest.mark.asyncio
    @patch('tools.tool_params.validate_args_for_mode')
    async def test_soft_error_detected_via_is_error_flag(self, mock_validate, caplog):
        mock_validate.return_value = Mock()
        enabled_tools = make_enabled_tools(
            return_value=[
                {
                    'type': 'text',
                    'text': 'Error searching index: connection refused',
                    'is_error': True,
                }
            ]
        )

        with caplog.at_level(logging.ERROR):
            result = await execute_tool('TestTool', {}, enabled_tools)

        assert isinstance(result, CallToolResult)
        assert result.is_error is True
        assert getattr(result.content[0], 'is_error', None) is None
        assert result.content[0].text == 'Error searching index: connection refused'
        error_records = [
            r
            for r in caplog.records
            if hasattr(r, 'event_type') and r.event_type == 'tool_execution'
        ]
        assert len(error_records) == 1
        assert error_records[0].status == 'error'

    @pytest.mark.asyncio
    @patch('tools.tool_params.validate_args_for_mode')
    async def test_text_starting_with_error_without_flag_is_success(self, mock_validate, caplog):
        """Text that happens to start with 'Error' but lacks is_error flag should be success."""
        mock_validate.return_value = Mock()
        enabled_tools = make_enabled_tools(
            return_value=[{'type': 'text', 'text': 'Error codes explained: 404 means not found'}]
        )

        with caplog.at_level(logging.INFO):
            await execute_tool('TestTool', {}, enabled_tools)

        records = [
            r
            for r in caplog.records
            if hasattr(r, 'event_type') and r.event_type == 'tool_execution'
        ]
        assert len(records) == 1
        assert records[0].status == 'success'

    @pytest.mark.asyncio
    async def test_unknown_tool_raises_value_error(self, caplog):
        with caplog.at_level(logging.ERROR):
            with pytest.raises(ValueError, match='Unknown or disabled tool'):
                await execute_tool('NonExistentTool', {}, {})

        error_records = [
            r
            for r in caplog.records
            if hasattr(r, 'event_type') and r.event_type == 'tool_execution'
        ]
        assert len(error_records) == 1
        assert error_records[0].status == 'error'
        assert error_records[0].error_type == 'UnknownToolError'

    @pytest.mark.asyncio
    @patch('tools.tool_params.validate_args_for_mode')
    async def test_exception_in_tool_propagates_and_logs(self, mock_validate, caplog):
        mock_validate.return_value = Mock()
        enabled_tools = make_enabled_tools()
        enabled_tools['TestTool']['function'] = AsyncMock(side_effect=RuntimeError('boom'))

        with caplog.at_level(logging.ERROR):
            with pytest.raises(RuntimeError, match='boom'):
                await execute_tool('TestTool', {}, enabled_tools)

        error_records = [
            r
            for r in caplog.records
            if hasattr(r, 'event_type') and r.event_type == 'tool_execution'
        ]
        assert len(error_records) == 1
        assert error_records[0].status == 'error'
        assert error_records[0].error_type == 'RuntimeError'

    @pytest.mark.asyncio
    @patch('tools.tool_params.validate_args_for_mode')
    async def test_validation_error_logs_error_status(self, mock_validate, caplog):
        """Validation failures (missing required field) should log status='error'."""
        mock_validate.side_effect = ValueError("Missing required field: 'query_dsl'")
        enabled_tools = make_enabled_tools()

        with caplog.at_level(logging.ERROR):
            with pytest.raises(ValueError, match='Missing required field'):
                await execute_tool('TestTool', {}, enabled_tools)

        error_records = [
            r
            for r in caplog.records
            if hasattr(r, 'event_type') and r.event_type == 'tool_execution'
        ]
        assert len(error_records) == 1
        assert error_records[0].status == 'error'
        assert error_records[0].error_type == 'ValidationError'

    @pytest.mark.asyncio
    @patch('tools.tool_params.validate_args_for_mode')
    async def test_duration_ms_is_populated(self, mock_validate, caplog):
        mock_validate.return_value = Mock()
        enabled_tools = make_enabled_tools()

        with caplog.at_level(logging.INFO):
            await execute_tool('TestTool', {}, enabled_tools)

        records = [r for r in caplog.records if hasattr(r, 'duration_ms')]
        assert len(records) == 1
        assert records[0].duration_ms >= 0

    @pytest.mark.asyncio
    @patch('tools.tool_params.validate_args_for_mode')
    async def test_tool_key_logged(self, mock_validate, caplog):
        mock_validate.return_value = Mock()
        enabled_tools = make_enabled_tools(
            tool_key='SearchIndexTool', display_name='SearchIndexTool'
        )

        with caplog.at_level(logging.INFO):
            await execute_tool('SearchIndexTool', {}, enabled_tools)

        records = [r for r in caplog.records if hasattr(r, 'tool_key')]
        assert len(records) == 1
        assert records[0].tool_key == 'SearchIndexTool'

    @pytest.mark.asyncio
    @patch('tools.tool_params.validate_args_for_mode')
    async def test_client_name_field_logged_from_contextvar(self, mock_validate, caplog):
        """The 'client_name' field in the log reflects the client_name_var contextvar."""
        mock_validate.return_value = Mock()
        enabled_tools = make_enabled_tools()

        # Simulate middleware having set the client name
        token = client_name_var.set('test-agent')
        try:
            with caplog.at_level(logging.INFO):
                await execute_tool('TestTool', {}, enabled_tools)
        finally:
            client_name_var.reset(token)

        records = [
            r
            for r in caplog.records
            if hasattr(r, 'event_type') and r.event_type == 'tool_execution'
        ]
        assert len(records) == 1
        assert records[0].client_name == 'test-agent'

    @pytest.mark.asyncio
    @patch('tools.tool_params.validate_args_for_mode')
    async def test_client_name_defaults_to_unknown(self, mock_validate, caplog):
        """Without middleware, client name defaults to 'unknown'."""
        mock_validate.return_value = Mock()
        enabled_tools = make_enabled_tools()

        with caplog.at_level(logging.INFO):
            await execute_tool('TestTool', {}, enabled_tools)

        records = [
            r
            for r in caplog.records
            if hasattr(r, 'event_type') and r.event_type == 'tool_execution'
        ]
        assert len(records) == 1
        assert records[0].client_name == 'unknown'
