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


def _guess_insert_event(code: str, turn: int = 1) -> dict:
    """A minimal stand-in for a real DynamoDB Streams record. The handler
    never reads anything from NewImage beyond PK/SK (it re-fetches the room's
    current state itself rather than trusting the stream image), so nothing
    else needs to be realistic here."""
    return {
        "Records": [
            {
                "eventName": "INSERT",
                "dynamodb": {
                    "NewImage": {
                        "PK": {"S": f"ROOM#{code}"},
                        "SK": {"S": f"GUESS#{turn:04d}"},
                    }
                },
            }
        ]
    }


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


def test_no_notification_when_the_coop_guess_finishes_the_round(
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

    notifications_module.handler(_guess_insert_event(room.code), lambda_context)

    # Nobody's turn once the team's done, win or lose - a separate "team
    # finished" notification is a deliberately different, not yet built
    # feature, not this one silently standing in for it.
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
