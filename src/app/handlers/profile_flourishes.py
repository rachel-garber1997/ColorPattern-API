from __future__ import annotations

from aws_lambda_powertools import Logger
from aws_lambda_powertools.event_handler.api_gateway import Router
from aws_lambda_powertools.event_handler.exceptions import BadRequestError
from pydantic import ValidationError

from app.exceptions import ProfileFlourishNotFoundError
from app.handlers.players import repository
from app.models.profile_flourish import (
    PROFILE_FLOURISH_CATALOG,
    PROFILE_FLOURISHES_BY_ID,
    EquippedProfileFlourish,
    EquipProfileFlourish,
    ProfileFlourishCatalog,
)

logger = Logger()
router = Router()


@router.get("/profile-flourishes")
def list_profile_flourishes():
    """The full profile-flourish catalog - see handlers/themes.py's
    list_themes for why this is public, unauthenticated, and safe to change
    with a backend deploy alone.
    """
    return ProfileFlourishCatalog(profile_flourishes=PROFILE_FLOURISH_CATALOG).model_dump()


@router.get("/players/<player_id>/equipped-flourish")
def get_equipped_flourish(player_id: str):
    # No ownership check on player_id, same as every other player-scoped
    # cosmetic endpoint - a flourish is meant to be visible to other
    # players, so reading someone else's equipped flourish is the whole
    # point, not a leak.
    return EquippedProfileFlourish(
        flourish_id=repository.get_equipped_flourish(player_id)
    ).model_dump()


@router.put("/players/<player_id>/equipped-flourish")
def set_equipped_flourish(player_id: str):
    try:
        payload = EquipProfileFlourish.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    if payload.flourish_id not in PROFILE_FLOURISHES_BY_ID:
        raise ProfileFlourishNotFoundError(payload.flourish_id)

    repository.set_equipped_flourish(player_id, payload.flourish_id)
    return EquippedProfileFlourish(flourish_id=payload.flourish_id).model_dump()
