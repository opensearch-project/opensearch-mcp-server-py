# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

import json
import pytest
import re
from importlib import resources
from tools.tool_annotations import read_only_annotations, write_annotations
from tools.ui_resources import (
    STRUCTURED_CONTENT_MAX_BYTES,
    STRUCTURED_CONTENT_MAX_COLUMNS,
    STRUCTURED_CONTENT_MAX_ROWS,
    UI_RESOURCES,
    apps_enabled,
    apps_for_unknown_clients,
    bound_resource_uris,
    cap_structured_content,
    finalize_view_payload,
    load_ui_html,
    resource_meta,
    tool_ui_meta,
    view_structured_content,
)
from types import SimpleNamespace
from unittest.mock import Mock, patch


# Shared view components: every view loads common.js, then the components it uses.
COMPONENTS = {'common.js', 'table.js'}
# Registered by the rows_view fixture in tests/conftest.py.
TEST_VIEW_URI = 'ui://opensearch/test-rows'


def _rows(n, width=1, value='x'):
    return [[value] * width for _ in range(n)]


def _payload(rows, columns=None, **extra):
    return {
        'kind': 'test_rows',
        'version': 1,
        'columns': columns or ['a'],
        'rows': rows,
        **extra,
    }


class TestFlag:
    @pytest.mark.parametrize(
        'value,expected', [('true', True), ('TRUE', True), ('false', False), ('', False)]
    )
    def test_apps_enabled(self, monkeypatch, value, expected):
        monkeypatch.setenv('OPENSEARCH_MCP_APPS_ENABLED', value)
        assert apps_enabled() is expected

    def test_apps_disabled_by_default(self, monkeypatch):
        monkeypatch.delenv('OPENSEARCH_MCP_APPS_ENABLED', raising=False)
        assert apps_enabled() is False

    @pytest.mark.parametrize(
        'value,expected', [('true', True), (' True ', True), ('1', False), ('', False)]
    )
    def test_apps_for_unknown_clients(self, monkeypatch, value, expected):
        monkeypatch.setenv('OPENSEARCH_MCP_APPS_UNKNOWN_CLIENTS', value)
        assert apps_for_unknown_clients() is expected

    def test_unknown_clients_off_by_default(self, monkeypatch):
        monkeypatch.delenv('OPENSEARCH_MCP_APPS_UNKNOWN_CLIENTS', raising=False)
        assert apps_for_unknown_clients() is False


