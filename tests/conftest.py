# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

import os
import pytest


TEST_VIEW_URI = 'ui://opensearch/test-rows'


def _test_rows_builder(raw, args):
    if not isinstance(raw, dict) or not isinstance(raw.get('rows'), list):
        return None
    return {
        'kind': 'test_rows',
        'version': 1,
        'cluster': getattr(args, 'opensearch_cluster_name', '') or '',
        'columns': raw['columns'],
        'rows': raw['rows'],
        'meta': {},
    }


@pytest.fixture
def rows_view(monkeypatch):
    """Register a test-only MCP Apps view of kind test_rows over the shared view runtime.

    The server ships no views of its own yet; this stands in for one so its tests do not
    depend on a particular view.
    """
    from tools import ui_resources

    monkeypatch.setitem(
        ui_resources.UI_RESOURCES,
        TEST_VIEW_URI,
        {
            'name': 'opensearch-test-rows',
            'title': 'OpenSearch test rows',
            'description': 'Test view.',
            'scripts': ['common.js', 'table.js'],
            'clipboard': True,
        },
    )
    monkeypatch.setitem(ui_resources.VIEW_BUILDERS, 'test_rows', _test_rows_builder)
    ui_resources.load_ui_html.cache_clear()
    yield TEST_VIEW_URI
    ui_resources.load_ui_html.cache_clear()


def pytest_addoption(parser):
    parser.addoption(
        '--run-evals',
        action='store_true',
        default=False,
        help='Run LLM eval tests that call the Anthropic API (requires ANTHROPIC_API_KEY)',
    )


def pytest_collection_modifyitems(config, items):
    if not config.getoption('--run-evals'):
        skip = pytest.mark.skip(
            reason='LLM eval tests are skipped by default; pass --run-evals to run them'
        )
        for item in items:
            if item.get_closest_marker('eval'):
                item.add_marker(skip)
    elif not os.environ.get('ANTHROPIC_API_KEY'):
        skip = pytest.mark.skip(reason='ANTHROPIC_API_KEY environment variable is not set')
        for item in items:
            if item.get_closest_marker('eval'):
                item.add_marker(skip)
