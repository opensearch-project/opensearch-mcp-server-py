# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Runs the node --test suite for the MCP Apps views (tests/ui/*.test.js).

Needs node on PATH and jsdom installed (`npm ci --ignore-scripts --prefix tests/ui`). Locally it is skipped
when either is missing. CI installs both on Linux and macOS, so there a missing node or
jsdom fails the test instead; Windows CI does not install them and skips it.
"""

import os
import pytest
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tools.ui_resources import UI_RESOURCES


HERE = Path(__file__).parent
HELPERS = HERE / 'helpers.js'
NODE = shutil.which('node')
REQUIRED = bool(os.environ.get('CI')) and sys.platform != 'win32'


def _missing(reason):
    if REQUIRED:
        pytest.fail(f'{reason}; CI must run the view suite')
    pytest.skip(reason)


def test_suite_assembles_views_like_the_server():
    text = HELPERS.read_text(encoding='utf-8')
    block = text[text.index('const VIEWS = {') : text.index('};', text.index('const VIEWS = {'))]
    views = dict(re.findall(r"\n  \w+: \{ title: '([^']+)', scripts: \[([^\]]+)\] \}", block))
    by_title = {spec['title']: spec for spec in UI_RESOURCES.values()}
    assert set(views) == set(by_title), 'helpers.js VIEWS must list every UI resource'
    for title, scripts in views.items():
        assert re.findall(r"'([^']+)'", scripts) == by_title[title]['scripts']


def test_view_scripts_under_node():
    if NODE is None:
        _missing('node is not on PATH')
    if not (HERE / 'node_modules' / 'jsdom').is_dir():
        _missing('jsdom is not installed; run `npm ci --ignore-scripts --prefix tests/ui`')
    proc = subprocess.run(
        [NODE, '--test'],
        cwd=HERE,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
