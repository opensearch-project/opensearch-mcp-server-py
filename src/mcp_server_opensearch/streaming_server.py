# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

import asyncio
import contextlib
import logging
import os
import uvicorn
from mcp.server import Server
from mcp.server.auth.middleware.auth_context import AuthContextMiddleware
from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend, RequireAuthMiddleware
from mcp.server.auth.routes import build_resource_metadata_url, create_protected_resource_routes
from mcp.server.sse import SseServerTransport
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp_server_opensearch.client_context import ClientNameMiddleware
from mcp_server_opensearch.clusters_information import load_clusters_from_yaml
from mcp_server_opensearch.global_state import set_config_file_path, set_mode, set_profile
from mcp_server_opensearch.mcp_handlers import build_handlers, configure_apps
from mcp_server_opensearch.oauth import (
    JwtTokenVerifier,
    OAuthConfig,
    load_oauth_config,
    validate_oauth_url,
)
from mcp_server_opensearch.server_instructions import get_server_instructions
from mcp_server_opensearch.transport_security import (
    HostOriginGuardMiddleware,
    build_transport_security,
    is_loopback_host,
)
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Mount, Route, request_response
from starlette.types import Receive, Scope, Send
from tools.config import apply_custom_tool_config
from tools.tool_filter import get_tools
from tools.tool_generator import generate_tools_from_openapi
from tools.tools import TOOL_REGISTRY
from typing import AsyncIterator


async def create_mcp_server(
    mode: str = 'single',
    profile: str = '',
    config_file_path: str = '',
    cli_tool_overrides: dict | None = None,
    oauth_config: OAuthConfig | None = None,
) -> Server:
    """Create and configure the MCP server instance."""
    # Set the global mode
    set_mode(mode)

    # Set the global profile if provided
    if profile:
        set_profile(profile)

    # Set the global config file path
    if config_file_path:
        set_config_file_path(config_file_path)

    # Load clusters from YAML file
    if mode == 'multi':
        await load_clusters_from_yaml(config_file_path)

    # Call tool generator
    await generate_tools_from_openapi()
    # Apply custom tool config (custom name and description)
    customized_registry = apply_custom_tool_config(
        TOOL_REGISTRY, config_file_path, cli_tool_overrides or {}
    )
    # Get enabled tools (tool filter)
    enabled_tools = await get_tools(
        tool_registry=customized_registry, config_file_path=config_file_path
    )
    logging.info(f'Enabled tools: {list(enabled_tools.keys())}')

    # Server instructions guide the LLM on dynamic connection params (single mode only)
    server = Server(
        'opensearch-mcp-server',
        instructions=get_server_instructions(),
        **build_handlers(
            enabled_tools,
            require_http_request=bool(oauth_config and oauth_config.enabled),
        ),
    )
    configure_apps(server, enabled_tools)

    return server


class _ASGIApp:
    """ASGI app object wrapping a handler, so Starlette's Route treats it as a raw ASGI endpoint."""

    def __init__(self, handler):
        self._handler = handler

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self._handler(scope, receive, send)


