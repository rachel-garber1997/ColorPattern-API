from __future__ import annotations

import json
import os

import boto3
from aws_lambda_powertools import Logger
from aws_lambda_powertools.utilities.typing import LambdaContext
from botocore.exceptions import ClientError

from app.exceptions import RoomNotFoundError
from app.repository.players_repository import PlayersRepository
from app.repository.rooms_repository import RoomsRepository

logger = Logger()


def _dynamodb_resource():
    endpoint_url = os.environ.get("DYNAMODB_ENDPOINT_URL")
    if not endpoint_url:
        return None
    return boto3.resource("dynamodb", endpoint_url=endpoint_url)


# Created once per cold start and reused across warm invocations - same
# pattern as handlers/rooms.py and handlers/players.py's module-level
# repositories. This function only ever reads rooms/players (never writes),
# and never touches the two APNs platform application ARNs at all - it
# publishes straight to a device's already-created EndpointArn, which
# PlayersRepository.list_device_endpoints reads back from what
# register_device_token stored.
rooms_repository = RoomsRepository(
    table_name=os.environ["TABLE_NAME"], dynamodb_resource=_dynamodb_resource()
)
players_repository = PlayersRepository(
    table_name=os.environ["TABLE_NAME"], dynamodb_resource=_dynamodb_resource()
)
sns = boto3.client("sns")


def handler(event: dict, context: LambdaContext) -> None:
    """DynamoDB Streams trigger: fires "it's your turn" push notifications
    for co-op rooms.

    Reacts to every GUESS# item insert - both modes write one per guess, so
    this doesn't need to distinguish co-op from competitive itself.
    RoomsRepository.get_room() already knows how to turn "a guess was just
    inserted" into "whose turn is it now", returning next_player_id=None for
    both cases that don't need a push: a competitive room (no such concept
    at all) and a co-op round that just finished on this very guess (nobody's
    turn once the team's done, win or lose - that's a different, not yet
    built notification). One check after re-reading the room's current state
    covers both, without this handler needing to know the difference.
    """
    for record in event.get("Records", []):
        if record.get("eventName") != "INSERT":
            continue
        new_image = record.get("dynamodb", {}).get("NewImage", {})
        sk = new_image.get("SK", {}).get("S", "")
        if not sk.startswith("GUESS#"):
            continue

        pk = new_image["PK"]["S"]
        code = pk.removeprefix("ROOM#")
        try:
            state = rooms_repository.get_room(code)
        except RoomNotFoundError:
            continue  # closed or expired between the guess and this trigger running

        if state.next_player_id is None:
            continue

        _notify_turn(state.next_player_id, code)


def _notify_turn(player_id: str, room_code: str) -> None:
    for device in players_repository.list_device_endpoints(player_id):
        # SNS requires the JSON message's top-level key to match the exact
        # protocol of the target endpoint - APNS_SANDBOX and APNS are
        # entirely separate services to SNS, the same way they are to Apple.
        apns_key = "APNS_SANDBOX" if device["environment"] == "sandbox" else "APNS"
        message = json.dumps(
            {
                "default": "It's your turn!",
                apns_key: json.dumps(
                    {
                        "aps": {
                            "alert": {"title": "Color Pattern", "body": "It's your turn!"},
                            "sound": "default",
                        },
                        "room_code": room_code,
                    }
                ),
            }
        )
        try:
            sns.publish(TargetArn=device["endpoint_arn"], Message=message, MessageStructure="json")
        except ClientError:
            # A single stale endpoint (e.g. the app was uninstalled, which
            # APNs eventually reports back as EndpointDisabled) must never
            # stop every other device - or every other player in this same
            # batch - from being notified.
            logger.exception(f"Failed to publish push notification to {device['endpoint_arn']}")
