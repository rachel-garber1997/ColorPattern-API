import os

import pytest

from app.exceptions import (
    GameAlreadyCompleteError,
    NotYourTurnError,
    PlayerNotInRoomError,
    RoomFullError,
    RoomNotFoundError,
    RoomNotReadyError,
)
from app.models.room import GameMode


def _room_answer(dynamodb_resource, code: str) -> list[int]:
    """Peek at the hidden answer directly in DynamoDB, for tests that need
    to construct a winning guess without knowing it in advance."""
    table = dynamodb_resource.Table(os.environ["TABLE_NAME"])
    item = table.get_item(Key={"PK": f"ROOM#{code}", "SK": "METADATA"})["Item"]
    return [int(v) for v in item["answer"]]


def _shifted(sequence: list[int], color_pool_size: int) -> list[int]:
    """A same-length sequence guaranteed to differ from `sequence` at every
    position (a full cyclic shift has no fixed points)."""
    return [(v % color_pool_size) + 1 for v in sequence]


def _join_full_room(repository, code: str) -> None:
    for i in range(4):
        repository.join_room(code, f"player{i}", f"Player {i}")


def test_create_room_competitive_has_seed_guesses(repository):
    room = repository.create_room(GameMode.COMPETITIVE, sequence_length=4, color_pool_size=6)

    assert len(room.code) == 6
    assert room.code == room.code.upper()
    assert len(room.seed_guesses) == 4
    for seed in room.seed_guesses:
        assert len(seed.sequence) == 4
        assert seed.colors_correct >= seed.correct_spot


def test_create_room_coop_has_no_seed_guesses(repository):
    room = repository.create_room(GameMode.COOP, 4, 6)

    assert room.seed_guesses == []


def test_join_room_assigns_sequential_slots(repository):
    room = repository.create_room(GameMode.COOP, 4, 6)

    alice = repository.join_room(room.code, "alice", "Alice")
    bob = repository.join_room(room.code, "bob", "Bob")

    assert alice.slot == 1
    assert bob.slot == 2


def test_join_room_is_idempotent_for_same_player(repository):
    room = repository.create_room(GameMode.COOP, 4, 6)

    first = repository.join_room(room.code, "alice", "Alice")
    second = repository.join_room(room.code, "alice", "Alice Again")

    assert first.slot == second.slot
    assert second.display_name == "Alice"  # the original join wins, not overwritten


def test_join_room_fails_when_full(repository):
    room = repository.create_room(GameMode.COOP, 4, 6)
    _join_full_room(repository, room.code)

    with pytest.raises(RoomFullError):
        repository.join_room(room.code, "player5", "Player 5")


def test_join_unknown_room_raises(repository):
    with pytest.raises(RoomNotFoundError):
        repository.join_room("ZZZZZZ", "alice", "Alice")


def test_get_room_reflects_joined_players(repository):
    room = repository.create_room(GameMode.COMPETITIVE, 4, 6)
    repository.join_room(room.code, "alice", "Alice")

    state = repository.get_room(room.code)

    assert state.open_slots == 3
    assert state.is_full is False
    assert len(state.players) == 1
    assert state.is_complete is False


def test_get_room_unknown_code_raises(repository):
    with pytest.raises(RoomNotFoundError):
        repository.get_room("ZZZZZZ")


def test_competitive_guess_scores_match_seed_guess(repository):
    room = repository.create_room(GameMode.COMPETITIVE, 4, 6)
    repository.join_room(room.code, "alice", "Alice")
    seed = room.seed_guesses[0]

    guess = repository.submit_guess(room.code, "alice", seed.sequence)

    assert guess.turn == 1
    assert guess.colors_correct == seed.colors_correct
    assert guess.correct_spot == seed.correct_spot


def test_competitive_turn_increments_per_player(repository, dynamodb_resource):
    room = repository.create_room(GameMode.COMPETITIVE, 4, 6)
    repository.join_room(room.code, "alice", "Alice")
    wrong = _shifted(_room_answer(dynamodb_resource, room.code), 6)

    first = repository.submit_guess(room.code, "alice", wrong)
    second = repository.submit_guess(room.code, "alice", wrong)

    assert first.turn == 1
    assert second.turn == 2


