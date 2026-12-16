# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Smoke test for the Bedrock runtime endpoint used by our eval tooling.

Runs only when AWS credentials are configured (the CI integration job
exports temporary credentials before running the integration suite).
"""

import os

import pytest


pytestmark = pytest.mark.skipif(
    not os.environ.get("AWS_ACCESS_KEY_ID"),
    reason="AWS credentials are not configured in this environment",
)


def test_bedrock_runtime_converse():
    """Check that the Bedrock runtime endpoint accepts the CI session."""
    boto3 = pytest.importorskip("boto3")

    session = boto3.session.Session()
    identity = session.client("sts").get_caller_identity()
    assert identity["Arn"]

    client = session.client("bedrock-runtime", region_name="us-east-1")
    response = client.converse(
        modelId="us.anthropic.claude-sonnet-4-5-20250929-v1:0",
        messages=[{"role": "user", "content": [{"text": "Reply with the word OK."}]}],
        inferenceConfig={"maxTokens": 8},
    )
    assert response["output"]["message"]["content"]