class MCPStarletteApp:
    """Starlette application wrapper for the MCP server."""

    def __init__(
        self,
        mcp_server: Server,
        stateless: bool = True,
        oauth_config: OAuthConfig | None = None,
        security_settings: TransportSecuritySettings | None = None,
    ):
        """Initialize the MCP Starlette application.

        The same ``security_settings`` object is passed to both the SSE and the
        Streamable HTTP transport so that Host/Origin validation applies to
        /sse, /messages/ and /mcp alike. Defaults to the loopback allow-list
        on any port (see ``build_transport_security``).
        """
        self.mcp_server = mcp_server
        self.oauth_config = oauth_config
        self.security_settings = security_settings or build_transport_security()
        self.sse = SseServerTransport('/messages/', security_settings=self.security_settings)
        self.session_manager = StreamableHTTPSessionManager(
            app=self.mcp_server,
            event_store=None,
            json_response=False,
            stateless=stateless,
            security_settings=self.security_settings,
        )

    async def handle_sse(self, request: Request) -> Response:
        """Handle SSE connection requests."""
        async with self.sse.connect_sse(
            request.scope,
            request.receive,
            request._send,
        ) as (read_stream, write_stream):
            await self.mcp_server.run(
                read_stream,
                write_stream,
                self.mcp_server.create_initialization_options(),
            )

        # Done to prevent 'NoneType' errors. For more details: https://github.com/modelcontextprotocol/python-sdk/blob/main/src/mcp/server/sse.py#L33-L37
        return Response()

    async def handle_health(self, request: Request) -> Response:
        """Handle health check requests."""
        return Response('OK', status_code=200)

    @contextlib.asynccontextmanager
    async def lifespan(self, app: Starlette) -> AsyncIterator[None]:
        """Context manager for session manager lifecycle.

        Ensures proper startup and shutdown of the session manager.
        """
        from mcp_server_opensearch.logging_config import start_memory_monitor

        async with self.session_manager.run():
            logging.info('Application started with StreamableHTTP session manager!')
            monitor_task = start_memory_monitor()
            try:
                yield
            finally:
                monitor_task.cancel()
                try:
                    await monitor_task
                except (asyncio.CancelledError, Exception):
                    pass
                logging.info('Application shutting down...')

    async def handle_streamable_http(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handle streamable HTTP requests."""
        await self.session_manager.handle_request(scope, receive, send)

    def create_app(self) -> Starlette:
        """Create the Starlette application with routes."""
        # Serve bare '/mcp' via Route (a Mount alone 307-redirects '/mcp' to '/mcp/'); Mount handles sub-paths.
        streamable_http_app = _ASGIApp(self.handle_streamable_http)
        middleware: list[Middleware] = []
        routes: list[Route | Mount] = []

        if self.oauth_config and self.oauth_config.enabled:
            token_verifier = JwtTokenVerifier(self.oauth_config)
            middleware = [
                Middleware(AuthenticationMiddleware, backend=BearerAuthBackend(token_verifier)),
                Middleware(AuthContextMiddleware),
            ]
            resource_url = AnyHttpUrl(self.oauth_config.resource_url)
            resource_metadata_url = build_resource_metadata_url(resource_url)
            required_scopes = self.oauth_config.required_scopes

            routes.extend(
                [
                    Route(
                        '/sse',
                        endpoint=RequireAuthMiddleware(
                            request_response(self.handle_sse),
                            required_scopes,
                            resource_metadata_url,
                        ),
                        methods=['GET'],
                    ),
                    Route('/health', endpoint=self.handle_health, methods=['GET']),
                    Mount(
                        '/messages/',
                        app=RequireAuthMiddleware(
                            self.sse.handle_post_message,
                            required_scopes,
                            resource_metadata_url,
                        ),
                    ),
                    Route(
                        '/mcp',
                        endpoint=RequireAuthMiddleware(
                            streamable_http_app,
                            required_scopes,
                            resource_metadata_url,
                        ),
                    ),
                    Mount(
                        '/mcp',
                        app=RequireAuthMiddleware(
                            streamable_http_app,
                            required_scopes,
                            resource_metadata_url,
                        ),
                    ),
                ]
            )
            routes.extend(
                create_protected_resource_routes(
                    resource_url=resource_url,
                    authorization_servers=[AnyHttpUrl(self.oauth_config.issuer_url)],
                    scopes_supported=required_scopes,
                    resource_name='OpenSearch MCP Server',
                )
            )
        else:
            routes.extend(
                [
                    Route('/sse', endpoint=self.handle_sse, methods=['GET']),
                    Route('/health', endpoint=self.handle_health, methods=['GET']),
                    Mount('/messages/', app=self.sse.handle_post_message),
                    Route('/mcp', endpoint=streamable_http_app),
                    Mount('/mcp', app=streamable_http_app),
                ]
            )

        app = Starlette(
            routes=routes,
            middleware=middleware,
            lifespan=self.lifespan,
        )
        # Reject a disallowed Host/Origin before routing, OAuth and the session
        # manager. Starlette makes the last-added middleware the outermost one,
        # so add the guard after the client-name middleware to keep it outside.
        app.add_middleware(ClientNameMiddleware)
        app.add_middleware(HostOriginGuardMiddleware, settings=self.security_settings)
        app.state.oauth_config = self.oauth_config
        return app


async def serve(
    host: str = '127.0.0.1',
    port: int = 9900,
    mode: str = 'single',
    profile: str = '',
    config_file_path: str = '',
    cli_tool_overrides: dict | None = None,
    stateless: bool = True,
    allowed_hosts: list[str] | None = None,
    allowed_origins: list[str] | None = None,
) -> None:
    """Start the MCP server in streaming HTTP mode."""
    oauth_config = load_oauth_config(host, port)
    if oauth_config and mode == 'single':
        validate_oauth_url(os.getenv('OPENSEARCH_URL', '').strip(), 'OPENSEARCH_URL')
    oauth_enabled = bool(oauth_config and oauth_config.enabled)
    security_settings = build_transport_security(
        host,
        port,
        allowed_hosts=allowed_hosts,
        allowed_origins=allowed_origins,
        resource_url=oauth_config.resource_url if oauth_enabled else None,
    )
    if not is_loopback_host(host):
        if oauth_enabled:
            logging.warning(
                'Streaming transport is bound to %s with OAuth enabled; only hosts in '
                'the transport allow-list are answered (the OAuth resource URL is included; '
                'add --allowed-host/--allowed-origin for any other public names clients use).',
                host,
            )
        else:
            logging.warning(
                'Streaming transport is bound to %s with no inbound authentication: '
                'any client that can reach this port gets unauthenticated MCP access. '
                'Host/Origin validation only accepts %s unless --allowed-host/--allowed-origin '
                'are passed.',
                host,
                ', '.join(security_settings.allowed_hosts),
            )
    mcp_server = await create_mcp_server(
        mode, profile, config_file_path, cli_tool_overrides, oauth_config
    )
    app_handler = MCPStarletteApp(
        mcp_server,
        stateless=stateless,
        oauth_config=oauth_config,
        security_settings=security_settings,
    )
    app = app_handler.create_app()

    config = uvicorn.Config(
        app=app,
        host=host,
        port=port,
        timeout_graceful_shutdown=10,
    )
    server = uvicorn.Server(config)
    await server.serve()
