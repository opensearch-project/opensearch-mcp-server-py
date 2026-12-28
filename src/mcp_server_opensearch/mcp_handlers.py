# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""MCP request handlers shared by the stdio and streaming transports."""

import logging
from mcp.server import Server
from mcp.server.apps import APP_MIME_TYPE, EXTENSION_ID, client_supports_apps
from mcp.shared.exceptions import MCPError
from mcp.types import (
    INVALID_PARAMS,
    METHOD_NOT_FOUND,
    CallToolRequestParams,
    CallToolResult,
    ListResourcesResult,
    ListToolsResult,
    ReadResourceRequestParams,
    ReadResourceResult,
    Resource,
    TextResourceContents,
    Tool,
)
from pydantic import BaseModel
from starlette.requests import Request
from tools.ui_resources import (
    UI_RESOURCES,
    apps_enabled,
    apps_for_unknown_clients,
    bound_resource_uris,
    finalize_view_payload,
    is_app_callable,
    is_view_bound,
    load_ui_html,
    resource_meta,
    tool_ui_meta,
)
from typing import Any


logger = logging.getLogger(__name__)


def client_apps_support(ctx: Any) -> bool | None:
    """Return True/False when the client's capabilities are known, None when they are not.

    Stateless streamable HTTP on protocols before 2026-07-28 never sees the client's
    capabilities, so those requests report None.
    """
    session = getattr(ctx, 'session', None)
    if getattr(session, 'client_capabilities', None) is None:
        return None
    return client_supports_apps(ctx)


def _advertises_apps(capabilities: Any) -> bool:
    extensions = capabilities.get('extensions') if isinstance(capabilities, dict) else None
    settings = extensions.get(EXTENSION_ID) if isinstance(extensions, dict) else None
    mime_types = settings.get('mimeTypes') if isinstance(settings, dict) else None
    return isinstance(mime_types, list) and APP_MIME_TYPE in mime_types


def apps_apply(support: bool | None) -> bool:
    """Return True when Apps apply to a client, given its client_apps_support() value.

    A client that advertises the UI extension gets Apps. A client whose capabilities are
    unknown gets them only with OPENSEARCH_MCP_APPS_UNKNOWN_CLIENTS on.
    """
    return support is True or (support is None and apps_for_unknown_clients())


async def _gate_handshake(ctx, call_next):
    # A client Apps do not apply to gets the flag-off handshake.
    result = await call_next(ctx)
    if ctx.method not in ('initialize', 'server/discover'):
        return result
    if isinstance(result, BaseModel):
        result = result.model_dump(by_alias=True, mode='json', exclude_none=True)
    elif not isinstance(result, dict):
        logger.warning(
            f'MCP Apps gating skipped for {ctx.method}: unexpected result type '
            f'{type(result).__name__}'
        )
        return result
    if ctx.method == 'initialize':
        capabilities = (ctx.params or {}).get('capabilities')
        support = _advertises_apps(capabilities) if isinstance(capabilities, dict) else None
    else:
        support = client_apps_support(ctx)
    if apps_apply(support):
        return result
    server_caps = dict(result.get('capabilities') or {})
    # UI resources are the only resources this server serves, so the capability goes too.
    server_caps.pop('resources', None)
    extensions = {
        k: v for k, v in (server_caps.get('extensions') or {}).items() if k != EXTENSION_ID
    }
    if extensions:
        server_caps['extensions'] = extensions
    else:
        server_caps.pop('extensions', None)
    return {**result, 'capabilities': server_caps}


def _view_bound_tool(enabled_tools: dict, display_name: str) -> tuple[str, dict] | None:
    for key, tool_info in enabled_tools.items():
        if tool_info.get('display_name', key) == display_name:
            return (key, tool_info) if is_view_bound(tool_info) else None
    return None


def _apps_on(enabled_tools: dict) -> bool:
    # With no view bound to an enabled tool, Apps change nothing, as with the flag off.
    return apps_enabled() and bool(bound_resource_uris(enabled_tools))