def test_competitive_guess_creates_result_when_solved(repository, dynamodb_resource):
    room = repository.create_room(GameMode.COMPETITIVE, 4, 6)
    repository.join_room(room.code, "alice", "Alice")
    answer = _room_answer(dynamodb_resource, room.code)

    guess = repository.submit_guess(room.code, "alice", answer)

    assert guess.colors_correct == 4
    assert guess.correct_spot == 4
    state = repository.get_room(room.code)
    assert len(state.results) == 1
    assert state.results[0].player_id == "alice"
    assert state.results[0].guess_count == 1


def test_competitive_guess_after_solved_raises(repository, dynamodb_resource):
    room = repository.create_room(GameMode.COMPETITIVE, 4, 6)
    repository.join_room(room.code, "alice", "Alice")
    answer = _room_answer(dynamodb_resource, room.code)
    repository.submit_guess(room.code, "alice", answer)

    with pytest.raises(GameAlreadyCompleteError):
        repository.submit_guess(room.code, "alice", answer)


def test_room_complete_once_every_player_finishes(repository, dynamodb_resource):
    room = repository.create_room(GameMode.COMPETITIVE, 4, 6)
    _join_full_room(repository, room.code)
    answer = _room_answer(dynamodb_resource, room.code)

    for player_id in ["player0", "player1", "player2"]:
        repository.submit_guess(room.code, player_id, answer)
    assert repository.get_room(room.code).is_complete is False

    repository.submit_guess(room.code, "player3", answer)
    assert repository.get_room(room.code).is_complete is True


def test_guess_by_non_member_raises(repository):
    room = repository.create_room(GameMode.COMPETITIVE, 4, 6)

    with pytest.raises(PlayerNotInRoomError):
        repository.submit_guess(room.code, "stranger", [1, 2, 3, 4])


def test_submit_guess_wrong_length_raises(repository):
    room = repository.create_room(GameMode.COMPETITIVE, 4, 6)
    repository.join_room(room.code, "alice", "Alice")

    with pytest.raises(ValueError):
        repository.submit_guess(room.code, "alice", [1, 2, 3])


def test_submit_guess_out_of_range_value_raises(repository):
    room = repository.create_room(GameMode.COMPETITIVE, 4, 6)
    repository.join_room(room.code, "alice", "Alice")

    with pytest.raises(ValueError):
        repository.submit_guess(room.code, "alice", [1, 2, 3, 99])


def test_coop_requires_full_room(repository):
    room = repository.create_room(GameMode.COOP, 4, 6)
    repository.join_room(room.code, "alice", "Alice")

    with pytest.raises(RoomNotReadyError):
        repository.submit_guess(room.code, "alice", [1, 2, 3, 4])


def test_coop_enforces_turn_order(repository):
    room = repository.create_room(GameMode.COOP, 4, 6)
    _join_full_room(repository, room.code)

    with pytest.raises(NotYourTurnError):
        repository.submit_guess(room.code, "player1", [1, 2, 3, 4])


def test_coop_turn_rotates_through_players(repository, dynamodb_resource):
    room = repository.create_room(GameMode.COOP, 4, 6)
    _join_full_room(repository, room.code)
    wrong = _shifted(_room_answer(dynamodb_resource, room.code), 6)

    first = repository.submit_guess(room.code, "player0", wrong)
    assert first.turn == 1
    assert repository.get_room(room.code).next_player_id == "player1"

    second = repository.submit_guess(room.code, "player1", wrong)
    assert second.turn == 2


def test_coop_marks_solved_and_blocks_further_guesses(repository, dynamodb_resource):
    room = repository.create_room(GameMode.COOP, 4, 6)
    _join_full_room(repository, room.code)
    answer = _room_answer(dynamodb_resource, room.code)

    guess = repository.submit_guess(room.code, "player0", answer)

    assert guess.correct_spot == 4
    state = repository.get_room(room.code)
    assert state.solved is True
    assert state.is_complete is True

    with pytest.raises(GameAlreadyCompleteError):
        repository.submit_guess(room.code, "player1", answer)
