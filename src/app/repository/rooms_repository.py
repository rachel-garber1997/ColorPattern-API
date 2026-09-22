from __future__ import annotations

import secrets
import time
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from app.exceptions import (
    GameAlreadyCompleteError,
    NotYourTurnError,
    PlayerNotInRoomError,
    RoomFullError,
    RoomNotFoundError,
    RoomNotReadyError,
)
from app.models.room import GameMode, Guess, Player, PlayerResult, Room, RoomState, SeedGuess
from app.utils.room_codes import generate_room_code
from app.utils.scoring import score_guess

TTL_SECONDS = 5 * 24 * 60 * 60  # rooms are short-lived; nothing here needs to outlive a round
MAX_PLAYERS = 4
SEED_GUESS_COUNT = 4
CODE_GENERATION_ATTEMPTS = 5
MAX_SEED_GUESS_ATTEMPTS = 50

_serializer = TypeSerializer()


def _low_level(item: dict) -> dict:
    """Convert a plain dict to DynamoDB's low-level attribute format.

    The resource-level Table object has no transaction support, so atomic
    multi-item writes (slot-claiming, room creation) go through the
    low-level client instead, which needs this format.
    """
    return {key: _serializer.serialize(value) for key, value in item.items()}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _random_sequence(length: int, color_pool_size: int) -> list[int]:
    return [secrets.choice(range(1, color_pool_size + 1)) for _ in range(length)]


def _generate_seed_guesses(
    answer: list[int], sequence_length: int, color_pool_size: int
) -> list[SeedGuess]:
    """Generate the competitive-mode seed guesses shown to every player.

    Neither a duplicate of another seed guess nor the answer itself (which
    would just hand a player the win for free) is allowed - either is
    discarded and replaced with a freshly generated one.
    """
    seed_guesses: list[SeedGuess] = []
    seen_sequences: set[tuple[int, ...]] = set()
    attempts = 0
    while len(seed_guesses) < SEED_GUESS_COUNT:
        attempts += 1
        if attempts > MAX_SEED_GUESS_ATTEMPTS:
            raise RuntimeError(
                "Could not generate enough distinct, non-winning seed guesses - "
                "sequence_length/color_pool_size may be too small"
            )

        guess = _random_sequence(sequence_length, color_pool_size)
        colors_correct, correct_spot = score_guess(answer, guess)
        if correct_spot == sequence_length:
            continue  # never hand the player the win via a seed guess
        if tuple(guess) in seen_sequences:
            continue  # no two seed guesses may be identical

        seen_sequences.add(tuple(guess))
        seed_guesses.append(
            SeedGuess(sequence=guess, colors_correct=colors_correct, correct_spot=correct_spot)
        )

    return seed_guesses


