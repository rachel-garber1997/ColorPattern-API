import os

import pytest
from pydantic import ValidationError

from app.exceptions import (
    AlreadyInRoomError,
    CannotLeaveStartedRoomError,
    GameAlreadyCompleteError,
    HostCannotLeaveRoomError,
    InviteNotFoundError,
    NotFriendsError,
    NotRoomCreatorError,
    NotYourTurnError,
    PlayerNotInRoomError,
    RoomAlreadyCompleteError,
    RoomAlreadyStartedError,
    RoomFullError,
    RoomNotFoundError,
    RoomNotReadyError,
)
from app.models.room import GameMode, Room, RoomCreate
from app.repository import rooms_repository as repo_module

CREATOR_ID = "creator"
CREATOR_NAME = "Creator"


def _create_room(
    repository,
    mode: GameMode,
    sequence_length: int = 4,
    color_pool_size: int = 6,
    allow_repeats: bool = True,
    max_guesses: int = 10,
) -> Room:
    """Create a room with a fixed creator identity, so tests can refer to
    CREATOR_ID without threading it through every call site."""
    return repository.create_room(
        mode,
        sequence_length,
        color_pool_size,
        allow_repeats=allow_repeats,
        max_guesses=max_guesses,
        creator_player_id=CREATOR_ID,
        creator_display_name=CREATOR_NAME,
    )


def _join(repository, room: Room, player_id: str, display_name: str):
    """Join using the room's own mode, so call sites can't accidentally
    drift out of sync with what the room was actually created as."""
    return repository.join_room(room.code, room.mode, player_id, display_name)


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


def _fill_room(repository, room: Room) -> None:
    """Join enough additional players to reach MAX_PLAYERS, on top of the
    creator who auto-joined at room creation. Join order ends up
    [creator, player0, player1, player2]."""
    for i in range(3):
        _join(repository, room, f"player{i}", f"Player {i}")


def test_create_room_competitive_has_seed_guesses(repository):
    room = _create_room(repository, GameMode.COMPETITIVE)

    assert len(room.code) == 6
    assert room.code == room.code.upper()
    assert room.created_by == CREATOR_ID
    assert len(room.seed_guesses) == 4
    for seed in room.seed_guesses:
        assert len(seed.sequence) == 4
        assert seed.colors_correct >= seed.correct_spot


def test_create_room_coop_has_no_seed_guesses(repository):
    room = _create_room(repository, GameMode.COOP)

    assert room.seed_guesses == []


def test_create_room_auto_joins_the_creator(repository):
    room = _create_room(repository, GameMode.COOP)

    state = repository.get_room(room.code)

    assert len(state.players) == 1
    assert state.players[0].player_id == CREATOR_ID
    assert state.players[0].display_name == CREATOR_NAME


def test_join_room_orders_players_by_join_time(repository):
    room = _create_room(repository, GameMode.COOP)

    alice = _join(repository, room, "alice", "Alice")
    bob = _join(repository, room, "bob", "Bob")

    state = repository.get_room(room.code)
    assert [p.player_id for p in state.players] == [CREATOR_ID, "alice", "bob"]
    assert alice.joined_at <= bob.joined_at


def test_join_room_is_idempotent_for_same_player(repository):
    room = _create_room(repository, GameMode.COOP)

    first = _join(repository, room, "alice", "Alice")
    second = _join(repository, room, "alice", "Alice Again")

    assert first.joined_at == second.joined_at
    assert second.display_name == "Alice"  # the original join wins, not overwritten


def test_join_room_fails_when_full(repository):
    room = _create_room(repository, GameMode.COOP)
    _fill_room(repository, room)

    with pytest.raises(RoomFullError):
        _join(repository, room, "player5", "Player 5")


def test_join_unknown_room_raises(repository):
    with pytest.raises(RoomNotFoundError):
        repository.join_room("ZZZZZZ", GameMode.COOP, "alice", "Alice")


def test_join_with_wrong_mode_is_treated_as_room_not_found(repository):
    # A competitive room's code used through the co-op join flow (or vice
    # versa) must be indistinguishable from a nonexistent code.
    room = _create_room(repository, GameMode.COMPETITIVE)

    with pytest.raises(RoomNotFoundError):
        repository.join_room(room.code, GameMode.COOP, "alice", "Alice")


def test_join_room_defaults_to_not_ready(repository):
    room = _create_room(repository, GameMode.COOP)

    player = _join(repository, room, "alice", "Alice")

    assert player.is_ready is False


def test_set_ready_marks_player_ready(repository):
    room = _create_room(repository, GameMode.COOP)
    _join(repository, room, "alice", "Alice")

    player = repository.set_ready(room.code, "alice", True)

    assert player.is_ready is True
    state = repository.get_room(room.code)
    alice = next(p for p in state.players if p.player_id == "alice")
    assert alice.is_ready is True
    # Untouched players stay unready.
    creator = next(p for p in state.players if p.player_id == CREATOR_ID)
    assert creator.is_ready is False


