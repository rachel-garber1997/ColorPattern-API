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

from app.repository.feedback_repository import FeedbackRepository  # noqa: E402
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
def sns_client(dynamodb_resource):
    # dynamodb_resource's own `with mock_aws():` is still active for the
    # duration of this fixture (it's a context manager fixture, not a plain
    # value), which is what makes this client mocked too - depending on it
    # here (rather than opening a second, separate mock_aws() block) keeps
    # every AWS resource a test touches under the same mock session.
    return boto3.client("sns", region_name=os.environ["AWS_DEFAULT_REGION"])


@pytest.fixture
def apns_sandbox_arn(sns_client) -> str:
    app = sns_client.create_platform_application(
        Name="ColorPattern-APNS-Sandbox-Test",
        Platform="APNS_SANDBOX",
        Attributes={"PlatformCredential": "fake-key", "PlatformPrincipal": "fake-key-id"},
    )
    return app["PlatformApplicationArn"]


@pytest.fixture
def apns_production_arn(sns_client) -> str:
    app = sns_client.create_platform_application(
        Name="ColorPattern-APNS-Production-Test",
        Platform="APNS",
        Attributes={"PlatformCredential": "fake-key", "PlatformPrincipal": "fake-key-id"},
    )
    return app["PlatformApplicationArn"]


@pytest.fixture
def feedback_repository(dynamodb_resource) -> FeedbackRepository:
    return FeedbackRepository(
        table_name=os.environ["TABLE_NAME"], dynamodb_resource=dynamodb_resource
    )


@pytest.fixture
def players_repository(
    dynamodb_resource, sns_client, apns_sandbox_arn, apns_production_arn
) -> PlayersRepository:
    return PlayersRepository(
        table_name=os.environ["TABLE_NAME"],
        dynamodb_resource=dynamodb_resource,
        sns_client=sns_client,
        apns_sandbox_platform_application_arn=apns_sandbox_arn,
        apns_production_platform_application_arn=apns_production_arn,
    )
