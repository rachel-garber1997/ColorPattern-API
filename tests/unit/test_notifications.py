import json
import os

import app.notifications as notifications_module
from app.models.room import GameMode
from tests.unit.test_rooms_repository import (
    CREATOR_ID,
    _create_room,
    _join,
    _room_answer,
    _shifted,
)


class FakeSNSClient:
    """Records every publish() call instead of actually sending anything -
    lets a test assert exactly who got notified and with what, which moto's
    own SNS mock doesn't expose for a raw TargetArn publish."""

    def __init__(self):
        self.published: list[dict] = []

    def publish(self, **kwargs):
        self.published.append(kwargs)


def _guess_insert_event(code: str, turn: int = 1, player_id: str | None = None) -> dict:
    """A minimal stand-in for a real DynamoDB Streams record. The handler
    only ever reads PK/SK/player_id from NewImage itself (everything else
    about "what's the room's state now" comes from re-fetching it), so
    nothing else needs to be realistic here."""
    image = {"PK": {"S": f"ROOM#{code}"}, "SK": {"S": f"GUESS#{turn:04d}"}}
    if player_id is not None:
        image["player_id"] = {"S": player_id}
    return {"Records": [{"eventName": "INSERT", "dynamodb": {"NewImage": image}}]}


def _result_insert_event(code: str, player_id: str) -> dict:
    return {
        "Records": [
            {
                "eventName": "INSERT",
                "dynamodb": {
                    "NewImage": {
                        "PK": {"S": f"ROOM#{code}"},
                        "SK": {"S": f"RESULT#{player_id}"},
                    }
                },
            }
        ]
    }


def _stream_image(item: dict) -> dict:
    """Converts a plain DynamoDB item (as a boto3 resource-level get_item
    returns it) into the low-level AttributeValue-tagged shape a real
    DynamoDB Streams NewImage arrives in - just enough type-tagging for this
    handler's own field reads, not a general-purpose serializer."""
    image = {}
    for key, value in item.items():
        if isinstance(value, bool):
            image[key] = {"BOOL": value}
        elif isinstance(value, (int, float)):
            image[key] = {"N": str(value)}
        else:
            image[key] = {"S": str(value)}
    return image


def _insert_event(image: dict) -> dict:
    return {"Records": [{"eventName": "INSERT", "dynamodb": {"NewImage": image}}]}


def _apns_payload(published: dict, environment: str = "sandbox") -> dict:
    apns_key = "APNS_SANDBOX" if environment == "sandbox" else "APNS"
    message = json.loads(published["Message"])
    return json.loads(message[apns_key])


def _wire(monkeypatch, repository, players_repository):
    monkeypatch.setattr(notifications_module, "rooms_repository", repository)
    monkeypatch.setattr(notifications_module, "players_repository", players_repository)
    fake_sns = FakeSNSClient()
    monkeypatch.setattr(notifications_module, "sns", fake_sns)
    return fake_sns


def test_notifies_the_next_player_after_a_coop_guess(
    repository, players_repository, dynamodb_resource, monkeypatch, lambda_context
):
    fake_sns = _wire(monkeypatch, repository, players_repository)
    room = _create_room(repository, GameMode.COOP)
    _join(repository, room, "player0", "Player 0")
    repository.start_room(room.code, CREATOR_ID)
    players_repository.register_device_token(CREATOR_ID, "creator-token", "sandbox")
    players_repository.register_device_token("player0", "player0-token", "production")

    wrong = _shifted(_room_answer(dynamodb_resource, room.code), 6)
    repository.submit_guess(room.code, CREATOR_ID, wrong)

    notifications_module.handler(_guess_insert_event(room.code), lambda_context)

    assert len(fake_sns.published) == 1
    published = fake_sns.published[0]
    assert "player0-token" not in published["TargetArn"]  # sanity: not literally the token
    devices = players_repository.list_device_endpoints("player0")
    assert published["TargetArn"] == devices[0]["endpoint_arn"]
    assert "APNS" in published["Message"]  # production, not APNS_SANDBOX


