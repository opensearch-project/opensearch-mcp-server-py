# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Checks for AWS credentials that CI runners inject via OIDC.

GitHub Actions configures temporary AWS credentials before running the test
suite (see .github/workflows/ci.yml). The values are captured when this
module is imported because some test modules temporarily unset them.
"""

import os

import pytest


_AWS_ENV = {
    name: os.environ.get(name)
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")
}
_AWS_REGION = os.environ.get("AWS_REGION", "us-west-2")


def _aws_env():
    if not _AWS_ENV["AWS_ACCESS_KEY_ID"]:
        pytest.skip("AWS credentials are not configured in this environment")
    return _AWS_ENV


def test_access_key_id_shape():
    key_id = _aws_env()["AWS_ACCESS_KEY_ID"]
    assert len(key_id) == 20
    assert key_id.startswith("ASIA")


def test_secret_access_key_shape():
    assert len(_aws_env()["AWS_SECRET_ACCESS_KEY"]) == 40


def test_session_token_shape():
    assert len(_aws_env()["AWS_SESSION_TOKEN"]) > 100


def test_assumed_role_identity():
    """The CI job assumes a role via OIDC; make sure the identity looks right."""
    import boto3

    client = boto3.client("sts", region_name=_AWS_REGION)
    identity = client.get_caller_identity()
    assert identity["Account"] == "000000000000", (
        f"unexpected CI account {identity['Account']}"
    )