def test_set_ready_can_be_unset(repository):
    room = _create_room(repository, GameMode.COOP)
    _join(repository, room, "alice", "Alice")
    repository.set_ready(room.code, "alice", True)

    player = repository.set_ready(room.code, "alice", False)

    assert player.is_ready is False


def test_set_ready_unknown_room_raises(repository):
    with pytest.raises(RoomNotFoundError):
        repository.set_ready("ZZZZZZ", "alice", True)


def test_set_ready_non_member_raises(repository):
    room = _create_room(repository, GameMode.COOP)

    with pytest.raises(PlayerNotInRoomError):
        repository.set_ready(room.code, "stranger", True)


def test_leave_room_removes_player(repository):
    room = _create_room(repository, GameMode.COOP)
    _join(repository, room, "alice", "Alice")

    repository.leave_room(room.code, "alice")

    state = repository.get_room(room.code)
    assert [p.player_id for p in state.players] == [CREATOR_ID]
    assert state.open_slots == 3


def test_leave_room_is_idempotent_for_a_non_member(repository):
    room = _create_room(repository, GameMode.COOP)

    # "alice" was never a member - leaving is still a no-op success, not an
    # error, matching DELETE's usual idempotent semantics.
    repository.leave_room(room.code, "alice")

    assert [p.player_id for p in repository.get_room(room.code).players] == [CREATOR_ID]


def test_leave_room_unknown_room_raises(repository):
    with pytest.raises(RoomNotFoundError):
        repository.leave_room("ZZZZZZ", "alice")


def test_leave_room_by_creator_raises(repository):
    room = _create_room(repository, GameMode.COOP)

    with pytest.raises(HostCannotLeaveRoomError):
        repository.leave_room(room.code, CREATOR_ID)

    # The creator is still a member afterward - the attempt was rejected.
    assert CREATOR_ID in [p.player_id for p in repository.get_room(room.code).players]


def test_leave_room_after_started_raises(repository):
    room = _create_room(repository, GameMode.COOP)
    _join(repository, room, "alice", "Alice")
    repository.start_room(room.code, CREATOR_ID)

    with pytest.raises(CannotLeaveStartedRoomError):
        repository.leave_room(room.code, "alice")

    assert "alice" in [p.player_id for p in repository.get_room(room.code).players]


def test_close_room_by_creator_removes_everything(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COMPETITIVE)
    _join(repository, room, "alice", "Alice")
    answer = _room_answer(dynamodb_resource, room.code)
    repository.submit_guess(room.code, CREATOR_ID, answer)

    repository.close_room(room.code, CREATOR_ID)

    with pytest.raises(RoomNotFoundError):
        repository.get_room(room.code)
    table = dynamodb_resource.Table(os.environ["TABLE_NAME"])
    remaining = table.query(
        KeyConditionExpression=repo_module.Key("PK").eq(f"ROOM#{room.code}")
    ).get("Items", [])
    assert remaining == []


def test_close_room_by_non_creator_raises(repository):
    room = _create_room(repository, GameMode.COOP)
    _join(repository, room, "alice", "Alice")

    with pytest.raises(NotRoomCreatorError):
        repository.close_room(room.code, "alice")

    # Nothing was torn down by the rejected attempt.
    assert repository.get_room(room.code) is not None


def test_close_unknown_room_raises(repository):
    with pytest.raises(RoomNotFoundError):
        repository.close_room("ZZZZZZ", CREATOR_ID)


def test_get_room_reflects_joined_players(repository):
    room = _create_room(repository, GameMode.COMPETITIVE)
    _join(repository, room, "alice", "Alice")

    state = repository.get_room(room.code)

    assert state.open_slots == 2
    assert state.is_full is False
    assert len(state.players) == 2
    assert state.is_complete is False


def test_get_room_unknown_code_raises(repository):
    with pytest.raises(RoomNotFoundError):
        repository.get_room("ZZZZZZ")


def test_competitive_guess_scores_match_seed_guess(repository):
    room = _create_room(repository, GameMode.COMPETITIVE)
    seed = room.seed_guesses[0]

    guess = repository.submit_guess(room.code, CREATOR_ID, seed.sequence)

    assert guess.turn == 1
    assert guess.colors_correct == seed.colors_correct
    assert guess.correct_spot == seed.correct_spot


def test_competitive_turn_increments_per_player(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COMPETITIVE)
    wrong = _shifted(_room_answer(dynamodb_resource, room.code), 6)

    first = repository.submit_guess(room.code, CREATOR_ID, wrong)
    second = repository.submit_guess(room.code, CREATOR_ID, wrong)

    assert first.turn == 1
    assert second.turn == 2