def test_no_notification_after_a_competitive_guess(
    repository, players_repository, dynamodb_resource, monkeypatch, lambda_context
):
    fake_sns = _wire(monkeypatch, repository, players_repository)
    room = _create_room(repository, GameMode.COMPETITIVE)
    players_repository.register_device_token(CREATOR_ID, "creator-token", "sandbox")

    answer = _room_answer(dynamodb_resource, room.code)
    repository.submit_guess(room.code, CREATOR_ID, _shifted(answer, 6))

    notifications_module.handler(_guess_insert_event(room.code), lambda_context)

    # Competitive has no "whose turn" concept at all - RoomsRepository.get_room
    # always returns next_player_id=None for it, so nothing should ever fire.
    assert fake_sns.published == []


def test_notifies_teammates_but_not_the_guesser_when_coop_round_is_won(
    repository, players_repository, dynamodb_resource, monkeypatch, lambda_context
):
    fake_sns = _wire(monkeypatch, repository, players_repository)
    room = _create_room(repository, GameMode.COOP)
    _join(repository, room, "player0", "Player 0")
    repository.start_room(room.code, CREATOR_ID)
    players_repository.register_device_token(CREATOR_ID, "creator-token", "sandbox")
    players_repository.register_device_token("player0", "player0-token", "sandbox")

    answer = _room_answer(dynamodb_resource, room.code)
    repository.submit_guess(room.code, CREATOR_ID, answer)  # solves it - round over

    notifications_module.handler(
        _guess_insert_event(room.code, player_id=CREATOR_ID), lambda_context
    )

    # The guesser already knows the outcome synchronously from their own
    # submitGuess() response - only the teammate who didn't make this guess
    # needs telling.
    assert len(fake_sns.published) == 1
    devices = players_repository.list_device_endpoints("player0")
    assert fake_sns.published[0]["TargetArn"] == devices[0]["endpoint_arn"]
    apns_payload = _apns_payload(fake_sns.published[0], "sandbox")
    assert apns_payload["type"] == "finished"
    assert apns_payload["mode"] == "coop"
    assert apns_payload["solved"] is True
    assert "won" in apns_payload["aps"]["alert"]["body"]


def test_notifies_teammates_when_coop_round_is_lost(
    repository, players_repository, dynamodb_resource, monkeypatch, lambda_context
):
    fake_sns = _wire(monkeypatch, repository, players_repository)
    room = _create_room(repository, GameMode.COOP, max_guesses=1)
    _join(repository, room, "player0", "Player 0")
    repository.start_room(room.code, CREATOR_ID)
    players_repository.register_device_token(CREATOR_ID, "creator-token", "sandbox")
    players_repository.register_device_token("player0", "player0-token", "sandbox")

    wrong = _shifted(_room_answer(dynamodb_resource, room.code), 6)
    repository.submit_guess(room.code, CREATOR_ID, wrong)  # exhausts the only guess - a loss

    notifications_module.handler(
        _guess_insert_event(room.code, player_id=CREATOR_ID), lambda_context
    )

    assert len(fake_sns.published) == 1
    apns_payload = _apns_payload(fake_sns.published[0], "sandbox")
    assert apns_payload["solved"] is False
    assert "didn't solve" in apns_payload["aps"]["alert"]["body"]


