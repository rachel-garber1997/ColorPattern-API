from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

# Matches GameColor's own CaseIterable order on every client (red, blue,
# green, yellow, orange, purple, pink, cyan, lightPink, gold) - icons[i]
# reskins whichever color a client renders at that same position. The color
# itself, and its 1-based backend index, never changes: a theme only changes
# how an already-scored slot is drawn, never what it means.
COLOR_SLOT_COUNT = 10

DEFAULT_THEME_ID = "classic"


class Theme(BaseModel):
    theme_id: str
    display_name: str
    description: str
    # A distinct SF Symbol name per color slot, so no two pegs in the same
    # theme look alike. `None` means "just the plain color, no icon" - what
    # the built-in Classic theme uses. A client that doesn't recognize a
    # symbol name (an older OS, a typo in a future catalog edit) falls back
    # to the plain color rather than breaking - see PegTheme.swift.
    icons: list[str | None] = Field(..., min_length=COLOR_SLOT_COUNT, max_length=COLOR_SLOT_COUNT)
    # A soft tint the client can use behind the board for this theme - kept
    # to a single hex color, never a bundled image, so a new theme is only
    # ever data returned by /themes, not something that requires an app
    # update to ship.
    accent_color_hex: str


THEME_CATALOG: list[Theme] = [
    Theme(
        theme_id="classic",
        display_name="Classic",
        description="The original pegs.",
        icons=[None] * COLOR_SLOT_COUNT,
        accent_color_hex="#F2F2F7",
    ),
    Theme(
        theme_id="safari",
        display_name="Safari",
        description="A different animal on every peg.",
        icons=[
            "pawprint.fill",
            "tortoise.fill",
            "hare.fill",
            "ladybug.fill",
            "ant.fill",
            "fish.fill",
            "bird.fill",
            "cat.fill",
            "dog.fill",
            "leaf.fill",
        ],
        accent_color_hex="#EDE6D6",
    ),
    Theme(
        theme_id="science-lab",
        display_name="Science lab",
        description="Chemistry, biology, and physics side by side.",
        icons=[
            "testtube.2",
            "cross.vial.fill",
            "microbe.fill",
            "atom",
            "waveform.path.ecg",
            "bolt.fill",
            "gearshape.fill",
            "brain.head.profile",
            "magnifyingglass",
            "thermometer",
        ],
        accent_color_hex="#E3EEF2",
    ),
    Theme(
        theme_id="cosmic",
        display_name="Cosmic",
        description="A small piece of the night sky on every peg.",
        icons=[
            "moon.fill",
            "moon.stars.fill",
            "star.fill",
            "star.circle.fill",
            "sparkles",
            "sun.max.fill",
            "sun.min.fill",
            "cloud.moon.fill",
            "globe",
            "circle.hexagongrid.fill",
        ],
        accent_color_hex="#1C1B2E",
    ),
    Theme(
        theme_id="botanical",
        display_name="Botanical",
        description="A garden through every season.",
        icons=[
            "leaf.fill",
            "leaf.arrow.circlepath",
            "drop.fill",
            "wind",
            "cloud.rain.fill",
            "snowflake",
            "flame.fill",
            "sun.max.fill",
            "ladybug.fill",
            "camera.macro",
        ],
        accent_color_hex="#E8F0E1",
    ),
    Theme(
        theme_id="ocean",
        display_name="Ocean",
        description="Tides, weather, and one lucky fish.",
        icons=[
            "fish.fill",
            "water.waves",
            "drop.fill",
            "humidity.fill",
            "wind",
            "sun.max.fill",
            "cloud.fill",
            "moon.stars.fill",
            "snowflake",
            "thermometer.sun.fill",
        ],
        accent_color_hex="#DCEEF2",
    ),
]

THEMES_BY_ID: dict[str, Theme] = {theme.theme_id: theme for theme in THEME_CATALOG}


class EquipTheme(BaseModel):
    model_config = ConfigDict(extra="forbid")

    theme_id: str = Field(..., min_length=1, max_length=64)


class ThemeCatalog(BaseModel):
    """GET /themes"""

    themes: list[Theme]


class EquippedTheme(BaseModel):
    """GET and PUT /players/{player_id}/equipped-theme - always a real
    theme_id, falling back to DEFAULT_THEME_ID for a player who never chose."""

    theme_id: str
