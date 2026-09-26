from __future__ import annotations

import secrets
import time
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from app.exceptions import (
    AlreadyInRoomError,
    CannotLeaveStartedRoomError,
    GameAlreadyCompleteError,
    GuessLimitReachedError,
    HostCannotLeaveRoomError,
    InviteNotFoundError,
    NotFriendsError,
    NotRoomCreatorError,
    NotYourTurnError,
    PlayerNotInRoomError,
    RoomAlreadyCompleteError,
    RoomAlreadyStartedError,
    RoomFullError,
    RoomNotFoundError,
    RoomNotReadyError,
)
from app.models.room import (
    GameMode,
    Guess,
    Invite,
    Player,
    PlayerResult,
    Room,
    RoomState,
    RoomSummary,
    SeedGuess,
)
from app.utils.room_codes import generate_room_code
from app.utils.scoring import score_guess

TTL_SECONDS = 7 * 24 * 60 * 60  # rooms are short-lived; nothing here needs to outlive a round
MAX_PLAYERS = 4
SEED_GUESS_COUNT = 4
CODE_GENERATION_ATTEMPTS = 5
MAX_SEED_GUESS_ATTEMPTS = 50

_secure_random = secrets.SystemRandom()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _random_sequence(length: int, color_pool_size: int, allow_repeats: bool) -> list[int]:
    pool = range(1, color_pool_size + 1)
    if allow_repeats:
        return [_secure_random.choice(pool) for _ in range(length)]
    return _secure_random.sample(pool, length)


