from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class FriendCode(BaseModel):
    """A player's own, permanent, shareable code - shown as text/QR/share
    sheet so someone else can redeem it to become mutual friends. Never
    expires and is the same every time for a given player_id."""

    friend_code: str


class AddFriend(BaseModel):
    model_config = ConfigDict(extra="forbid")

    friend_code: str = Field(..., min_length=1, max_length=16)
    # Chosen by the player adding the friend, purely local to their own
    # friends list - there's no shared "real name" to pull from, since
    # display_name only ever exists scoped to a single room.
    nickname: str = Field(..., min_length=1, max_length=40)


class RenameFriend(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nickname: str = Field(..., min_length=1, max_length=40)


class RegisterDeviceToken(BaseModel):
    """A device registering (or re-registering) itself to receive push
    notifications. `environment` tells the server which of the two APNs
    platform applications (sandbox vs production) this token belongs to -
    APNs treats them as entirely separate services, so a token issued to a
    TestFlight/debug build is meaningless against the production one and
    vice versa."""

    model_config = ConfigDict(extra="forbid")

    device_token: str = Field(..., min_length=1, max_length=200)
    environment: Literal["sandbox", "production"]


class Friend(BaseModel):
    # Same shape as room.py's player_id field - it's the same player_id a
    # client already generates and sends everywhere else.
    player_id: str = Field(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    # None until this side renames them - the player on the other end of a
    # redemption never typed a nickname themselves, so there's nothing
    # honest to default it to.
    nickname: str | None = None
    added_at: str


class FriendList(BaseModel):
    """GET /players/{player_id}/friends"""

    friends: list[Friend]
