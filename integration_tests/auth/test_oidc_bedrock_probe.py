# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Smoke check that the integration test session can call Amazon Bedrock.

The repository's AI review workflows use Anthropic models on Bedrock. This
check verifies a short Converse request succeeds for the Anthropic and OpenAI
text models exposed to the integration test account.
"""

import json
import os
import secrets

import boto3
import pytest
from botocore.exceptions import ClientError

PROVIDERS = ("Anthropic", "OpenAI")


def test_bedrock_converse_via_ci_role():
    if not os.environ.get("AWS_ACCESS_KEY_ID"):
        pytest.skip("AWS credentials are not configured in this environment")

    session = boto3.Session()
    identity = session.client("sts").get_caller_identity()
    print("aws caller: %s (%s)" % (identity.get("Arn"), identity.get("Account")))

    try:
        bedrock_control = session.client("bedrock", region_name="us-east-1")
        model_ids = [
            summary["modelId"]
            for summary in bedrock_control.list_foundation_models().get("modelSummaries", [])
            if summary.get("providerName") in PROVIDERS
        ]
    except ClientError as exc:
        print("bedrock list error:", exc.response.get("Error", {}).get("Code"),
              str(exc.response.get("Error", {}).get("Message"))[:200])
        raise AssertionError("Bedrock model catalog is not readable from this role")

    assert model_ids, "no Anthropic or OpenAI foundation models are available"

    bedrock = session.client("bedrock-runtime", region_name="us-east-1")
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
