from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class GameMode(StrEnum):
    COMPETITIVE = "competitive"
    COOP = "coop"


class RoomCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: GameMode
    sequence_length: int = Field(default=4, ge=3, le=8)
    color_pool_size: int = Field(default=6, ge=2, le=10)


class SeedGuess(BaseModel):
    sequence: list[int]
    colors_correct: int
    correct_spot: int


class Room(BaseModel):
    """Room metadata as returned to clients - the secret answer is never included."""

    code: str
    mode: GameMode
    sequence_length: int
    color_pool_size: int
    seed_guesses: list[SeedGuess] = Field(default_factory=list)
    created_at: str


class PlayerJoin(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # No "#" - that's the delimiter used internally in DynamoDB sort keys.
    player_id: str = Field(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    display_name: str = Field(..., min_length=1, max_length=40)


class Player(BaseModel):
    slot: int
    player_id: str
    display_name: str
    joined_at: str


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


class RoomState(BaseModel):
    """Full room view returned by GET /rooms/{code}."""

    code: str
    mode: GameMode
    sequence_length: int
    color_pool_size: int
    seed_guesses: list[SeedGuess]
    created_at: str
    players: list[Player]
    open_slots: int
    is_full: bool
    guesses: list[Guess]
    results: list[PlayerResult] = Field(default_factory=list)  # competitive only
    solved: bool | None = None  # co-op only
    is_complete: bool
    next_player_id: str | None = None  # co-op only, while not yet complete
