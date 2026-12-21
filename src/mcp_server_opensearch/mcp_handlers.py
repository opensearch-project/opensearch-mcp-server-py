# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""MCP request handlers shared by the stdio and streaming transports."""

from mcp.shared.exceptions import MCPError
from mcp.types import CallToolRequestParams, CallToolResult, ListToolsResult, TextContent, Tool
from starlette.requests import Request


def build_handlers(enabled_tools: dict, require_http_request: bool = False) -> dict:
    """Return the on_* keyword arguments for Server(...) that serve the enabled tools.

    With require_http_request, a tool call that did not arrive on an HTTP request (as OAuth
    requires) returns an error result instead of running the tool.
    """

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
            return _build_call_tool_result(
                [
                    TextContent(
                        type='text',
                        text=str(e),
                    )
                ],
                is_error=True,
            )
        finally:
            request_context_var.reset(token)

    return {'on_list_tools': _list_tools, 'on_call_tool': _call_tool}
