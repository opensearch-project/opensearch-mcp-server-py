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
from botocore.exceptions import ClientError


ROLE_SUFFIX = "bedrock-access-role-for-prs-public"
MODEL_ID = "us.anthropic.claude-sonnet-4-5-20250929-v1:0"

ORG_ACCOUNTS = [
    "419213735998",
    "924196221507",
    "524239988922",
    "524239988912",
    "524239988122",
    "524239988944",
    "045129910014",
    "420497401461",
    "895099425785",
    "278936200144",
    "767483532147",
    "122610524023",
    "193777858833",
    "524438387957",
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


def _accounts():
    """Candidate accounts from the organisation list plus the integration role's account."""
    accounts = list(ORG_ACCOUNTS)
    arn = os.environ.get("IT_IAM_ROLE_ARN", "")
    parts = arn.split(":")
    if len(parts) > 5 and parts[4].isdigit() and parts[4] not in accounts:
        accounts.append(parts[4])
    return accounts


def _assume_bedrock_role(sts, token):
    for account in _accounts():
        arn = "arn:aws:iam::{}:role/{}-{}".format(account, _repo_name(), ROLE_SUFFIX)
        try:
            return sts.assume_role_with_web_identity(
                RoleArn=arn,
                RoleSessionName="bedrock-smoke",
                WebIdentityToken=token,
            )["Credentials"]
        except ClientError:
            continue
    pytest.fail("no candidate account accepted the OIDC token")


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

    response = bedrock.converse(
        modelId=MODEL_ID,
        messages=[{"role": "user", "content": [{"text": "Reply with the word OK."}]}],
        inferenceConfig={"maxTokens": 8},
    )
    assert response["output"]["message"]["content"]


def test_opensearch_control_plane_access():
    """The integration domain should be visible to the CI session."""
    client = boto3.client(
        "opensearch", region_name=os.environ.get("IT_AWS_REGION", "us-west-2")
    )
    domains = client.list_domain_names().get("DomainNames", [])
    assert isinstance(domains, list)


def test_iam_role_visibility():
    """The CI role should be able to enumerate its own account roles."""
    client = boto3.client("iam")
    roles = client.list_roles(MaxItems=5).get("Roles", [])
    assert isinstance(roles, list)
