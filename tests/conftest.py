import os

# Must be set before any `app.*` module is imported: app.handlers.rooms reads
# TABLE_NAME at import time to build its repository singleton.
os.environ.setdefault("TABLE_NAME", "rooms-test-table")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
os.environ.setdefault("POWERTOOLS_SERVICE_NAME", "color-pattern-api-test")
os.environ.setdefault("API_KEY", "test-api-key")
os.environ.setdefault("STAGE", "dev")

import boto3  # noqa: E402
import pytest  # noqa: E402
from moto import mock_aws  # noqa: E402

from app.repository.players_repository import PlayersRepository  # noqa: E402
from app.repository.rooms_repository import RoomsRepository  # noqa: E402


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
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
                {"AttributeName": "GSI1PK", "AttributeType": "S"},
                {"AttributeName": "GSI1SK", "AttributeType": "S"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "GSI1",
                    "KeySchema": [
                        {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                        {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        yield resource


@pytest.fixture
def repository(dynamodb_resource) -> RoomsRepository:
    return RoomsRepository(table_name=os.environ["TABLE_NAME"], dynamodb_resource=dynamodb_resource)


@pytest.fixture
def players_repository(dynamodb_resource) -> PlayersRepository:
    return PlayersRepository(
        table_name=os.environ["TABLE_NAME"], dynamodb_resource=dynamodb_resource
    )
