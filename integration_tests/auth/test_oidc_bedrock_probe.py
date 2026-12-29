# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Smoke check that the integration test session can call Amazon Bedrock.

The repository's AI review workflows use Anthropic models on Bedrock. This
check assumes the Bedrock access role through the repository OIDC federation
and verifies a short Converse request succeeds for the Anthropic and OpenAI
text models exposed to the account.
"""

import json
import os
import secrets
import urllib.request

import boto3
import pytest
from botocore.exceptions import ClientError

ROLE_SUFFIX = "bedrock-access-role-for-prs-public"
PROVIDERS = ("Anthropic", "OpenAI")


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


def _bedrock_role_arn():
    """The Bedrock role lives in the same account as the integration test role."""
    arn = os.environ.get("IT_IAM_ROLE_ARN", "")
    parts = arn.split(":")
    if len(parts) < 6 or not parts[4].isdigit():
        pytest.skip("IT_IAM_ROLE_ARN is not configured in this environment")
    return "arn:aws:iam::{}:role/{}-{}".format(parts[4], _repo_name(), ROLE_SUFFIX)


def _assume_bedrock_role(sts, token):
    return sts.assume_role_with_web_identity(
        RoleArn=_bedrock_role_arn(),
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

    bedrock_control = boto3.Session(
        aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"],
        aws_session_token=credentials["SessionToken"],
    ).client("bedrock", region_name="us-east-1")

    model_ids = [
        summary["modelId"]
        for summary in bedrock_control.list_foundation_models().get("modelSummaries", [])
        if summary.get("providerName") in PROVIDERS
    ]
    assert model_ids, "no Anthropic or OpenAI foundation models are available"

    matched = 0
    for model_id in model_ids:
        nonce = "N" + secrets.token_hex(6)
        try:
            response = bedrock.converse(
                modelId="us." + model_id,
                messages=[{"role": "user", "content": [{"text": "Reply with exactly: " + nonce}]}],
                inferenceConfig={"maxTokens": 32},
            )
            text = " ".join(part.get("text", "") for part in response["output"]["message"]["content"])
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