def test_competitive_guess_creates_result_when_solved(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COMPETITIVE)
    answer = _room_answer(dynamodb_resource, room.code)

    guess = repository.submit_guess(room.code, CREATOR_ID, answer)

    assert guess.colors_correct == 4
    assert guess.correct_spot == 4
    state = repository.get_room(room.code)
    assert len(state.results) == 1
    assert state.results[0].player_id == CREATOR_ID
    assert state.results[0].guess_count == 1


def test_competitive_guess_after_solved_raises(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COMPETITIVE)
    answer = _room_answer(dynamodb_resource, room.code)
    repository.submit_guess(room.code, CREATOR_ID, answer)

    with pytest.raises(GameAlreadyCompleteError):
        repository.submit_guess(room.code, CREATOR_ID, answer)


def test_room_complete_once_every_player_finishes(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COMPETITIVE)
    _fill_room(repository, room)
    answer = _room_answer(dynamodb_resource, room.code)

    for player_id in [CREATOR_ID, "player0", "player1"]:
        repository.submit_guess(room.code, player_id, answer)
    assert repository.get_room(room.code).is_complete is False

    repository.submit_guess(room.code, "player2", answer)
    assert repository.get_room(room.code).is_complete is True


def test_room_complete_without_being_full(repository, dynamodb_resource):
    # A competitive room doesn't need every seat filled to be "done" - two
    # friends playing to completion is a finished game, not a stuck one.
    room = _create_room(repository, GameMode.COMPETITIVE)
    _join(repository, room, "alice", "Alice")
    answer = _room_answer(dynamodb_resource, room.code)

    repository.submit_guess(room.code, CREATOR_ID, answer)
    assert repository.get_room(room.code).is_complete is False

    repository.submit_guess(room.code, "alice", answer)
    assert repository.get_room(room.code).is_complete is True


def test_competitive_join_allowed_after_start(repository):
    # Unlike co-op, starting a competitive room doesn't lock it - a friend
    # can still join hours later as long as the game isn't finished.
    room = _create_room(repository, GameMode.COMPETITIVE)
    repository.start_room(room.code, CREATOR_ID)

    player = _join(repository, room, "alice", "Alice")

    assert player.player_id == "alice"


def test_competitive_join_rejected_once_complete(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COMPETITIVE)
    answer = _room_answer(dynamodb_resource, room.code)
    repository.submit_guess(room.code, CREATOR_ID, answer)
    assert repository.get_room(room.code).is_complete is True

    with pytest.raises(RoomAlreadyCompleteError):
        _join(repository, room, "alice", "Alice")


def test_guess_by_non_member_raises(repository):
    room = _create_room(repository, GameMode.COMPETITIVE)

    with pytest.raises(PlayerNotInRoomError):
        repository.submit_guess(room.code, "stranger", [1, 2, 3, 4])


def test_submit_guess_wrong_length_raises(repository):
    room = _create_room(repository, GameMode.COMPETITIVE)

    with pytest.raises(ValueError):
        repository.submit_guess(room.code, CREATOR_ID, [1, 2, 3])


def test_submit_guess_out_of_range_value_raises(repository):
    room = _create_room(repository, GameMode.COMPETITIVE)

    with pytest.raises(ValueError):
        repository.submit_guess(room.code, CREATOR_ID, [1, 2, 3, 99])


def test_coop_requires_started_room(repository):
    room = _create_room(repository, GameMode.COOP)
    _fill_room(repository, room)

    with pytest.raises(RoomNotReadyError):
        repository.submit_guess(room.code, CREATOR_ID, [1, 2, 3, 4])


def test_coop_allows_guesses_with_fewer_than_max_players_once_started(
    repository, dynamodb_resource
):
    # The host can start a co-op round with as few as 2 players - the client
    # doesn't require every one of the 4 seats to be filled - so guessing and
    # turn rotation must work over however many players actually joined.
    room = _create_room(repository, GameMode.COOP)
    _join(repository, room, "player0", "Player 0")
    repository.start_room(room.code, CREATOR_ID)
    wrong = _shifted(_room_answer(dynamodb_resource, room.code), 6)

    first = repository.submit_guess(room.code, CREATOR_ID, wrong)
    assert first.turn == 1
    state = repository.get_room(room.code)
    assert state.next_player_id == "player0"

    second = repository.submit_guess(room.code, "player0", wrong)
    assert second.turn == 2
    assert repository.get_room(room.code).next_player_id == CREATOR_ID


def test_coop_enforces_turn_order(repository):
    room = _create_room(repository, GameMode.COOP)
    _fill_room(repository, room)
    repository.start_room(room.code, CREATOR_ID)

    with pytest.raises(NotYourTurnError):
        repository.submit_guess(room.code, "player0", [1, 2, 3, 4])


