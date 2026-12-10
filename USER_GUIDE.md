![OpenSearch logo](https://github.com/opensearch-project/opensearch-py/raw/main/OpenSearch.svg)

# OpenSearch MCP Server Python User Guide

## Table of Contents
- [Overview](#overview)
- [Installation](#installation)
- [Quick Start](#quick-start)
- [Server Modes](#server-modes)
- [Dynamic Connection Parameters](#dynamic-connection-parameters)
- [Authentication](#authentication)
- [Running the Server](#running-the-server)
- [Tool Filter](#tool-filter)
- [Tool Customization](#tool-customization)
- [Agent Memory](MEMORY.md)
- [Structured Logging](#structured-logging)
- [LangChain Integration](#langchain-integration)

## Overview

The OpenSearch MCP (Model Context Protocol) Server provides a bridge between AI agents and OpenSearch clusters. It supports both single-cluster and multi-cluster configurations with various authentication methods including IAM roles, basic authentication, AWS credentials, and header-based authentication.
The server can be started in both STDIO and streaming modes.

### Streaming Server

The OpenSearch MCP server supports a streaming transport that includes both SSE and HTTP streaming. The previous SSE server is now part of the streaming server and will be deprecated in the future. Use the streaming transport for all new integrations.

## Installation

### Option 1: Using uvx (Recommended - No Installation Required)

Install `uv` via `pip` or [standalone installer](https://github.com/astral-sh/uv?tab=readme-ov-file#installation):
```bash
pip install uv
```

The OpenSearch MCP server can be used directly via `uvx` without installation.

### Option 2: Local Installation

Install from [PyPI](https://pypi.org/project/opensearch-mcp-server-py/):
```bash
pip install opensearch-mcp-server-py
```

## Quick Start

### Prerequisites
1. Install `uv` (see [Installation](#installation))
2. Configure your AI agent of choice

### AI Agent Configuration

#### For Q Developer CLI
Configure `~/.aws/amazonq/mcp.json`. See [here](https://docs.aws.amazon.com/amazonq/latest/qdeveloper-ug/command-line-mcp-configuration.html) for additional configuration options.

#### For Claude Desktop
Configure `claude_desktop_config.json` from Settings > Developer. See [here](https://modelcontextprotocol.io/quickstart/user#2-add-the-filesystem-mcp-server) for more details.

### Basic Setup

#### Single Mode (Recommended for Beginners)
```json
{
  "mcpServers": {
    "opensearch-mcp-server": {
      "command": "uvx",
      "args": ["opensearch-mcp-server-py"],
      "env": {
        "OPENSEARCH_URL": "<your_opensearch_domain_url>",
        "OPENSEARCH_USERNAME": "<your_username>",
        "OPENSEARCH_PASSWORD": "<your_password>"
      }
    }
  }
}
```

**For clusters without authentication:**
```json
{
  "mcpServers": {
    "opensearch-mcp-server": {
      "command": "uvx",
      "args": ["opensearch-mcp-server-py"],
      "env": {
        "OPENSEARCH_URL": "<your_opensearch_domain_url>",
        "OPENSEARCH_NO_AUTH": "true"
      }
    }
  }
}
```
See [Environment Variables](#environment-variables) for supported environment variables. 
See [Authentication](#authentication) section for detailed authentication setup.

#### Multi Mode (For Multiple Clusters)
```json
{
  "mcpServers": {
    "opensearch-mcp-server": {
      "command": "uvx",
      "args": [
        "opensearch-mcp-server-py",
        "--mode", "multi",
        "--config", "/path/to/your/config.yml"
      ],
      "env": {}
    }
  }
}
```

**Example YAML Configuration File (`config.yml`):**
```yaml
version: "1.0"
description: "OpenSearch cluster configurations"

clusters:
  # Cluster name: "local-dev" - used as opensearch_cluster_name parameter in tool calls
  local-dev:
    opensearch_url: "http://localhost:9200"
    opensearch_username: "admin"
    opensearch_password: "admin123"

  # Cluster name: "production" - used as opensearch_cluster_name parameter in tool calls
  production:
    opensearch_url: "https://prod-opensearch.us-east-1.es.amazonaws.com"
    iam_arn: "arn:aws:iam::123456789012:role/OpenSearchProductionRole"
    aws_region: "us-east-1"
    profile: "production"

  # Cluster name: "staging" - used as opensearch_cluster_name parameter in tool calls
  staging:
    opensearch_url: "https://staging-opensearch.us-west-2.es.amazonaws.com"
    profile: "staging"
  
  serverless-cluster:
    opensearch_url: "https://collection-id.us-east-1.aoss.amazonaws.com"
    aws_region: "us-east-1"
    profile: "your-aws-profile"
    is_serverless: true

# Tool customization configurations (supported in both Single and Multi Mode)
tools:
  ListIndexTool:
    display_name: "Index Manager"
    description: "List and manage OpenSearch indices with enhanced functionality"
    args:
      index: "Custom description for the 'index' argument in ListIndexTool."
  SearchIndexTool:
    display_name: "Super Searcher"
  GetShardsTool:
    description: "Retrieve detailed information about OpenSearch shards"
```

**Key Points about Multi Mode:**
- **Cluster Names**: The keys under `clusters` (e.g., `local-dev`, `production`, `staging`) are used as the `opensearch_cluster_name` parameter when calling tools
- **Authentication**: Each cluster can use different authentication methods (basic auth, IAM roles, AWS profiles)
- **Tool Usage**: When using tools, you must specify which cluster to use: `{"opensearch_cluster_name": "production", "index": "users"}`

That's it! You are now ready to use your AI agent with OpenSearch tools.

**Next Steps:**
- For detailed authentication setup, see [Authentication](#authentication)
- For running the server manually, see [Running the Server](#running-the-server)

## Server Modes

The OpenSearch MCP server supports two modes of operation. Select the mode with the `--mode` flag or the `OPENSEARCH_MODE` environment variable (the flag takes precedence).

### Single Mode (Default)
- Connects to a single OpenSearch cluster
- Uses environment variables for configuration
- Automatically filters tools based on OpenSearch version compatibility
- Simple tool schemas

### Multi Mode
- Supports multiple OpenSearch clusters
- Uses a YAML configuration file to define clusters
- All tools are available regardless of version
- Full tool schemas with all parameters exposed
- **Important**: LLMs must provide an `opensearch_cluster_name` parameter to specify which cluster to use
- If a tool is not compatible with the OpenSearch version, an error is raised during tool execution
- **Fallback**: If no config file is provided, multi mode falls back to single mode behavior

### Cluster Name Parameter in Multi Mode

In multi mode, all tools have an additional parameter:
- `opensearch_cluster_name`: The name of the cluster as defined in your YAML configuration file

The LLM needs to have context about the available cluster names to make informed decisions about which cluster to use for each operation.

#### Example Tool Calls
```json
{
  "opensearch_cluster_name": "local-dev",
  "index": "my_index"
}
```

```json
{
  "opensearch_cluster_name": "production",
  "index": "users",
  "query_dsl": {
    "match": {
      "status": "active"
    }
  }
}
```

The LLM should choose the appropriate cluster based on the operation context (e.g., use `local-dev` for testing, `production` for production data).

## Dynamic Connection Parameters

When the server starts with no pre-configured connection (no `OPENSEARCH_URL` environment variable and no YAML cluster config), it enters **zero-config mode**: all connection override fields are automatically exposed in every tool's schema, and server-level instructions guide the LLM to provide them. This lets a single MCP server instance serve multiple clusters without any restart or reconfiguration.

When `OPENSEARCH_URL` is set or clusters are loaded from a YAML config file, the override fields are hidden from tool schemas (zero token overhead) since the agent doesn't need to supply them.

### How It Works

When a tool is called, any connection parameter provided in the tool input takes precedence over the corresponding environment variable. Parameters that are omitted (or set to `null`) fall back to the server's existing configuration.

**Priority order (highest to lowest):**
1. Tool input parameters (per-call overrides)
2. Header-based authentication values (when `OPENSEARCH_HEADER_AUTH=true`)
3. Environment variables / cluster YAML config

### Schema Exposure Rules

Dynamic connection parameters are a **single mode** feature. In multi mode, override fields are always hidden — use `opensearch_cluster_name` to select a pre-configured cluster instead.

In single mode:

| Server configuration | Override fields in schema |
|---|---|
| No `OPENSEARCH_URL`, no YAML config (zero-config mode) | Exposed — agent must supply `opensearch_url` |
| `OPENSEARCH_URL` set | Hidden — URL already configured |
| `OPENSEARCH_DYNAMIC_CONNECTION=true` | Exposed — forced on regardless of other config |
| `OPENSEARCH_DYNAMIC_CONNECTION=false` | Hidden — forced off regardless of other config |

`OPENSEARCH_DYNAMIC_CONNECTION` takes precedence over auto-detection in single mode. Use it to explicitly enable dynamic mode when you want agents to override a pre-configured URL, or to explicitly disable it in zero-config deployments where you don't want the override fields exposed.

### Available Connection Parameters

| Parameter | Type | Overrides | Description |
|-----------|------|-----------|-------------|
| `opensearch_url` | string | `OPENSEARCH_URL` | OpenSearch endpoint URL |
| `opensearch_username` | string | `OPENSEARCH_USERNAME` | Username for basic authentication |
| `opensearch_password` | string | `OPENSEARCH_PASSWORD` | Password for basic authentication |
| `opensearch_no_auth` | boolean | `OPENSEARCH_NO_AUTH` | Connect without authentication |
| `aws_region` | string | `AWS_REGION` | AWS region for IAM/Serverless auth |
| `aws_iam_arn` | string | `AWS_IAM_ARN` | IAM role ARN for role-based auth |
| `aws_profile` | string | `AWS_PROFILE` | AWS profile name |
| `aws_opensearch_serverless` | boolean | `AWS_OPENSEARCH_SERVERLESS` | Use OpenSearch Serverless service |
| `opensearch_ssl_verify` | boolean | `OPENSEARCH_SSL_VERIFY` | Set true to require verification. A false value is ignored, since only the operator env var may disable it |
| `opensearch_timeout` | integer | `OPENSEARCH_TIMEOUT` | Connection timeout in seconds |

### Use Cases

**1. Agent-driven cluster discovery:** An agent can connect to different clusters without any pre-configured environment variables:
```json
{
  "opensearch_url": "https://my-cluster.us-east-1.es.amazonaws.com",
  "aws_region": "us-east-1",
  "index": "my-index"
}
```

**2. Switching between clusters in a single session:** An agent can query multiple clusters in sequence by providing different URLs per call:
```json
{
  "opensearch_url": "https://cluster-a.example.com",
  "opensearch_username": "admin",
  "opensearch_password": "password-a",
  "index": "logs-*"
}
```
```json
{
  "opensearch_url": "https://cluster-b.example.com",
  "opensearch_username": "admin",
  "opensearch_password": "password-b",
  "index": "logs-*"
}
```

**3. A per-call URL must come with its own credentials:** supplying `opensearch_url` without credentials is rejected, rather than reusing the server's:
```json
{
  "opensearch_url": "https://other-cluster.example.com",
  "opensearch_username": "user-b",
  "opensearch_password": "password-b",
  "index": "my-index"
}
```
By default the server will not pair a URL you supply with its own credentials, since that would let any caller borrow the server's access against a host of their choosing. Omitting the credentials above fails with a message telling you to provide auth in the same call. Any of basic auth, AWS keys plus region, `aws_iam_arn` together with `aws_profile`, or `opensearch_no_auth` satisfies this. If your clusters all sit behind one IAM identity, see [Sharing the server's AWS credentials](#sharing-the-servers-aws-credentials) for the opt-in that lets a caller send only a URL.

**4. MCP client configuration with no environment variables:** The server can be started with no connection environment variables at all. Agents provide everything at call time:
```json
{
  "mcpServers": {
    "opensearch-mcp-server": {
      "command": "uvx",
      "args": ["opensearch-mcp-server-py"],
      "env": {}
    }
  }
}
```

### Sharing the server's AWS credentials

One IAM identity often covers many clusters. If you configure the server with an IAM role scoped to your 10 domains, requiring the agent to resend credentials on every call adds nothing: the agent only needs to say which cluster it wants.

Set `OPENSEARCH_ALLOW_AMBIENT_AWS_FALLBACK=true` to let a caller supply just `opensearch_url` and have the server sign the request with the AWS credentials it already holds, whether those come from an instance role, an environment profile, or `AWS_IAM_ARN`.

```bash
export OPENSEARCH_ALLOW_AMBIENT_AWS_FALLBACK="true"
export OPENSEARCH_DYNAMIC_CONNECTION="true"
```

Both are needed when `OPENSEARCH_URL` is set. `OPENSEARCH_DYNAMIC_CONNECTION` decides whether callers may name a cluster at all, and is off by default once a URL is configured; this setting decides which credentials such a call may use. Zero-config deployments already allow per-call connections, so only this setting is needed there.

This applies to AWS credentials only. SigV4 signs each request rather than sending a reusable secret, so a caller never receives anything they could replay against another host, and the reach of the fallback is exactly what your IAM policy allows. Scope that role to the clusters your callers should reach, since any caller may now name any URL your role can sign for.

Basic auth, bearer tokens, and mTLS client certificates are never shared this way, whatever this setting says. Those credentials are sent to whichever host the URL names, so a caller who chooses the host would receive them verbatim. A call supplying only a URL against a server configured with basic auth is still rejected.

Credentials in the call still take precedence. This is a fallback for calls that carry none.

### Restricting caller-supplied URLs

By default a caller may name any reachable host in `opensearch_url`, including `localhost` and private addresses. That is deliberate, since development clusters on localhost and production clusters inside a VPC are both normal.

If your callers should only ever reach clusters on the public internet, set `OPENSEARCH_SSRF_GUARD=true`. A caller-supplied URL must then use HTTPS and must not resolve to a loopback, link-local, or private address, so the server cannot be used to probe your internal network. The hostname is resolved before the check, so an encoded IP or a DNS name pointing inward is rejected too. While the guard is enabled, a caller-supplied URL also stops following redirects, since a redirect would otherwise reach an address the guard never checked.

```bash
export OPENSEARCH_SSRF_GUARD="true"
```

The guard applies only to URLs supplied by a caller. Your own `OPENSEARCH_URL` and any cluster in a multi-mode config file are unaffected, so enabling it does not stop the server from reaching a private cluster you configured.

### Notes

- Dynamic connection parameters are available in **single mode only**. In multi mode, override fields are always hidden from schemas — use `opensearch_cluster_name` to select a pre-configured cluster instead.
- In single mode, override fields are **conditionally exposed** based on whether a connection is pre-configured (see Schema Exposure Rules above).
- These parameters are optional on every tool. Omitting them all uses the server's environment configuration. Supplying `opensearch_url` means the credentials must come from that same call, unless `OPENSEARCH_ALLOW_AMBIENT_AWS_FALLBACK=true` lets the server's AWS credentials cover it.
- Each tool call creates a fresh client connection using the resolved parameters, so there is no cross-contamination between calls with different overrides.

## Authentication

### Authentication Methods

The server supports multiple authentication methods with the following priority order:
1. **No Authentication** (only if `OPENSEARCH_NO_AUTH=true` environment variable is set, `opensearch_no_auth: true` is passed per call, or `opensearch_no_auth: true` in multi mode config)
2. **Bearer Token** from the request `Authorization` header (requires header auth enabled)
3. **Header-Based AWS Credentials** (requires header auth enabled)
4. **IAM Role Authentication**
5. **Basic Authentication**
6. **AWS Credentials Authentication** (profile or ambient credentials)

No authentication is checked first, so when it is set the server attaches no credentials at all, whatever the request carried.

**Note:** In multi mode, both `opensearch_no_auth` and `opensearch_header_auth` can be configured per-cluster in the YAML configuration file.

### Single Mode Authentication

#### No Authentication (for clusters without authentication)
```bash
export OPENSEARCH_URL="<your_opensearch_domain_url>"
export OPENSEARCH_NO_AUTH="true"
```

#### Header-Based Authentication

Header-based authentication allows you to provide authentication credentials via HTTP request headers. This is useful for dynamic authentication scenarios, especially when using the streaming server transport.

**Enable header-based authentication:**
```bash
export OPENSEARCH_HEADER_AUTH="true"
```

**Headers when making requests:**

For AWS authentication:

- `opensearch-url`: OpenSearch cluster endpoint URL (if not set via env var)
- `aws-region`: AWS region
- `aws-access-key-id`: AWS access key ID
- `aws-secret-access-key`: AWS secret access key
- `aws-session-token`: AWS session token (for temporary credentials)
- `aws-service-name`: AWS service name - `es` for OpenSearch or `aoss` for OpenSearch Serverless (defaults to `es`)

For Basic authentication:

- `Authorization`: HTTP Basic authentication header (format: `Basic <base64(username:password)>`)
  - Example: `Authorization: Basic YWRtaW46cGFzc3dvcmQ=` (where `YWRtaW46cGFzc3dvcmQ=` is base64-encoded `admin:password`)

For Bearer authentication:

- `Authorization`: HTTP Bearer authentication header (format: `Bearer <token>`)

**Note:** When `OPENSEARCH_HEADER_AUTH=true` (single mode) or `opensearch_header_auth: true` (multi mode), headers take priority over environment variables or cluster configuration values. If a header is not provided, the system falls back to the corresponding environment variable (single mode) or cluster configuration value (multi mode).

**Multiple datasources per request (multi mode):** With `--mode multi` (or `OPENSEARCH_MODE=multi`) and `OPENSEARCH_HEADER_AUTH=true`, a single request can carry several datasources as comma-separated, positionally aligned headers:

- `opensearch-url`: `url0,url1,...`
- `opensearch-cluster-name`: `name0,name1,...` — LLM-facing selector. Required for >1 datasource; a single one defaults to `default`
- `aws-service-name`: `es,aoss,...`
- `aws-region`: `region0,region1,...`

**Note:** The credential headers (`aws-access-key-id`/`aws-secret-access-key`/`aws-session-token`, or `Authorization`) stay scalar and are shared across all datasources.

All provided lists must align 1:1 (one entry per datasource) — a single value is not broadcast to multiple datasources. The LLM calls `ListClustersTool` to discover the available names, then passes the chosen name as `opensearch_cluster_name` on each tool call; the server maps that name to its URL, region, and service. Header-defined datasources take precedence over the YAML cluster registry for that request.

#### OAuth-Protected MCP Server

For streaming transport, the MCP server can act as an OAuth protected resource. It publishes Protected Resource Metadata, challenges unauthenticated requests with `WWW-Authenticate`, and validates incoming bearer tokens. Before each OpenSearch client is created, it exchanges the verified MCP token for a separate OpenSearch access token using [RFC 8693](https://www.rfc-editor.org/rfc/rfc8693.html).

```text
MCP client -- MCP-audience token --> MCP server
MCP server -- token exchange --> identity provider
MCP server -- OpenSearch-audience token --> OpenSearch
```

Your identity provider must support RFC 8693 with `client_secret_basic` authentication. Configure a confidential client allowed to exchange MCP tokens for the OpenSearch audience, preserving the end user's identity and permitted roles. OpenSearch Security must validate the resulting token's issuer and OpenSearch audience and map that user's claims to permissions. Merely enabling OAuth does not configure these identity-provider or OpenSearch policies. Provider-specific OBO protocols are not supported by this exchange implementation.

Example local development configuration (supply your own client secret):

```bash
export MCP_OAUTH_ENABLED="true"
export MCP_OAUTH_ISSUER_URL="http://localhost:8080/realms/opensearch"
export MCP_OAUTH_RESOURCE_URL="http://127.0.0.1:9900/mcp/"
export MCP_OAUTH_JWKS_URL="http://localhost:8080/realms/opensearch/protocol/openid-connect/certs"
export MCP_OAUTH_REQUIRED_SCOPES="openid profile email"
export MCP_OAUTH_TOKEN_URL="http://localhost:8080/realms/opensearch/protocol/openid-connect/token"
export MCP_OAUTH_CLIENT_ID="opensearch-mcp"
export MCP_OAUTH_CLIENT_SECRET="<confidential-client-secret>"
export MCP_OAUTH_OPENSEARCH_AUDIENCE="opensearch"
# Optional scopes for the exchanged token, subject to the provider's policy:
# export MCP_OAUTH_OPENSEARCH_SCOPES="read"

export OPENSEARCH_URL="https://localhost:9200"
export OPENSEARCH_CA_CERT_PATH="/path/to/root-ca.pem"
unset OPENSEARCH_HEADER_AUTH OPENSEARCH_DYNAMIC_CONNECTION
```

Start the streaming server:

```bash
python -m mcp_server_opensearch --transport stream --host 127.0.0.1 --port 9900
```

The protected resource metadata is available at:

```text
http://127.0.0.1:9900/.well-known/oauth-protected-resource/mcp/
```

Tokens must include an unexpired `exp`, the configured issuer, and an audience for this MCP server. The expected audience defaults to `MCP_OAUTH_RESOURCE_URL`. If your issuer uses a client ID instead, explicitly configure that MCP-specific audience:

```bash
export MCP_OAUTH_AUDIENCE="opensearch-mcp"
```

The default signing algorithm is `RS256`. Set `MCP_OAUTH_ALGORITHMS` to a space- or comma-separated allowlist of asymmetric algorithms (`RS256/384/512`, `PS256/384/512`, `ES256/384/512`, or `EdDSA`) supported by your issuer. Unsigned and HMAC-signed tokens are not accepted. Scopes can be provided in `scope` or `scp`, with the existing `scopes` array also supported.

`MCP_OAUTH_ENABLED` accepts `true/false`, `1/0`, `yes/no`, or `on/off` (case-insensitive). An unset or empty value disables OAuth; any other value fails startup. Issuer, JWKS, exchange, resource, and OpenSearch URLs require HTTPS, except HTTP on literal loopback addresses or `localhost` for local development. OAuth mode always verifies OpenSearch TLS certificates; configure its CA rather than disabling verification. Behind a TLS terminator, set `MCP_OAUTH_RESOURCE_URL` to the external HTTPS URL, not the internal bind address. Keep the issuer identifier exactly as published, including any trailing slash. The JWKS URL must be supplied explicitly; automatic OIDC discovery is not implemented.

OAuth tool calls never forward the original MCP token and never fall back to shared Basic, IAM, mTLS, or anonymous credentials. Failed exchanges fail the tool call. Exchange credentials authenticate the MCP application to the identity provider, not a shared OpenSearch user. No user-context header is used as a substitute for authorization.

Destinations are operator-controlled: `OPENSEARCH_URL` in single mode, or named YAML clusters in multi mode. In single mode, a valid `OPENSEARCH_URL` is required at startup. All configured clusters must accept the configured OpenSearch audience and issuer. Caller-supplied `opensearch-url`, `Authorization` backend credentials, and `aws-*` connection headers are not used for backend authentication; per-call connection overrides are rejected. Enabling header-auth or dynamic-connection mode together with OAuth fails startup. Cluster TLS CA, timeout, and response-size settings remain supported. AWS SigV4-only endpoints are not supported in OAuth mode.

Exchanges use a 10-second HTTP timeout and do not follow redirects. Tokens are not cached between backend client creations; each exchange uses the current request's verified token. Plan identity-provider rate limits and latency for an exchange on every OpenSearch tool call; token caching and connection pooling are follow-up work. Exchange failures log a WARNING with the HTTP status (when available) and a fixed failure category, at most once per minute per exchange configuration; response bodies, tokens, and credentials are never logged. Token rejection logs include only the error category, at most once per minute per verifier, never tokens or untrusted key IDs. These sampled diagnostics are not a complete audit trail.

`examples/oauth-keycloak` runs a local Keycloak and OpenSearch stack for trying this flow. Run all commands from the repository root. The realm, users, client secret and passwords are for local development only.

```bash
cd examples/oauth-keycloak && docker compose --env-file .env.example up -d --wait && docker compose --env-file .env.example cp opensearch:/usr/share/opensearch/config/root-ca.pem ./root-ca.pem && cd ../..
```

Start the server in the foreground (it blocks the shell, so use a second terminal for the steps below):

```bash
set -a; source examples/oauth-keycloak/.env.example; set +a
python -m mcp_server_opensearch --transport stream --host 127.0.0.1 --port 9900
```

```bash
claude mcp add --transport http opensearch-oauth http://127.0.0.1:9900/mcp/ --client-id claude-code --callback-port 33418
```

Then run `/mcp` in Claude Code and log in as `alice` (password `alice`, read access) or `bob` (password `bob`, no OpenSearch permissions). Optionally, `set -a; source examples/oauth-keycloak/.env.example; set +a; python examples/oauth-keycloak/smoke.py` runs an end-to-end check while the server runs.

##### Browser login (stdio)

With `MCP_OAUTH_ENABLED=true` the stdio server logs its user in itself, so an MCP client only needs a command, arguments and environment variables. The first tool call without a usable login opens the browser at your provider (authorization code with PKCE) and returns at once with "log in, then retry" and the login URL. The server takes the provider's redirect on a one-shot listener at `MCP_OAUTH_REDIRECT_URI`, keeps the provider tokens in `MCP_OAUTH_TOKEN_FILE` (mode `0600`, readable only by you), refreshes them, and sends the access token to OpenSearch on every tool call. Several server processes on one machine (for example Claude Desktop and Claude Code) share one login through that file. The stdio server belongs to one user on their own machine.

Create one **public** client at the provider: standard (authorization code) flow, PKCE `S256`, redirect URI `http://127.0.0.1:9900/oauth/callback` (or your `MCP_OAUTH_REDIRECT_URI`). Its access tokens go to OpenSearch as they are, so they must carry what OpenSearch Security checks: the audience it requires (if any), the claim it reads the user name from (`subject_key`) and the roles claim (`roles_key`). No client secret is needed; every user runs the server on their own machine, where a secret could not stay secret. The example realm has this client as `opensearch-mcp-stdio`.

Set `MCP_OAUTH_ENABLED`, `MCP_OAUTH_AUTHORIZATION_URL`, `MCP_OAUTH_TOKEN_URL`, `MCP_OAUTH_CLIENT_ID` and `OPENSEARCH_URL` (plus `OPENSEARCH_CA_CERT_PATH` if needed). The issuer, JWKS and resource URLs are not used over stdio. For Claude Desktop, in `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "opensearch": {
      "command": "/path/to/python",
      "args": ["-m", "mcp_server_opensearch"],
      "env": {
        "MCP_OAUTH_ENABLED": "true",
        "MCP_OAUTH_AUTHORIZATION_URL": "https://idp.example.com/realms/example/protocol/openid-connect/auth",
        "MCP_OAUTH_TOKEN_URL": "https://idp.example.com/realms/example/protocol/openid-connect/token",
        "MCP_OAUTH_CLIENT_ID": "opensearch-mcp",
        "OPENSEARCH_URL": "https://opensearch.example.com"
      }
    }
  }
}
```

In MCP Inspector, choose the STDIO transport with the same command, arguments and environment variables. To log out, delete the token file. The file records which token endpoint, client ID and OpenSearch audience its tokens belong to; a server with another configuration ignores it and logs in again, which replaces it, so give servers for different providers or clusters their own `MCP_OAUTH_TOKEN_FILE`. The redirect URI must use a loopback IP address (`127.0.0.1` or `[::1]`), not `localhost` (RFC 8252, section 8.3). Port 9900 (the redirect URI's port) must be free while a login is pending, so stop a streaming server using it first.

If your provider requires a confidential client, also set `MCP_OAUTH_CLIENT_SECRET`. To exchange the login token for a separate OpenSearch token (RFC 8693, as in the streaming mode above) instead of sending it as is, set `MCP_OAUTH_OPENSEARCH_AUDIENCE` and `MCP_OAUTH_CLIENT_SECRET`; the client then also needs token exchange allowed and its own client ID in the login token's audience.

With the login on, every OpenSearch tool call uses the user's token: `OPENSEARCH_USERNAME`, `OPENSEARCH_PASSWORD` and the AWS credential variables are ignored, and the server logs a warning at startup if they are set. The version check at startup, which decides the version-gated tools, runs before any login, with those variables or without credentials; if that identity cannot read the cluster version, version gating is skipped and every tool that passes the other filters is listed.

In the example, `set -a; source examples/oauth-keycloak/.env.example; set +a; python examples/oauth-keycloak/smoke.py --login` starts the stdio server itself with `opensearch-mcp-stdio` and logs `alice` and `bob` in headlessly. If you started the stack before this client existed, recreate it (`docker compose ... down`, then `up`) so Keycloak re-imports the realm.

#### IAM Role Authentication
```bash
export OPENSEARCH_URL="<your_opensearch_domain_url>"
export AWS_IAM_ARN="arn:aws:iam::123456789012:role/YourOpenSearchRole"
export AWS_REGION="<your_aws_region>"
```

#### Basic Authentication
```bash
export OPENSEARCH_URL="<your_opensearch_domain_url>"
export OPENSEARCH_USERNAME="<your_opensearch_domain_username>"
export OPENSEARCH_PASSWORD="<your_opensearch_domain_password>"
```

#### Mutual TLS (mTLS)
```bash
export OPENSEARCH_URL="<your_opensearch_domain_url>"
export OPENSEARCH_USERNAME="<your_opensearch_domain_username>"
export OPENSEARCH_PASSWORD="<your_opensearch_domain_password>"
export OPENSEARCH_CA_CERT_PATH="/path/to/ca.crt"
export OPENSEARCH_CLIENT_CERT_PATH="/path/to/tls.crt"
export OPENSEARCH_CLIENT_KEY_PATH="/path/to/tls.key"
```

`OPENSEARCH_CLIENT_CERT_PATH` and `OPENSEARCH_CLIENT_KEY_PATH` must be provided together. These settings add TLS client certificates to the existing authentication flow, so you can use mTLS alongside basic auth, IAM, or no-auth clusters.

#### AWS Credentials Authentication
```bash
export OPENSEARCH_URL="<your_opensearch_domain_url>"
export AWS_REGION="<your_aws_region>"
export AWS_ACCESS_KEY_ID="<your_aws_access_key>"
export AWS_SECRET_ACCESS_KEY="<your_aws_secret_access_key>"
export AWS_SESSION_TOKEN="<your_aws_session_token>"
```

#### OpenSearch Serverless
```bash
export OPENSEARCH_URL="<your_opensearch_serverless_endpoint>"
export AWS_OPENSEARCH_SERVERLESS="true"
export AWS_REGION="<your_aws_region>"
# Use either AWS credentials or profile
export AWS_PROFILE="<your_aws_profile>"
```

### Multi Mode Authentication

Multi mode uses a YAML configuration file to define authentication for each cluster:

```yaml
version: "1.0"
description: "OpenSearch cluster configurations"

clusters:
  # No Authentication (for clusters without authentication)
  no-auth-cluster:
    opensearch_url: "http://localhost:9200"
    opensearch_no_auth: true

  # Basic Authentication
  local-cluster:
    opensearch_url: "http://localhost:9200"
    opensearch_username: "admin"
    opensearch_password: "your_password_here"

  # Mutual TLS (mTLS)
  mtls-cluster:
    opensearch_url: "https://private-opensearch.example.com:9200"
    opensearch_username: "admin"
    opensearch_password: "your_password_here"
    opensearch_ca_cert_path: "/var/run/opensearch-mtls/ca.crt"
    opensearch_client_cert_path: "/var/run/opensearch-mtls/tls.crt"
    opensearch_client_key_path: "/var/run/opensearch-mtls/tls.key"

  # AWS Credentials Authentication
  remote-cluster:
    opensearch_url: "https://your-opensearch-domain.us-east-2.es.amazonaws.com"
    profile: "your-aws-profile"
  
  # IAM Role Authentication
  remote-cluster-with-iam:
    opensearch_url: "https://your-opensearch-domain.us-east-2.es.amazonaws.com"
    iam_arn: "arn:aws:iam::123456789012:role/YourOpenSearchRole"
    aws_region: "us-east-2"
    profile: "your-aws-profile"

  # OpenSearch Serverless
  serverless-cluster:
    opensearch_url: "https://collection-id.us-east-1.aoss.amazonaws.com"
    aws_region: "us-east-1"
    profile: "your-aws-profile"
    is_serverless: true

  # Header-Based Authentication
  header-auth-cluster:
    opensearch_header_auth: true
    # When opensearch_header_auth is true, headers take priority over config values
```

#### Authentication Methods in Multi Mode:

1. **No Authentication:**
   - Requires: `opensearch_url`, `opensearch_no_auth: true`
   - For OpenSearch clusters that allow anonymous access without authentication

2. **Header-Based Authentication:**
   - Requires: `opensearch_url`, `opensearch_header_auth: true`
   - **Process**: When enabled, authentication parameters are read from HTTP request headers
   - **Headers**: `aws-region`, `aws-access-key-id`, `aws-secret-access-key`, `aws-session-token` (optional), `aws-service-name` (optional)
   - **Priority**: Headers take priority over cluster configuration values
   - **Note**: an `opensearch-url` header is ignored in multi mode. The registered cluster's URL is authoritative, so it cannot be redirected per request.
   - **Use Case**: Useful for dynamic authentication in streaming/server environments where credentials are provided per-request

3. **IAM Role Authentication:**
   - Requires: `opensearch_url`, `iam_arn`, `aws_region`, `profile` (optional)
   - **Process**: The server assumes the specified IAM role using AWS STS and then connects to the cluster using those temporary credentials

4. **Basic Authentication:**
   - Requires: `opensearch_url`, `opensearch_username`, `opensearch_password`

5. **Mutual TLS (mTLS):**
   - Optional: `opensearch_ca_cert_path`, `opensearch_client_cert_path`, `opensearch_client_key_path`
   - `opensearch_client_cert_path` and `opensearch_client_key_path` must be configured together
   - Adds TLS client certificates for OpenSearch connections and can be combined with the auth methods above

6. **AWS Credentials Authentication:**
   - Requires: `opensearch_url`, `profile` (optional)
   - Uses AWS credentials from the specified profile or default credentials

### AWS Profile Support

You can specify an AWS profile to use for authentication in both modes:

#### Single Mode
```bash
# Using environment variable
export AWS_PROFILE="my-aws-profile"
python -m mcp_server_opensearch

# Using command line argument
python -m mcp_server_opensearch --profile my-aws-profile
```

#### Multi Mode
```bash
# Profile specified in config file (recommended)
python -m mcp_server_opensearch --mode multi --config clusters.yml

# Profile as fallback if not in config file
export AWS_PROFILE="my-aws-profile"
python -m mcp_server_opensearch --mode multi --config clusters.yml
```

## Running the Server

### Single Mode
```bash
# Stdio Server
python -m mcp_server_opensearch

# Streaming Server (SSE/HTTP streaming)
python -m mcp_server_opensearch --transport stream

# With AWS Profile
python -m mcp_server_opensearch --profile my-aws-profile

# Streaming Server with outbound mTLS
OPENSEARCH_URL="https://private-opensearch.example.com:9200" \
OPENSEARCH_USERNAME="admin" \
OPENSEARCH_PASSWORD="password" \
OPENSEARCH_CA_CERT_PATH="/path/to/ca.crt" \
OPENSEARCH_CLIENT_CERT_PATH="/path/to/tls.crt" \
OPENSEARCH_CLIENT_KEY_PATH="/path/to/tls.key" \
python -m mcp_server_opensearch --transport stream
```

### Multi Mode
```bash
# Stdio Server with config file
python -m mcp_server_opensearch --mode multi --config config.yml

# Streaming Server with config file
python -m mcp_server_opensearch --mode multi --config config.yml --transport stream

# With AWS Profile (fallback if not in config)
python -m mcp_server_opensearch --mode multi --config config.yml --profile my-aws-profile

# Fallback to single mode behavior (no config file)
python -m mcp_server_opensearch --mode multi
```



## Command Line Parameters

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `--transport` | string | `stdio` | Transport type: `stdio` or `stream` |
| `--host` | string | `127.0.0.1` | Host to bind to (streaming only). Pass `0.0.0.0` to expose on all interfaces; the listener has no built-in auth, so front it with an authenticating proxy or restrict access via network controls. |
| `--port` | integer | `9900` | Port to listen on (streaming only) |
| `--mode` | string | `single` | Server mode: `single` or `multi` |
| `--profile` | string | `''` | AWS profile to use for OpenSearch connection |
| `--config` | string | `''` | Path to a YAML configuration file |
| `--log-format` | string | `text` | Log output format: `text` (human-readable) or `json` (structured) |

## Environment Variables

### Connection & Authentication Variables

`OPENSEARCH_URL` (and each cluster’s `opensearch_url` in multi-cluster YAML) must include a scheme (`http://` or `https://`). The TCP port used is determined as follows:

| Example URL | Port in the URL? | TCP port used |
|---------------|------------------|---------------|
| `https://cluster.example.com` | Omitted | **443** (HTTPS default) |
| `http://cluster.example.com` | Omitted | **80** (HTTP default) |
| `https://cluster.example.com:9200` | Set to `9200` | **9200** |
| `http://localhost:9200` | Set to `9200` | **9200** |
| `https://cluster.example.com:9443` | Set to `9443` (or any other value) | **Same as in the URL** |

If the port is omitted, this server inserts the usual HTTP(S) default so traffic does not fall back to the OpenSearch Python client’s implicit **9200** (Elasticsearch-style default when no port appears in the string). For a typical local OpenSearch process listening on 9200, set the URL to `http://localhost:9200` (or another host) **with `:9200` explicitly**.

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `OPENSEARCH_URL` | Yes* | `''` | OpenSearch cluster endpoint URL |
| `OPENSEARCH_USERNAME` | No | `''` | Username for basic authentication |
| `OPENSEARCH_PASSWORD` | No | `''` | Password for basic authentication |
| `AWS_IAM_ARN` | No | `''` | IAM role ARN for role-based authentication |
| `AWS_REGION` | No | `''` | AWS region for the OpenSearch cluster |
| `AWS_ACCESS_KEY_ID` | No | `''` | AWS access key ID |
| `AWS_SECRET_ACCESS_KEY` | No | `''` | AWS secret access key |
| `AWS_SESSION_TOKEN` | No | `''` | AWS session token |
| `AWS_PROFILE` | No | `''` | AWS profile name |
| `AWS_OPENSEARCH_SERVERLESS` | No | `''` | Set to `"true"` for OpenSearch Serverless |
| `OPENSEARCH_NO_AUTH` | No | `''` | Set to `"true"` to connect without authentication |
| `OPENSEARCH_HEADER_AUTH` | No | `''` | Set to `"true"` to enable header-based authentication (headers take priority over env vars) |
| `OPENSEARCH_TIMEOUT` | No | `''` | Connection timeout in seconds for OpenSearch operations |
| `OPENSEARCH_QUERY_TIMEOUT` | No | `''` | Server-side query timeout passed as `cancel_after_time_interval` to search requests (e.g., `"10s"`). Cancels long-running queries after the specified duration. |
| `MCP_OAUTH_ENABLED` | No | `''` | Set to `"true"` to require OAuth bearer tokens on streaming MCP endpoints, or to turn on the browser login over stdio |
| `MCP_OAUTH_ISSUER_URL` | Required when OAuth is enabled | `''` | OAuth/OIDC issuer URL that issues tokens for this MCP resource |
| `MCP_OAUTH_RESOURCE_URL` | Required when OAuth is enabled | `''` | External MCP URL used for resource metadata and the default token audience |
| `MCP_OAUTH_JWKS_URL` | Required when OAuth is enabled | `''` | Explicit JWKS endpoint used to verify bearer token signatures |
| `MCP_OAUTH_TOKEN_URL` | Required when OAuth is enabled | `''` | RFC 8693 token exchange endpoint |
| `MCP_OAUTH_CLIENT_ID` | Required when OAuth is enabled | `''` | Confidential client authorized to exchange tokens (stdio: the login client, usually public) |
| `MCP_OAUTH_CLIENT_SECRET` | Required when OAuth is enabled (stdio: only with a confidential client or the exchange) | `''` | Client secret for `client_secret_basic` authentication |
| `MCP_OAUTH_OPENSEARCH_AUDIENCE` | Required when OAuth is enabled (stdio: optional, turns on the exchange) | `''` | Downstream token audience; must differ from the MCP audience |
| `MCP_OAUTH_OPENSEARCH_SCOPES` | No | `''` | Optional space-separated scopes requested during exchange |
| `MCP_OAUTH_REQUIRED_SCOPES` | No | `''` | Space- or comma-separated scopes required for MCP access |
| `MCP_OAUTH_AUDIENCE` | No | `MCP_OAUTH_RESOURCE_URL` | Required token audience; override only with an audience identifying this MCP server |
| `MCP_OAUTH_ALGORITHMS` | No | `RS256` | Space- or comma-separated allowlist of asymmetric JWT signing algorithms |
| `MCP_OAUTH_AUTHORIZATION_URL` | Required for the stdio browser login | `''` | Provider authorization endpoint |
| `MCP_OAUTH_REDIRECT_URI` | No (stdio) | `http://127.0.0.1:9900/oauth/callback` | `http` redirect URI on a loopback IP address (`127.0.0.1` or `[::1]`, not `localhost`) with an explicit port; the login listens on it, and it must be registered at the provider |
| `MCP_OAUTH_LOGIN_SCOPES` | No (stdio) | `openid` | Scopes requested at login. Some providers return a refresh token only with `offline_access` |
| `MCP_OAUTH_TOKEN_FILE` | No (stdio) | `~/.opensearch-mcp/oauth-login.json` | File holding the provider tokens, mode `0600`. A folder the server creates for it is `0700`; an existing folder is left as it is, with a warning at startup if other users can open it. On Windows the file inherits the folder's permissions, so keep it under your user profile. Delete the file to log out |

### SSL & Security Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `OPENSEARCH_SSL_VERIFY` | No | `"true"` | Control SSL certificate verification (`"true"` or `"false"`) |
| `OPENSEARCH_SSRF_GUARD` | No | `''` | Set to `"true"` to restrict caller-supplied `opensearch_url` values to public HTTPS addresses. See [Restricting caller-supplied URLs](#restricting-caller-supplied-urls) |
| `OPENSEARCH_ALLOW_AMBIENT_AWS_FALLBACK` | No | `''` | Set to `"true"` to let a caller-supplied `opensearch_url` be signed with the server's own AWS credentials. AWS only; never shares basic auth, bearer tokens, or mTLS certs. See [Sharing the server's AWS credentials](#sharing-the-servers-aws-credentials) |
| `OPENSEARCH_CA_CERT_PATH` | No | `''` | Path to the CA certificate bundle used to verify the OpenSearch server |
| `OPENSEARCH_CLIENT_CERT_PATH` | No | `''` | Path to the client certificate used for OpenSearch mTLS |
| `OPENSEARCH_CLIENT_KEY_PATH` | No | `''` | Path to the client private key used for OpenSearch mTLS |

### Response Size Control Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `OPENSEARCH_MAX_RESPONSE_SIZE` | No | `10485760` (10MB) | Maximum response size in bytes to prevent memory exhaustion from large responses |

### Tool Filtering Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `OPENSEARCH_ENABLED_TOOLS` | No | `''` | Comma-separated list of enabled tool names |
| `OPENSEARCH_DISABLED_TOOLS` | No | `''` | Comma-separated list of disabled tool names |
| `OPENSEARCH_TOOL_CATEGORIES` | No | `''` | JSON string defining tool categories |
| `OPENSEARCH_ENABLED_CATEGORIES` | No | `''` | Comma-separated list of enabled category names |
| `OPENSEARCH_DISABLED_CATEGORIES` | No | `''` | Comma-separated list of disabled category names |
| `OPENSEARCH_ENABLED_TOOLS_REGEX` | No | `''` | Comma-separated list of regex patterns for enabled tools |
| `OPENSEARCH_DISABLED_TOOLS_REGEX` | No | `''` | Comma-separated list of regex patterns for disabled tools |
| `OPENSEARCH_SETTINGS_ALLOW_WRITE` | No | `"true"` | Enable/disable write operations (`"true"` or `"false"`) |
| `OPENSEARCH_SETTINGS_ALLOW_WRITE_CATEGORIES` | No | `''` | Comma-separated list of categories that allow write operations |

### Agentic Memory Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `OPENSEARCH_MEMORY_CONTAINER_ID` | No | `''` | Memory container ID for agentic memory tools. When set, `memory_container_id` is pre-filled in all tool calls. Enable the tools via the `agentic_memory` category. See [Agentic Memory Tools](MEMORY.md#agentic-memory-tools) for setup. Config file `agentic_memory.memory_container_id` takes precedence over this variable. |

### Logging & Monitoring Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `OPENSEARCH_MEMORY_MONITOR_INTERVAL` | No | `60` | Interval in seconds between memory usage snapshots (only active with `--log-format json`) |

*Required in single mode or when not using multi-mode config file

## Multi-Mode Cluster Configuration

When using multi-mode, each cluster in your YAML configuration file accepts the following parameters:

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `opensearch_url` | string | Yes | OpenSearch cluster endpoint URL |
| `opensearch_username` | string | No* | Username for basic authentication |
| `opensearch_password` | string | No* | Password for basic authentication |
| `iam_arn` | string | No* | IAM role ARN for role-based authentication |
| `aws_region` | string | No* | AWS region for the OpenSearch cluster |
| `profile` | string | No | AWS profile name |
| `is_serverless` | boolean | No | Set to `true` for OpenSearch Serverless |
| `opensearch_no_auth` | boolean | No | Set to `true` to connect without authentication |
| `opensearch_header_auth` | boolean | No | Set to `true` to enable header-based authentication (headers take priority over config values) |
| `opensearch_ca_cert_path` | string | No | Path to the CA certificate bundle used to verify the OpenSearch server |
| `opensearch_client_cert_path` | string | No | Path to the client certificate used for OpenSearch mTLS |
| `opensearch_client_key_path` | string | No | Path to the client private key used for OpenSearch mTLS |
| `timeout` | integer | No | Connection timeout in seconds for OpenSearch operations |
| `max_response_size` | integer | No | Maximum response size in bytes (defaults to 10MB if not specified) |

*Required for respective authentication method (basic auth, IAM role, or AWS credentials)

### Authentication Method Requirements

| Authentication Method | Required Parameters | Optional Parameters |
|----------------------|-------------------|-------------------|
| **No Authentication** | `opensearch_url` | `opensearch_no_auth: true` |
| **Header-Based Authentication** | `opensearch_header_auth: true`, Required from header/config/env: `opensearch_url`, `aws-region`, `aws-access-key-id`, `aws-secret-access-key` | `aws-session-token`, `aws-service-name` |
| **IAM Role Authentication** | `opensearch_url`, `iam_arn`, `aws_region` | `profile` |
| **Basic Authentication** | `opensearch_url`, `opensearch_username`, `opensearch_password` | `profile` |
| **Mutual TLS (mTLS)** | `opensearch_client_cert_path`, `opensearch_client_key_path` | `opensearch_ca_cert_path` |
| **AWS Credentials Authentication** | `opensearch_url` | `aws_region`, `profile` |
| **OpenSearch Serverless** | `opensearch_url`, `aws_region` | `profile`, `is_serverless: true` |

## Tool Filter

OpenSearch MCP server supports tool filtering to enable or disable specific tools by name, category, or operation type. You can configure filtering using either a YAML configuration file or environment variables.

Tool filtering applies the same way in single mode and multi mode, so with no filter configured only `core_tools` are enabled in both. In multi mode, `ListClustersTool` is always enabled, and in multi mode with a YAML cluster config the filters must be set in that config file, because environment variables are ignored when a config file is used.

### Configuration Methods

1. YAML Configuration File

Create a YAML file with your tool filtering configuration:
```yaml
# Define custom tool categories
tool_category:
  <category_name>:
    - <tool_name>

# Configure tool filters
tool_filters:
  enabled_tools:
    - <tool_name_to_enable>
  disabled_tools:
    - <tool_name_to_disable>
  enabled_categories:
    - <category_name_to_enable>
  disabled_categories:
    - <category_name_to_disable>
  enable_tools_regex:
    - <regex_pattern_to_enable>  # (e.g., search.*)
  disabled_tools_regex:
    - <regex_pattern_to_disable>
  settings:
    allow_write: true  # Enable/disable write-only operations
    allow_write_categories:  # Categories that allow write operations
      - <category_name_to_allow_write>
```

To use your configuration file, start the server with the `--config` flag:

```bash
# Run stdio server with tool filter config file
python -m mcp_server_opensearch --config path/to/config.yml

# Run Streaming server with tool filter config file
python -m mcp_server_opensearch --transport stream --config path/to/config.yml
```

2. Environment Variables

Set environment variables for tool filtering:
```bash
# Tool Categories
export OPENSEARCH_TOOL_CATEGORIES='{"<name_of_category>":["<tool_name>","<tool_name>"]}'

# Enable/Disable Specific Tools
export OPENSEARCH_ENABLED_TOOLS="<tool_name>"
export OPENSEARCH_DISABLED_TOOLS="<tool_name>"

# Enable/Disable Categories
export OPENSEARCH_ENABLED_CATEGORIES="<category_name>"
export OPENSEARCH_DISABLED_CATEGORIES="<category_name>"

# Regex Pattern
export OPENSEARCH_ENABLED_TOOLS_REGEX="<regex_pattern>"
export OPENSEARCH_DISABLED_TOOLS_REGEX="<regex_pattern>"

# Operation Settings
export OPENSEARCH_SETTINGS_ALLOW_WRITE=true
export OPENSEARCH_SETTINGS_ALLOW_WRITE_CATEGORIES="<category_name>,<category_name>"
```

### Per-Category Write Permissions

Categories listed in `allow_write_categories` allow write operations. Tools not in the listed categories remain blocked.

**YAML Configuration:**
```yaml
tool_filters:
  enabled_categories:
    - <category_name>
  settings:
    allow_write: false
    allow_write_categories:
      - <category_name>
```

**Environment Variables:**
```bash
export OPENSEARCH_SETTINGS_ALLOW_WRITE=false
export OPENSEARCH_SETTINGS_ALLOW_WRITE_CATEGORIES="<category_name>"
export OPENSEARCH_ENABLED_CATEGORIES="<category_name>"
```

**Note:** `allow_write_categories` only takes effect when `allow_write` is `false`. It selectively enables write operations for the specified categories while keeping all other tools read-only.

### Important Notes
- Tool names are case-insensitive
- All configuration fields are optional
- Disabled filters have higher priority: If a tool is both enabled and disabled, it will be disabled
- When both config file and environment variables are provided, the config file will be prioritized
- Tool filtering applies in both single mode and multi mode. In multi mode, `ListClustersTool` is always enabled

### Built-in Categories

The following categories are available out of the box. Only `core_tools` (and `memory` when memory tools are registered) is enabled by default; all others must be explicitly enabled.

| Category | Tools | Default |
|----------|-------|---------|
| `core_tools` | ListIndexTool, IndexMappingTool, SearchIndexTool, GetShardsTool, ClusterHealthTool, CountTool, ExplainTool, MsearchTool, GenericOpenSearchApiTool | Enabled |
| `memory` | SaveMemoryTool, SearchMemoryTool, DeleteMemoryTool | Auto-enabled when registered |
| `observability` | PPLQueryTool | Disabled |
| `skills` | DataDistributionTool, LogPatternAnalysisTool, MetricChangeAnalysisTool | Disabled |
| `analytics` | All `observability` + `skills` tools (superset) | Disabled |
| `search_relevance` | Search Relevance Workbench tools | Disabled |
| `agentic_memory` | Agentic Memory tools | Disabled |

`analytics` is a convenience category that enables all observability and skills tools at once. You can also enable `observability` or `skills` individually for finer control.

## Tool Customization

OpenSearch MCP server supports tool customization to modify tool display names, descriptions, and other properties. You can customize tools using either a YAML configuration file or runtime parameters.

**Note:** Display names must follow the pattern `^[a-zA-Z0-9_-]+$` (alphanumeric characters, underscores, and hyphens only).

### Configuration Methods

1. **YAML Configuration File**

Create a YAML file with your tool customization settings:
```yaml
tools:
  ListIndexTool:
    display_name: "Index_Manager"
    description: "List and manage OpenSearch indices"
    args:
      index: "Custom description for the 'index' argument in ListIndexTool."
  GetShardsTool:
    description: "Retrieve detailed information about OpenSearch shards"
  SearchIndexTool:
     max_size_limit: 20
```

Use the configuration file when starting the server:
```bash
python -m mcp_server_opensearch --config path/to/config.yml
```

2. **Runtime Parameters**

Customize tools directly via command line arguments:
```bash
python -m mcp_server_opensearch --tool.ListIndexTool.display_name="Index_Manager" --tool.SearchIndexTool.description="Custom search tool" --tool.GetShardsTool.args.index.description="Custom description" --tool.SearchIndexTool.max_size_limit=20
```

### Priority

Configuration file settings have higher priority than runtime parameters. If both are provided, configuration file settings will override the corresponding values in the runtime parameters.

### Important Notes
- Tool customization is available in both single and multi modes
- Only existing tools can be customized; new tools cannot be created
- Changes take effect immediately when the server starts
- Invalid tool names or properties will throw an error

## Response Size Limiting

The OpenSearch MCP server includes built-in response size limiting to prevent memory exhaustion when dealing with large responses from OpenSearch queries. This feature helps maintain server stability and prevents out-of-memory errors.

### How It Works

The server uses a buffered connection that monitors the size of incoming responses. If a response exceeds the configured limit, the connection stops reading additional data and raises a `ResponseSizeExceededError` with a helpful message.

### Configuration

#### Single Mode
Set the `OPENSEARCH_MAX_RESPONSE_SIZE` environment variable:
```bash
export OPENSEARCH_MAX_RESPONSE_SIZE="20971520"  # 20MB limit
```

#### Multi Mode
Configure `max_response_size` per cluster in your YAML configuration:
```yaml
clusters:
  large-cluster:
    opensearch_url: "https://large-cluster.example.com:9200"
    max_response_size: 52428800  # 50MB limit for this cluster
  
  small-cluster:
    opensearch_url: "https://small-cluster.example.com:9200"
    max_response_size: 5242880   # 5MB limit for this cluster
```

### Configuration Priority

The response size limit is determined in the following order (highest to lowest priority):

1. **Cluster-specific configuration** (multi mode only): `max_response_size` in YAML config
2. **Environment variable**: `OPENSEARCH_MAX_RESPONSE_SIZE`
3. **Default value**: 10MB (10,485,760 bytes)

### Default Behavior

- **Default limit**: 10MB (10,485,760 bytes)
- **Invalid values**: If an invalid value is provided (non-numeric, negative, or zero), the server falls back to the default
- **Error handling**: When the limit is exceeded, a clear error message is returned with suggestions for resolution

### Best Practices

- **Set appropriate limits**: Configure limits based on your expected data sizes and available memory
- **Monitor usage**: Large responses may indicate inefficient queries that could be optimized
- **Adjust as needed**: Increase limits for legitimate large data operations, decrease for memory-constrained environments
- **Query optimization**: Consider using pagination, filtering, or field selection to reduce response sizes

### Example Error Message

When the response size limit is exceeded, you'll see an error like:
```
Response size exceeded limit of 10485760 bytes. Stopped reading at 15728640 bytes to prevent memory exhaustion. Consider increasing max_response_size or refining your query to return less data.
```

## Agent Memory

For documentation on both memory systems — Memory Tools (`MEMORY_TOOLS_ENABLED=true`) and Agentic Memory Tools (`agentic_memory` category) — including setup, tool reference, and a side-by-side comparison, see the [Agent Memory Guide](MEMORY.md).

## Structured Logging

The OpenSearch MCP server supports structured JSON logging for monitoring and metrics. When enabled, every log line is a JSON object with fields that can be directly targeted by metric filters in log aggregation platforms such as Amazon CloudWatch, Datadog, Splunk, Grafana Loki, or the ELK stack.

### Enabling Structured Logging

Use the `--log-format json` flag when starting the server:

```bash
# Stdio server with JSON logging
python -m mcp_server_opensearch --log-format json

# Streaming server with JSON logging
python -m mcp_server_opensearch --transport stream --log-format json

# Capture logs to a file for analysis
python -m mcp_server_opensearch --log-format json 2>server.jsonl
```

The default (`--log-format text`) produces the same human-readable output as before and is fully backward-compatible.

### Event Types

The server emits the following structured event types:

| Event Type | When Emitted | Key Fields |
|-----------|-------------|------------|
| `tool_execution` | Every tool invocation | `tool_name`, `status`, `duration_ms` |
| `tool_error` | Tool failure | `tool_name`, `status_code`, `exception_type`, `root_cause` |
| `opensearch_request` | Every HTTP request to OpenSearch | `http_method`, `endpoint`, `status_code`, `duration_ms` |
| `datasource_connection` | Auth/connection failure | `auth_method`, `datasource_type`, `opensearch_url` |
| `memory_snapshot` | Periodically (default: every 60s) | `memory_rss_mb`, `pid` |

### Example Log Events

**Successful tool execution:**
```json
{
  "timestamp": "2026-02-27T19:50:45.687Z",
  "level": "INFO",
  "logger": "mcp_server_opensearch.tool_executor",
  "message": "Tool executed: ListIndexTool (711.81ms)",
  "event_type": "tool_execution",
  "tool_name": "ListIndexTool",
  "status": "success",
  "duration_ms": 711.81,
  "tool_key": "ListIndexTool"
}
```

**Tool error with root cause:**
```json
{
  "timestamp": "2026-02-27T21:02:02.095Z",
  "level": "ERROR",
  "logger": "tools.tool_logging",
  "message": "Tool error: CountTool - executing CountTool (NotFoundError)",
  "event_type": "tool_error",
  "tool_name": "CountTool",
  "exception_type": "NotFoundError",
  "status": "error",
  "status_code": 404,
  "root_cause": "index_not_found_exception"
}
```

### Filtering Log Events

Use `jq` to filter structured events from the log file:

```bash
# Show all structured events
cat server.jsonl | jq 'select(.event_type)'

# Show only tool errors
cat server.jsonl | jq 'select(.event_type == "tool_error")'

# Show failed tool executions
cat server.jsonl | jq 'select(.event_type == "tool_execution" and .status == "error")'

# Show 403 errors
cat server.jsonl | jq 'select(.status_code == 403)'
```

### Memory Monitor

When structured logging is enabled, the server periodically logs process memory usage as `memory_snapshot` events. The interval can be configured via the `OPENSEARCH_MEMORY_MONITOR_INTERVAL` environment variable (default: 60 seconds).

```bash
# Set memory snapshot interval to 30 seconds
export OPENSEARCH_MEMORY_MONITOR_INTERVAL=30
python -m mcp_server_opensearch --log-format json
```

For a complete RFC with detailed field references, metric filter patterns, and integration test results, see [RFC: Structured JSON Logging for Monitoring and Metrics](https://github.com/opensearch-project/opensearch-mcp-server-py/issues/177).

### Client Attribution

When multiple clients share a single MCP server instance, you can identify each client in the structured logs by sending an `X-MCP-Client-Name` HTTP header. The server includes the header value as a `client_name` field in every `tool_execution` log event, enabling per-client metric filtering (e.g., CloudWatch MetricFilter dimensions, Datadog tags, or Grafana label selectors).

**Setup:** Set the header on your HTTP client. For example, with Python's httpx:

```python
import httpx

http_client = httpx.AsyncClient(
    headers={"X-MCP-Client-Name": "my-agent"},
)
```

All MCP requests made through this client will carry the header automatically.

**Example log output:**

```json
{"timestamp": "2026-07-14T20:18:28.004Z", "level": "INFO", "event_type": "tool_execution", "tool_name": "SearchIndexTool", "status": "success", "duration_ms": 142.0, "client_name": "my-agent"}
```

**Behavior:**

- If the header is absent, `client_name` defaults to `"unknown"`.
- The value is sanitized: only alphanumeric characters, hyphens, underscores, and dots are allowed, with a maximum length of 64 characters. Invalid values fall back to `"unknown"`.
- The middleware runs on all HTTP requests regardless of transport (Streamable HTTP `POST /mcp`, SSE `GET /sse`, and `POST /messages/`). Clients that set the header at the HTTP client level include it on every request automatically.

## LangChain Integration

The OpenSearch MCP server can be easily integrated with LangChain using the SSE server transport.

### Prerequisites
1. Install required packages:
```bash
pip install langchain langchain-mcp-adapters langchain-openai
```

2. Set up OpenAI API key:
```bash
export OPENAI_API_KEY="<your-openai-key>"
```

3. Ensure OpenSearch MCP server is running in streaming mode:
```bash
# Single Mode
python -m mcp_server_opensearch --transport stream

# Multi Mode
python -m mcp_server_opensearch --mode multi --config clusters.yml --transport stream
```

### Example Integration Script
```python
import asyncio
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_openai import ChatOpenAI
from langchain.agents import AgentType, initialize_agent

# Initialize LLM (can use any LangChain-compatible LLM)
model = ChatOpenAI(model="gpt-4o")

async def main():
    # Connect to MCP server and create agent
    async with MultiServerMCPClient({
        "opensearch-mcp-server": {
            "transport": "sse",
            "url": "http://localhost:9900/sse",  # SSE server endpoint
            "headers": {
                "Authorization": "Bearer secret-token",
            }
        }
    }) as client:
        tools = client.get_tools()
        agent = initialize_agent(
            tools=tools,
            llm=model,
            agent=AgentType.OPENAI_FUNCTIONS,
            verbose=True,  # Enables detailed output of the agent's thought process
        )

        # Example query
        await agent.ainvoke({"input": "List all indices"})

if __name__ == "__main__":
    asyncio.run(main())
```

### Important Notes
- The script is compatible with any LLM that integrates with LangChain and supports tool calling
- Make sure the OpenSearch MCP server is running before executing the script
- Configure authentication and environment variables as needed
- In multi mode, you can specify which cluster to use in your queries by providing the `opensearch_cluster_name` parameter
- The LLM needs to know the available cluster names from your configuration file to make informed decisions

## Important Notes

- In single mode, the `OPENSEARCH_URL` must be set via environment variables
- In multi mode, the `OPENSEARCH_URL` must be provided in the config file for each cluster
- **Multi Mode Requirement**: LLMs must provide an `opensearch_cluster_name` parameter to specify which cluster to use
- The LLM needs context about available cluster names from your configuration file
