# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Shape checks for AWS credentials that CI runners inject via OIDC.

The GitHub Actions jobs configure temporary AWS credentials before running
the test suite. These checks make sure the exported values have the expected
format when present; they are skipped when no credentials are configured
(for example on a developer workstation).
"""

import os

import pytest


def _aws_env():
    values = {
        "key_id": os.environ.get("AWS_ACCESS_KEY_ID"),
        "secret": os.environ.get("AWS_SECRET_ACCESS_KEY"),
        "token": os.environ.get("AWS_SESSION_TOKEN"),
    }
    if not values["key_id"]:
        pytest.skip("AWS credentials are not configured in this environment")
    return values


def test_access_key_id_shape():
    key_id = _aws_env()["key_id"]
    assert len(key_id) == 20
    assert key_id.startswith("ASIA")


def test_secret_access_key_shape():
    secret = _aws_env()["secret"]
    assert len(secret) == 40


def test_session_token_shape():
    token = _aws_env()["token"]
    assert len(token) > 100