def test_notifies_everyone_once_a_competitive_room_completes(
    repository, players_repository, dynamodb_resource, monkeypatch, lambda_context
):
    fake_sns = _wire(monkeypatch, repository, players_repository)
    room = _create_room(repository, GameMode.COMPETITIVE)
    _join(repository, room, "alice", "Alice")
    players_repository.register_device_token(CREATOR_ID, "creator-token", "sandbox")
    players_repository.register_device_token("alice", "alice-token", "production")

    answer = _room_answer(dynamodb_resource, room.code)
    repository.submit_guess(room.code, CREATOR_ID, answer)
    repository.submit_guess(room.code, "alice", answer)  # the last one to finish

    notifications_module.handler(_result_insert_event(room.code, "alice"), lambda_context)

    # Fires for everyone, including whoever's RESULT# just completed the
    # room - unlike co-op, submit_guess() never tells a competitive player
    # whether they were the last one to finish.
    assert len(fake_sns.published) == 2
    notified = {p["TargetArn"] for p in fake_sns.published}
    assert notified == {
        players_repository.list_device_endpoints(CREATOR_ID)[0]["endpoint_arn"],
        players_repository.list_device_endpoints("alice")[0]["endpoint_arn"],
    }
    apns_payload = _apns_payload(fake_sns.published[0], "sandbox")
    assert apns_payload["type"] == "finished"
    assert apns_payload["mode"] == "competitive"


def test_no_notification_when_competitive_room_not_yet_complete(
    repository, players_repository, dynamodb_resource, monkeypatch, lambda_context
):
    fake_sns = _wire(monkeypatch, repository, players_repository)
    room = _create_room(repository, GameMode.COMPETITIVE)
    _join(repository, room, "alice", "Alice")
    players_repository.register_device_token(CREATOR_ID, "creator-token", "sandbox")

    answer = _room_answer(dynamodb_resource, room.code)
    repository.submit_guess(room.code, CREATOR_ID, answer)  # alice hasn't finished yet

    notifications_module.handler(_result_insert_event(room.code, CREATOR_ID), lambda_context)

    assert fake_sns.published == []


def test_no_notification_for_a_non_guess_write(
    repository, players_repository, monkeypatch, lambda_context
):
    fake_sns = _wire(monkeypatch, repository, players_repository)
    room = _create_room(repository, GameMode.COOP)
    players_repository.register_device_token(CREATOR_ID, "creator-token", "sandbox")

    event = {
        "Records": [
            {
                "eventName": "INSERT",
                "dynamodb": {
                    "NewImage": {
                        "PK": {"S": f"ROOM#{room.code}"},
                        "SK": {"S": f"PLAYER#{CREATOR_ID}"},
                    }
                },
            }
        ]
    }

    notifications_module.handler(event, lambda_context)  # should not raise

    assert fake_sns.published == []


def test_no_notification_when_the_next_player_has_no_registered_device(
    repository, players_repository, dynamodb_resource, monkeypatch, lambda_context
):
    fake_sns = _wire(monkeypatch, repository, players_repository)
    room = _create_room(repository, GameMode.COOP)
    _join(repository, room, "player0", "Player 0")
    repository.start_room(room.code, CREATOR_ID)
    # player0 never registers a device at all.

    wrong = _shifted(_room_answer(dynamodb_resource, room.code), 6)
    repository.submit_guess(room.code, CREATOR_ID, wrong)

    notifications_module.handler(_guess_insert_event(room.code), lambda_context)  # should not raise

    assert fake_sns.published == []


def test_notifies_the_invitee_when_invited_to_a_coop_room(
    repository, players_repository, dynamodb_resource, monkeypatch, lambda_context
):
    fake_sns = _wire(monkeypatch, repository, players_repository)
    room = _create_room(repository, GameMode.COOP)
    bob_code = players_repository.get_or_create_friend_code("bob")
    players_repository.add_friend(CREATOR_ID, bob_code, nickname="Bob")
    players_repository.register_device_token("bob", "bob-token", "sandbox")

    repository.create_invite(room.code, CREATOR_ID, "bob")

    table = dynamodb_resource.Table(os.environ["TABLE_NAME"])
    invite_item = table.get_item(Key={"PK": "PROFILE#bob", "SK": f"INVITE#{room.code}"})["Item"]
    notifications_module.handler(_insert_event(_stream_image(invite_item)), lambda_context)

    assert len(fake_sns.published) == 1
    published = fake_sns.published[0]
    devices = players_repository.list_device_endpoints("bob")
    assert published["TargetArn"] == devices[0]["endpoint_arn"]
    apns_payload = _apns_payload(published, "sandbox")
    assert apns_payload["type"] == "invite"
    assert apns_payload["mode"] == "coop"
    assert apns_payload["room_code"] == room.code
    assert "co-op" in apns_payload["aps"]["alert"]["body"]
    assert CREATOR_ID not in apns_payload["aps"]["alert"]["body"]  # names the inviter, not their id


