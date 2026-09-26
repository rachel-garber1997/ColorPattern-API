from __future__ import annotations

from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from app.exceptions import CannotFriendSelfError, FriendCodeNotFoundError, FriendNotFoundError
from app.models.player import Friend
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

    def __init__(self, table_name: str, dynamodb_resource=None):
        resource = dynamodb_resource or boto3.resource("dynamodb")
        self._table = resource.Table(table_name)

    # --- friend code ------------------------------------------------------

    def get_or_create_friend_code(self, player_id: str) -> str:
        """A player's own code is permanent and lazily created on first
        request, then always the same afterwards - there's no "regenerate"
        concept, since the whole point is something stable enough to put on
        a QR code you might show the same friend more than once.
        """
        pk = f"PROFILE#{player_id}"
        existing = self._table.get_item(Key={"PK": pk, "SK": "IDENTITY"}).get("Item")
        if existing is not None:
            return str(existing["friend_code"])

        now = _now_iso()
        for _ in range(CODE_GENERATION_ATTEMPTS):
            code = generate_room_code()
            try:
                # Reserve the code first (reverse lookup: code -> player_id).
                # Reserving before writing IDENTITY means a collision is
                # caught here, before this player's own row is ever touched.
                self._table.put_item(
                    Item={"PK": f"FRIENDCODE#{code}", "SK": "PROFILE", "player_id": player_id},
                    ConditionExpression="attribute_not_exists(PK)",
                )
            except ClientError as exc:
                if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                    continue  # code collision - try another one
                raise

            try:
                self._table.put_item(
                    Item={"PK": pk, "SK": "IDENTITY", "friend_code": code, "created_at": now},
                    ConditionExpression="attribute_not_exists(PK)",
                )
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
                # This player's IDENTITY was created by a concurrent request
                # in the instant since our lookup above - the reverse-lookup
                # row this call just reserved is simply never read (nothing
                # points at it, since IDENTITY holds the code everyone
                # actually uses), so it's harmless to leave behind. Hand back
                # whichever code won.
                return str(
                    self._table.get_item(Key={"PK": pk, "SK": "IDENTITY"})["Item"]["friend_code"]
                )
            else:
                return code

        raise RuntimeError("Could not generate a unique friend code after several attempts")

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
        # Plain delete, same philosophy as leave_room: removing a friendship
        # that's already gone is a no-op, not an error. Unilateral by
        # design - this only ever touches the caller's own row, so
        # unfriending someone doesn't require or notify them.
        self._table.delete_item(
            Key={"PK": f"PROFILE#{player_id}", "SK": f"FRIEND#{friend_player_id}"}
        )
