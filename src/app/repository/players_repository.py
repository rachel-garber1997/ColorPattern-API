from __future__ import annotations

from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from app.exceptions import CannotFriendSelfError, FriendCodeNotFoundError, FriendNotFoundError
from app.models.player import Friend
from app.models.profile_flourish import DEFAULT_FLOURISH_ID
from app.models.theme import DEFAULT_THEME_ID
from app.models.win_effect import DEFAULT_WIN_EFFECT_ID
from app.utils.room_codes import generate_room_code

CODE_GENERATION_ATTEMPTS = 5


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class PlayersRepository:
    """Friends are a different shape of data than rooms entirely: durable,
    not tied to any room, and never TTL'd - a friendship is meant to outlive
    any single game. Kept in its own partition family (`PROFILE#<playerId>`)
    and its own repository, deliberately separate from RoomsRepository's
    `ROOM#<code>` partitions, even though both live in the same DynamoDB
    table.
    """

    def __init__(
        self,
        table_name: str,
        dynamodb_resource=None,
        sns_client=None,
        apns_sandbox_platform_application_arn: str | None = None,
        apns_production_platform_application_arn: str | None = None,
    ):
        resource = dynamodb_resource or boto3.resource("dynamodb")
        self._table = resource.Table(table_name)
        self._sns = sns_client or boto3.client("sns")
        self._apns_sandbox_arn = apns_sandbox_platform_application_arn
        self._apns_production_arn = apns_production_platform_application_arn

    # --- friend code ------------------------------------------------------

    def get_or_create_friend_code(self, player_id: str) -> str:
        """A player's own code is lazily created on first request. It's
        long-lived (something stable enough to put on a QR code you might
        show the same friend more than once), but not permanent - see
        regenerate_friend_code below for why a player might want to replace
        it.
        """
        pk = f"PROFILE#{player_id}"
        existing = self._table.get_item(Key={"PK": pk, "SK": "IDENTITY"}).get("Item")
        if existing is not None:
            return str(existing["friend_code"])

        now = _now_iso()
        code = self._reserve_new_friend_code(player_id)
        try:
            self._table.put_item(
                Item={"PK": pk, "SK": "IDENTITY", "friend_code": code, "created_at": now},
                ConditionExpression="attribute_not_exists(PK)",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            # This player's IDENTITY was created by a concurrent request in
            # the instant since our lookup above - the reverse-lookup row
            # this call just reserved is simply never read (nothing points
            # at it, since IDENTITY holds the code everyone actually uses),
            # so it's harmless to leave behind. Hand back whichever code won.
            return str(
                self._table.get_item(Key={"PK": pk, "SK": "IDENTITY"})["Item"]["friend_code"]
            )
        return code

    def regenerate_friend_code(self, player_id: str) -> str:
        """Invalidates this player's current friend_code (if any) and issues
        a new one in its place - existing friendships are completely
        unaffected, since a friendship is keyed by player_id, not by the
        code that happened to introduce it (the code is only ever consulted
        once, at redemption time, to look up whose it is). This is the
        deliberate alternative to a block list: a leaked or spammed code
        stops working the moment a new one is issued, without touching who's
        already a friend - "change my address," not "ban this person."
        """
        pk = f"PROFILE#{player_id}"
        existing = self._table.get_item(Key={"PK": pk, "SK": "IDENTITY"}).get("Item")
        old_code = str(existing["friend_code"]) if existing is not None else None

        new_code = self._reserve_new_friend_code(player_id)
        now = _now_iso()
        # Unconditional, unlike get_or_create_friend_code's - this call's
        # whole point is to overwrite whatever code was there before.
        self._table.put_item(
            Item={"PK": pk, "SK": "IDENTITY", "friend_code": new_code, "created_at": now}
        )

        if old_code is not None:
            self._table.delete_item(Key={"PK": f"FRIENDCODE#{old_code}", "SK": "PROFILE"})
        return new_code

    def _reserve_new_friend_code(self, player_id: str) -> str:
        """Generates a fresh code and reserves the reverse-lookup row
        (code -> player_id) pointing at it, retrying on a collision. Doesn't
        touch the player's own IDENTITY row - callers decide separately
        whether that's a conditional first-write or an unconditional
        overwrite.
        """
        for _ in range(CODE_GENERATION_ATTEMPTS):
            code = generate_room_code()
            try:
                self._table.put_item(
                    Item={"PK": f"FRIENDCODE#{code}", "SK": "PROFILE", "player_id": player_id},
                    ConditionExpression="attribute_not_exists(PK)",
                )
            except ClientError as exc:
                if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                    continue  # code collision - try another one
                raise
            else:
                return code

        raise RuntimeError("Could not generate a unique friend code after several attempts")

    # --- push notifications -------------------------------------------

    def register_device_token(self, player_id: str, device_token: str, environment: str) -> None:
        """Registers this player's device with APNs (via the SNS platform
        application matching their build's environment) and remembers the
        resulting endpoint - this is what a future "it's your turn" push
        looks up to know where to actually send. Calling this again with the
        same token is effectively a no-op against SNS itself:
        CreatePlatformEndpoint is idempotent for an unchanged token (the same
        token always resolves back to the same EndpointArn), so re-
        registering just refreshes this player's stored copy of it - useful
        for the common case of the OS handing the app a fresh token on
        launch even though it's usually identical to the last one.
        """
        platform_application_arn = self._platform_application_arn(environment)
        response = self._sns.create_platform_endpoint(
            PlatformApplicationArn=platform_application_arn,
            Token=device_token,
        )

        self._table.put_item(
            Item={
                "PK": f"PROFILE#{player_id}",
                "SK": f"DEVICE#{device_token}",
                "device_token": device_token,
                "environment": environment,
                "endpoint_arn": response["EndpointArn"],
                "registered_at": _now_iso(),
            }
        )

    def list_device_endpoints(self, player_id: str) -> list[dict]:
        """Every device this player has registered for push (see
        register_device_token above) - each with its own endpoint_arn and
        environment, since a player may have more than one (a reinstall, a
        second phone, etc). This is what the "it's your turn" DynamoDB
        Streams trigger (app.notifications) looks up to know where to
        actually send.
        """
        items = self._table.query(
            KeyConditionExpression=Key("PK").eq(f"PROFILE#{player_id}")
            & Key("SK").begins_with("DEVICE#"),
        ).get("Items", [])
        return [{"endpoint_arn": i["endpoint_arn"], "environment": i["environment"]} for i in items]

    def _platform_application_arn(self, environment: str) -> str:
        if environment == "sandbox":
            return self._apns_sandbox_arn
        if environment == "production":
            return self._apns_production_arn
        raise ValueError(f"Unknown push environment '{environment}'")

    # --- cosmetics ------------------------------------------------------

    def get_equipped_theme(self, player_id: str) -> str:
        """Which peg/board theme this player currently has equipped -
        defaults to Classic for a player who has never changed it, so there's
        no need to seed every new profile with a row up front.
        """
        item = self._table.get_item(Key={"PK": f"PROFILE#{player_id}", "SK": "EQUIPPED_THEME"}).get(
            "Item"
        )
        return str(item["theme_id"]) if item is not None else DEFAULT_THEME_ID

    def set_equipped_theme(self, player_id: str, theme_id: str) -> None:
        # Unconditional, same as add_friend's own writes - this call's whole
        # point is to overwrite whatever was equipped before. Catalog
        # membership is validated by the caller (see handlers/themes.py),
        # not here - this repository just persists whatever it's handed.
        self._table.put_item(
            Item={
                "PK": f"PROFILE#{player_id}",
                "SK": "EQUIPPED_THEME",
                "theme_id": theme_id,
                "updated_at": _now_iso(),
            }
        )

    def get_equipped_win_effect(self, player_id: str) -> str:
        """Which win effect this player currently has equipped - defaults to
        Confetti for a player who has never changed it, same reasoning as
        get_equipped_theme above.
        """
        item = self._table.get_item(
            Key={"PK": f"PROFILE#{player_id}", "SK": "EQUIPPED_WIN_EFFECT"}
        ).get("Item")
        return str(item["effect_id"]) if item is not None else DEFAULT_WIN_EFFECT_ID

    def set_equipped_win_effect(self, player_id: str, effect_id: str) -> None:
        self._table.put_item(
            Item={
                "PK": f"PROFILE#{player_id}",
                "SK": "EQUIPPED_WIN_EFFECT",
                "effect_id": effect_id,
                "updated_at": _now_iso(),
            }
        )

    def get_equipped_flourish(self, player_id: str) -> str:
        """Which profile flourish this player currently has equipped -
        defaults to None for a player who has never changed it, same
        reasoning as get_equipped_theme above.
        """
        item = self._table.get_item(
            Key={"PK": f"PROFILE#{player_id}", "SK": "EQUIPPED_FLOURISH"}
        ).get("Item")
        return str(item["flourish_id"]) if item is not None else DEFAULT_FLOURISH_ID

    def set_equipped_flourish(self, player_id: str, flourish_id: str) -> None:
        self._table.put_item(
            Item={
                "PK": f"PROFILE#{player_id}",
                "SK": "EQUIPPED_FLOURISH",
                "flourish_id": flourish_id,
                "updated_at": _now_iso(),
            }
        )

    # --- friends ------------------------------------------------------

    def add_friend(self, player_id: str, friend_code: str, nickname: str) -> Friend:
        lookup = self._table.get_item(Key={"PK": f"FRIENDCODE#{friend_code}", "SK": "PROFILE"}).get(
            "Item"
        )
        if lookup is None:
            raise FriendCodeNotFoundError(friend_code)

        friend_player_id = str(lookup["player_id"])
        if friend_player_id == player_id:
            raise CannotFriendSelfError(player_id)

        now = _now_iso()
        # A single redemption is the whole handshake - both sides become
        # friends immediately, not a request the other side has to
        # separately accept. Plain puts (not conditional) so redeeming the
        # same code twice - e.g. a double-tap - just re-confirms the
        # friendship rather than erroring.
        self._table.put_item(
            Item={
                "PK": f"PROFILE#{player_id}",
                "SK": f"FRIEND#{friend_player_id}",
                "friend_player_id": friend_player_id,
                "nickname": nickname,
                "added_at": now,
            }
        )
        try:
            self._table.put_item(
                Item={
                    "PK": f"PROFILE#{friend_player_id}",
                    "SK": f"FRIEND#{player_id}",
                    "friend_player_id": player_id,
                    "nickname": None,
                    "added_at": now,
                },
                # Don't clobber a nickname the other side may have already
                # set for you (e.g. they'd previously redeemed a code you
                # showed them, then this call is a second, independent
                # redemption of the same code by someone re-scanning it).
                ConditionExpression="attribute_not_exists(PK)",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

        return Friend(player_id=friend_player_id, nickname=nickname, added_at=now)

    def list_friends(self, player_id: str) -> list[Friend]:
        items = self._table.query(
            KeyConditionExpression=Key("PK").eq(f"PROFILE#{player_id}")
            & Key("SK").begins_with("FRIEND#"),
        ).get("Items", [])
        friends = [
            Friend(
                player_id=i["friend_player_id"],
                nickname=i.get("nickname"),
                added_at=i["added_at"],
            )
            for i in items
        ]
        # Alphabetical (falling back to player_id for an unnamed friend) -
        # this is a contact list a person scans by name, not a feed sorted
        # by recency.
        return sorted(friends, key=lambda f: (f.nickname or f.player_id).lower())

    def rename_friend(self, player_id: str, friend_player_id: str, nickname: str) -> Friend:
        try:
            response = self._table.update_item(
                Key={"PK": f"PROFILE#{player_id}", "SK": f"FRIEND#{friend_player_id}"},
                UpdateExpression="SET nickname = :n",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeValues={":n": nickname},
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise FriendNotFoundError(player_id, friend_player_id) from exc
            raise

        item = response["Attributes"]
        return Friend(
            player_id=item["friend_player_id"],
            nickname=item.get("nickname"),
            added_at=item["added_at"],
        )

    def remove_friend(self, player_id: str, friend_player_id: str) -> None:
        # Mutual, same as becoming friends was: removing one side's copy
        # removes the other's too, so a friendship can't outlive one party's
        # decision to end it. Plain deletes, same philosophy as leave_room -
        # removing a friendship that's already (partly or fully) gone is a
        # no-op, not an error.
        self._table.delete_item(
            Key={"PK": f"PROFILE#{player_id}", "SK": f"FRIEND#{friend_player_id}"}
        )
        self._table.delete_item(
            Key={"PK": f"PROFILE#{friend_player_id}", "SK": f"FRIEND#{player_id}"}
        )
