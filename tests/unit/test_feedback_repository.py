import os

from boto3.dynamodb.conditions import Key


def test_submit_feedback_stores_category_message_and_player_id(
    feedback_repository, dynamodb_resource
):
    feedback_repository.submit_feedback("alice", "bug", "The board freezes after a win.")

    table = dynamodb_resource.Table(os.environ["TABLE_NAME"])
    items = table.query(KeyConditionExpression=Key("PK").eq("FEEDBACK")).get("Items", [])

    assert len(items) == 1
    item = items[0]
    assert item["player_id"] == "alice"
    assert item["category"] == "bug"
    assert item["message"] == "The board freezes after a win."
    assert "created_at" in item
    assert "feedback_id" in item


def test_submit_feedback_from_different_players_all_land_in_one_partition(
    feedback_repository, dynamodb_resource
):
    # The whole point of the fixed "FEEDBACK" partition key is that every
    # submission - regardless of who sent it - shows up in a single Query
    # against that one partition, so it can be read back as one
    # chronological list from the AWS console.
    feedback_repository.submit_feedback("alice", "bug", "Bug report")
    feedback_repository.submit_feedback("bob", "feature_request", "Feature idea")

    table = dynamodb_resource.Table(os.environ["TABLE_NAME"])
    items = table.query(KeyConditionExpression=Key("PK").eq("FEEDBACK")).get("Items", [])

    assert {i["player_id"] for i in items} == {"alice", "bob"}


def test_submit_feedback_twice_from_same_player_creates_two_items(
    feedback_repository, dynamodb_resource
):
    feedback_repository.submit_feedback("alice", "bug", "First report")
    feedback_repository.submit_feedback("alice", "bug", "Second report")

    table = dynamodb_resource.Table(os.environ["TABLE_NAME"])
    items = table.query(KeyConditionExpression=Key("PK").eq("FEEDBACK")).get("Items", [])

    assert len(items) == 2
