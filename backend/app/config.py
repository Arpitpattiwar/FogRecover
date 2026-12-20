import os
import re

from app.repository import MemoryRepository, Repository


def configured_repository() -> Repository:
    mode = os.environ.get("REPOSITORY_MODE", "memory")
    if mode == "memory":
        return MemoryRepository()
    if mode != "dynamodb":
        raise RuntimeError("REPOSITORY_MODE must be memory or dynamodb")

    import boto3
    from botocore.config import Config

    from app.dynamodb import DynamoRepository

    table = os.environ.get("DYNAMODB_TABLE", "")
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,255}", table) or not region:
        raise RuntimeError("Set AWS_REGION and DYNAMODB_TABLE for DynamoDB mode")
    endpoint = os.environ.get("DYNAMODB_LOCAL_ENDPOINT")
    options = {
        "region_name": region,
        "config": Config(connect_timeout=2, read_timeout=4, retries={"mode": "standard", "total_max_attempts": 3}),
    }
    if endpoint:
        # DynamoDB Local needs a Signature V4 header but uses no real AWS credentials.
        options.update(endpoint_url=endpoint, aws_access_key_id="Local", aws_secret_access_key="Local")
    return DynamoRepository(boto3.client("dynamodb", **options), table)
