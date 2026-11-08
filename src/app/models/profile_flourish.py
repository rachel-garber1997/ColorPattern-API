from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

DEFAULT_FLOURISH_ID = "none"


class ProfileFlourish(BaseModel):
    flourish_id: str
    display_name: str
    description: str
    # SF Symbol name for the small badge shown on a player's avatar - None
    # for "no badge," what the default None flourish uses. Same "client
    # falls back quietly on an unrecognized name" reasoning as Theme.icons
    # in theme.py.
    icon: str | None
    accent_color_hex: str


PROFILE_FLOURISH_CATALOG: list[ProfileFlourish] = [
    ProfileFlourish(
        flourish_id="none",
        display_name="None",
        description="No badge - just your name.",
        icon=None,
        accent_color_hex="#8E8E93",
    ),
    ProfileFlourish(
        flourish_id="star",
        display_name="Star",
        description="A gold star badge.",
        icon="star.fill",
        accent_color_hex="#D4A017",
    ),
    ProfileFlourish(
        flourish_id="flame",
        display_name="Flame",
        description="A fiery badge.",
        icon="flame.fill",
        accent_color_hex="#E2572B",
    ),
    ProfileFlourish(
        flourish_id="bolt",
        display_name="Bolt",
        description="A charged-up badge.",
        icon="bolt.fill",
        accent_color_hex="#E8B923",
    ),
    ProfileFlourish(
        flourish_id="crown",
        display_name="Crown",
        description="A regal badge.",
        icon="crown.fill",
        accent_color_hex="#8452C9",
    ),
    ProfileFlourish(
        flourish_id="wave",
        display_name="Wave",
        description="A cool, calm badge.",
        icon="water.waves",
        accent_color_hex="#2E86AB",
    ),
]

PROFILE_FLOURISHES_BY_ID: dict[str, ProfileFlourish] = {
    flourish.flourish_id: flourish for flourish in PROFILE_FLOURISH_CATALOG
}


class EquipProfileFlourish(BaseModel):
    model_config = ConfigDict(extra="forbid")

    flourish_id: str = Field(..., min_length=1, max_length=64)


class ProfileFlourishCatalog(BaseModel):
    """GET /profile-flourishes"""

    profile_flourishes: list[ProfileFlourish]


class EquippedProfileFlourish(BaseModel):
    """GET and PUT /players/{player_id}/equipped-flourish - always a real
    flourish_id, falling back to DEFAULT_FLOURISH_ID."""

    flourish_id: str
