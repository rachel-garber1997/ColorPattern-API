class DomainError(Exception):
    """Base class for errors raised by the domain/repository layer."""


class RoomNotFoundError(DomainError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(f"Room '{code}' not found")


class RoomFullError(DomainError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(f"Room '{code}' is full")


class RoomAlreadyStartedError(DomainError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(f"Room '{code}' has already started and is no longer joinable")


class RoomAlreadyCompleteError(DomainError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(f"Room '{code}' has already finished and is no longer joinable")


class NotRoomCreatorError(DomainError):
    """Raised for any creator-only action (starting or closing a room)."""

    def __init__(self, code: str, player_id: str):
        self.code = code
        self.player_id = player_id
        super().__init__(
            f"Player '{player_id}' did not create room '{code}' and cannot perform this action"
        )


class RoomNotReadyError(DomainError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(f"Room '{code}' is still waiting for players to join")


class PlayerNotInRoomError(DomainError):
    def __init__(self, code: str, player_id: str):
        self.code = code
        self.player_id = player_id
        super().__init__(f"Player '{player_id}' has not joined room '{code}'")


class NotYourTurnError(DomainError):
    def __init__(self, code: str, player_id: str):
        self.code = code
        self.player_id = player_id
        super().__init__(f"It is not player '{player_id}''s turn in room '{code}'")


class GameAlreadyCompleteError(DomainError):
    def __init__(self, message: str):
        super().__init__(message)


class GuessLimitReachedError(DomainError):
    def __init__(self, message: str):
        super().__init__(message)


class HostCannotLeaveRoomError(DomainError):
    def __init__(self, code: str, player_id: str):
        self.code = code
        self.player_id = player_id
        super().__init__(
            f"Player '{player_id}' created room '{code}' and cannot leave it - "
            "close the room instead"
        )


class CannotLeaveStartedRoomError(DomainError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(f"Room '{code}' has already started - players can no longer leave")


class FriendCodeNotFoundError(DomainError):
    def __init__(self, friend_code: str):
        self.friend_code = friend_code
        super().__init__(f"Friend code '{friend_code}' is not valid")


class CannotFriendSelfError(DomainError):
    def __init__(self, player_id: str):
        self.player_id = player_id
        super().__init__(f"Player '{player_id}' cannot add themselves as a friend")


class FriendNotFoundError(DomainError):
    def __init__(self, player_id: str, friend_player_id: str):
        self.player_id = player_id
        self.friend_player_id = friend_player_id
        super().__init__(f"Player '{player_id}' has no friend '{friend_player_id}'")


class NotFriendsError(DomainError):
    def __init__(self, player_id: str, friend_player_id: str):
        self.player_id = player_id
        self.friend_player_id = friend_player_id
        super().__init__(
            f"Player '{friend_player_id}' is not one of player '{player_id}''s friends - "
            "invites can only be sent to friends"
        )


class AlreadyInRoomError(DomainError):
    def __init__(self, code: str, player_id: str):
        self.code = code
        self.player_id = player_id
        super().__init__(f"Player '{player_id}' is already in room '{code}'")


class InviteNotFoundError(DomainError):
    def __init__(self, code: str, invitee_player_id: str):
        self.code = code
        self.invitee_player_id = invitee_player_id
        super().__init__(f"No pending invite for player '{invitee_player_id}' in room '{code}'")


class ThemeNotFoundError(DomainError):
    def __init__(self, theme_id: str):
        self.theme_id = theme_id
        super().__init__(f"Theme '{theme_id}' does not exist")


class WinEffectNotFoundError(DomainError):
    def __init__(self, effect_id: str):
        self.effect_id = effect_id
        super().__init__(f"Win effect '{effect_id}' does not exist")


class ProfileFlourishNotFoundError(DomainError):
    def __init__(self, flourish_id: str):
        self.flourish_id = flourish_id
        super().__init__(f"Profile flourish '{flourish_id}' does not exist")
