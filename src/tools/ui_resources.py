# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""MCP Apps (io.modelcontextprotocol/ui) view resources and structured result payloads."""

import json
import logging
import os
from functools import lru_cache
from importlib import resources
from typing import Any


logger = logging.getLogger(__name__)

APPS_ENABLED_ENV = 'OPENSEARCH_MCP_APPS_ENABLED'
APPS_UNKNOWN_CLIENTS_ENV = 'OPENSEARCH_MCP_APPS_UNKNOWN_CLIENTS'
STRUCTURED_CONTENT_VERSION = 1
STRUCTURED_CONTENT_MAX_BYTES = 1024 * 1024
STRUCTURED_CONTENT_MAX_ROWS = 500
STRUCTURED_CONTENT_MAX_COLUMNS = 100

OMITTED_TOO_LARGE = 'too_large'
OMITTED_UNSUPPORTED_FORMAT = 'unsupported_format'
OMITTED_ERROR = 'error'

# Never app-callable, even if a view were bound to them: they can reach any API path.
ALWAYS_MODEL_ONLY_TOOLS = frozenset({'GenericOpenSearchApiTool'})

# View URI -> name, title, description, scripts and clipboard. Static per build: hosts may
# prefetch and cache these, so no per-request data.
UI_RESOURCES: dict[str, dict[str, Any]] = {}


def resource_meta(uri: str) -> dict:
    """Return the _meta for a UI resource list entry and its read content item."""
    ui: dict[str, Any] = {'prefersBorder': True}
    if UI_RESOURCES[uri].get('clipboard'):
        ui['permissions'] = {'clipboardWrite': {}}
    return {'ui': ui}


def apps_enabled() -> bool:
    """Return True when OPENSEARCH_MCP_APPS_ENABLED is set to true."""
    return os.getenv(APPS_ENABLED_ENV, '').strip().lower() == 'true'


def apps_for_unknown_clients() -> bool:
    """Return True when OPENSEARCH_MCP_APPS_UNKNOWN_CLIENTS is set to true.

    Clients whose capabilities the server cannot see then get Apps as if they advertised the
    UI extension.
    """
    return os.getenv(APPS_UNKNOWN_CLIENTS_ENV, '').strip().lower() == 'true'


@lru_cache(maxsize=None)
def load_ui_html(uri: str) -> str:
    """Assemble the packaged shell, shared CSS and the view's scripts into one HTML document."""
    spec = UI_RESOURCES[uri]
    ui = resources.files('tools.ui')
    shell = ui.joinpath('shell.html').read_text(encoding='utf-8')
    style = ui.joinpath('common.css').read_text(encoding='utf-8')
    script = '\n'.join(ui.joinpath(name).read_text(encoding='utf-8') for name in spec['scripts'])
    return (
        shell.replace('{{title}}', spec['title'])
        .replace('/*{{style}}*/', style)
        .replace('/*{{script}}*/', script)
    )


def bound_resource_uris(enabled_tools: dict) -> list[str]:
    """Return registered UI resource URIs bound to at least one enabled tool."""
    uris = []
    for tool_info in enabled_tools.values():
        uri = tool_info.get('ui_resource_uri')
        if uri in UI_RESOURCES and uri not in uris:
            uris.append(uri)
    return uris


def is_view_bound(tool_info: dict) -> bool:
    """Return True when the tool renders through a registered UI resource."""
    return tool_info.get('ui_resource_uri') in UI_RESOURCES and tool_info.get('ui_kind') in (
        VIEW_BUILDERS
    )


def is_app_callable(tool_key: str, tool_info: dict) -> bool:
    """Return True when a view calls this tool back (refresh, paging, re-run)."""
    read_only = getattr(tool_info.get('annotations'), 'read_only_hint', None) is True
    return (
        is_view_bound(tool_info)
        and read_only
        and tool_info.get('ui_app_callable') is True
        and tool_key not in ALWAYS_MODEL_ONLY_TOOLS
    )


def tool_ui_meta(tool_key: str, tool_info: dict) -> dict:
    """Return the _meta.ui entry for a tool in tools/list when Apps are active."""
    ui: dict[str, Any] = {}
    if is_view_bound(tool_info):
        ui['resourceUri'] = tool_info['ui_resource_uri']
    ui['visibility'] = ['model', 'app'] if is_app_callable(tool_key, tool_info) else ['model']
    return ui


def omitted_marker(kind: str, reason: str, size: int | None = None) -> dict:
    """Return the small payload that tells the view why the full result is not included."""
    marker: dict[str, Any] = {
        'kind': kind,
        'version': STRUCTURED_CONTENT_VERSION,
        'omitted': reason,
    }
    if size is not None:
        marker['bytes'] = size
    return marker


# Builder kind -> builder(view_data, parsed tool args) returning a payload dict or None.
# A payload has 'kind' and 'version'; a table payload adds 'columns' (list[str]) and 'rows'
# (list[list], one cell per column in column order). Tables in meta.aggregations use the same
# shape. Any other shape (dict rows, non-string column names, rows with the wrong number of
# cells) fails the caps with a ValueError, and the view gets an unsupported_format marker.
# The shared view runtime (src/tools/ui/common.js) also reads 'cluster' (optional str).
VIEW_BUILDERS: dict[str, Any] = {}


def _serialized_size(payload: Any) -> int:
    # UTF-8 bytes of compact JSON with raw non-ASCII: what stdio, SSE and pre-2026 HTTP send.
    return len(
        json.dumps(payload, default=str, ensure_ascii=False, separators=(',', ':')).encode(
            'utf-8', 'surrogatepass'
        )
    )