def build_handlers(enabled_tools: dict, require_http_request: bool = False) -> dict:
    """Return the on_* keyword arguments for Server(...) that serve the enabled tools.

    With require_http_request, a tool call that did not arrive on an HTTP request (as OAuth
    requires) returns an error result instead of running the tool. With
    OPENSEARCH_MCP_APPS_ENABLED on and a view bound to an enabled tool, view-bound tools also
    serve MCP Apps metadata, structuredContent and UI resources to clients Apps apply to (see
    apps_apply).
    """
    apps = _apps_on(enabled_tools)

    def active(ctx) -> bool:
        return apps and apps_apply(client_apps_support(ctx))

    async def _list_tools(ctx, params) -> ListToolsResult:
        apps_active = active(ctx)
        tools = []
        for tool_name, tool_info in enabled_tools.items():
            meta = {'category': tool_info['category']} if tool_info.get('category') else {}
            if apps_active:
                meta['ui'] = tool_ui_meta(tool_name, tool_info)
            tools.append(
                Tool(
                    name=tool_info.get('display_name', tool_name),
                    description=tool_info['description'],
                    input_schema=tool_info['input_schema'],
                    annotations=tool_info.get('annotations'),
                    meta=meta or None,  # type: ignore[call-arg]
                )
            )
        return ListToolsResult(tools=tools)

    async def _call_tool(ctx, params: CallToolRequestParams) -> CallToolResult:
        from mcp_server_opensearch.client_context import request_context_var
        from mcp_server_opensearch.tool_executor import (
            ToolCallError,
            _build_call_tool_result,
            execute_tool,
        )
        from tools.tool_logging import tool_error_data

        view_tool = _view_bound_tool(enabled_tools, params.name) if active(ctx) else None
        token = request_context_var.set(ctx.request)
        try:
            if require_http_request and not isinstance(ctx.request, Request):
                raise ValueError('OAuth tool calls require an authenticated HTTP request')
            if view_tool is None:
                return await execute_tool(params.name, params.arguments or {}, enabled_tools)
            return await execute_tool(
                params.name, params.arguments or {}, enabled_tools, view=True
            )
        except MCPError:
            raise
        except Exception as e:
            exception_type = e.error_type if isinstance(e, ToolCallError) else type(e).__name__
            result = _build_call_tool_result(
                [
                    {
                        'type': 'text',
                        'text': str(e),
                        'json_data': tool_error_data(exception_type, str(e)),
                    }
                ],
                is_error=True,
            )
            if view_tool:
                key, info = view_tool
                marker = finalize_view_payload(
                    None, info['ui_kind'], params.name, True, is_app_callable(key, info)
                )
                result = result.model_copy(
                    update={'structured_content': {**marker, **result.structured_content}}
                )
            return result
        finally:
            request_context_var.reset(token)

    handlers = {'on_list_tools': _list_tools, 'on_call_tool': _call_tool}
    if not apps:
        return handlers

    uris = bound_resource_uris(enabled_tools)

    def require_active(ctx, method: str) -> None:
        if not active(ctx):
            raise MCPError(code=METHOD_NOT_FOUND, message='Method not found', data=method)

    async def _list_resources(ctx, params) -> ListResourcesResult:
        require_active(ctx, 'resources/list')
        return ListResourcesResult(
            resources=[
                Resource(
                    uri=uri,
                    name=UI_RESOURCES[uri]['name'],
                    description=UI_RESOURCES[uri]['description'],
                    mime_type=APP_MIME_TYPE,
                    meta=resource_meta(uri),  # type: ignore[call-arg]
                )
                for uri in uris
            ]
        )

    async def _read_resource(ctx, params: ReadResourceRequestParams) -> ReadResourceResult:
        require_active(ctx, 'resources/read')
        uri = str(params.uri)
        if uri not in uris:
            raise MCPError(code=INVALID_PARAMS, message=f'Resource not found: {uri}')
        return ReadResourceResult(
            contents=[
                TextResourceContents(
                    uri=uri,
                    mime_type=APP_MIME_TYPE,
                    text=load_ui_html(uri),
                    meta=resource_meta(uri),  # type: ignore[call-arg]
                )
            ]
        )

    handlers['on_list_resources'] = _list_resources
    handlers['on_read_resource'] = _read_resource
    return handlers


def configure_apps(server: Server, enabled_tools: dict) -> None:
    """Advertise the MCP Apps extension and gate the handshake when Apps are on and bound."""
    if _apps_on(enabled_tools):
        server.extensions[EXTENSION_ID] = {}
        server.middleware.append(_gate_handshake)
