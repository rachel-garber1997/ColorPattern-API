from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class GameMode(StrEnum):
    COMPETITIVE = "competitive"
    COOP = "coop"


class RoomCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: GameMode
    sequence_length: int = Field(default=4, ge=3, le=8)
    color_pool_size: int = Field(default=6, ge=2, le=10)
    allow_repeats: bool = True
    # A generous cap, not a "you lose after this many" rule - effectively
    # unlimited for how this game is actually played, just a ceiling on how
    # many guess rows one player/room can write.
    max_guesses: int = Field(default=10, ge=1, le=50)
    # The creator, auto-joined as the room's first player. Recorded as
    # created_by so only they can later start the game.
    player_id: str = Field(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    display_name: str = Field(..., min_length=1, max_length=40)

    @model_validator(mode="after")
    def _check_repeats_are_possible(self) -> RoomCreate:
        if not self.allow_repeats and self.color_pool_size < self.sequence_length:
            raise ValueError(
                "color_pool_size must be >= sequence_length when allow_repeats is false - "
                "there aren't enough distinct colors to fill the sequence without repeats"
            )
        return self


class SeedGuess(BaseModel):
    sequence: list[int]
    colors_correct: int
    correct_spot: int


class Room(BaseModel):
    """Room metadata as returned to clients.

    The secret answer is never included, except `answer` - which is only
    ever populated by the handler in dev, and only when the caller opts in
    via the X-Debug-Answer header. See handlers/rooms.py.
    """

    code: str
    mode: GameMode
    sequence_length: int
    color_pool_size: int
    allow_repeats: bool
    max_guesses: int
    created_by: str
    seed_guesses: list[SeedGuess] = Field(default_factory=list)
    created_at: str
    answer: list[int] | None = None


class PlayerJoin(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Required so a competitive room's code can't be joined through the
    # co-op flow (or vice versa) - checked against the room's actual mode
    # server-side; a mismatch is treated as if the code doesn't exist.
    mode: GameMode
    # No "#" - that's the delimiter used internally in DynamoDB sort keys.
    player_id: str = Field(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    display_name: str = Field(..., min_length=1, max_length=40)


class Player(BaseModel):
    player_id: str
    display_name: str
    joined_at: str
    is_ready: bool = False


class SetReady(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_ready: bool = True


class SetHidden(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Purely a per-player display preference for GET /players/{playerId}/rooms
    # - never affects the shared room (other players, is_complete, results
    # all stay exactly as they were). Defaults true so PUT .../hidden with no
    # body means "hide it", matching SetReady's default-true convention.
    hidden: bool = True


class RoomStart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    player_id: str = Field(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class RoomClose(BaseModel):
    model_config = ConfigDict(extra="forbid")

    player_id: str = Field(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class GuessSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    player_id: str = Field(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    # Loose static bound; the exact length must match the room's
    # sequence_length, which is only known once the room is loaded, so
    # that check happens in the repository layer instead of here.
    sequence: list[int] = Field(..., min_length=1, max_length=8)


class Guess(BaseModel):
    turn: int
    player_id: str
    sequence: list[int]
    colors_correct: int
    correct_spot: int
    guessed_at: str


class PlayerResult(BaseModel):
    player_id: str
    guess_count: int
    solved_at: str
    # True if this guess_count'th guess actually solved it; False means the
    # player used every allowed guess without solving - still "finished" for
    # is_complete's purposes, just not a win.
    solved: bool = True


class RoomSummary(BaseModel):
    """One row of GET /players/{playerId}/rooms - just enough to sort a
    room into a waiting/in-progress/done list without pulling its full
    guess history and seed guesses."""

    code: str
    mode: GameMode
    created_by: str
    created_at: str
    players_count: int
    max_players: int
    started: bool
    is_complete: bool
    # Whether the player this list was requested for has personally finished
    # their part of this room - for competitive, they have a RESULT#; for
    # co-op there's no per-player split, so this just mirrors is_complete.
    # Lets a client tell "it's your turn" apart from "waiting on others"
    # without pulling the full room state for every row in the list.
    has_current_player_finished: bool
    # Only meaningful once is_complete is true (None otherwise, including
    # "finished but still waiting on others"): whether this player is one of
    # the (possibly tied) best finishers - solved it, and in no more guesses
    # than anyone else who solved it. A client shouldn't declare "you won" or
    # "you lost" before this is set.
    did_current_player_win: bool | None = None


class InviteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The inviter - must already be a member of the room being invited to.
    player_id: str = Field(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    # Who's being invited - must be one of the inviter's own friends (see
    # PlayersRepository); there's no other way to reach someone with an
    # invite, by design.
    friend_player_id: str = Field(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class InviteAccept(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Still required even though the invite already names the room and the
    # invitee - display_name is per-room, not something a friendship or
    # invite carries over from anywhere else.
    display_name: str = Field(..., min_length=1, max_length=40)


class Invite(BaseModel):
    """An invitation to a specific room, addressed to a specific friend.
    Mirrored under both the room's own partition (so the room can show who's
    been invited) and the invitee's own PROFILE# partition (so they can see
    every invite waiting for them without knowing the room code) - see
    RoomsRepository.create_invite. Resolving it (accept or decline) deletes
    both copies; there's no "declined" history kept."""

    room_code: str
    mode: GameMode
    inviter_player_id: str
    inviter_display_name: str
    invitee_player_id: str
    created_at: str


class RoomState(BaseModel):
    """Full room view returned by GET /rooms/{code}."""

    code: str
    mode: GameMode
    sequence_length: int
    color_pool_size: int
    allow_repeats: bool
    max_guesses: int
    created_by: str
    seed_guesses: list[SeedGuess]
    created_at: str
    players: list[Player]
    open_slots: int
    is_full: bool
    started: bool
    started_at: str | None = None
    guesses: list[Guess]
    results: list[PlayerResult] = Field(default_factory=list)  # competitive only
    solved: bool | None = None  # co-op only
    is_complete: bool
    next_player_id: str | None = None  # co-op only, while not yet complete
    answer: list[int] | None = None  # dev-only, X-Debug-Answer - see Room.answer
    invites: list[Invite] = Field(default_factory=list)  # pending, this room's own view


class RoomList(BaseModel):
    """GET /players/{player_id}/rooms"""

    rooms: list[RoomSummary]


class InviteList(BaseModel):
    """GET /players/{player_id}/invites"""

    invites: list[Invite]
