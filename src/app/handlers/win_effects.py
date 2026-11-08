from __future__ import annotations

from aws_lambda_powertools import Logger
from aws_lambda_powertools.event_handler.api_gateway import Router
from aws_lambda_powertools.event_handler.exceptions import BadRequestError
from pydantic import ValidationError

from app.exceptions import WinEffectNotFoundError
from app.handlers.players import repository
from app.models.win_effect import (
    WIN_EFFECT_CATALOG,
    WIN_EFFECTS_BY_ID,
    EquippedWinEffect,
    EquipWinEffect,
    WinEffectCatalog,
)

logger = Logger()
router = Router()


@router.get("/win-effects")
def list_win_effects():
    """The full win-effect catalog - see handlers/themes.py's list_themes for
    why this is public, unauthenticated, and safe to change with a backend
    deploy alone.
    """
    return WinEffectCatalog(win_effects=WIN_EFFECT_CATALOG).model_dump()


@router.get("/players/<player_id>/equipped-win-effect")
def get_equipped_win_effect(player_id: str):
    return EquippedWinEffect(
        effect_id=repository.get_equipped_win_effect(player_id)
    ).model_dump()


@router.put("/players/<player_id>/equipped-win-effect")
def set_equipped_win_effect(player_id: str):
    try:
        payload = EquipWinEffect.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    if payload.effect_id not in WIN_EFFECTS_BY_ID:
        raise WinEffectNotFoundError(payload.effect_id)

    repository.set_equipped_win_effect(player_id, payload.effect_id)
    return EquippedWinEffect(effect_id=payload.effect_id).model_dump()