class RoomsRepository:
    def __init__(self, table_name: str, dynamodb_resource=None):
        self._table_name = table_name
        resource = dynamodb_resource or boto3.resource("dynamodb")
        self._table = resource.Table(table_name)
        # Deliberately NOT `resource.meta.client`: under moto, transact_write_items
        # called through a resource-derived client throws a spurious internal
        # TypeError on every call, even for a trivial single-item Put. A
        # freshly constructed low-level client (same region/endpoint) doesn't
        # hit this - see the two clients' behavior differ identically in prod
        # (same underlying credentials/session), so this is a moto-only quirk.
        self._client = boto3.client(
            "dynamodb",
            region_name=resource.meta.client.meta.region_name,
            endpoint_url=resource.meta.client.meta.endpoint_url,
        )

    # --- creation -----------------------------------------------------

    def create_room(self, mode: GameMode, sequence_length: int, color_pool_size: int) -> Room:
        answer = _random_sequence(sequence_length, color_pool_size)
        seed_guesses = []
        if mode == GameMode.COMPETITIVE:
            seed_guesses = _generate_seed_guesses(answer, sequence_length, color_pool_size)

        now = _now_iso()
        ttl = int(time.time()) + TTL_SECONDS

        for _ in range(CODE_GENERATION_ATTEMPTS):
            code = generate_room_code()
            pk = f"ROOM#{code}"
            metadata_item = {
                "PK": pk,
                "SK": "METADATA",
                "mode": mode.value,
                "sequence_length": sequence_length,
                "color_pool_size": color_pool_size,
                "answer": answer,
                "seed_guesses": [g.model_dump() for g in seed_guesses],
                "created_at": now,
                "ttl": ttl,
            }
            transact_items = [
                {
                    "Put": {
                        "TableName": self._table_name,
                        "Item": _low_level(metadata_item),
                        "ConditionExpression": "attribute_not_exists(PK)",
                    }
                }
            ]
            for slot in range(1, MAX_PLAYERS + 1):
                transact_items.append(
                    {
                        "Put": {
                            "TableName": self._table_name,
                            "Item": _low_level({"PK": pk, "SK": f"SLOT#{slot}", "ttl": ttl}),
                        }
                    }
                )

            try:
                self._client.transact_write_items(TransactItems=transact_items)
            except ClientError as exc:
                if exc.response["Error"]["Code"] == "TransactionCanceledException":
                    continue  # room code collision - try another one
                raise
            else:
                return Room(
                    code=code,
                    mode=mode,
                    sequence_length=sequence_length,
                    color_pool_size=color_pool_size,
                    seed_guesses=seed_guesses,
                    created_at=now,
                )

        raise RuntimeError("Could not generate a unique room code after several attempts")

    # --- joining --------------------------------------------------------

    def join_room(self, code: str, player_id: str, display_name: str) -> Player:
        pk = f"ROOM#{code}"

        existing = self._table.query(
            KeyConditionExpression=Key("PK").eq(pk) & Key("SK").begins_with("PLAYER#"),
        ).get("Items", [])
        for item in existing:
            if item["player_id"] == player_id:
                # Idempotent re-join: hand back their existing seat rather
                # than trying to claim another one.
                return Player(
                    slot=int(item["slot"]),
                    player_id=item["player_id"],
                    display_name=item["display_name"],
                    joined_at=item["joined_at"],
                )

        metadata = self._table.get_item(Key={"PK": pk, "SK": "METADATA"}).get("Item")
        if metadata is None:
            raise RoomNotFoundError(code)
        ttl = int(metadata["ttl"])

        open_slots = sorted(
            self._table.query(
                KeyConditionExpression=Key("PK").eq(pk) & Key("SK").begins_with("SLOT#"),
            ).get("Items", []),
            key=lambda i: i["SK"],
        )
        if not open_slots:
            raise RoomFullError(code)

        now = _now_iso()
        for slot_item in open_slots:
            slot_number = int(slot_item["SK"].split("#")[1])
            player_item = {
                "PK": pk,
                "SK": f"PLAYER#{slot_number}#{player_id}",
                "slot": slot_number,
                "player_id": player_id,
                "display_name": display_name,
                "joined_at": now,
                "ttl": ttl,
                # Sparse GSI1: only PLAYER# items carry these, so GSI1 holds
                # nothing but room-membership records. Lets a client query
                # "every room this playerId has joined" without a scan -
                # not wired to an endpoint yet, but the data's ready for it.
                "GSI1PK": player_id,
                "GSI1SK": now,
            }
            transact_items = [
                {
                    "Delete": {
                        "TableName": self._table_name,
                        "Key": _low_level({"PK": pk, "SK": slot_item["SK"]}),
                        "ConditionExpression": "attribute_exists(PK)",
                    }
                },
                {
                    "Put": {
                        "TableName": self._table_name,
                        "Item": _low_level(player_item),
                        "ConditionExpression": "attribute_not_exists(PK)",
                    }
                },
            ]
            try:
                self._client.transact_write_items(TransactItems=transact_items)
            except ClientError as exc:
                if exc.response["Error"]["Code"] == "TransactionCanceledException":
                    continue  # someone else claimed this slot first - try the next one
                raise
            else:
                return Player(
                    slot=slot_number, player_id=player_id, display_name=display_name, joined_at=now
                )

        raise RoomFullError(code)

    # --- reading ----------------------------------------------------------

    def get_room(self, code: str) -> RoomState:
        pk = f"ROOM#{code}"
        items = self._query_partition(pk)

        metadata = next((i for i in items if i["SK"] == "METADATA"), None)
        if metadata is None:
            raise RoomNotFoundError(code)

        mode = GameMode(metadata["mode"])
        players = sorted(
            (
                Player(
                    slot=int(i["slot"]),
                    player_id=i["player_id"],
                    display_name=i["display_name"],
                    joined_at=i["joined_at"],
                )
                for i in items
                if i["SK"].startswith("PLAYER#")
            ),
            key=lambda p: p.slot,
        )
        open_slots = sum(1 for i in items if i["SK"].startswith("SLOT#"))
        guesses = sorted(
            (
                Guess(
                    turn=int(i["turn"]),
                    player_id=i["player_id"],
                    sequence=[int(v) for v in i["sequence"]],
                    colors_correct=int(i["colors_correct"]),
                    correct_spot=int(i["correct_spot"]),
                    guessed_at=i["guessed_at"],
                )
                for i in items
                if i["SK"].startswith("GUESS#")
            ),
            key=lambda g: g.guessed_at,
        )
        results = [
            PlayerResult(
                player_id=i["player_id"],
                guess_count=int(i["guess_count"]),
                solved_at=i["solved_at"],
            )
            for i in items
            if i["SK"].startswith("RESULT#")
        ]
        is_solved = any(i["SK"] == "SOLVED" for i in items)
        is_full = open_slots == 0

        if mode == GameMode.COMPETITIVE:
            solved = None
            is_complete = is_full and len(results) == len(players)
            next_player_id = None
        else:
            solved = is_solved
            is_complete = is_solved
            next_player_id = None
            if is_full and not is_complete:
                next_turn = max((g.turn for g in guesses), default=0) + 1
                next_player_id = players[(next_turn - 1) % len(players)].player_id

        return RoomState(
            code=code,
            mode=mode,
            sequence_length=int(metadata["sequence_length"]),
            color_pool_size=int(metadata["color_pool_size"]),
            seed_guesses=[SeedGuess(**g) for g in metadata.get("seed_guesses", [])],
            created_at=metadata["created_at"],
            players=players,
            open_slots=open_slots,
            is_full=is_full,
            guesses=guesses,
            results=results,
            solved=solved,
            is_complete=is_complete,
            next_player_id=next_player_id,
        )

    def _query_partition(self, pk: str) -> list[dict]:
        items: list[dict] = []
        kwargs: dict = {"KeyConditionExpression": Key("PK").eq(pk)}
        while True:
            response = self._table.query(**kwargs)
            items.extend(response.get("Items", []))
            if "LastEvaluatedKey" not in response:
                return items
            kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]

    # --- guessing -----------------------------------------------------

    def submit_guess(self, code: str, player_id: str, sequence: list[int]) -> Guess:
        pk = f"ROOM#{code}"
        metadata = self._table.get_item(Key={"PK": pk, "SK": "METADATA"}).get("Item")
        if metadata is None:
            raise RoomNotFoundError(code)

        mode = GameMode(metadata["mode"])
        sequence_length = int(metadata["sequence_length"])
        color_pool_size = int(metadata["color_pool_size"])
        answer = [int(v) for v in metadata["answer"]]
        ttl = int(metadata["ttl"])

        if len(sequence) != sequence_length:
            raise ValueError(f"Guess must have exactly {sequence_length} values")
        if any(v < 1 or v > color_pool_size for v in sequence):
            raise ValueError(f"Guess values must be between 1 and {color_pool_size}")

        players = sorted(
            self._table.query(
                KeyConditionExpression=Key("PK").eq(pk) & Key("SK").begins_with("PLAYER#"),
            ).get("Items", []),
            key=lambda i: int(i["slot"]),
        )
        if player_id not in {p["player_id"] for p in players}:
            raise PlayerNotInRoomError(code, player_id)

        colors_correct, correct_spot = score_guess(answer, sequence)
        now = _now_iso()

        if mode == GameMode.COMPETITIVE:
            return self._submit_competitive_guess(
                pk,
                code,
                player_id,
                sequence,
                colors_correct,
                correct_spot,
                sequence_length,
                now,
                ttl,
            )
        return self._submit_coop_guess(
            pk,
            code,
            player_id,
            players,
            sequence,
            colors_correct,
            correct_spot,
            sequence_length,
            now,
            ttl,
        )

    def _submit_competitive_guess(
        self, pk, code, player_id, sequence, colors_correct, correct_spot, sequence_length, now, ttl
    ) -> Guess:
        if (
            self._table.get_item(Key={"PK": pk, "SK": f"RESULT#{player_id}"}).get("Item")
            is not None
        ):
            raise GameAlreadyCompleteError(
                f"Player '{player_id}' has already finished room '{code}'"
            )

        prior_guesses = self._table.query(
            KeyConditionExpression=Key("PK").eq(pk) & Key("SK").begins_with(f"GUESS#{player_id}#"),
        ).get("Items", [])
        turn = len(prior_guesses) + 1

        guess_item = {
            "PK": pk,
            "SK": f"GUESS#{player_id}#{turn:04d}",
            "turn": turn,
            "player_id": player_id,
            "sequence": sequence,
            "colors_correct": colors_correct,
            "correct_spot": correct_spot,
            "guessed_at": now,
            "ttl": ttl,
        }
        try:
            self._table.put_item(Item=guess_item, ConditionExpression="attribute_not_exists(PK)")
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise GameAlreadyCompleteError(
                    f"A guess for turn {turn} was already recorded for player '{player_id}' - "
                    "this usually means the same guess was submitted twice at once"
                ) from exc
            raise

        if correct_spot == sequence_length:
            result_item = {
                "PK": pk,
                "SK": f"RESULT#{player_id}",
                "player_id": player_id,
                "guess_count": turn,
                "solved_at": now,
                "ttl": ttl,
            }
            self._table.put_item(Item=result_item, ConditionExpression="attribute_not_exists(PK)")

        return Guess(
            turn=turn,
            player_id=player_id,
            sequence=sequence,
            colors_correct=colors_correct,
            correct_spot=correct_spot,
            guessed_at=now,
        )

    def _submit_coop_guess(
        self,
        pk,
        code,
        player_id,
        players,
        sequence,
        colors_correct,
        correct_spot,
        sequence_length,
        now,
        ttl,
    ) -> Guess:
        if len(players) < MAX_PLAYERS:
            raise RoomNotReadyError(code)
        if self._table.get_item(Key={"PK": pk, "SK": "SOLVED"}).get("Item") is not None:
            raise GameAlreadyCompleteError(f"Room '{code}' has already been solved")

        existing_guesses = self._table.query(
            KeyConditionExpression=Key("PK").eq(pk) & Key("SK").begins_with("GUESS#"),
        ).get("Items", [])
        last_turn = max((int(g["turn"]) for g in existing_guesses), default=0)
        next_turn = last_turn + 1
        expected_player_id = players[(next_turn - 1) % len(players)]["player_id"]
        if expected_player_id != player_id:
            raise NotYourTurnError(code, player_id)

        guess_item = {
            "PK": pk,
            "SK": f"GUESS#{next_turn:04d}",
            "turn": next_turn,
            "player_id": player_id,
            "sequence": sequence,
            "colors_correct": colors_correct,
            "correct_spot": correct_spot,
            "guessed_at": now,
            "ttl": ttl,
        }
        try:
            self._table.put_item(Item=guess_item, ConditionExpression="attribute_not_exists(PK)")
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                # Someone else's guess for this turn landed first.
                raise NotYourTurnError(code, player_id) from exc
            raise

        if correct_spot == sequence_length:
            solved_item = {
                "PK": pk,
                "SK": "SOLVED",
                "solved_at": now,
                "solved_by": player_id,
                "final_turn": next_turn,
                "ttl": ttl,
            }
            self._table.put_item(Item=solved_item, ConditionExpression="attribute_not_exists(PK)")

        return Guess(
            turn=next_turn,
            player_id=player_id,
            sequence=sequence,
            colors_correct=colors_correct,
            correct_spot=correct_spot,
            guessed_at=now,
        )
