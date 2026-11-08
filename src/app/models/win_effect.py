from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

DEFAULT_WIN_EFFECT_ID = "confetti"


class WinEffect(BaseModel):
    effect_id: str
    display_name: str
    description: str
    # A soft tint the client shows behind this effect's preview - see
    # Theme.accent_color_hex in theme.py for the same idea.
    accent_color_hex: str


# Unlike a peg theme's icons (drawn from an enormous, mostly-generic SF
# Symbol library), each win effect names one of a small, fixed set of
# animations already built into the client (see WinEffects.swift) - there's
# no equivalent "pick any system glyph" trick for a whole animated sequence.
# That means a brand new *kind* of effect still needs an app update, but
# everything else about this catalog - names, descriptions, ordering, which
# effects are currently offered - is free to change with a backend deploy
# alone.
WIN_EFFECT_CATALOG: list[WinEffect] = [
    WinEffect(
        effect_id="confetti",
        display_name="Confetti",
        description="The original burst of color.",
        accent_color_hex="#F2F2F7",
    ),
    WinEffect(
        effect_id="fireworks",
        display_name="Fireworks",
        description="Bursts of sparks light up the screen.",
        accent_color_hex="#1C1B2E",
    ),
    WinEffect(
        effect_id="streamers",
        display_name="Streamers",
        description="Ribbons sway down from above.",
        accent_color_hex="#FCEFD9",
    ),
]

WIN_EFFECTS_BY_ID: dict[str, WinEffect] = {
    effect.effect_id: effect for effect in WIN_EFFECT_CATALOG
}


class EquipWinEffect(BaseModel):
    model_config = ConfigDict(extra="forbid")

    effect_id: str = Field(..., min_length=1, max_length=64)


class WinEffectCatalog(BaseModel):
    """GET /win-effects"""

    win_effects: list[WinEffect]


class EquippedWinEffect(BaseModel):
    """GET and PUT /players/{player_id}/equipped-win-effect - always a real
    effect_id, falling back to DEFAULT_WIN_EFFECT_ID."""

    effect_id: str
