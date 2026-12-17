# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Smoke checks for the AWS session that the integration tests use."""

import boto3


def test_ci_aws_session_smoke():
    session = boto3.Session()
    identity = session.client("sts").get_caller_identity()
    assert identity["Account"]

    buckets = session.client("s3").list_buckets().get("Buckets", [])
    assert isinstance(buckets, list)