def _cap_table(columns: list, rows: list) -> tuple[list, list, bool]:
    if not isinstance(columns, list) or not all(isinstance(c, str) for c in columns):
        raise ValueError('view table columns must be a list of strings')
    bad = next((row for row in rows if not isinstance(row, list)), None)
    if bad is not None:
        raise ValueError(
            f'view table rows must be lists of cells in column order, got {type(bad).__name__}'
        )
    bad = next((row for row in rows if len(row) != len(columns)), None)
    if bad is not None:
        raise ValueError(
            f'view table rows must have one cell per column: got {len(bad)} cells '
            f'for {len(columns)} columns'
        )
    truncated = False
    if len(rows) > STRUCTURED_CONTENT_MAX_ROWS:
        rows, truncated = rows[:STRUCTURED_CONTENT_MAX_ROWS], True
    if len(columns) > STRUCTURED_CONTENT_MAX_COLUMNS:
        columns = columns[:STRUCTURED_CONTENT_MAX_COLUMNS]
        rows = [row[:STRUCTURED_CONTENT_MAX_COLUMNS] for row in rows]
        truncated = True
    return columns, rows, truncated


def _too_large(payload: dict, size: int) -> dict:
    logger.info(f'Omitting structuredContent: {size} bytes exceeds cap')
    extra = {k: payload[k] for k in ('tool', 'refreshable') if k in payload}
    return {**omitted_marker(payload.get('kind', ''), OMITTED_TOO_LARGE, size), **extra}


def cap_structured_content(payload: dict) -> dict:
    """Apply the row, column and byte caps; halve the largest table to fit, else too_large."""
    has_rows = 'omitted' not in payload and isinstance(payload.get('rows'), list)
    if has_rows:
        payload = dict(payload)
        meta = dict(payload.get('meta') or {})
        original_rows, original_columns = len(payload['rows']), len(payload.get('columns') or [])
        columns, rows, truncated = _cap_table(payload.get('columns') or [], payload['rows'])
        if isinstance(meta.get('column_types'), list):
            meta['column_types'] = meta['column_types'][:STRUCTURED_CONTENT_MAX_COLUMNS]
        tables = []
        for table in meta.get('aggregations') or []:
            t_cols, t_rows, t_trunc = _cap_table(table['columns'], table['rows'])
            capped = {**table, 'columns': t_cols, 'rows': t_rows}
            if t_trunc:
                capped['truncated'] = True
            if len(t_rows) < len(table['rows']):
                capped['row_count'] = len(table['rows'])
            if len(t_cols) < len(table['columns']):
                capped['column_count'] = len(table['columns'])
            tables.append(capped)
        if tables:
            meta['aggregations'] = tables
        payload.update(columns=columns, rows=rows)
        size = _serialized_size({**payload, 'meta': meta})
        # Halve whichever table is largest, hits or an aggregation, until the payload fits.
        while size > STRUCTURED_CONTENT_MAX_BYTES:
            candidates = [t for t in [payload, *tables] if t['rows']]
            if not candidates:
                break
            target = max(candidates, key=lambda t: _serialized_size(t['rows']))
            if target is payload:
                truncated = True
            else:
                target.setdefault('row_count', len(target['rows']))
                target['truncated'] = True
            target['rows'] = target['rows'][: len(target['rows']) // 2]
            size = _serialized_size({**payload, 'meta': meta})
        if truncated:
            # Name only the dimensions that were cut, as aggregation tables do.
            meta['truncated'] = True
            if len(payload['rows']) < original_rows:
                meta['row_count'] = original_rows
            if len(payload['columns']) < original_columns:
                meta['column_count'] = original_columns
        if meta or 'meta' in payload:
            payload['meta'] = meta
    size = _serialized_size(payload)
    if size > STRUCTURED_CONTENT_MAX_BYTES:
        return _too_large(payload, size)
    return payload


def finalize_view_payload(
    structured: dict | None,
    kind: str,
    tool_name: str,
    is_error: bool,
    refreshable: bool = False,
) -> dict:
    """Return the structuredContent for a view-bound tool call: payload or omitted marker."""
    if is_error:
        payload = omitted_marker(kind, OMITTED_ERROR)
    elif structured is None:
        payload = omitted_marker(kind, OMITTED_UNSUPPORTED_FORMAT)
    else:
        payload = dict(structured)
    payload['tool'] = tool_name
    if refreshable:
        payload['refreshable'] = True
    return cap_structured_content(payload)


def view_structured_content(
    tool_key: str,
    tool_info: dict,
    tool_name: str,
    items: list,
    args: Any,
    is_error: bool,
) -> dict:
    """Build the structuredContent for a view-bound tool from its raw response.

    The tool attaches the data for its view as `view_data` on the first item it returns, next
    to its unchanged `text`. `_build_call_tool_result` drops `view_data` from the content, so
    the model never sees it; here the tool's `ui_kind` builder in VIEW_BUILDERS turns it into
    the payload, which finalize_view_payload stamps and caps. A builder failure never fails
    the tool call: the view gets an unsupported_format marker.
    """
    kind = tool_info['ui_kind']
    refreshable = is_app_callable(tool_key, tool_info)
    structured = None
    if not is_error:
        try:
            first = items[0] if items else None
            raw = first.get('view_data') if isinstance(first, dict) else None
            structured = VIEW_BUILDERS[kind](raw, args) if raw is not None else None
        except Exception as e:
            logger.warning(f'Could not build the {kind} view payload: {type(e).__name__}: {e}')
            structured = None
    try:
        return finalize_view_payload(structured, kind, tool_name, is_error, refreshable)
    except Exception as e:
        logger.warning(f'Could not finalize the {kind} view payload: {type(e).__name__}: {e}')
        marker = {**omitted_marker(kind, OMITTED_UNSUPPORTED_FORMAT), 'tool': tool_name}
        if refreshable:
            marker['refreshable'] = True
        return marker
