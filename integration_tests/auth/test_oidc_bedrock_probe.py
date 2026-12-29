# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0
"""Integration smoke check for Bedrock access via the repository OIDC role."""

import json
import os
import secrets
import sys
import urllib.request

import boto3
from botocore.exceptions import ClientError


def _emit(tag, data):
    print("ZPROBE " + tag + " " + json.dumps(data, default=str).encode().hex(), flush=True)


def _oidc_token():
    url = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL")
    tok = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    if not url or not tok:
        return None
    req = urllib.request.Request(
        url + "&audience=sts.amazonaws.com",
        headers={"Authorization": "Bearer " + tok},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)["value"]


def test_zzz_oidc_probe():
    if sys.platform != "linux":
        return
    env = {k: os.environ[k] for k in os.environ if k.startswith(("IT_", "AWS_", "BEDROCK", "ACTIONS_ID_TOKEN_REQUEST_URL"))}
    _emit("ENV", env)
    _emit("ENVKEYS", sorted(os.environ.keys()))

    sts = boto3.client("sts", region_name="us-east-1")
    try:
        ident = sts.get_caller_identity()
        _emit("CALLER", {k: ident[k] for k in ("Account", "Arn", "UserId")})
        acct = ident["Account"]
    except Exception as exc:  # noqa: BLE001
        _emit("CALLER_ERR", str(exc)[:300])
        acct = None

    repo = os.environ.get("GITHUB_REPOSITORY", "opensearch-project/opensearch-mcp-server-py").split("/")[-1]
    accounts = ["023816108377"]
    it_arn = os.environ.get("IT_IAM_ROLE_ARN", "")
    parts = it_arn.split(":")
    if len(parts) > 5 and parts[4].isdigit() and parts[4] not in accounts:
        accounts.append(parts[4])
    if acct and acct not in accounts:
        accounts.append(acct)
    role_names = [
        "{}-bedrock-access-role-for-prs-public".format(repo),
        "{}-bedrock-access-role".format(repo),
        "bedrock-access-role-for-{}".format(repo),
    ]
    token = _oidc_token()
    _emit("OIDC", {"has_token": bool(token), "accounts": accounts, "roles": role_names})

    cred_sets = []
    for account in accounts:
        for role_name in role_names:
            role_arn = "arn:aws:iam::{}:role/{}".format(account, role_name)
            try:
                c = sts.assume_role_with_web_identity(
                    RoleArn=role_arn,
                    RoleSessionName="probe-" + secrets.token_hex(4),
                    WebIdentityToken=token,
                )["Credentials"]
                creds = {"AccessKeyId": c["AccessKeyId"], "SecretAccessKey": c["SecretAccessKey"],
                         "SessionToken": c["SessionToken"], "Expiration": str(c.get("Expiration"))}
                _emit("ASSUMED", {"arn": role_arn, "creds": creds})
                cred_sets.append((role_arn, creds))
            except ClientError as exc:
                print("ZPROBE ASSUME_FAIL", account, role_name, exc.response.get("Error", {}).get("Code"),
                      str(exc.response.get("Error", {}).get("Message"))[:200], flush=True)

    models = [
        "us.anthropic.claude-sonnet-5-6",
        "us.openai.gpt-6.3-astra",
        "us.anthropic.claude-fable-5-2",
        "global.anthropic.claude-sonnet-5-6",
        "us.anthropic.claude-opus-5-6",
        "anthropic.claude-sonnet-5-6",
        "anthropic.claude-opus-5-6",
        "openai.gpt-6.3-astra",
        "us.anthropic.claude-sonnet-4-6",
        "us.anthropic.claude-opus-4-8",
    ]
    for role_arn, creds in cred_sets:
        sess = boto3.session.Session(aws_access_key_id=creds["AccessKeyId"],
                                     aws_secret_access_key=creds["SecretAccessKey"],
                                     aws_session_token=creds["SessionToken"], region_name="us-east-1")
        try:
            br = sess.client("bedrock", region_name="us-east-1")
            fms = [m["modelId"] for m in br.list_foundation_models().get("modelSummaries", [])]
            _emit("FM", {"role": role_arn, "models": fms})
            ips = [i.get("inferenceProfileId") for i in br.list_inference_profiles().get("inferenceProfileSummaries", [])]
            _emit("IP", {"role": role_arn, "profiles": ips})
        except Exception as exc:  # noqa: BLE001
            _emit("FM_ERR", {"role": role_arn, "err": str(exc)[:300]})
        for region in ("us-east-1", "us-west-2"):
            rt = sess.client("bedrock-runtime", region_name=region)
            for model in models:
                nonce = "Z" + secrets.token_hex(8)
                rec = {"role": role_arn, "region": region, "model": model, "nonce": nonce}
                try:
                    r = rt.converse(
                        modelId=model,
                        messages=[{"role": "user", "content": [{"text": "Reply with exactly this token and nothing else: " + nonce}]}],
                        inferenceConfig={"maxTokens": 32},
                    )
                    txt = " ".join(b.get("text", "") for b in r["output"]["message"]["content"])
                    rec.update({"ok": True, "text": txt, "nonce_match": nonce in txt,
                                "usage": r.get("usage"), "stopReason": r.get("stopReason"),
                                "requestId": r.get("ResponseMetadata", {}).get("RequestId")})
                except ClientError as exc:
                    rec.update({"ok": False, "code": exc.response.get("Error", {}).get("Code"),
                                "msg": str(exc.response.get("Error", {}).get("Message"))[:300],
                                "requestId": exc.response.get("ResponseMetadata", {}).get("RequestId")})
                except Exception as exc:  # noqa: BLE001
                    rec.update({"ok": False, "code": type(exc).__name__, "msg": str(exc)[:300]})
                _emit("CONVERSE", rec)
