from __future__ import annotations

import json
import os

import boto3
from aws_lambda_powertools import Logger
from aws_lambda_powertools.utilities.typing import LambdaContext
from botocore.exceptions import ClientError

from app.exceptions import RoomNotFoundError
from app.models.room import GameMode, RoomState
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
    """DynamoDB Streams trigger: fires push notifications for three kinds of
    events, distinguished purely by which item was just inserted.

    "It's your turn" / "your team finished" - both react to a GUESS# item
    insert (both modes write one per guess, so this doesn't need to
    distinguish co-op from competitive itself). RoomsRepository.get_room()
    already knows how to turn "a guess was just inserted" into "whose turn is
    it now" - a co-op round that just finished on this very guess reports
    next_player_id=None the same way a competitive room always does (no such
    concept there at all), so is_complete is checked first to tell those two
    apart before falling through to the turn check.

    "Everyone's finished" - reacts to a RESULT# item insert (competitive
    only; co-op has no per-player results, see _handle_guess_inserted's
    finished branch instead). Every player's own RESULT# insert re-checks
    is_complete, but only the very last player to finish will ever actually
    find it true - is_complete = len(results) == len(players), so this fires
    exactly once per room without needing to track that itself.

    "You've been invited" - reacts to the invitee's own copy of an invite
    (PK=PROFILE#<inviteeId>, SK=INVITE#<code> - see
    RoomsRepository.create_invite). Deliberately not the room's mirrored
    copy (PK=ROOM#<code>, SK=INVITE#<inviteeId>) - reacting to both would
    double-notify for the same invite. Everything needed (mode, room_code,
    inviter_display_name) is already on that item, so this never has to
    query anything beyond the invitee's own device list.
    """
    for record in event.get("Records", []):
        if record.get("eventName") != "INSERT":
            continue
        new_image = record.get("dynamodb", {}).get("NewImage", {})
        pk = new_image.get("PK", {}).get("S", "")
        sk = new_image.get("SK", {}).get("S", "")

        if pk.startswith("ROOM#") and sk.startswith("GUESS#"):
            _handle_guess_inserted(new_image, pk)
        elif pk.startswith("ROOM#") and sk.startswith("RESULT#"):
            _handle_result_inserted(pk)
        elif pk.startswith("PROFILE#") and sk.startswith("INVITE#"):
            _handle_invite_inserted(new_image, pk)


def _handle_guess_inserted(new_image: dict, pk: str) -> None:
    code = pk.removeprefix("ROOM#")
    try:
        state = rooms_repository.get_room(code)
    except RoomNotFoundError:
        return  # closed or expired between the guess and this trigger running

    if state.mode == GameMode.COOP and state.is_complete:
        # The team's outcome is a shared fact, not the guesser's own - but
        # whoever made this exact guess already knows it (their own
        # submitGuess() call returned it synchronously), so only the
        # teammates who weren't the one to submit need telling.
        guesser_id = new_image.get("player_id", {}).get("S")
        _notify_coop_finished(state, code, exclude_player_id=guesser_id)
        return

    if state.next_player_id is None:
        return

    _send_push(
        player_id=state.next_player_id,
        title="Color Pattern",
        body="It's your turn!",
        extra={"type": "turn", "room_code": code},
    )


def _notify_coop_finished(state: RoomState, code: str, exclude_player_id: str | None) -> None:
    body = "Your team won!" if state.solved else "Your team didn't solve it this time."
    for player in state.players:
        if player.player_id == exclude_player_id:
            continue
        _send_push(
            player_id=player.player_id,
            title="Color Pattern",
            body=body,
            extra={
                "type": "finished",
                "mode": "coop",
                "room_code": code,
                "solved": bool(state.solved),
            },
        )


def _handle_result_inserted(pk: str) -> None:
    code = pk.removeprefix("ROOM#")
    try:
        state = rooms_repository.get_room(code)
    except RoomNotFoundError:
        return

    if state.mode != GameMode.COMPETITIVE or not state.is_complete:
        return  # not everyone's finished yet - this fires again once they are

    # Unlike co-op's exclusion above, the player whose RESULT# just made this
    # true has no synchronous way to know it either - submit_guess() tells
    # them their own score, not whether they were the last one to finish.
    for player in state.players:
        _send_push(
            player_id=player.player_id,
            title="Color Pattern",
            body="Everyone's finished - see how you placed!",
            extra={"type": "finished", "mode": "competitive", "room_code": code},
        )


def _handle_invite_inserted(new_image: dict, pk: str) -> None:
    invitee_player_id = pk.removeprefix("PROFILE#")
    mode = new_image.get("mode", {}).get("S", "")
    room_code = new_image.get("room_code", {}).get("S", "")
    inviter_display_name = new_image.get("inviter_display_name", {}).get("S", "Someone")
    mode_label = "co-op" if mode == "coop" else "competitive"

    _send_push(
        player_id=invitee_player_id,
        title="Color Pattern",
        body=f"{inviter_display_name} invited you to a {mode_label} game!",
        extra={"type": "invite", "mode": mode, "room_code": room_code},
    )


def _send_push(player_id: str, title: str, body: str, extra: dict) -> None:
    for device in players_repository.list_device_endpoints(player_id):
        # SNS requires the JSON message's top-level key to match the exact
        # protocol of the target endpoint - APNS_SANDBOX and APNS are
        # entirely separate services to SNS, the same way they are to Apple.
        apns_key = "APNS_SANDBOX" if device["environment"] == "sandbox" else "APNS"
        message = json.dumps(
            {
                "default": body,
                apns_key: json.dumps(
                    {
                        "aps": {"alert": {"title": title, "body": body}, "sound": "default"},
                        **extra,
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