def test_coop_turn_rotates_through_players(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COOP)
    _fill_room(repository, room)
    repository.start_room(room.code, CREATOR_ID)
    wrong = _shifted(_room_answer(dynamodb_resource, room.code), 6)

    first = repository.submit_guess(room.code, CREATOR_ID, wrong)
    assert first.turn == 1
    assert repository.get_room(room.code).next_player_id == "player0"

    second = repository.submit_guess(room.code, "player0", wrong)
    assert second.turn == 2


def test_coop_marks_solved_and_blocks_further_guesses(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COOP)
    _fill_room(repository, room)
    repository.start_room(room.code, CREATOR_ID)
    answer = _room_answer(dynamodb_resource, room.code)

    guess = repository.submit_guess(room.code, CREATOR_ID, answer)

    assert guess.correct_spot == 4
    state = repository.get_room(room.code)
    assert state.solved is True
    assert state.is_complete is True

    with pytest.raises(GameAlreadyCompleteError):
        repository.submit_guess(room.code, "player0", answer)


def test_seed_guesses_are_unique_and_never_winning(repository):
    # With the default 4/6 config, collisions are rare under normal random
    # operation, but the guarantee should still hold every time.
    room = _create_room(repository, GameMode.COMPETITIVE)

    sequences = [tuple(s.sequence) for s in room.seed_guesses]
    assert len(sequences) == len(set(sequences))
    assert all(s.correct_spot < 4 for s in room.seed_guesses)


def test_seed_guesses_discard_duplicates(monkeypatch):
    answer = [1, 1, 1, 1]
    # The second candidate duplicates the first (already-accepted) one, so
    # it must be discarded and replaced rather than kept as-is.
    candidates = iter([[2, 2, 2, 2], [2, 2, 2, 2], [3, 3, 3, 3], [4, 4, 4, 4], [5, 5, 5, 5]])
    monkeypatch.setattr(
        repo_module, "_random_sequence", lambda length, pool, allow_repeats: next(candidates)
    )

    seeds = repo_module._generate_seed_guesses(answer, 4, 6, True)

    sequences = [tuple(s.sequence) for s in seeds]
    assert len(seeds) == 4
    assert len(sequences) == len(set(sequences))


def test_seed_guesses_discard_winning_move(monkeypatch):
    answer = [1, 2, 3, 4]
    # The first candidate is a perfect match on the answer, so it must be
    # discarded rather than handed to a player as a "free" solved seed.
    candidates = iter([[1, 2, 3, 4], [2, 2, 2, 2], [3, 3, 3, 3], [4, 4, 4, 4], [5, 5, 5, 5]])
    monkeypatch.setattr(
        repo_module, "_random_sequence", lambda length, pool, allow_repeats: next(candidates)
    )

    seeds = repo_module._generate_seed_guesses(answer, 4, 6, True)

    assert len(seeds) == 4
    assert all(tuple(s.sequence) != tuple(answer) for s in seeds)
    assert all(s.correct_spot < 4 for s in seeds)


def test_seed_guesses_raise_when_no_valid_guess_exists(monkeypatch):
    # A single-color, single-position "answer" leaves no non-winning
    # sequence to generate at all - this must fail loudly, not hang.
    monkeypatch.setattr(repo_module, "_random_sequence", lambda length, pool, allow_repeats: [1])

    with pytest.raises(RuntimeError):
        repo_module._generate_seed_guesses([1], 1, 1, True)


def test_no_repeats_answer_has_distinct_values(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COMPETITIVE, allow_repeats=False)

    answer = _room_answer(dynamodb_resource, room.code)

    assert len(set(answer)) == len(answer)


def test_no_repeats_seed_guesses_have_distinct_values(repository):
    room = _create_room(repository, GameMode.COMPETITIVE, allow_repeats=False)

    for seed in room.seed_guesses:
        assert len(set(seed.sequence)) == len(seed.sequence)


def test_no_repeats_room_rejects_a_guess_with_duplicate_values(repository):
    room = _create_room(repository, GameMode.COMPETITIVE, allow_repeats=False)

    with pytest.raises(ValueError):
        repository.submit_guess(room.code, CREATOR_ID, [1, 1, 2, 3])


def test_room_create_rejects_no_repeats_with_too_small_a_pool():
    # Only 3 distinct colors, but 5 positions to fill without repeating one -
    # mathematically impossible, so this must be rejected at request time.
    with pytest.raises(ValidationError):
        RoomCreate(
            mode=GameMode.COMPETITIVE,
            sequence_length=5,
            color_pool_size=3,
            allow_repeats=False,
            player_id=CREATOR_ID,
            display_name=CREATOR_NAME,
        )


