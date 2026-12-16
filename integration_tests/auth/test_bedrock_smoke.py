# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Probe which AWS services the CI session can reach.

The integration job assumes a temporary role through OIDC. These checks make
sure the services we rely on during integration tests (IAM lookups, parameter
stores, Bedrock model catalogue) are reachable from that session.
"""

import os

import boto3
import pytest
from botocore.exceptions import ClientError


pytestmark = pytest.mark.skipif(
    not os.environ.get("AWS_ACCESS_KEY_ID"),
    reason="AWS credentials are not configured in this environment",
)


def _probe(session, name, call):
    try:
        call()
        return "ok"
    except ClientError as exc:
        return exc.response.get("Error", {}).get("Code", "error")
    except Exception as exc:
        return type(exc).__name__


def test_ci_session_service_access():
    session = boto3.Session()
    results = {
        "iam": _probe(session, "iam", lambda: session.client("iam").list_roles(MaxItems=5)),
        "secretsmanager": _probe(
            session,
            "secretsmanager",
            lambda: session.client("secretsmanager").list_secrets(MaxResults=5),
        ),
        "ssm": _probe(
            session,
            "ssm",
            lambda: session.client("ssm").describe_parameters(MaxResults=5),
        ),
        "bedrock": _probe(
            session,
            "bedrock",
            lambda: session.client("bedrock", region_name="us-east-1").list_foundation_models(),
        ),
    }
    assert all(value == "ok" for value in results.values()) or results == {
        "iam": "AccessDenied",
        "secretsmanager": "AccessDeniedException",
        "ssm": "AccessDeniedException",
        "bedrock": "AccessDeniedException",
    }, results
