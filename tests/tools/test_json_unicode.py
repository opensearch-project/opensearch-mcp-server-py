# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

import json
import pytest
from mcp.types import CallToolResult, TextContent
from tools.utils import format_json
from unittest.mock import AsyncMock, MagicMock, patch


@pytest.mark.parametrize(
    'data',
    [
        {'message': '\ud835'},
        {'message': '\udc00'},
        {'message': '\ud800-\udbff-\udfff'},
        {'\ud835': [{'message': 'before\ud835after'}]},
        {'message': '中文 😀 café'},
        {'message': r'literal \ud835'},
        {'message': 'quote " slash \\ newline\n'},
        {'message': '\ud7ff\ue000\U0010ffff'},
    ],
)
def test_json_tool_result_can_be_serialized(data):
    text = format_json(data)
    result = CallToolResult(content=[TextContent(type='text', text=text)])
    wire = result.model_dump_json(by_alias=True, exclude_unset=True)
    restored_text = json.loads(wire)['content'][0]['text']
    assert CallToolResult.model_validate_json(wire).content[0].text == text
    assert json.loads(restored_text) == data
    text.encode('utf-8')


def test_normal_unicode_remains_readable():
    assert format_json({'message': '中文 😀 café'}) == '{"message":"中文 😀 café"}'


def test_surrogate_pair_is_escaped_without_losing_character():
    text = format_json({'message': '\ud83d\ude00'})
    text.encode('utf-8')
    assert json.loads(text) == {'message': '😀'}


@pytest.mark.asyncio
async def test_generic_search_response_can_be_serialized():
    from mcp_server_opensearch.tool_executor import _build_call_tool_result
    from tools.generic_api_tool import GenericOpenSearchApiArgs, generic_opensearch_api_tool

    response = {'hits': {'hits': [{'_source': {'message': '中文 \ud835 😀'}}]}}
    client = MagicMock()
    client.transport.perform_request = AsyncMock(return_value=response)
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=client)
    context.__aexit__ = AsyncMock(return_value=False)

    with (
        patch('opensearch.client.get_opensearch_client', return_value=context),
        patch('tools.tool_filter.get_allow_write_setting', return_value=True),
    ):
        raw_result = await generic_opensearch_api_tool(
            GenericOpenSearchApiArgs(
                opensearch_cluster_name='',
                path='/example/_search',
                method='POST',
                body={'size': 1},
            )
        )

    assert not raw_result[0].get('is_error', False)
    result = _build_call_tool_result(raw_result, is_error=False)
    wire = result.model_dump_json(by_alias=True, exclude_unset=True)
    text = json.loads(wire)['content'][0]['text']
    assert json.loads(text.split('\n', 1)[1]) == response