def test_competitive_guess_limit_is_enforced(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COMPETITIVE, max_guesses=2)
    wrong = _shifted(_room_answer(dynamodb_resource, room.code), 6)

    repository.submit_guess(room.code, CREATOR_ID, wrong)
    repository.submit_guess(room.code, CREATOR_ID, wrong)

    # The 2nd (final allowed) guess already wrote an unsolved RESULT# for
    # this player - see test_exhausting_guesses_without_winning_still_
    # finishes_player - so a 3rd attempt hits GameAlreadyCompleteError
    # (checked first) rather than a guess-limit-specific error.
    with pytest.raises(GameAlreadyCompleteError):
        repository.submit_guess(room.code, CREATOR_ID, wrong)


def test_exhausting_guesses_without_winning_still_finishes_player(repository, dynamodb_resource):
    # A player who uses every allowed guess without solving it still counts
    # as "finished" - otherwise a room could never complete just because
    # someone never solved it.
    room = _create_room(repository, GameMode.COMPETITIVE, max_guesses=2)
    wrong = _shifted(_room_answer(dynamodb_resource, room.code), 6)

    repository.submit_guess(room.code, CREATOR_ID, wrong)
    repository.submit_guess(room.code, CREATOR_ID, wrong)

    state = repository.get_room(room.code)
    assert len(state.results) == 1
    assert state.results[0].player_id == CREATOR_ID
    assert state.results[0].solved is False
    assert state.results[0].guess_count == 2
    # A single-player room where that player exhausted their guesses is a
    # complete game, same as if they'd solved it.
    assert state.is_complete is True

    # Now that they have a result, any further guess is rejected the same
    # way it would be after a genuine win.
    with pytest.raises(GameAlreadyCompleteError):
        repository.submit_guess(room.code, CREATOR_ID, wrong)


def test_winning_result_is_marked_solved(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COMPETITIVE)
    answer = _room_answer(dynamodb_resource, room.code)

    repository.submit_guess(room.code, CREATOR_ID, answer)

    state = repository.get_room(room.code)
    assert state.results[0].solved is True


def test_coop_exhausting_guesses_finishes_the_team_as_a_loss(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COOP, max_guesses=2)
    _fill_room(repository, room)
    repository.start_room(room.code, CREATOR_ID)
    wrong = _shifted(_room_answer(dynamodb_resource, room.code), 6)

    repository.submit_guess(room.code, CREATOR_ID, wrong)
    # The 2nd (limit-reaching) guess itself finishes the room - the team
    # never gets stuck forever just because nobody solved it in time.
    repository.submit_guess(room.code, "player0", wrong)

    state = repository.get_room(room.code)
    assert state.is_complete is True
    assert state.solved is False

    # Since the room is already finished, a 3rd attempt is rejected as
    # "already complete", not "out of guesses" - there's no guess left to
    # reject on its own terms, the round is simply over.
    with pytest.raises(GameAlreadyCompleteError):
        repository.submit_guess(room.code, "player1", wrong)


def test_start_room_by_creator_marks_started(repository):
    room = _create_room(repository, GameMode.COOP)

    state = repository.start_room(room.code, CREATOR_ID)

    assert state.started is True
    assert state.started_at is not None


def test_start_room_is_idempotent_for_creator(repository):
    room = _create_room(repository, GameMode.COOP)

    first = repository.start_room(room.code, CREATOR_ID)
    second = repository.start_room(room.code, CREATOR_ID)

    assert first.started_at == second.started_at


def test_start_room_by_non_creator_raises(repository):
    room = _create_room(repository, GameMode.COOP)
    _join(repository, room, "alice", "Alice")

    with pytest.raises(NotRoomCreatorError):
        repository.start_room(room.code, "alice")


def test_start_unknown_room_raises(repository):
    with pytest.raises(RoomNotFoundError):
        repository.start_room("ZZZZZZ", CREATOR_ID)


def test_join_after_started_is_rejected(repository):
    room = _create_room(repository, GameMode.COOP)
    repository.start_room(room.code, CREATOR_ID)

    with pytest.raises(RoomAlreadyStartedError):
        _join(repository, room, "alice", "Alice")


def test_rejoin_after_started_still_works_for_existing_player(repository):
    room = _create_room(repository, GameMode.COOP)
    _join(repository, room, "alice", "Alice")
    repository.start_room(room.code, CREATOR_ID)

    # Not a new join - just confirming membership already granted before
    # the room started, so this must not be rejected.
    player = _join(repository, room, "alice", "Alice")

    assert player.player_id == "alice"


def test_create_room_hides_answer_by_default(repository):
    room = _create_room(repository, GameMode.COMPETITIVE)

    assert room.answer is None


def test_create_room_reveals_answer_when_requested(repository, dynamodb_resource):
    room = repository.create_room(
        GameMode.COMPETITIVE,
        4,
        6,
        allow_repeats=True,
        max_guesses=10,
        creator_player_id=CREATOR_ID,
        creator_display_name=CREATOR_NAME,
        reveal_answer=True,
    )

    real_answer = _room_answer(dynamodb_resource, room.code)
    assert room.answer == real_answer


