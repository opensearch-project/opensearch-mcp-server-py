# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Shared tool execution with structured logging for metrics.

Extracts the duplicated call_tool() logic from stdio_server.py and
streaming_server.py into a single function that wraps tool invocation
with timing, error detection, and structured metric event logging.

Emits a structured log event (event_type="tool_execution") for every
tool invocation, enabling metric filters for:
- Tool execution failure alarms
- Invocation counts by tool name
- Execution latency by tool name
- Error rates by error type and tool
"""

import logging
import time
from mcp.types import CallToolResult, ContentBlock, TextContent
from mcp_server_opensearch.client_context import client_name_var
from tools.utils import escape_unicode_surrogates


logger = logging.getLogger(__name__)


class ToolCallError(ValueError):
    """A tool call rejected before the tool ran. error_type names why, as in the metric log."""

    def __init__(self, error_type: str, message: str):
        """Create the error with its error_type and message."""
        super().__init__(message)
        self.error_type = error_type


def _safe_json_data(value):
    """Escape surrogates in structured output without modifying the tool's data."""
    if isinstance(value, str):
        return escape_unicode_surrogates(value)
    if isinstance(value, dict):
        return {_safe_json_data(k): _safe_json_data(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_safe_json_data(v) for v in value]
    return value


def _build_call_tool_result(result: list, is_error: bool) -> CallToolResult:
    """Build the shared tool response with UTF-8-safe text and structured data."""
    # Only the first non-None json_data in the result list is used.
    # All current tools return exactly one content block, so this is not a limitation in practice.
    # If a future tool needs to return multiple structured blocks it
    # should merge them into a single dict before returning.

    content: list[ContentBlock] = []
    structured_content = None
    for item in result or []:
        if isinstance(item, dict):
            if (
                'json_data' in item
                and item['json_data'] is not None
                and structured_content is None
            ):
                data = _safe_json_data(item['json_data'])
                structured_content = data if isinstance(data, dict) else {'result': data}
            item = TextContent(type=item.get('type', 'text'), text=item.get('text', ''))
        if isinstance(item, TextContent):
            text = escape_unicode_surrogates(item.text)
            if text != item.text:
                item = item.model_copy(update={'text': text})
        content.append(item)

    return CallToolResult(
        content=content, is_error=is_error, structured_content=structured_content
    )


async def execute_tool(
    name: str,
    arguments: dict,
    enabled_tools: dict,
    view: bool = False,
) -> CallToolResult:
    """Execute an MCP tool with structured logging for metrics.

    Resolves the tool by display name, validates arguments, executes,
    and emits a structured log event with timing and status information.

    Args:
        name: The display name of the tool as seen by the MCP client.
        arguments: The raw argument dict from the MCP protocol.
        enabled_tools: The enabled tools registry dict.
        view: Build MCP Apps structuredContent. The caller passes True only for a view-bound tool.

    Returns:
        list[TextContent]: The tool's result (success or error text).

    Raises:
        ToolCallError: If the tool name is unknown or disabled, or its arguments are invalid.
    """
    start_time = time.monotonic()
    status = 'success'
    error_type = None
    found_tool_key = None
    is_error = False

    try:
        # Resolve tool by display name
        for key, tool_info in enabled_tools.items():
            if tool_info.get('display_name', key) == name:
                found_tool_key = key
                break

        if not found_tool_key:
            status = 'error'
            error_type = 'UnknownToolError'
            raise ToolCallError(error_type, f'Unknown or disabled tool: {name}')

        tool = enabled_tools[found_tool_key]
        from tools.tool_logging import tool_error_data
        from tools.tool_params import validate_args_for_mode
        from tools.ui_resources import view_structured_content

        try:
            parsed = validate_args_for_mode(arguments, tool['args_model'])
        except ValueError as e:
            raise ToolCallError('ValidationError', str(e)) from e

        def finish(items: list, error: bool) -> CallToolResult:
            result = _build_call_tool_result(items, error)
            if not view:
                return result
            structured = view_structured_content(found_tool_key, tool, name, items, parsed, error)
            if error and result.structured_content:
                structured = {**structured, **result.structured_content}
            return result.model_copy(update={'structured_content': structured})

        # Reject tools OpenSearch Serverless cannot serve when this call resolves to
        # a serverless connection. Returns immediately with a clear error instead of
        # letting the request fail downstream (404 / long timeout).
        from opensearch.client import is_serverless_connection
        from tools.tool_filter import SERVERLESS_COMPATIBLE_TOOLS

        if found_tool_key not in SERVERLESS_COMPATIBLE_TOOLS and is_serverless_connection(parsed):
            status = 'error'
            error_type = 'ServerlessUnsupportedToolError'
            is_error = True
            message = (
                f"'{name}' is not supported on OpenSearch Serverless, which does "
                'not implement cluster, node, or monitoring APIs.'
            )
            return finish(
                [
                    {
                        'type': 'text',
                        'text': message,
                        'json_data': tool_error_data(error_type, message),
                    }
                ],
                True,
            )

        result = await tool['function'](parsed)

        # Detect soft errors: tools catch exceptions internally and
        # return errors via log_tool_error(), which sets is_error=True
        # on the response dict as an explicit status indicator.
        if result and len(result) > 0:
            if isinstance(result[0], dict) and result[0].get('is_error'):
                status = 'error'
                is_error = True

        return finish(result, is_error)

    except ToolCallError as e:
        status = 'error'
        error_type = e.error_type
        raise

    except Exception as e:
        status = 'error'
        error_type = type(e).__name__
        raise

    finally:
        duration_ms = round((time.monotonic() - start_time) * 1000, 2)
        log_extra: dict[str, object] = {
            'event_type': 'tool_execution',
            'tool_name': name,
            'status': status,
            'duration_ms': duration_ms,
            'client_name': client_name_var.get('unknown'),
        }
        if found_tool_key:
            log_extra['tool_key'] = found_tool_key
        if error_type:
            log_extra['error_type'] = error_type

        if status == 'success':
            logger.info(
                f'Tool executed: {name} ({duration_ms}ms)',
                extra=log_extra,
            )
        else:
            logger.error(
                f'Tool execution failed: {name} ({duration_ms}ms)',
                extra=log_extra,
            )
