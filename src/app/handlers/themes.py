from __future__ import annotations

from aws_lambda_powertools import Logger
from aws_lambda_powertools.event_handler.api_gateway import Router
from aws_lambda_powertools.event_handler.exceptions import BadRequestError
from pydantic import ValidationError

from app.exceptions import ThemeNotFoundError
from app.handlers.players import repository
from app.models.theme import THEME_CATALOG, THEMES_BY_ID, EquippedTheme, EquipTheme, ThemeCatalog

logger = Logger()
router = Router()


@router.get("/themes")
def list_themes():
    """The full peg/board theme catalog - static, public, and unauthenticated
    of any player context, so a new theme can ship by editing THEME_CATALOG
    and redeploying the backend alone: no app update, no app-store review,
    and no change to GameColor's own color-to-index mapping, which every
    theme reskins but never touches.
    """
    return ThemeCatalog(themes=THEME_CATALOG).model_dump()


@router.get("/players/<player_id>/equipped-theme")
def get_equipped_theme(player_id: str):
    return EquippedTheme(theme_id=repository.get_equipped_theme(player_id)).model_dump()


@router.put("/players/<player_id>/equipped-theme")
def set_equipped_theme(player_id: str):
    try:
        payload = EquipTheme.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    if payload.theme_id not in THEMES_BY_ID:
        raise ThemeNotFoundError(payload.theme_id)

    repository.set_equipped_theme(player_id, payload.theme_id)
    return EquippedTheme(theme_id=payload.theme_id).model_dump()