class TestCaps:
    def test_cap_keeps_small_payload(self):
        payload = _payload([['x'], ['y']], meta={'k': 1})
        assert cap_structured_content(payload) == payload

    def test_cap_truncates_rows_and_columns(self):
        columns = [f'c{i}' for i in range(120)]
        rows = [list(range(120)) for _ in range(600)]
        payload = _payload(rows, columns, meta={'column_types': ['int'] * 120})
        capped = cap_structured_content(payload)
        assert len(capped['rows']) == STRUCTURED_CONTENT_MAX_ROWS
        assert len(capped['columns']) == STRUCTURED_CONTENT_MAX_COLUMNS
        assert all(len(r) == STRUCTURED_CONTENT_MAX_COLUMNS for r in capped['rows'])
        assert capped['meta'] == {
            'column_types': ['int'] * 100,
            'truncated': True,
            'row_count': 600,
            'column_count': 120,
        }
        assert len(payload['rows']) == 600  # input not mutated

    def test_byte_cap_counts_utf8_bytes_of_raw_json(self):
        # 5 x 60,000 CJK characters: 900 KB as UTF-8, 1.8 MB if counted with \u escapes.
        payload = _payload(_rows(5, value='\u4e2d' * 60_000))
        capped = cap_structured_content(payload)
        assert len(capped['rows']) == 5 and 'truncated' not in capped.get('meta', {})
        wire = json.dumps(capped, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        assert 900_000 < len(wire) <= STRUCTURED_CONTENT_MAX_BYTES
        over = _rows(5, value='\u4e2d' * 120_000)  # 1.8 MB as UTF-8
        capped = cap_structured_content({**payload, 'rows': over})
        assert len(capped['rows']) == 2 and capped['meta']['row_count'] == 5

    def test_byte_cap_survives_lone_surrogates(self):
        assert cap_structured_content(_payload([['\ud800x']]))['rows'] == [['\ud800x']]

    def test_byte_cap_halves_rows_until_it_fits(self):
        capped = cap_structured_content(_payload(_rows(10, value='x' * 200_000)))
        assert len(capped['rows']) == 5
        assert capped['meta'] == {'truncated': True, 'row_count': 10}
        assert len(json.dumps(capped)) <= STRUCTURED_CONTENT_MAX_BYTES

    def test_cap_names_only_the_dimension_that_was_cut(self):
        columns = [f'c{i}' for i in range(STRUCTURED_CONTENT_MAX_COLUMNS + 5)]
        capped = cap_structured_content(_payload([list(range(len(columns)))] * 3, columns))
        assert capped['meta'] == {
            'truncated': True,
            'column_count': STRUCTURED_CONTENT_MAX_COLUMNS + 5,
        }
        assert len(capped['rows']) == 3

    def test_byte_cap_can_reach_zero_rows(self):
        capped = cap_structured_content(_payload([['x' * (STRUCTURED_CONTENT_MAX_BYTES + 1)]]))
        assert capped['rows'] == []
        assert capped['meta']['truncated'] is True and capped['meta']['row_count'] == 1

    def test_too_large_only_when_zero_rows_still_exceed(self):
        payload = _payload(
            [['small']],
            meta={'index': 'i' * (STRUCTURED_CONTENT_MAX_BYTES + 1)},
            tool='SearchIndexTool',
            refreshable=True,
        )
        marker = cap_structured_content(payload)
        assert marker['omitted'] == 'too_large'
        assert marker['bytes'] > STRUCTURED_CONTENT_MAX_BYTES
        assert {k: marker[k] for k in ('tool', 'refreshable')} == {
            'tool': 'SearchIndexTool',
            'refreshable': True,
        }
        assert 'rows' not in marker

    def test_too_large_payload_without_rows(self):
        payload = {'kind': 'tree', 'version': 1, 'tree': 'x' * (STRUCTURED_CONTENT_MAX_BYTES + 1)}
        assert cap_structured_content(payload)['omitted'] == 'too_large'

    def test_cap_truncates_extra_tables(self):
        tables = [{'name': 'big', 'columns': ['key', 'doc_count'], 'rows': [['k', 1]] * 501}]
        capped = cap_structured_content(_payload([['x']], meta={'aggregations': tables}))
        table = capped['meta']['aggregations'][0]
        assert len(table['rows']) == 500 and table['truncated'] is True
        assert table['row_count'] == 501
        assert 'truncated' not in capped['meta']

    def test_cap_reports_only_columns_when_only_columns_are_cut(self):
        columns = [f'c{i}' for i in range(STRUCTURED_CONTENT_MAX_COLUMNS + 1)]
        tables = [{'name': 'wide', 'columns': columns, 'rows': [list(range(len(columns)))] * 3}]
        table = cap_structured_content(_payload([['x']], meta={'aggregations': tables}))['meta'][
            'aggregations'
        ][0]
        assert table['truncated'] is True and 'row_count' not in table
        assert table['column_count'] == STRUCTURED_CONTENT_MAX_COLUMNS + 1
        assert len(table['columns']) == STRUCTURED_CONTENT_MAX_COLUMNS and len(table['rows']) == 3

    @pytest.mark.parametrize('width', [2, STRUCTURED_CONTENT_MAX_COLUMNS + 1])
    def test_dict_rows_fail_with_a_clear_error(self, width):
        columns = [f'c{i}' for i in range(width)]
        rows = [dict.fromkeys(columns, 1)]
        with pytest.raises(
            ValueError, match='rows must be lists of cells in column order, got dict'
        ):
            cap_structured_content(_payload(rows, columns))
        tables = [{'name': 't', 'columns': columns, 'rows': rows}]
        with pytest.raises(ValueError, match='got dict'):
            cap_structured_content(_payload([['x']], meta={'aggregations': tables}))

    @pytest.mark.parametrize(
        'columns,rows,message',
        [
            (['a', 'b'], [['x', 'y'], ['x']], 'got 1 cells for 2 columns'),
            (['a'], [['x', 'y']], 'got 2 cells for 1 columns'),
            (['a', 1], [['x', 'y']], 'columns must be a list of strings'),
            ('ab', [['x', 'y']], 'columns must be a list of strings'),
        ],
    )
    def test_table_shape_errors_are_clear(self, columns, rows, message):
        with pytest.raises(ValueError, match=message):
            cap_structured_content(_payload(rows, columns))
        tables = [{'name': 't', 'columns': columns, 'rows': rows}]
        with pytest.raises(ValueError, match=message):
            cap_structured_content(_payload([['x']], meta={'aggregations': tables}))

    def test_byte_cap_halves_the_largest_table(self):
        tables = [
            {'name': 'small', 'columns': ['key', 'doc_count'], 'rows': [['a', 1]]},
            {'name': 'big', 'columns': ['key', 'doc_count'], 'rows': [['x' * 300_000, 1]] * 8},
        ]
        payload = _payload([['x'], ['y']], meta={'aggregations': tables})
        capped = cap_structured_content(payload)
        small, big = capped['meta']['aggregations']
        assert 'omitted' not in capped
        assert capped['rows'] == payload['rows'] and 'truncated' not in capped['meta']
        assert small == {'name': 'small', 'columns': ['key', 'doc_count'], 'rows': [['a', 1]]}
        assert len(big['rows']) == 2 and big['truncated'] is True and big['row_count'] == 8
        assert len(json.dumps(capped)) <= STRUCTURED_CONTENT_MAX_BYTES

    def test_byte_cap_halves_main_and_extra_tables_by_size(self):
        tables = [{'name': 'g', 'columns': ['k'], 'rows': [['g' * 200_000]] * 4}]
        payload = _payload([['h' * 200_000]] * 4, meta={'aggregations': tables})
        capped = cap_structured_content(payload)
        assert len(capped['rows']) + len(capped['meta']['aggregations'][0]['rows']) <= 5
        assert capped['rows'] and capped['meta']['aggregations'][0]['rows']
        assert capped['meta']['truncated'] is True
        assert len(json.dumps(capped)) <= STRUCTURED_CONTENT_MAX_BYTES


def _info(kind='test_rows', **extra):
    return {
        'ui_resource_uri': TEST_VIEW_URI,
        'ui_kind': kind,
        'annotations': read_only_annotations('t'),
        **extra,
    }


class TestViewPayload:
    def test_finalize_adds_tool_and_refreshable(self):
        payload = finalize_view_payload(_payload([[1]]), 'test_rows', 'Rows', False, True)
        assert payload['tool'] == 'Rows'
        assert payload['refreshable'] is True
        assert payload['rows'] == [[1]]

    @pytest.mark.parametrize(
        'structured,is_error,reason',
        [
            (None, False, 'unsupported_format'),
            (None, True, 'error'),
            ({'rows': []}, True, 'error'),
        ],
    )
    def test_finalize_markers(self, structured, is_error, reason):
        payload = finalize_view_payload(structured, 'test_rows', 'Rows', is_error)
        assert payload == {'kind': 'test_rows', 'version': 1, 'omitted': reason, 'tool': 'Rows'}

    def test_view_structured_content_builds_from_view_data(self, rows_view):
        items = [{'type': 'text', 'text': 't', 'view_data': {'columns': ['n'], 'rows': [[7]]}}]
        args = SimpleNamespace(opensearch_cluster_name='c1')
        sc = view_structured_content(
            'RowsTool', _info(ui_app_callable=True), 'Rows', items, args, False
        )
        assert sc == {
            'kind': 'test_rows',
            'version': 1,
            'cluster': 'c1',
            'columns': ['n'],
            'rows': [[7]],
            'meta': {},
            'tool': 'Rows',
            'refreshable': True,
        }

    def test_view_structured_content_without_view_data(self, rows_view):
        sc = view_structured_content(
            'X', _info(), 'X', [{'type': 'text', 'text': 't'}], None, False
        )
        assert sc['omitted'] == 'unsupported_format' and 'refreshable' not in sc

    def test_view_structured_content_builder_failure(self, rows_view):
        items = [{'type': 'text', 'text': 't', 'view_data': {'rows': []}}]
        broken = Mock(side_effect=TypeError('bad'))
        with patch.dict('tools.ui_resources.VIEW_BUILDERS', {'test_rows': broken}):
            sc = view_structured_content('X', _info(), 'X', items, None, False)
        assert sc == {
            'kind': 'test_rows',
            'version': 1,
            'omitted': 'unsupported_format',
            'tool': 'X',
        }

    def test_dict_rows_become_unsupported_format_with_a_clear_warning(self, rows_view, caplog):
        columns = [f'c{i}' for i in range(STRUCTURED_CONTENT_MAX_COLUMNS + 1)]
        view_data = {'columns': columns, 'rows': [dict.fromkeys(columns, 1)]}
        items = [{'type': 'text', 'text': 't', 'view_data': view_data}]
        sc = view_structured_content('X', _info(), 'X', items, None, False)
        assert sc == {
            'kind': 'test_rows',
            'version': 1,
            'omitted': 'unsupported_format',
            'tool': 'X',
        }
        assert 'ValueError: view table rows must be lists of cells in column order' in caplog.text

    def test_dict_rows_marker_keeps_refreshable(self, rows_view):
        view_data = {'columns': ['a'], 'rows': [{'a': 1}]}
        items = [{'type': 'text', 'text': 't', 'view_data': view_data}]
        sc = view_structured_content('X', _info(ui_app_callable=True), 'X', items, None, False)
        assert sc['omitted'] == 'unsupported_format' and sc['refreshable'] is True

    def test_view_structured_content_finalize_failure(self, rows_view):
        with patch('tools.ui_resources.finalize_view_payload', side_effect=RuntimeError('boom')):
            sc = view_structured_content('X', _info(), 'X', [], None, False)
        assert sc == {
            'kind': 'test_rows',
            'version': 1,
            'omitted': 'unsupported_format',
            'tool': 'X',
        }


class TestToolVisibility:
    def test_view_bound_read_tool_is_app_visible_only_when_app_callable(self, rows_view):
        assert tool_ui_meta('RowsTool', _info(ui_app_callable=True)) == {
            'resourceUri': rows_view,
            'visibility': ['model', 'app'],
        }
        assert tool_ui_meta('RowsTool', _info()) == {
            'resourceUri': rows_view,
            'visibility': ['model'],
        }

    def test_write_unbound_and_generic_tools_stay_model_only(self, rows_view):
        write = _info(
            ui_app_callable=True,
            annotations=write_annotations('w', destructive=False, idempotent=False),
        )
        assert tool_ui_meta('W', write)['visibility'] == ['model']
        assert tool_ui_meta('GenericOpenSearchApiTool', _info(ui_app_callable=True)) == {
            'resourceUri': rows_view,
            'visibility': ['model'],
        }
        assert tool_ui_meta('Plain', {'ui_app_callable': True}) == {'visibility': ['model']}
        unknown = _info(ui_resource_uri='ui://unknown/view', ui_app_callable=True)
        assert tool_ui_meta('U', unknown) == {'visibility': ['model']}
        assert tool_ui_meta('K', _info(kind='no_builder', ui_app_callable=True)) == {
            'visibility': ['model']
        }

    def test_registry_binds_no_views_yet(self):
        from tools.tools import TOOL_REGISTRY

        assert not any(v.get('ui_resource_uri') for v in TOOL_REGISTRY.values())


class TestRegistry:
    SINKS = (
        r'innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\s*\(|new\s+Function\s*\('
        r'|setTimeout\s*\(\s*[\'"]|setInterval\s*\(\s*[\'"]'
    )

    def test_runtime_assembles_and_is_self_contained(self, rows_view):
        html = load_ui_html(rows_view)
        assert html.startswith('<!DOCTYPE html>')
        assert '{{' not in html
        assert '<title>OpenSearch test rows</title>' in html
        assert 'ui/initialize' in html and 'function buildDataSection(' in html
        assert '<script src' not in html and '<link' not in html
        assert '@import' not in html and 'url(' not in html
        assert 'fetch(' not in html and 'XMLHttpRequest' not in html
        assert 'WebSocket' not in html and 'EventSource' not in html
        urls = re.findall(r'https?://[^\s\'"]*', html)
        assert urls == ['http://www.w3.org/2000/svg']  # SVG namespace, not a load
        assert html.count('</script>') == 1  # no script text can close the inline script early

    @pytest.mark.parametrize(
        'name',
        sorted(
            p.name
            for p in resources.files('tools.ui').iterdir()
            if p.name.endswith(('.html', '.js', '.css'))
        ),
    )
    def test_view_files_have_no_html_injection_sinks(self, name):
        text = resources.files('tools.ui').joinpath(name).read_text(encoding='utf-8')
        sinks = re.findall(self.SINKS, text)
        assert sinks == [], f'{name} uses {sinks}; build DOM nodes and set textContent instead'

    def test_every_ui_file_is_a_component_or_used_by_a_view(self):
        files = {
            p.name
            for p in resources.files('tools.ui').iterdir()
            if p.name.endswith(('.html', '.js', '.css'))
        }
        used = {'shell.html', 'common.css', *COMPONENTS}
        for spec in UI_RESOURCES.values():
            used.update(spec['scripts'])
        assert files == used

    def test_resource_meta(self, rows_view, monkeypatch):
        clip = {'ui': {'prefersBorder': True, 'permissions': {'clipboardWrite': {}}}}
        assert resource_meta(rows_view) == clip
        monkeypatch.setitem(UI_RESOURCES[rows_view], 'clipboard', False)
        assert resource_meta(rows_view) == {'ui': {'prefersBorder': True}}

    def test_bound_resource_uris_only_for_enabled_tools(self, rows_view):
        tools = {
            'A': {'ui_resource_uri': rows_view},
            'B': {'ui_resource_uri': rows_view},
            'C': {},
            'D': {'ui_resource_uri': 'ui://unknown/view'},
        }
        assert bound_resource_uris(tools) == [rows_view]
        assert bound_resource_uris({'C': {}}) == []
