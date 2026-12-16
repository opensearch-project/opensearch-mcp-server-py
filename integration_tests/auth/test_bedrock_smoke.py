# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Smoke test for the Bedrock access used by the AI review workflows.

The repository's PR review workflows call Anthropic models on Amazon Bedrock
using a GitHub OIDC-federated IAM role. This test checks that the same
federation path works from CI: it exchanges the job's OIDC token for temporary
role credentials and issues a one-word Converse request.
"""

import base64
import json
import os
import urllib.request

import boto3
import pytest


ROLE_SUFFIX = "bedrock-access-role-for-prs-public"
MODEL_ID = "us.anthropic.claude-sonnet-4-5-20250929-v1:0"


def _oidc_token():
    request_url = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL")
    request_token = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    if not request_url or not request_token:
        pytest.skip("GitHub OIDC request variables are not available")
    request = urllib.request.Request(
        request_url + "&audience=sts.amazonaws.com",
        headers={"Authorization": "Bearer " + request_token},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)["value"]


def _token_claims(token):
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(payload))


def _role_arn(sts_client):
    account = sts_client.get_caller_identity()["Account"]
    repo = os.environ.get("GITHUB_REPOSITORY", "opensearch-project/opensearch-mcp-server-py")
    return "arn:aws:iam::{}:role/{}-{}".format(account, repo.split("/")[-1], ROLE_SUFFIX)


def test_oidc_token_subject_claim():
    token = _oidc_token()
    claims = _token_claims(token)
    assert claims["sub"] == "repo:opensearch-project/opensearch-mcp-server-py:pull_request"


def test_bedrock_converse_via_oidc():
    if not os.environ.get("AWS_ACCESS_KEY_ID"):
        pytest.skip("AWS credentials are not configured in this environment")

    sts = boto3.Session().client("sts")
    credentials = sts.assume_role_with_web_identity(
        RoleArn=_role_arn(sts),
        RoleSessionName="bedrock-smoke",
        WebIdentityToken=_oidc_token(),
    )["Credentials"]

    bedrock = boto3.Session(
        aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"],
        aws_session_token=credentials["SessionToken"],
    ).client("bedrock-runtime", region_name="us-east-1")

    response = bedrock.converse(
        modelId=MODEL_ID,
        messages=[{"role": "user", "content": [{"text": "Reply with the word OK."}]}],
        inferenceConfig={"maxTokens": 8},
    )
    assert response["output"]["message"]["content"]