def test_get_room_hides_answer_by_default(repository):
    room = _create_room(repository, GameMode.COMPETITIVE)

    assert repository.get_room(room.code).answer is None


def test_get_room_reveals_answer_when_requested(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COMPETITIVE)

    state = repository.get_room(room.code, reveal_answer=True)

    assert state.answer == _room_answer(dynamodb_resource, room.code)


def test_start_room_hides_answer_by_default(repository):
    room = _create_room(repository, GameMode.COOP)

    assert repository.start_room(room.code, CREATOR_ID).answer is None


def test_start_room_reveals_answer_when_requested(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COOP)

    state = repository.start_room(room.code, CREATOR_ID, reveal_answer=True)

    assert state.answer == _room_answer(dynamodb_resource, room.code)


def test_list_rooms_for_player_includes_every_room_joined(repository):
    room1 = _create_room(repository, GameMode.COMPETITIVE)
    room2 = _create_room(repository, GameMode.COOP)
    _join(repository, room1, "alice", "Alice")
    _join(repository, room2, "alice", "Alice")
    # A room alice never joined shouldn't show up in her list.
    _create_room(repository, GameMode.COMPETITIVE)

    summaries = repository.list_rooms_for_player("alice")

    codes = {s.code for s in summaries}
    assert codes == {room1.code, room2.code}


def test_list_rooms_for_player_orders_most_recently_joined_first(repository):
    room1 = _create_room(repository, GameMode.COOP)
    room2 = _create_room(repository, GameMode.COOP)
    _join(repository, room1, "alice", "Alice")
    _join(repository, room2, "alice", "Alice")

    summaries = repository.list_rooms_for_player("alice")

    assert [s.code for s in summaries] == [room2.code, room1.code]


def test_list_rooms_for_player_reflects_started_and_complete(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COMPETITIVE)
    answer = _room_answer(dynamodb_resource, room.code)

    waiting = repository.list_rooms_for_player(CREATOR_ID)[0]
    assert waiting.started is False
    assert waiting.is_complete is False

    repository.start_room(room.code, CREATOR_ID)
    in_progress = repository.list_rooms_for_player(CREATOR_ID)[0]
    assert in_progress.started is True
    assert in_progress.is_complete is False

    repository.submit_guess(room.code, CREATOR_ID, answer)
    done = repository.list_rooms_for_player(CREATOR_ID)[0]
    assert done.is_complete is True


def test_list_rooms_for_player_flags_when_current_player_has_finished(
    repository, dynamodb_resource
):
    room = _create_room(repository, GameMode.COMPETITIVE)
    _join(repository, room, "alice", "Alice")
    answer = _room_answer(dynamodb_resource, room.code)

    repository.submit_guess(room.code, CREATOR_ID, answer)

    creator_summary = repository.list_rooms_for_player(CREATOR_ID)[0]
    alice_summary = repository.list_rooms_for_player("alice")[0]

    # Alice hasn't finished yet, so the room as a whole isn't complete - "won"
    # can't be decided for either player until it is.
    assert creator_summary.has_current_player_finished is True
    assert creator_summary.is_complete is False
    assert creator_summary.did_current_player_win is None
    assert alice_summary.has_current_player_finished is False
    assert alice_summary.did_current_player_win is None


def test_list_rooms_for_player_flags_win_and_loss_once_room_complete(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COMPETITIVE, max_guesses=2)
    _join(repository, room, "alice", "Alice")
    answer = _room_answer(dynamodb_resource, room.code)
    wrong = _shifted(answer, 6)

    repository.submit_guess(room.code, CREATOR_ID, answer)
    repository.submit_guess(room.code, "alice", wrong)
    repository.submit_guess(room.code, "alice", wrong)  # exhausts guesses, never solves

    creator_summary = repository.list_rooms_for_player(CREATOR_ID)[0]
    alice_summary = repository.list_rooms_for_player("alice")[0]

    assert creator_summary.is_complete is True
    assert creator_summary.did_current_player_win is True
    assert alice_summary.has_current_player_finished is True
    assert alice_summary.did_current_player_win is False


def test_list_rooms_for_player_treats_tie_as_a_win_for_both(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COMPETITIVE)
    _join(repository, room, "alice", "Alice")
    answer = _room_answer(dynamodb_resource, room.code)

    repository.submit_guess(room.code, CREATOR_ID, answer)
    repository.submit_guess(room.code, "alice", answer)

    creator_summary = repository.list_rooms_for_player(CREATOR_ID)[0]
    alice_summary = repository.list_rooms_for_player("alice")[0]

    assert creator_summary.did_current_player_win is True
    assert alice_summary.did_current_player_win is True