def _generate_seed_guesses(
    answer: list[int], sequence_length: int, color_pool_size: int, allow_repeats: bool
) -> list[SeedGuess]:
    """Generate the competitive-mode seed guesses shown to every player.

    Neither a duplicate of another seed guess nor the answer itself (which
    would just hand a player the win for free) is allowed - either is
    discarded and replaced with a freshly generated one. When the room
    doesn't allow repeats, seed guesses must follow that rule too - the same
    constraint a player's own guesses are held to.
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

        guess = _random_sequence(sequence_length, color_pool_size, allow_repeats)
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

    # --- creation -----------------------------------------------------

    def create_room(
        self,
        mode: GameMode,
        sequence_length: int,
        color_pool_size: int,
        allow_repeats: bool,
        max_guesses: int,
        creator_player_id: str,
        creator_display_name: str,
        reveal_answer: bool = False,
    ) -> Room:
        answer = _random_sequence(sequence_length, color_pool_size, allow_repeats)
        seed_guesses = []
        if mode == GameMode.COMPETITIVE:
            seed_guesses = _generate_seed_guesses(
                answer, sequence_length, color_pool_size, allow_repeats
            )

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
                "allow_repeats": allow_repeats,
                "max_guesses": max_guesses,
                "created_by": creator_player_id,
                "answer": answer,
                "seed_guesses": [g.model_dump() for g in seed_guesses],
                "created_at": now,
                "ttl": ttl,
            }
            try:
                self._table.put_item(
                    Item=metadata_item, ConditionExpression="attribute_not_exists(PK)"
                )
            except ClientError as exc:
                if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                    continue  # room code collision - try another one
                raise
            else:
                # Auto-join the creator as the room's first player - a fresh
                # partition, so no idempotency/collision handling is needed
                # here the way join_room needs it for arbitrary later joins.
                self._table.put_item(
                    Item={
                        "PK": pk,
                        "SK": f"PLAYER#{creator_player_id}",
                        "player_id": creator_player_id,
                        "display_name": creator_display_name,
                        "joined_at": now,
                        "is_ready": False,
                        "hidden_from_list": False,
                        "ttl": ttl,
                        "GSI1PK": creator_player_id,
                        "GSI1SK": now,
                    }
                )
                return Room(
                    code=code,
                    mode=mode,
                    sequence_length=sequence_length,
                    color_pool_size=color_pool_size,
                    allow_repeats=allow_repeats,
                    max_guesses=max_guesses,
                    created_by=creator_player_id,
                    seed_guesses=seed_guesses,
                    created_at=now,
                    answer=answer if reveal_answer else None,
                )

        raise RuntimeError("Could not generate a unique room code after several attempts")

    # --- joining --------------------------------------------------------

    def join_room(self, code: str, mode: GameMode, player_id: str, display_name: str) -> Player:
        pk = f"ROOM#{code}"
        player_sk = f"PLAYER#{player_id}"

        metadata = self._table.get_item(Key={"PK": pk, "SK": "METADATA"}).get("Item")
        if metadata is None or GameMode(metadata["mode"]) != mode:
            # A competitive room's code used through the co-op join flow (or
            # vice versa) must look exactly like a nonexistent code to the
            # caller - not a different error that would leak "yes, this code
            # is real, just not for the mode you asked for".
            raise RoomNotFoundError(code)
        ttl = int(metadata["ttl"])

        existing = self._table.get_item(Key={"PK": pk, "SK": player_sk}).get("Item")
        if existing is not None:
            # Idempotent re-join: hand back their existing membership rather
            # than rejecting or double-adding them.
            return Player(
                player_id=existing["player_id"],
                display_name=existing["display_name"],
                joined_at=existing["joined_at"],
                is_ready=bool(existing.get("is_ready", False)),
            )

        current_players = self._table.query(
            KeyConditionExpression=Key("PK").eq(pk) & Key("SK").begins_with("PLAYER#"),
        ).get("Items", [])

        if mode == GameMode.COOP:
            # Co-op's turn order is a shared sequence over the current
            # member list (players[turn % len(players)]) and guessing
            # requires the room to already be full - a player joining
            # mid-game would shift whose turn every existing guess
            # "belongs to". Blocking joins the moment the room starts
            # sidesteps that entirely; relaxing it is a bigger redesign
            # than this mode needs right now.
            if self._table.get_item(Key={"PK": pk, "SK": "STARTED"}).get("Item") is not None:
                raise RoomAlreadyStartedError(code)
        else:
            # Competitive players guess independently - a late joiner just
            # starts their own turn-1 whenever they show up, so the only
            # thing that should ever stop a join is the game being over
            # (everyone who's currently in it has already finished). This
            # is what makes "host starts, texts the code, friends trickle
            # in over the next few hours" actually work.
            results = self._table.query(
                KeyConditionExpression=Key("PK").eq(pk) & Key("SK").begins_with("RESULT#"),
            ).get("Items", [])
            if current_players and len(results) == len(current_players):
                raise RoomAlreadyCompleteError(code)

        # Checking the count and then writing isn't perfectly atomic (two
        # brand-new players joining in the same instant could both pass this
        # check when the room has exactly one seat left), but DynamoDB has
        # no way to conditionally enforce "insert only if fewer than N items
        # already exist" without a separately-maintained counter attribute,
        # which would need updates rather than pure inserts/deletes. Good
        # enough for a code shared between friends, not machine-speed joins.
        if len(current_players) >= MAX_PLAYERS:
            raise RoomFullError(code)

        now = _now_iso()
        player_item = {
            "PK": pk,
            "SK": player_sk,
            "player_id": player_id,
            "display_name": display_name,
            "joined_at": now,
            "is_ready": False,
            "hidden_from_list": False,
            "ttl": ttl,
            # Sparse GSI1: only PLAYER# items carry these, so GSI1 holds
            # nothing but room-membership records. Lets a client query
            # "every room this playerId has joined" without a scan - not
            # wired to an endpoint yet, but the data's ready for it.
            "GSI1PK": player_id,
            "GSI1SK": now,
        }
        try:
            self._table.put_item(Item=player_item, ConditionExpression="attribute_not_exists(PK)")
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                # The same player_id joined again in the instant between our
                # lookup above and this write - hand back that record.
                existing = self._table.get_item(Key={"PK": pk, "SK": player_sk})["Item"]
                return Player(
                    player_id=existing["player_id"],
                    display_name=existing["display_name"],
                    joined_at=existing["joined_at"],
                    is_ready=bool(existing.get("is_ready", False)),
                )
            raise

        return Player(player_id=player_id, display_name=display_name, joined_at=now)

    # --- readiness --------------------------------------------------------

    def set_ready(self, code: str, player_id: str, is_ready: bool) -> Player:
        pk = f"ROOM#{code}"
        player_sk = f"PLAYER#{player_id}"

        if self._table.get_item(Key={"PK": pk, "SK": "METADATA"}).get("Item") is None:
            raise RoomNotFoundError(code)

        # A genuine update rather than an append: readiness is a flag on an
        # existing player row, polled by every other client in the room, not
        # a new fact being recorded - there's no append-only shape for "is
        # this player still ready" that wouldn't just be this with extra
        # steps.
        try:
            response = self._table.update_item(
                Key={"PK": pk, "SK": player_sk},
                UpdateExpression="SET is_ready = :r",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeValues={":r": is_ready},
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise PlayerNotInRoomError(code, player_id) from exc
            raise

        item = response["Attributes"]
        return Player(
            player_id=item["player_id"],
            display_name=item["display_name"],
            joined_at=item["joined_at"],
            is_ready=bool(item.get("is_ready", False)),
        )

    def set_hidden(self, code: str, player_id: str, hidden: bool) -> Player:
        pk = f"ROOM#{code}"
        player_sk = f"PLAYER#{player_id}"

        if self._table.get_item(Key={"PK": pk, "SK": "METADATA"}).get("Item") is None:
            raise RoomNotFoundError(code)

        # Same shape as set_ready above: a flag on this player's own row,
        # never read by anyone but this same player's own
        # list_rooms_for_player query - it doesn't touch the room's shared
        # state (other players, guesses, results) at all, which is the
        # whole point: declutter this one player's "my games" list without
        # taking away what everyone else can still see.
        try:
            response = self._table.update_item(
                Key={"PK": pk, "SK": player_sk},
                UpdateExpression="SET hidden_from_list = :h",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeValues={":h": hidden},
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise PlayerNotInRoomError(code, player_id) from exc
            raise

        item = response["Attributes"]
        result = Player(
            player_id=item["player_id"],
            display_name=item["display_name"],
            joined_at=item["joined_at"],
            is_ready=bool(item.get("is_ready", False)),
        )

        if hidden:
            self._delete_room_if_every_player_has_hidden_it(pk)

        return result

    def _delete_room_if_every_player_has_hidden_it(self, pk: str) -> None:
        """Garbage-collects a room the moment it's no longer reachable by
        anyone: like a mark-and-sweep collector, once every player who ever
        joined has hidden their own reference to it, nothing can ever look at
        it again, so there's no reason to wait out its TTL. A room with no
        players left at all (shouldn't normally happen - the creator can't
        leave, only hide) is left for TTL rather than treated as "everyone
        hid it".
        """
        players = self._table.query(
            KeyConditionExpression=Key("PK").eq(pk) & Key("SK").begins_with("PLAYER#"),
        ).get("Items", [])
        if players and all(bool(p.get("hidden_from_list", False)) for p in players):
            self._delete_partition(pk)

    # --- leaving --------------------------------------------------------

    def leave_room(self, code: str, player_id: str) -> None:
        pk = f"ROOM#{code}"
        metadata = self._table.get_item(Key={"PK": pk, "SK": "METADATA"}).get("Item")
        if metadata is None:
            raise RoomNotFoundError(code)
        if metadata["created_by"] == player_id:
            # The creator leaving would orphan the room - no one else can
            # ever call start_room (it's creator-only), so this is a
            # deliberately different, not-yet-built operation (closing/
            # deleting the room outright), not a plain leave.
            raise HostCannotLeaveRoomError(code, player_id)
        if self._table.get_item(Key={"PK": pk, "SK": "STARTED"}).get("Item") is not None:
            # Once started, a shrinking player list would shift whose turn
            # it is (co-op) or who counts toward is_complete (competitive) -
            # leaving is only safe pre-start, from the waiting room.
            raise CannotLeaveStartedRoomError(code)

        # A plain delete, not a conditional one: removing a row that's
        # already gone (never joined, or already left) is a no-op that still
        # leaves the caller with what they wanted - not a member of this
        # room - so there's nothing worth a 404/409 over.
        self._table.delete_item(Key={"PK": pk, "SK": f"PLAYER#{player_id}"})

    # --- starting -------------------------------------------------------

    def start_room(self, code: str, player_id: str, reveal_answer: bool = False) -> RoomState:
        pk = f"ROOM#{code}"
        metadata = self._table.get_item(Key={"PK": pk, "SK": "METADATA"}).get("Item")
        if metadata is None:
            raise RoomNotFoundError(code)
        if metadata["created_by"] != player_id:
            raise NotRoomCreatorError(code, player_id)

        started_item = {
            "PK": pk,
            "SK": "STARTED",
            "started_at": _now_iso(),
            "started_by": player_id,
            "ttl": int(metadata["ttl"]),
        }
        try:
            self._table.put_item(Item=started_item, ConditionExpression="attribute_not_exists(PK)")
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            # Already started (the creator-only check above means this can
            # only be the same creator re-triggering start) - idempotent.

        return self.get_room(code, reveal_answer=reveal_answer)

    # --- closing ----------------------------------------------------------

    def close_room(self, code: str, player_id: str) -> None:
        pk = f"ROOM#{code}"
        metadata = self._table.get_item(Key={"PK": pk, "SK": "METADATA"}).get("Item")
        if metadata is None:
            raise RoomNotFoundError(code)
        if metadata["created_by"] != player_id:
            raise NotRoomCreatorError(code, player_id)

        # Unlike leave_room's single delete_item, this tears down the whole
        # partition - metadata, every player, every guess/result/started/
        # solved marker - since closing ends the room for everyone in it,
        # not just one player's membership.
        self._delete_partition(pk)

    def _delete_partition(self, pk: str) -> None:
        items = self._query_partition(pk)
        with self._table.batch_writer() as batch:
            for item in items:
                batch.delete_item(Key={"PK": item["PK"], "SK": item["SK"]})

    # --- reading ----------------------------------------------------------

    def get_room(self, code: str, reveal_answer: bool = False) -> RoomState:
        pk = f"ROOM#{code}"
        items = self._query_partition(pk)

        metadata = next((i for i in items if i["SK"] == "METADATA"), None)
        if metadata is None:
            raise RoomNotFoundError(code)

        mode = GameMode(metadata["mode"])
        players = sorted(
            (
                Player(
                    player_id=i["player_id"],
                    display_name=i["display_name"],
                    joined_at=i["joined_at"],
                    is_ready=bool(i.get("is_ready", False)),
                )
                for i in items
                if i["SK"].startswith("PLAYER#")
            ),
            key=lambda p: p.joined_at,
        )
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
                # Rooms whose results were written before `solved` existed
                # don't have the attribute - treat them as wins, matching
                # what "finishing" meant before a loss could write RESULT#
                # at all.
                solved=bool(i.get("solved", True)),
            )
            for i in items
            if i["SK"].startswith("RESULT#")
        ]
        invites = [
            Invite(
                room_code=i["room_code"],
                mode=GameMode(i["mode"]),
                inviter_player_id=i["inviter_player_id"],
                inviter_display_name=i["inviter_display_name"],
                invitee_player_id=i["invitee_player_id"],
                created_at=i["created_at"],
            )
            for i in items
            if i["SK"].startswith("INVITE#")
        ]
        finished_item = next((i for i in items if i["SK"] == "FINISHED"), None)
        is_full = len(players) >= MAX_PLAYERS
        started_item = next((i for i in items if i["SK"] == "STARTED"), None)

        if mode == GameMode.COMPETITIVE:
            solved = None
            # Not gated on is_full: a competitive room doesn't need every
            # seat filled to be "done" - it's done once every player who
            # actually joined has finished, however many that turned out
            # to be (2 friends playing is a complete game, not a stuck one).
            is_complete = bool(players) and len(results) == len(players)
            next_player_id = None
        else:
            # Co-op finishes as a team, all at once - solving it and using
            # every guess without solving both end the round the same way,
            # `solved` just distinguishes which. Never left permanently
            # stuck: previously only a win completed the room at all, so a
            # team that ran out of guesses had no way to ever finish.
            solved = bool(finished_item["solved"]) if finished_item is not None else None
            is_complete = finished_item is not None
            next_player_id = None
            # Gated on "has the host started it" - not "is it full at 4" -
            # since the host can (and is meant to be able to) start a co-op
            # round with as few as 2 players. Turn order just cycles through
            # however many actually joined by the time it started, the same
            # "however many that turned out to be is a complete game"
            # philosophy competitive already uses. Gating this on is_full
            # instead used to leave next_player_id permanently null - and
            # every guess permanently rejected as RoomNotReadyError below -
            # for any co-op room that started with fewer than 4 players.
            if started_item is not None and not is_complete:
                next_turn = max((g.turn for g in guesses), default=0) + 1
                next_player_id = players[(next_turn - 1) % len(players)].player_id

        return RoomState(
            code=code,
            mode=mode,
            sequence_length=int(metadata["sequence_length"]),
            color_pool_size=int(metadata["color_pool_size"]),
            allow_repeats=bool(metadata["allow_repeats"]),
            max_guesses=int(metadata["max_guesses"]),
            created_by=metadata["created_by"],
            seed_guesses=[SeedGuess(**g) for g in metadata.get("seed_guesses", [])],
            created_at=metadata["created_at"],
            players=players,
            open_slots=MAX_PLAYERS - len(players),
            is_full=is_full,
            started=started_item is not None,
            started_at=started_item["started_at"] if started_item else None,
            guesses=guesses,
            results=results,
            solved=solved,
            is_complete=is_complete,
            next_player_id=next_player_id,
            invites=invites,
            answer=[int(v) for v in metadata["answer"]] if reveal_answer else None,
        )

    def list_rooms_for_player(self, player_id: str, limit: int = 50) -> list[RoomSummary]:
        """Every room this player has ever joined, most recently joined
        first, via GSI1 (sparse - only PLAYER# items carry GSI1PK/GSI1SK,
        so this never touches any other item type). Backs the "my games"
        list - waiting to start / in progress / done are all derivable from
        a RoomSummary's `started`/`is_complete` client-side. Rooms this
        player has hidden via set_hidden() are skipped - this is the one
        place that flag has any effect; it's invisible to everyone else and
        doesn't touch the room itself.
        """
        memberships = self._table.query(
            IndexName="GSI1",
            KeyConditionExpression=Key("GSI1PK").eq(player_id),
            ScanIndexForward=False,
            Limit=limit,
        ).get("Items", [])

        summaries: list[RoomSummary] = []
        for item in memberships:
            if bool(item.get("hidden_from_list", False)):
                continue
            code = item["PK"].removeprefix("ROOM#")
            try:
                state = self.get_room(code)
            except RoomNotFoundError:
                # Expired (TTL) or closed since this player joined it -
                # nothing to show for a room that no longer exists.
                continue
            has_finished, did_win = self._current_player_outcome(state, player_id)
            summaries.append(
                RoomSummary(
                    code=state.code,
                    mode=state.mode,
                    created_by=state.created_by,
                    created_at=state.created_at,
                    players_count=len(state.players),
                    max_players=MAX_PLAYERS,
                    started=state.started,
                    is_complete=state.is_complete,
                    has_current_player_finished=has_finished,
                    did_current_player_win=did_win,
                )
            )
        return summaries

    @staticmethod
    def _current_player_outcome(state: RoomState, player_id: str) -> tuple[bool, bool | None]:
        """Whether `player_id` has personally finished this room, and - only
        once the whole room is complete - whether they're one of its
        (possibly tied) best finishers. Co-op has no per-player split, so a
        player "finishes" exactly when the room does, and the team's shared
        `solved` (win or loss) is every player's own outcome too - there's
        no sense in which one teammate "wins" a co-op round the others lose.
        """
        if state.mode != GameMode.COMPETITIVE:
            return state.is_complete, (state.solved if state.is_complete else None)

        my_result = next((r for r in state.results if r.player_id == player_id), None)
        has_finished = my_result is not None
        if not state.is_complete:
            return has_finished, None

        solved_counts = [r.guess_count for r in state.results if r.solved]
        best = min(solved_counts, default=None)
        did_win = bool(
            my_result is not None
            and my_result.solved
            and best is not None
            and my_result.guess_count == best
        )
        return has_finished, did_win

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
        allow_repeats = bool(metadata["allow_repeats"])
        answer = [int(v) for v in metadata["answer"]]

        if len(sequence) != sequence_length:
            raise ValueError(f"Guess must have exactly {sequence_length} values")
        if any(v < 1 or v > color_pool_size for v in sequence):
            raise ValueError(f"Guess values must be between 1 and {color_pool_size}")
        if not allow_repeats and len(set(sequence)) != len(sequence):
            raise ValueError("This room doesn't allow repeated colors in a guess")

        players = sorted(
            self._table.query(
                KeyConditionExpression=Key("PK").eq(pk) & Key("SK").begins_with("PLAYER#"),
            ).get("Items", []),
            key=lambda i: i["joined_at"],
        )
        if player_id not in {p["player_id"] for p in players}:
            raise PlayerNotInRoomError(code, player_id)

        colors_correct, correct_spot = score_guess(answer, sequence)
        now = _now_iso()

        if mode == GameMode.COMPETITIVE:
            return self._submit_competitive_guess(
                pk, code, player_id, metadata, sequence, colors_correct, correct_spot, now
            )
        return self._submit_coop_guess(
            pk, code, player_id, players, metadata, sequence, colors_correct, correct_spot, now
        )

    def _submit_competitive_guess(
        self, pk, code, player_id, metadata, sequence, colors_correct, correct_spot, now
    ) -> Guess:
        sequence_length = int(metadata["sequence_length"])
        max_guesses = int(metadata["max_guesses"])
        ttl = int(metadata["ttl"])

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
        if len(prior_guesses) >= max_guesses:
            raise GuessLimitReachedError(
                f"Player '{player_id}' has already used all {max_guesses} guesses in room '{code}'"
            )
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

        solved = correct_spot == sequence_length
        # A player who uses every allowed guess without solving it still
        # counts as "finished" for is_complete's purposes - otherwise a
        # room with one player who never solves it could never complete,
        # even though there's nothing left for them to do. `solved=False`
        # distinguishes a loss from a win for the leaderboard.
        if solved or turn >= max_guesses:
            result_item = {
                "PK": pk,
                "SK": f"RESULT#{player_id}",
                "player_id": player_id,
                "guess_count": turn,
                "solved_at": now,
                "solved": solved,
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
        self, pk, code, player_id, players, metadata, sequence, colors_correct, correct_spot, now
    ) -> Guess:
        sequence_length = int(metadata["sequence_length"])
        max_guesses = int(metadata["max_guesses"])
        ttl = int(metadata["ttl"])

        # A host can start a co-op round with as few as 2 players (the client
        # doesn't require all 4 seats to be filled), so readiness is "has the
        # host started it" - not "is it full" - matching get_room's
        # next_player_id computation below.
        if self._table.get_item(Key={"PK": pk, "SK": "STARTED"}).get("Item") is None:
            raise RoomNotReadyError(code)
        if self._table.get_item(Key={"PK": pk, "SK": "FINISHED"}).get("Item") is not None:
            raise GameAlreadyCompleteError(f"Room '{code}' has already finished")

        existing_guesses = self._table.query(
            KeyConditionExpression=Key("PK").eq(pk) & Key("SK").begins_with("GUESS#"),
        ).get("Items", [])
        if len(existing_guesses) >= max_guesses:
            raise GuessLimitReachedError(
                f"Room '{code}' has already used all {max_guesses} guesses"
            )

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

        solved = correct_spot == sequence_length
        # A team that uses every allowed guess without solving it still
        # finishes the round - there's no next turn for anyone to take once
        # guesses run out, and the whole point of co-op is winning or losing
        # together, not getting stuck in limbo forever. `solved` is what
        # distinguishes the two outcomes for RoomState.solved.
        if solved or next_turn >= max_guesses:
            finished_item = {
                "PK": pk,
                "SK": "FINISHED",
                "solved_at": now,
                "solved_by": player_id if solved else None,
                "final_turn": next_turn,
                "solved": solved,
                "ttl": ttl,
            }
            self._table.put_item(Item=finished_item, ConditionExpression="attribute_not_exists(PK)")

        return Guess(
            turn=next_turn,
            player_id=player_id,
            sequence=sequence,
            colors_correct=colors_correct,
            correct_spot=correct_spot,
            guessed_at=now,
        )

    # --- invites ------------------------------------------------------
    #
    # An invite lives as two mirrored items - PK=ROOM#<code>,
    # SK=INVITE#<inviteeId> (so the room can show who's been invited) and
    # PK=PROFILE#<inviteeId>, SK=INVITE#<code> (so the invitee can see every
    # invite waiting for them without knowing any room codes) - the same
    # two-copies-in-sync idiom PlayersRepository uses for friendships,
    # just spanning a room's partition instead of two players' partitions.
    # Both carry the room's own ttl, so an invite to a room that closes or
    # expires disappears from the invitee's list too, with no separate
    # cleanup pass needed.

    def create_invite(self, code: str, inviter_player_id: str, invitee_player_id: str) -> Invite:
        pk = f"ROOM#{code}"
        metadata = self._table.get_item(Key={"PK": pk, "SK": "METADATA"}).get("Item")
        if metadata is None:
            raise RoomNotFoundError(code)

        players = self._table.query(
            KeyConditionExpression=Key("PK").eq(pk) & Key("SK").begins_with("PLAYER#"),
        ).get("Items", [])
        inviter = next((p for p in players if p["player_id"] == inviter_player_id), None)
        if inviter is None:
            raise PlayerNotInRoomError(code, inviter_player_id)
        if any(p["player_id"] == invitee_player_id for p in players):
            raise AlreadyInRoomError(code, invitee_player_id)

        # Invites can only reach a friend - there's no other way to address
        # someone with one, by design (see the API README's Friends section).
        friendship = self._table.get_item(
            Key={"PK": f"PROFILE#{inviter_player_id}", "SK": f"FRIEND#{invitee_player_id}"}
        ).get("Item")
        if friendship is None:
            raise NotFriendsError(inviter_player_id, invitee_player_id)

        now = _now_iso()
        invite_fields = {
            "room_code": code,
            "mode": metadata["mode"],
            "inviter_player_id": inviter_player_id,
            "inviter_display_name": inviter["display_name"],
            "invitee_player_id": invitee_player_id,
            "created_at": now,
        }
        ttl = int(metadata["ttl"])
        # Plain puts, not conditional - re-inviting the same friend (e.g. a
        # double-tap, or they missed the first one) just refreshes the
        # invite's timestamp rather than erroring or duplicating it.
        self._table.put_item(
            Item={"PK": pk, "SK": f"INVITE#{invitee_player_id}", "ttl": ttl, **invite_fields}
        )
        self._table.put_item(
            Item={
                "PK": f"PROFILE#{invitee_player_id}",
                "SK": f"INVITE#{code}",
                "ttl": ttl,
                **invite_fields,
            }
        )
        return Invite(**invite_fields)

    def list_invites_for_player(self, player_id: str) -> list[Invite]:
        items = self._table.query(
            KeyConditionExpression=Key("PK").eq(f"PROFILE#{player_id}")
            & Key("SK").begins_with("INVITE#"),
        ).get("Items", [])
        invites = [
            Invite(
                room_code=i["room_code"],
                mode=GameMode(i["mode"]),
                inviter_player_id=i["inviter_player_id"],
                inviter_display_name=i["inviter_display_name"],
                invitee_player_id=i["invitee_player_id"],
                created_at=i["created_at"],
            )
            for i in items
        ]
        return sorted(invites, key=lambda inv: inv.created_at, reverse=True)

    def accept_invite(self, code: str, invitee_player_id: str, display_name: str) -> Player:
        pk = f"ROOM#{code}"
        invite = self._table.get_item(Key={"PK": pk, "SK": f"INVITE#{invitee_player_id}"}).get(
            "Item"
        )
        if invite is None:
            raise InviteNotFoundError(code, invitee_player_id)

        metadata = self._table.get_item(Key={"PK": pk, "SK": "METADATA"}).get("Item")
        if metadata is None:
            raise RoomNotFoundError(code)

        # join_room already enforces every real invariant (room full,
        # already started/complete) - accepting an invite is still a real
        # join, never a bypass of any of that. The room's actual mode is
        # looked up here rather than trusted from the client, since an
        # invite already unambiguously names one specific room.
        player = self.join_room(code, GameMode(metadata["mode"]), invitee_player_id, display_name)
        self._delete_invite(code, invitee_player_id)
        return player

    def decline_invite(self, code: str, invitee_player_id: str) -> None:
        pk = f"ROOM#{code}"
        invite = self._table.get_item(Key={"PK": pk, "SK": f"INVITE#{invitee_player_id}"}).get(
            "Item"
        )
        if invite is None:
            raise InviteNotFoundError(code, invitee_player_id)
        self._delete_invite(code, invitee_player_id)

    def _delete_invite(self, code: str, invitee_player_id: str) -> None:
        self._table.delete_item(Key={"PK": f"ROOM#{code}", "SK": f"INVITE#{invitee_player_id}"})
        self._table.delete_item(Key={"PK": f"PROFILE#{invitee_player_id}", "SK": f"INVITE#{code}"})