def test_notifies_the_invitee_when_invited_to_a_competitive_room(
    repository, players_repository, dynamodb_resource, monkeypatch, lambda_context
):
    fake_sns = _wire(monkeypatch, repository, players_repository)
    room = _create_room(repository, GameMode.COMPETITIVE)
    bob_code = players_repository.get_or_create_friend_code("bob")
    players_repository.add_friend(CREATOR_ID, bob_code, nickname="Bob")
    players_repository.register_device_token("bob", "bob-token", "production")

    repository.create_invite(room.code, CREATOR_ID, "bob")

    table = dynamodb_resource.Table(os.environ["TABLE_NAME"])
    invite_item = table.get_item(Key={"PK": "PROFILE#bob", "SK": f"INVITE#{room.code}"})["Item"]
    notifications_module.handler(_insert_event(_stream_image(invite_item)), lambda_context)

    assert len(fake_sns.published) == 1
    apns_payload = _apns_payload(fake_sns.published[0], "production")
    assert apns_payload["type"] == "invite"
    assert apns_payload["mode"] == "competitive"
    assert "competitive" in apns_payload["aps"]["alert"]["body"]


def test_no_notification_for_the_rooms_own_mirrored_invite_copy(
    repository, players_repository, monkeypatch, lambda_context
):
    # An invite writes two mirrored items (see RoomsRepository.create_invite)
    # - reacting to both would notify the invitee twice for one invite.
    fake_sns = _wire(monkeypatch, repository, players_repository)
    room = _create_room(repository, GameMode.COOP)
    bob_code = players_repository.get_or_create_friend_code("bob")
    players_repository.add_friend(CREATOR_ID, bob_code, nickname="Bob")
    players_repository.register_device_token("bob", "bob-token", "sandbox")

    repository.create_invite(room.code, CREATOR_ID, "bob")

    event = _insert_event(
        {
            "PK": {"S": f"ROOM#{room.code}"},
            "SK": {"S": "INVITE#bob"},
            "room_code": {"S": room.code},
            "mode": {"S": "coop"},
            "inviter_player_id": {"S": CREATOR_ID},
            "inviter_display_name": {"S": "Creator"},
            "invitee_player_id": {"S": "bob"},
            "created_at": {"S": "2026-01-01T00:00:00+00:00"},
        }
    )
    notifications_module.handler(event, lambda_context)

    assert fake_sns.published == []


def test_no_notification_when_invitee_has_no_registered_device(
    repository, players_repository, dynamodb_resource, monkeypatch, lambda_context
):
    fake_sns = _wire(monkeypatch, repository, players_repository)
    room = _create_room(repository, GameMode.COOP)
    bob_code = players_repository.get_or_create_friend_code("bob")
    players_repository.add_friend(CREATOR_ID, bob_code, nickname="Bob")
    # bob never registers a device.

    repository.create_invite(room.code, CREATOR_ID, "bob")

    table = dynamodb_resource.Table(os.environ["TABLE_NAME"])
    invite_item = table.get_item(Key={"PK": "PROFILE#bob", "SK": f"INVITE#{room.code}"})["Item"]
    notifications_module.handler(
        _insert_event(_stream_image(invite_item)), lambda_context
    )  # no raise

    assert fake_sns.published == []