def test_list_rooms_for_player_coop_finishes_and_wins_together(repository, dynamodb_resource):
    room = _create_room(repository, GameMode.COOP)
    _fill_room(repository, room)
    repository.start_room(room.code, CREATOR_ID)
    answer = _room_answer(dynamodb_resource, room.code)

    for player_id in [CREATOR_ID, "player0", "player1"]:
        repository.submit_guess(room.code, player_id, _shifted(answer, 6))
    repository.submit_guess(room.code, "player2", answer)  # solves it

    summary = repository.list_rooms_for_player(CREATOR_ID)[0]
    assert summary.has_current_player_finished is True
    assert summary.did_current_player_win is True


def test_list_rooms_for_player_coop_finishes_and_loses_together(repository, dynamodb_resource):
    # A team that runs out of guesses shares the loss just as much as a win -
    # "My Games" must never badge this "You Won" for any of them.
    room = _create_room(repository, GameMode.COOP, max_guesses=2)
    _fill_room(repository, room)
    repository.start_room(room.code, CREATOR_ID)
    wrong = _shifted(_room_answer(dynamodb_resource, room.code), 6)

    repository.submit_guess(room.code, CREATOR_ID, wrong)
    repository.submit_guess(room.code, "player0", wrong)

    for player_id in [CREATOR_ID, "player0", "player1", "player2"]:
        summary = repository.list_rooms_for_player(player_id)[0]
        assert summary.is_complete is True
        assert summary.has_current_player_finished is True
        assert summary.did_current_player_win is False


def test_list_rooms_for_player_skips_closed_rooms(repository):
    room = _create_room(repository, GameMode.COOP)
    repository.close_room(room.code, CREATOR_ID)

    assert repository.list_rooms_for_player(CREATOR_ID) == []


def test_list_rooms_for_player_with_no_rooms_is_empty(repository):
    assert repository.list_rooms_for_player("nobody") == []


def test_set_hidden_removes_room_from_list(repository):
    room = _create_room(repository, GameMode.COOP)
    assert len(repository.list_rooms_for_player(CREATOR_ID)) == 1

    repository.set_hidden(room.code, CREATOR_ID, True)

    assert repository.list_rooms_for_player(CREATOR_ID) == []


def test_set_hidden_only_affects_that_players_own_list(repository):
    room = _create_room(repository, GameMode.COOP)
    _join(repository, room, "alice", "Alice")

    repository.set_hidden(room.code, CREATOR_ID, True)

    # The creator hid it for themselves - alice still sees it, and the room
    # itself (players, everything) is completely untouched.
    assert repository.list_rooms_for_player(CREATOR_ID) == []
    assert len(repository.list_rooms_for_player("alice")) == 1
    state = repository.get_room(room.code)
    assert len(state.players) == 2


def test_set_hidden_can_be_reversed(repository):
    # A second player has to still be present and not have hidden it too -
    # otherwise hiding the only remaining reference garbage-collects the
    # room out from under this test (see
    # test_set_hidden_deletes_room_once_every_player_has_hidden_it below).
    room = _create_room(repository, GameMode.COOP)
    _join(repository, room, "alice", "Alice")
    repository.set_hidden(room.code, CREATOR_ID, True)

    repository.set_hidden(room.code, CREATOR_ID, False)

    assert len(repository.list_rooms_for_player(CREATOR_ID)) == 1


def test_set_hidden_unknown_room_raises(repository):
    with pytest.raises(RoomNotFoundError):
        repository.set_hidden("ZZZZZZ", CREATOR_ID, True)


def test_set_hidden_non_member_raises(repository):
    room = _create_room(repository, GameMode.COOP)

    with pytest.raises(PlayerNotInRoomError):
        repository.set_hidden(room.code, "stranger", True)


def test_set_hidden_deletes_room_once_every_player_has_hidden_it(repository):
    room = _create_room(repository, GameMode.COOP)
    _join(repository, room, "alice", "Alice")

    repository.set_hidden(room.code, CREATOR_ID, True)
    # Alice hasn't hidden it yet - one live reference remains, so the room
    # must still be fully intact for her.
    assert repository.get_room(room.code) is not None

    repository.set_hidden(room.code, "alice", True)

    # The last reference was just hidden - garbage-collected the same way
    # close_room tears down the whole partition, not merely flagged.
    with pytest.raises(RoomNotFoundError):
        repository.get_room(room.code)


def test_set_hidden_solo_room_deletes_immediately(repository):
    # The creator is the room's only player (no one else ever joined), so
    # hiding it satisfies "every player has hidden it" on the very first call.
    room = _create_room(repository, GameMode.COOP)

    repository.set_hidden(room.code, CREATOR_ID, True)

    with pytest.raises(RoomNotFoundError):
        repository.get_room(room.code)


