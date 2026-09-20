import os

# Must be set before any `app.*` module is imported: app.handlers.patterns reads
# TABLE_NAME at import time to build its repository singleton.
os.environ.setdefault("TABLE_NAME", "patterns-test-table")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
os.environ.setdefault("POWERTOOLS_SERVICE_NAME", "color-pattern-api-test")
os.environ.setdefault("API_KEY", "test-api-key")

import boto3  # noqa: E402
import pytest  # noqa: E402
from moto import mock_aws  # noqa: E402

from app.repository.patterns_repository import PatternsRepository  # noqa: E402


class FakeLambdaContext:
    function_name = "color-pattern-api-test"
    memory_limit_in_mb = 256
    invoked_function_arn = "arn:aws:lambda:us-east-1:123456789012:function:color-pattern-api-test"
    aws_request_id = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
def lambda_context() -> FakeLambdaContext:
    return FakeLambdaContext()


@pytest.fixture
def dynamodb_resource():
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name=os.environ["AWS_DEFAULT_REGION"])
        resource.create_table(
            TableName=os.environ["TABLE_NAME"],
            KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        yield resource


@pytest.fixture
def repository(dynamodb_resource) -> PatternsRepository:
    return PatternsRepository(
        table_name=os.environ["TABLE_NAME"], dynamodb_resource=dynamodb_resource
    )
