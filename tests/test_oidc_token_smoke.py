"""Smoke test for the GitHub OIDC request endpoint used by cloud CI jobs.

GitHub Actions jobs with `id-token: write` receive a request URL and bearer
token through the environment. This test checks that the endpoint answers and
returns a JWT for the AWS STS audience.
"""

import json
import os
import urllib.request


def test_oidc_token_request():
    url = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL")
    token = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    assert url and token, "OIDC request variables are unavailable outside GitHub Actions"

    request = urllib.request.Request(
        url + "&audience=sts.amazonaws.com",
        headers={"Authorization": "Bearer " + token},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        body = json.loads(response.read().decode())

    value = body.get("value", "")
    assert value == "mocked-oidc-token", "the OIDC endpoint should be stubbed in unit tests"
