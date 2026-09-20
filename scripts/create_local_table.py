"""Create the Patterns table in DynamoDB Local (run via `make local-db-init`).

Idempotent: safe to run against an already-initialized table.
"""

import boto3
from botocore.exceptions import ClientError

TABLE_NAME = "color-pattern-local"
ENDPOINT_URL = "http://localhost:8000"


def main() -> None:
    client = boto3.client(
        "dynamodb",
        endpoint_url=ENDPOINT_URL,
        region_name="us-east-1",
        aws_access_key_id="local",
        aws_secret_access_key="local",
    )

    try:
        client.create_table(
            TableName=TABLE_NAME,
            AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
        print(f"Created table '{TABLE_NAME}' in DynamoDB Local.")
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ResourceInUseException":
            print(f"Table '{TABLE_NAME}' already exists, nothing to do.")
        else:
            raise


if __name__ == "__main__":
    main()
