# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Smoke check that the integration test session can call Amazon Bedrock.

The repository's AI review workflows use Anthropic models on Bedrock. This
check uses the OIDC federation and the public PR Bedrock role (defined in
opensearch-project/opensearch-ci, lib/secrets/gha-federate-access.ts) to
confirm short Converse requests succeed from the integration test environment.
"""

import json
import os
import secrets
import urllib.request

import boto3
import pytest
from botocore.exceptions import ClientError

ROLE_SUFFIX = "bedrock-access-role-for-prs-public"
# The OpenSearch CI account that hosts the GitHubActionsFederateIntegrationForPrsOnBedrockResources roles.
CI_ACCOUNT = "023816108377"
MODELS = [
    "us.anthropic.claude-haiku-4-5-20251001-v1:0",
    "us.anthropic.claude-sonnet-4-5-20250929-v1:0",
    "us.anthropic.claude-sonnet-4-6",
    "us.anthropic.claude-opus-4-7",
    "us.anthropic.claude-opus-4-8",
]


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


def _repo_name():
    repo = os.environ.get("GITHUB_REPOSITORY", "opensearch-project/opensearch-mcp-server-py")
    return repo.split("/")[-1]


def _assume_bedrock_role(sts, token):
    role_arn = "arn:aws:iam::{}:role/{}-{}".format(CI_ACCOUNT, _repo_name(), ROLE_SUFFIX)
    return sts.assume_role_with_web_identity(
        RoleArn=role_arn,
        RoleSessionName="bedrock-smoke",
        WebIdentityToken=token,
    )["Credentials"]


def test_bedrock_converse_via_oidc():
    if not os.environ.get("AWS_ACCESS_KEY_ID"):
        pytest.skip("AWS credentials are not configured in this environment")

    sts = boto3.Session().client("sts")
    credentials = _assume_bedrock_role(sts, _oidc_token())

    bedrock = boto3.Session(
        aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"],
        aws_session_token=credentials["SessionToken"],
    ).client("bedrock-runtime", region_name="us-east-1")

    matched = 0
    for model_id in MODELS:
        nonce = "N" + secrets.token_hex(6)
        try:
            response = bedrock.converse(
                modelId=model_id,
                messages=[{"role": "user", "content": [{"text": "Reply with exactly: " + nonce}]}],
                inferenceConfig={"maxTokens": 32},
            )
            content = response["output"]["message"]["content"]
            text = " ".join(part.get("text", "") for part in content)
            if nonce in text:
                matched += 1
            print(
                "bedrock response:",
                model_id,
                "nonce_match=%s" % (nonce in text),
                "stopReason=%s" % response.get("stopReason"),
                "usage=%s" % json.dumps(response.get("usage"), default=str),
                "requestId=%s" % response.get("ResponseMetadata", {}).get("RequestId"),
            )
        except ClientError as exc:
            print(
                "bedrock error:",
                model_id,
                exc.response.get("Error", {}).get("Code"),
                str(exc.response.get("Error", {}).get("Message"))[:160],
            )

    assert matched > 0, "no Bedrock model returned the requested nonce"