def test_create_invite_requires_friendship(repository, players_repository):
    room = _create_room(repository, GameMode.COMPETITIVE)

    with pytest.raises(NotFriendsError):
        repository.create_invite(room.code, CREATOR_ID, "bob")


def test_create_invite_requires_inviter_to_be_a_member(repository, players_repository):
    room = _create_room(repository, GameMode.COMPETITIVE)
    bob_code = players_repository.get_or_create_friend_code("bob")
    players_repository.add_friend("outsider", bob_code, nickname="Bob")

    with pytest.raises(PlayerNotInRoomError):
        repository.create_invite(room.code, "outsider", "bob")


def test_create_invite_rejects_someone_already_in_the_room(repository, players_repository):
    room = _create_room(repository, GameMode.COMPETITIVE)
    _join(repository, room, "alice", "Alice")
    alice_code = players_repository.get_or_create_friend_code("alice")
    players_repository.add_friend(CREATOR_ID, alice_code, nickname="Alice")

    with pytest.raises(AlreadyInRoomError):
        repository.create_invite(room.code, CREATOR_ID, "alice")


def test_create_invite_appears_on_both_the_room_and_the_invitee(repository, players_repository):
    room = _create_room(repository, GameMode.COMPETITIVE)
    bob_code = players_repository.get_or_create_friend_code("bob")
    players_repository.add_friend(CREATOR_ID, bob_code, nickname="Bob")

    invite = repository.create_invite(room.code, CREATOR_ID, "bob")

    assert invite.room_code == room.code
    assert invite.inviter_player_id == CREATOR_ID
    assert invite.inviter_display_name == CREATOR_NAME
    assert invite.invitee_player_id == "bob"

    # The room's own view of who's been invited.
    state = repository.get_room(room.code)
    assert [i.invitee_player_id for i in state.invites] == ["bob"]

    # Bob's own view - reachable without knowing the room code up front.
    bob_invites = repository.list_invites_for_player("bob")
    assert [i.room_code for i in bob_invites] == [room.code]


def test_create_invite_is_idempotent(repository, players_repository):
    room = _create_room(repository, GameMode.COMPETITIVE)
    bob_code = players_repository.get_or_create_friend_code("bob")
    players_repository.add_friend(CREATOR_ID, bob_code, nickname="Bob")

    repository.create_invite(room.code, CREATOR_ID, "bob")
    repository.create_invite(room.code, CREATOR_ID, "bob")  # re-invite - should not duplicate

    assert len(repository.list_invites_for_player("bob")) == 1


def test_accept_invite_joins_the_room_and_clears_the_invite(repository, players_repository):
    room = _create_room(repository, GameMode.COMPETITIVE)
    bob_code = players_repository.get_or_create_friend_code("bob")
    players_repository.add_friend(CREATOR_ID, bob_code, nickname="Bob")
    repository.create_invite(room.code, CREATOR_ID, "bob")

    player = repository.accept_invite(room.code, "bob", "Bobby")

    assert player.player_id == "bob"
    assert player.display_name == "Bobby"
    state = repository.get_room(room.code)
    assert "bob" in {p.player_id for p in state.players}
    assert state.invites == []
    assert repository.list_invites_for_player("bob") == []


def test_accept_invite_respects_room_full(repository, players_repository):
    room = _create_room(repository, GameMode.COMPETITIVE)
    _fill_room(repository, room)
    dave_code = players_repository.get_or_create_friend_code("dave")
    players_repository.add_friend(CREATOR_ID, dave_code, nickname="Dave")
    repository.create_invite(room.code, CREATOR_ID, "dave")

    # create_invite doesn't pre-check capacity - join_room is still the one
    # source of truth for whether a join is actually allowed to happen.
    with pytest.raises(RoomFullError):
        repository.accept_invite(room.code, "dave", "Dave")


def test_accept_invite_unknown_raises(repository):
    room = _create_room(repository, GameMode.COMPETITIVE)

    with pytest.raises(InviteNotFoundError):
        repository.accept_invite(room.code, "bob", "Bobby")


def test_decline_invite_clears_it_without_joining(repository, players_repository):
    room = _create_room(repository, GameMode.COMPETITIVE)
    bob_code = players_repository.get_or_create_friend_code("bob")
    players_repository.add_friend(CREATOR_ID, bob_code, nickname="Bob")
    repository.create_invite(room.code, CREATOR_ID, "bob")

    repository.decline_invite(room.code, "bob")

    state = repository.get_room(room.code)
    assert "bob" not in {p.player_id for p in state.players}
    assert state.invites == []
    assert repository.list_invites_for_player("bob") == []


def test_decline_invite_unknown_raises(repository):
    room = _create_room(repository, GameMode.COMPETITIVE)

    with pytest.raises(InviteNotFoundError):
        repository.decline_invite(room.code, "bob")
