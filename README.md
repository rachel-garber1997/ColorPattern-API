# color-pattern API

A Mastermind-style multiplayer guessing game. No accounts, no login - players join an ephemeral
"room" via a 6-character code and play anonymously (device-generated `player_id`). Two modes:

- **competitive** - one hidden answer, up to 4 players each guess independently (their own pace,
  fully async), ranked by fewest guesses to solve.
- **coop** - one hidden answer, one shared sequence of guesses, players take turns.

Rooms are short-lived (7-day TTL) - nothing here is meant to be a permanent record. If a room
expires before everyone finishes, it just disappears; no historical data is kept.

## Stack

- **AWS SAM** — infrastructure as code (`template.yaml`) and local dev tooling
- **API Gateway HTTP API** — single `ANY /{proxy+}` route into one Lambda function
- **AWS Lambda Powertools** — request routing (`Router`), structured logging, tracing
- **Pydantic v2** — request validation and response models
- **DynamoDB** — single table, single-table design (see "Data model" below), on-demand billing
- **A Lambda authorizer checking a shared-secret `x-api-key` header** (see "Authentication" below —
  this is *not* Cognito, there's no per-user identity in this API at all)
- **pytest + moto** — unit tests against a mocked DynamoDB, no AWS account needed

## Project layout

```
template.yaml           SAM/CloudFormation template
samconfig.toml          Saved SAM CLI deploy parameters (dev + prod stacks)
openapi.json            Generated OpenAPI 3.1 spec - run `make openapi`, don't hand-edit
iam/                     The color-pattern-cli IAM policy (see "AWS setup")
bruno/                   Bruno collection for manual API testing (dev + prod environments)
scripts/
  create_local_table.py  Creates the DynamoDB Local table for `make local`
  generate_openapi.py    Writes openapi.json from src/app/openapi_spec.py
src/
  requirements.txt      Runtime dependencies bundled into the Lambda package
  app/
    main.py             API Lambda entrypoint: wires the routers, logging, tracing,
                         global exception handling (domain errors -> 400/403/404/409)
    authorizer.py        Auth Lambda entrypoint: checks x-api-key against ApiKeyValue
    notifications.py     DynamoDB Streams Lambda: sends "it's your turn" pushes for co-op
    exceptions.py        Domain-level exceptions (RoomNotFoundError, NotYourTurnError, etc.)
    openapi_spec.py      Every route with its request/response model - source of openapi.json
    handlers/
      rooms.py            /rooms, room membership, guesses, invites, a player's room list
      players.py          Friend codes, friends, push device tokens
      themes.py           Peg theme catalog + equipped theme
      win_effects.py      Win effect catalog + equipped win effect
      profile_flourishes.py  Profile flourish catalog + equipped flourish
      feedback.py         Bug reports / feature requests
      docs.py             GET /docs (Swagger UI) + GET /openapi.json, unauthenticated
    models/              Pydantic request AND response models - every endpoint has both
      room.py             Rooms, players, guesses, invites, room/invite lists
      player.py           Friend codes, friends, device tokens
      theme.py            Theme catalog (THEME_CATALOG) + equip models
      win_effect.py       Win effect catalog + equip models
      profile_flourish.py Profile flourish catalog + equip models
      feedback.py         Feedback submission
      health.py           GET /health
    repository/
      rooms_repository.py    All room DynamoDB access - creation, joining, guessing, invites
      players_repository.py  Friends, friend codes, device tokens, equipped cosmetics
      feedback_repository.py Feedback submissions
    utils/
      scoring.py           Pure function: scores a guess against the answer
      room_codes.py         Random 6-character room code generator
      pagination.py         Opaque pagination-token helpers for DynamoDB queries
tests/
  conftest.py             Shared fixtures (moto-backed DynamoDB table)
  unit/                   Handler, repository, scoring, authorizer, notification and
                          OpenAPI-spec tests
events/                   Sample events for `sam local invoke`
```

## Prerequisites

- [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html)
- Docker — `make build` uses `sam build --use-container` (so your local Python version doesn't have
  to match the Lambda runtime), and `sam local start-api` / DynamoDB Local always need it regardless
- The `color-pattern` AWS CLI profile configured (see "AWS setup" below) — only needed to deploy

## Local development

```bash
make install   # creates .venv, installs runtime + dev dependencies
make test      # runs the unit test suite (moto-mocked DynamoDB, no AWS needed)
make lint      # ruff check
make format    # ruff format
```

### Running the full API locally (Docker, no AWS account needed)

By default the app talks to real AWS DynamoDB. For a fully offline loop, `DYNAMODB_ENDPOINT_URL`
(read in `src/app/handlers/rooms.py`) redirects it to **DynamoDB Local** instead — a Docker
container that emulates DynamoDB. `env.local.json` sets that (and a fixed local API key) only for
`sam local` runs; deployed environments never set `DYNAMODB_ENDPOINT_URL`.

```bash
make local-db        # starts DynamoDB Local in Docker (docker-compose.yml), on :8000
make local-db-init   # creates the "color-pattern-local" table + GSI1 (safe to re-run)
make local           # builds with --use-container and starts the API on :3000
```

Leave that running, then in another terminal:

```bash
curl -s -X POST http://127.0.0.1:3000/rooms \
  -H "Content-Type: application/json" -H "x-api-key: local-dev-key" \
  -d '{"mode": "competitive", "sequence_length": 4, "color_pool_size": 6, "player_id": "host", "display_name": "Host"}'
# the creator (player_id/display_name above) is auto-joined as the room's first player

curl -s -X POST http://127.0.0.1:3000/rooms/<code>/players \
  -H "Content-Type: application/json" -H "x-api-key: local-dev-key" \
  -d '{"mode": "competitive", "player_id": "alice", "display_name": "Alice"}'
# mode must match the room's actual mode - a mismatch (or an unknown code) both
# return 404, so a competitive room's code can't be probed via the co-op join flow

curl -s http://127.0.0.1:3000/rooms/<code> -H "x-api-key: local-dev-key"
```

Or use the [Bruno collection](bruno/) — it has requests for every endpoint, including the full create/join/guess flow.

**Note:** `sam local start-api` doesn't invoke Lambda authorizers at all — it's a known SAM CLI
limitation, not a bug here. Locally, `x-api-key` is accepted but not actually checked; the header
above is included so requests look the same as they will against the deployed API. Testing the
authorizer itself happens via `tests/unit/test_authorizer.py` and against the real deployed stack.

When you're done, tear down the DynamoDB Local container with `make local-db-down`.

## AWS setup

This project deploys under its own IAM identity, kept separate from any other project sharing the
same AWS account:

1. A dedicated IAM user (e.g. `color-pattern-cli`) exists, with a policy scoped to only this
   project's resources (stacks/functions/tables named `color-pattern-*`, plus its own SAM
   artifacts bucket) — see `iam/color-pattern-cli-policy.json` for the exact policy.
2. Its access key is stored under a `color-pattern` profile in `~/.aws/credentials`, which
   `samconfig.toml` references via `profile = "color-pattern"` on every deploy/build target - so
   `make deploy` never touches whatever default/other-project credentials are active.

## Deploy to AWS

Every deploy shows you the CloudFormation changeset and waits for your `y/N` confirmation
(`confirm_changeset = true` in `samconfig.toml`) — run these yourself in your own terminal so you
see exactly what's about to change:

```bash
make deploy         # dev stack: color-pattern-api
make deploy-prod    # prod stack: color-pattern-api-prod (fully separate table/functions/API)
```

Each target generates a random API key on first run (`openssl rand -hex 32`), caches it in a
gitignored `.api-key.<stage>` file so it's stable across redeploys, and prints it after a
successful deploy. **Save that key** — it's the `x-api-key` header value for that stage.

After deploying, the API's base URL is in the stack outputs:

```bash
aws cloudformation describe-stacks --profile color-pattern \
  --stack-name color-pattern-api --query "Stacks[0].Outputs"
```

## CI/CD (GitHub Actions)

`.github/workflows/ci.yml` runs on every pull request and push:

| Trigger | What runs |
|---|---|
| Pull request | `ruff check` + `pytest` (no AWS access) |
| Push to `main` | Tests, deploy the **dev** stack, then tag the commit `build-<run number>` |
| Actions → CI → "Run workflow", picking a `build-*` tag under "Use workflow from" | Tests, then deploy that tag's commit to the **prod** stack after a reviewer approves |

Every `build-*` tag is a commit that passed tests and deployed to dev, so promoting to prod means
picking one - not necessarily the latest. Running the workflow from a branch deploys nothing.

Deploys (`.github/workflows/deploy.yml`) run `sam build` / `sam deploy` with the `ci-dev` /
`ci-prod` config-envs in `samconfig.toml`, which match the local ones minus `profile` and
`confirm_changeset`. `make deploy` / `make deploy-prod` still work locally as before.

### One-time setup

**1. AWS: let GitHub assume a deploy role (OIDC, no stored AWS keys).** Run as an account admin,
not the `color-pattern` profile (it can't create IAM providers or this role):

```bash
# Skip if the account already has this provider (e.g. from another project)
aws iam create-open-id-connect-provider \
  --url https://token.actions.githubusercontent.com \
  --client-id-list sts.amazonaws.com

aws iam create-role --role-name github-actions-color-pattern-deploy \
  --assume-role-policy-document file://iam/github-actions-trust-policy.json

aws iam put-role-policy --role-name github-actions-color-pattern-deploy \
  --policy-name color-pattern-deploy \
  --policy-document file://iam/color-pattern-cli-policy.json
```

The role reuses the CLI user's policy, so CI can do exactly what `make deploy` can. Its name
deliberately does **not** start with `color-pattern-api`: that policy can modify roles matching
`color-pattern-api*`, and the deploy role must not be able to edit its own trust policy. The trust
policy only accepts jobs running in this repo's `dev` or `prod` GitHub environment.

**2. GitHub: environments.** Settings → Environments:

- `dev`: Deployment branches → "Selected branches" → `main`.
- `prod`: Deployment branches and tags → "Selected branches and tags" → add a **tag** rule
  `build-*`, plus **Required reviewers** → yourself. This replaces the interactive changeset
  confirmation.

**3. GitHub: secrets and variables.** Copy the **existing** values. A new API key would break
every caller.

| Where | Name | Value |
|---|---|---|
| Environment `dev` → secret | `API_KEY` | contents of `.api-key.dev` |
| Environment `prod` → secret | `API_KEY` | contents of `.api-key.prod` |
| Repository → variable | `AWS_DEPLOY_ROLE_ARN` | `arn:aws:iam::448592647965:role/github-actions-color-pattern-deploy` |
| Repository → variable | `APNS_SANDBOX_PLATFORM_APPLICATION_ARN` | contents of `Certs/sandbox-platform-application-arn.txt` |
| Repository → variable | `APNS_PRODUCTION_PLATFORM_APPLICATION_ARN` | contents of `Certs/production-platform-application-arn.txt` |

With the `gh` CLI:

```bash
gh secret set API_KEY --env dev  < .api-key.dev
gh secret set API_KEY --env prod < .api-key.prod
gh variable set AWS_DEPLOY_ROLE_ARN --body arn:aws:iam::448592647965:role/github-actions-color-pattern-deploy
gh variable set APNS_SANDBOX_PLATFORM_APPLICATION_ARN    < Certs/sandbox-platform-application-arn.txt
gh variable set APNS_PRODUCTION_PLATFORM_APPLICATION_ARN < Certs/production-platform-application-arn.txt
```

## Data model

Single DynamoDB table, single-table design: one partition per room (`PK = ROOM#<code>`), item type
distinguished by `SK` prefix. See the "Extending with a new resource" section of prior design notes
for the full rationale; in short:

| Item | SK | Notes |
|---|---|---|
| Room metadata | `METADATA` | mode, sequence_length, color_pool_size, allow_repeats, max_guesses, created_by, the hidden answer, seed guesses (competitive), ttl |
| Player | `PLAYER#<playerId>` | also carries `is_ready` (default `false`), `hidden_from_list` (default `false`), and `GSI1PK`/`GSI1SK` (sparse index by playerId, backs `GET /players/{playerId}/rooms`) |
| Started | `STARTED` | written once, when the creator starts the game - blocks any further joins (co-op only, see "Creator / starting" below) |
| Guess (coop) | `GUESS#<turn>` | one shared sequence; a conditional put on the turn number serializes concurrent submissions |
| Guess (competitive) | `GUESS#<playerId>#<turn>` | independent per player, no contention |
| Result (competitive) | `RESULT#<playerId>` | guess_count, solved_at, solved - one per player who *finishes*, whether they solved it or ran out of guesses |
| Finished (coop) | `FINISHED` | written once, the moment the team either solves it or uses its last guess without solving - `solved` (bool) distinguishes the two, same as competitive's `RESULT#` |

Almost no `UpdateItem` calls - turn order and completion are derived by querying what rows exist,
and every write is either a plain insert or a conditional `Put` (the conditional-put on the next
`GUESS#<turn>` is what serializes concurrent co-op turn submissions). The deliberate exceptions are
`is_ready` and `hidden_from_list`: both are flags on an existing player row re-read by clients (the
first by every other player polling, the second only by that same player's own room list), not a
new fact being recorded, so `PUT /rooms/{code}/players/{playerId}/ready` and `.../hidden` genuinely
update them in place
via `UpdateItem` rather than forcing an append-only shape onto something that isn't. Every item
carries a `ttl` (7 days from room creation) so abandoned/finished rooms clean themselves up
automatically.

**One deliberate gap:** joining checks "how many `PLAYER#` rows exist, reject if already 4" rather
than claiming from a fixed pool of pre-allocated seats. DynamoDB has no primitive for "insert only
if fewer than N items already exist" without a separately-maintained counter (which would need
`UpdateItem`), so two brand-new players joining in the exact same instant when a room has one seat
left could both pass the check and both get seated - a narrow, accepted race for a code shared
between friends, not a guarantee this holds up under machine-speed concurrent joins.

`player_id` is expected to be an opaque, client-generated identifier (e.g. a UUID persisted on
device) - not a display name. It's the GSI1 partition key, so two different people both choosing
"alice" would collide there; `display_name` is the separate, human-readable field for that.

**`allow_repeats`** (default `true`) controls whether the hidden answer may contain the same color
more than once. When `false`, this is enforced everywhere a sequence gets generated or submitted:
the answer, the competitive-mode seed guesses, and every player's own guesses must all have
distinct values - a guess with a repeated color is rejected with `400`, not silently scored.
Setting it `false` also requires `color_pool_size >= sequence_length` (rejected with `400` at room
creation otherwise - there aren't enough distinct colors to fill the sequence without repeating
one).

**`max_guesses`** (default `10`, capped at `50`) is a spam guard, not a game rule - once a player
(competitive) or the room (co-op) has used it up, further guesses are rejected with `409` rather
than silently writing more rows. It doesn't mark anyone as "lost" or affect `is_complete`.

### Friends

A second, unrelated partition family in the same table, for a durable concept a room's `ROOM#<code>`
partitions were never meant to hold: recurring opponents. There's still no login of any kind - a
"friend" is just a link between two `player_id`s, the same opaque identifier every other endpoint
already uses.

| Item | PK | SK | Notes |
|---|---|---|---|
| Identity | `PROFILE#<playerId>` | `IDENTITY` | this player's own shareable `friend_code` - created lazily on first request, stable until this player regenerates it |
| Friend-code lookup | `FRIENDCODE#<code>` | `PROFILE` | reverse index: redeeming a code looks up the `player_id` it belongs to |
| Friendship | `PROFILE#<playerId>` | `FRIEND#<friendPlayerId>` | this player's own copy of the friendship - `nickname` (nullable), `added_at` |

No `ttl` on any of these - unlike a room, a friendship isn't meant to expire, so these rows live
until explicitly deleted (or forever, if never removed).

**Redeeming is the whole handshake:** `POST /players/{playerId}/friends` with someone else's
`friend_code` makes both players friends immediately - there's no separate "request" the other side
has to accept. The redeemer picks a `nickname` for their new friend; the other side gets a friendship
row too, but with `nickname: null`, since they never typed one - there's nothing honest to default it
to (there's no shared "real name" anywhere in this API; `display_name` only ever exists scoped to one
room). Each side's `nickname` is independent from then on, and renaming one
(`PUT .../friends/{friendPlayerId}`) only ever touches the caller's own row, same as
`hidden_from_list` on a room never touches what anyone else sees. Removing a friend
(`DELETE .../friends/{friendPlayerId}`) is different: it's mutual, the same way becoming friends was -
deleting your copy of the friendship deletes theirs too, so a friendship can't outlive one side's
decision to end it.

**Regenerating a code instead of blocking:** a `friend_code` is long-lived, not one-time-use, which
means a leaked or widely-shared copy could let someone spam a player with repeated (idempotent, so
harmless, but still annoying) add-friend attempts. Rather than a block/ban list, `POST
/players/{playerId}/friend-code/regenerate` lets a player "change their address" instead: it
invalidates the current code (deleting its `FRIENDCODE#` reverse-lookup row - redeeming it afterward
404s the same as any other unknown code) and issues a new one in its place. Existing friendships are
completely unaffected, since a friendship is keyed by `player_id`, not by the code that happened to
introduce it - the code is only ever consulted once, at redemption time.

**No account recovery:** since `player_id` is just a client-generated UUID with nothing behind it, a
friend who gets a new phone or reinstalls loses their old identity for good - their `player_id`
simply stops being anyone's, and a fresh install gets a brand-new one that starts with zero friends.
An existing friendship pointing at that old id is never cleaned up automatically; it just becomes
unreachable. Re-friending someone in that situation means exchanging a fresh code, the same as
meeting for the first time - this is an accepted trade-off of having no accounts, not a bug.

### Push notifications

A device registers itself with `POST /players/{playerId}/device-token` (`device_token`,
`environment`: `sandbox` or `production`), which creates an SNS platform endpoint for it and stores
the resulting `EndpointArn` - the two platform applications themselves (one per Apple environment)
aren't CloudFormation-managed (see `ApnsSandboxPlatformApplicationArn`/`ApnsProductionPlatformApplicationArn`
in `template.yaml`), since creating one means handing AWS the APNs `.p8` private key contents, which
has no secure representation in a template. `environment` matters because Apple's sandbox and
production APNs are entirely separate services - a token from a TestFlight/debug build only resolves
against the sandbox platform application, never the production one.

| Item | PK | SK | Notes |
|---|---|---|---|
| Device | `PROFILE#<playerId>` | `DEVICE#<deviceToken>` | `environment`, `endpoint_arn`, `registered_at` - no `ttl`, same as a friendship |

Registering is idempotent for an unchanged token: SNS's `CreatePlatformEndpoint` itself always
resolves the same token back to the same `EndpointArn`, so re-registering (which the OS does on
every launch, usually with an identical token) just refreshes this player's stored copy rather than
creating a duplicate. This endpoint only stores *where* to reach a player - nothing yet actually
sends a push; that's a separate, not-yet-built DynamoDB Streams trigger reacting to game events (e.g.
co-op's `next_player_id` changing), kept deliberately apart from this request-handling path so that a
bug here can register a bad token but can never itself fire off a notification.

### Invites

Invites are addressed only to friends - there's no other way to reach someone with one - and, unlike
a friendship, are tied to one specific room, so they live and die with it: each invite is mirrored as
two items, both carrying the room's own `ttl`, so an invite to a room that closes or expires
disappears from the invitee's list too, with nothing extra to clean up.

| Item | PK | SK | Notes |
|---|---|---|---|
| Invite (room's view) | `ROOM#<code>` | `INVITE#<inviteePlayerId>` | who's been invited and hasn't responded - deleted (and everything else in the partition with it) whenever the room closes, expires, or is garbage-collected |
| Invite (invitee's view) | `PROFILE#<inviteePlayerId>` | `INVITE#<code>` | lets the invitee see every invite waiting for them without knowing any room codes up front |

**Sending one:** `POST /rooms/{code}/invites` (`player_id` the inviter, `friend_player_id` the
invitee) requires the inviter to already be a member of the room (`403` otherwise) and the invitee to
already be one of the inviter's friends (`400` otherwise, `NotFriendsError`) - there's no way to spam
an invite at a stranger. `409` if the invitee is already in the room. Re-inviting the same friend is
idempotent (refreshes the invite rather than erroring or duplicating it), and `GET /rooms/{code}`'s
`invites` field is exactly this room's pending invites, at no extra query cost (it's already fetching
the whole partition).

**Responding:** `POST /rooms/{code}/invites/{inviteePlayerId}/accept` (`display_name`) is a real join -
it calls the exact same join logic `POST /rooms/{code}/players` does (room full, already started/
complete, all of it), just with the room's mode looked up server-side instead of trusted from the
client, since an invite already unambiguously names one room. `POST .../decline` just removes the
invite. Either way, both mirrored copies are deleted - there's no "declined" history kept, and no
separate way to retract an invite once sent (a natural follow-up, not built yet).

**Creator / starting:** `POST /rooms` requires `player_id`/`display_name` for the creator, who is
auto-joined as the room's first player and recorded as `created_by`. Only that player can call
`POST /rooms/{code}/start` (`403` for anyone else). What starting does to *joining* differs by
mode:

- **Co-op** locks the room the moment it starts - `join_room` rejects any *new* player with `409`,
  even if seats remain open. Its turn order is a shared sequence over the current member list, so
  a player joining mid-game would shift whose turn every existing guess "belongs to"; blocking
  joins at start avoids that entirely. `is_full` and `started` are independent - a host can start a
  room with as few as 2 of its 4 seats filled, and turn order/guessing are gated on `started`, not
  `is_full`, so a non-full co-op room plays normally over however many players actually joined
  (`RoomNotReadyError` from `/guesses` means "not started yet", not "not full").
- **Competitive** stays joinable after starting, for as long as the game isn't complete (see
  below) - each player guesses independently, so a late joiner just starts their own turn 1
  whenever they show up. This is what makes "host starts, texts the code, friends trickle in over
  the next few hours" work: nobody has to coordinate being online at the same moment.

Rejoining as someone who was already a member works in both modes (that's just confirming existing
membership, not letting someone new in).

**Ready state:** while waiting for the host to start, any player can signal "I'm ready" via
`PUT /rooms/{code}/players/{playerId}/ready` (body `{"is_ready": true}`, `is_ready` defaults to
`true` so an empty body also works). It's purely informational for other clients polling
`GET /rooms/{code}` - the server doesn't require everyone ready before `start` works, and nothing
resets it if the host starts anyway or if a player later un-readies.

**Leaving:** a non-creator member can remove themselves from a room via
`DELETE /rooms/{code}/players/{playerId}` (plain `DeleteItem`, no body) - other clients see them
disappear from `players` on their next `GET /rooms/{code}` poll. This is deliberately narrower than
deleting/closing the room outright (creator-only, see below): the creator gets `409` from this
endpoint instead (leaving would orphan the room, since only they can ever call `start`), and so
does anyone calling it after the room has started (a shrinking roster mid-game would shift co-op
turn order and competitive's `is_complete` count out from under it). Calling it for a `playerId`
that was never a member, or already left, is a no-op `204` - same idempotent spirit as rejoining.

**Closing:** only the creator can close a room outright, via `DELETE /rooms/{code}` (body
`{"player_id": ...}`, checked against `created_by` the same way `start` is - `403` for anyone
else). Unlike leaving, this tears down the *entire* partition - metadata, every player, every
guess/result, the started/solved markers - not just one player's row, since it ends the room for
everyone in it. Every other member's next `GET /rooms/{code}` (or any other call against that
code) gets a `404` identical to an unknown room, which is how a client is expected to notice the
room is gone and return to its own home screen. `404` if the room (or a room with that code) never
existed or is already closed.

**Completion:** a competitive room's `is_complete` is `true` once every player *who actually
joined* has *finished* - it does **not** require the room to be full. Two friends who both finish
is a complete game, not a stuck one waiting for two more seats that were never going to fill.
"Finished" means the player either solved it or used every one of their `max_guesses` without
solving it - either way, `submit_guess` writes their `RESULT#` (with `solved: true` or `false`
respectively) the moment they're done, since a room with a player who can never solve it would
otherwise never complete. Once complete, `join_room` rejects any further joins with `409`
(`RoomAlreadyCompleteError`) - the game is over, so there's nothing left to join. Co-op's completion
is the same idea, just team-wide instead of per-player, since there's only one shared sequence to
split into a per-player "did *they* finish" in the first place: `is_complete` is `true` once the
team either solves it or uses its last guess without solving, and `solved` (`true`/`false`)
distinguishes which. Both write the same `FINISHED` marker the instant the deciding guess lands -
previously only a win ever completed a co-op room at all, leaving a team that ran out of guesses
stuck forever with no way to finish; now finishing (win or loss) always happens together, exactly
once, for the whole team.

**Room history:** `GET /players/{playerId}/rooms` lists every room a given `player_id` has ever
joined (via a sparse GSI on the player-membership rows), most recently joined first, each with
just enough to sort it into a "waiting to start / in progress / done" list (`started`,
`is_complete`, `players_count`) without pulling its full guess history. Rooms that have since
closed or expired (7-day TTL) are silently skipped rather than erroring the whole list, and so are
any this player has hidden (see below).

Each row also carries `has_current_player_finished` and `did_current_player_win` - personalized to
whichever `player_id` the list was requested for, not the room as a whole. `has_current_player_finished`
is true once *that* player has a `RESULT#` (competitive) or the room is complete (co-op, which has no
per-player split). `did_current_player_win` stays `null` until `is_complete` is true - a room where
someone's still playing can't yet say who won, since they could still tie or beat the current best - and
once complete, it's true for every player tied for the fewest guesses among those who actually solved it
(a genuine tie is a win for everyone in it, not just whoever's row happens to sort first). This is what
lets a client show "Your Turn" / "Waiting on Others" / "You Won" / "You Lost" per room without fetching
each one's full state.

**Hiding:** a player who's finished but is still waiting on others (or who just wants to declutter
their own list) can remove a room from their own `GET /players/{playerId}/rooms` without affecting
anyone else, via `PUT /rooms/{code}/players/{playerId}/hidden` (body `{"hidden": true}`, defaults
to `true` so an empty body also works). This is purely a display preference on that one player's
own membership row - it never touches the room, its guesses/results, or what any other player
sees; their own score stays visible to everyone else regardless. Unlike leaving or closing, hiding
works at any point (before or after the room starts or completes) and doesn't require the room to
still be joinable - there's nothing destructive about it to gate. Pass `{"hidden": false}` to
un-hide it.

**Garbage collection:** hiding also doubles as the room's early-deletion trigger. Every time a
player hides a room, the repository checks whether every player who ever joined it now has
`hidden_from_list=true`; if so, the room is deleted immediately - metadata, players, guesses,
results, everything - the same full-partition teardown `close_room` does. A solo room (just its
creator, no one else ever joined) is deleted the moment its creator hides it; a multi-player room
waits until the last remaining player hides their own reference to it. This means a room only
sticks around waiting on its 7-day TTL when at least one player still has a live (non-hidden)
reference to it - once nothing can reach it any more, there's no reason to wait.

## API

| Method | Path                  | Auth | Description                                                         |
|--------|-----------------------|------|-----------------------------------------------------------------------|
| GET    | `/health`             | No   | Liveness + what's actually deployed                                   |
| GET    | `/docs`               | No   | Swagger UI for every route (see "Swagger UI" below)                  |
| GET    | `/openapi.json`       | No   | The OpenAPI spec `/docs` renders                                      |
| POST   | `/rooms`               | Yes  | Create a room (`mode`, `sequence_length`, `color_pool_size`, `allow_repeats`, `max_guesses`, `player_id`, `display_name`) - the creator is auto-joined |
| GET    | `/rooms/{code}`        | Yes  | Full room state - players, guesses so far, whose turn, started, is it complete |
| GET    | `/players/{playerId}/rooms` | Yes | Every room this player has joined, most recent first - just enough to list waiting/in-progress/done |
| POST   | `/rooms/{code}/players`| Yes  | Join a room (`mode`, `player_id`, `display_name`) - `404` if `mode` doesn't match the room's actual mode (treated the same as an unknown code), `409` once full, or once started (co-op), or once complete (competitive) |
| PUT    | `/rooms/{code}/players/{playerId}/ready` | Yes | Set this player's ready flag (`is_ready`, default `true`) - `403` if not a member; purely informational, doesn't gate `start` |
| PUT    | `/rooms/{code}/players/{playerId}/hidden` | Yes | Hide (or un-hide) this room from this player's own `GET /players/{playerId}/rooms` (`hidden`, default `true`) - `403` if not a member; never affects the room itself or anyone else |
| DELETE | `/rooms/{code}/players/{playerId}` | Yes | Leave a room (no body) - `204`, idempotent; `409` for the creator or once started |
| POST   | `/rooms/{code}/start`  | Yes  | Creator-only (`player_id`): returns full room state; blocks further joins in co-op, not in competitive |
| DELETE | `/rooms/{code}`       | Yes  | Creator-only (`player_id`): closes the room, deleting everything in it - `403` for anyone else |
| POST   | `/rooms/{code}/guesses`| Yes  | Submit a guess (`player_id`, `sequence`) - returns colors_correct/correct_spot |
| POST   | `/players/{playerId}/friend-code` | Yes | Get (creating on first call) this player's shareable friend code |
| POST   | `/players/{playerId}/friend-code/regenerate` | Yes | Invalidate the current friend code and issue a new one - existing friendships are unaffected |
| POST   | `/players/{playerId}/friends` | Yes | Redeem someone's friend code (`friend_code`, `nickname`) - `201`, makes both players friends immediately; `404` unknown code, `400` your own code |
| GET    | `/players/{playerId}/friends` | Yes | This player's friends, alphabetical by nickname (or player_id if unnamed) |
| PUT    | `/players/{playerId}/friends/{friendPlayerId}` | Yes | Rename a friend (`nickname`) - only this player's own copy of the friendship; `404` if not friends |
| DELETE | `/players/{playerId}/friends/{friendPlayerId}` | Yes | Remove a friend (no body) - `204`, idempotent, mutual (removes both sides' copies of the friendship) |
| POST   | `/rooms/{code}/invites` | Yes | Invite a friend to this room (`player_id` inviter, `friend_player_id` invitee) - `403` if inviter isn't a member, `400` if not friends, `409` if already in the room |
| GET    | `/players/{playerId}/invites` | Yes | Every pending invite addressed to this player, most recent first |
| POST   | `/rooms/{code}/invites/{inviteePlayerId}/accept` | Yes | Accept an invite (`display_name`) - joins the room via the same rules `POST /rooms/{code}/players` uses, then clears the invite; `404` if no such invite |
| POST   | `/rooms/{code}/invites/{inviteePlayerId}/decline` | Yes | Decline an invite (no body) - `204`, clears it without joining; `404` if no such invite |
| POST   | `/players/{playerId}/device-token` | Yes | Register (or refresh) this device's push token (`device_token`, `environment`: `sandbox` or `production`) - `201`, idempotent for an unchanged token |
| GET    | `/themes` | Yes | The peg theme catalog (`themes`) - static, changes with a backend deploy alone |
| GET    | `/players/{playerId}/equipped-theme` | Yes | This player's equipped `theme_id` - the default theme if they never chose one |
| PUT    | `/players/{playerId}/equipped-theme` | Yes | Equip a theme (`theme_id`) - echoes it back; `404` for an id not in the catalog |
| GET    | `/win-effects` | Yes | The win effect catalog (`win_effects`) |
| GET    | `/players/{playerId}/equipped-win-effect` | Yes | This player's equipped `effect_id` - the default effect if they never chose one |
| PUT    | `/players/{playerId}/equipped-win-effect` | Yes | Equip a win effect (`effect_id`) - echoes it back; `404` for an id not in the catalog |
| GET    | `/profile-flourishes` | Yes | The profile flourish catalog (`profile_flourishes`) |
| GET    | `/players/{playerId}/equipped-flourish` | Yes | Any player's equipped `flourish_id` (meant to be seen by others) - `none` if they never chose one |
| PUT    | `/players/{playerId}/equipped-flourish` | Yes | Equip a profile flourish (`flourish_id`) - echoes it back; `404` for an id not in the catalog |
| POST   | `/players/{playerId}/feedback` | Yes | Send a bug report or feature request (`category`: `bug` or `feature_request`, `message` up to 2000 chars) - `201` |

### OpenAPI spec

[`openapi.json`](openapi.json) is the full machine-readable contract: every route, its
request and response schema (generated from the Pydantic models), status codes, and the
`x-api-key` header. Import it into Swagger Editor, Postman, or Bruno, or diff it in a
PR to see exactly what changed for clients.

It's generated, not hand-written:

```bash
make openapi   # rewrites openapi.json from src/app/openapi_spec.py
```

`make test` fails if a handler route is missing from `src/app/openapi_spec.py`, or if
the committed `openapi.json` is stale - so after changing a route or model, run
`make openapi` and commit the result.

### Swagger UI

The API serves its own docs: open `$API_URL/docs` in a browser (or
http://127.0.0.1:3000/docs under `make local`). Click **Authorize** and enter the stage's API key
(`local-dev-key` locally, or the contents of `.api-key.dev` / `.api-key.prod`), then use
"Try it out" on any route.

`GET /docs` and `GET /openapi.json` are unauthenticated, like `/health` (see `template.yaml`):
a browser can't send `x-api-key` when opening a page. The spec only describes routes - calling
any of them still needs the key. Because the page is served by the API itself, "Try it out" is
same-origin and needs no CORS configuration.

```bash
curl "$API_URL/health"
# {"status": "ok", "version": "ac3ff2f", "stage": "dev"}
```

`version` is the git commit SHA that was checked out when you last ran `make deploy` (with a
`-dirty` suffix if the working tree had uncommitted changes at deploy time). It's deliberately
unauthenticated, since monitoring/uptime tools and deploy scripts shouldn't need credentials just
to check liveness.

Example flow:

```bash
# 1. Create a room (the creator is auto-joined as its first player)
curl -X POST "$API_URL/rooms" -H "x-api-key: $API_KEY" \
  -d '{"mode": "competitive", "sequence_length": 4, "color_pool_size": 6, "player_id": "host-device-uuid", "display_name": "Host"}'
# => {"code": "F3K9QX", "created_by": "host-device-uuid", "seed_guesses": [...], ...}

# 2. Someone else joins it - mode must match the room's actual mode, or this 404s
# exactly like an unknown code would (so a competitive room's code can't be probed
# via the co-op join flow, or vice versa)
curl -X POST "$API_URL/rooms/F3K9QX/players" -H "x-api-key: $API_KEY" \
  -d '{"mode": "competitive", "player_id": "alice-device-uuid", "display_name": "Alice"}'

# 2b. Alice pings the host that she's ready while everyone waits to start -
# other clients see this on their next GET /rooms/{code} poll
curl -X PUT "$API_URL/rooms/F3K9QX/players/alice-device-uuid/ready" -H "x-api-key: $API_KEY" \
  -d '{"is_ready": true}'
# => {"player_id": "alice-device-uuid", "display_name": "Alice", "is_ready": true, ...}

# 2c. Alice changes her mind and leaves before the game starts - she
# disappears from `players` on everyone else's next GET /rooms/{code} poll
curl -X DELETE "$API_URL/rooms/F3K9QX/players/alice-device-uuid" -H "x-api-key: $API_KEY"
# => 204 No Content

# 3. The creator starts the game - for competitive this does NOT lock the
# room; it's still fine for someone else to join hours later (step 3b)
curl -X POST "$API_URL/rooms/F3K9QX/start" -H "x-api-key: $API_KEY" \
  -d '{"player_id": "host-device-uuid"}'
# => {"started": true, "started_at": "...", ...}

# 3b. A friend joins after start, having only just seen the texted code -
# fine for competitive, would 409 for co-op
curl -X POST "$API_URL/rooms/F3K9QX/players" -H "x-api-key: $API_KEY" \
  -d '{"mode": "competitive", "player_id": "bob-device-uuid", "display_name": "Bob"}'

# 4. Guess
curl -X POST "$API_URL/rooms/F3K9QX/guesses" -H "x-api-key: $API_KEY" \
  -d '{"player_id": "alice-device-uuid", "sequence": [1, 2, 3, 4]}'
# => {"turn": 1, "colors_correct": 2, "correct_spot": 1, ...}

# 5. Check room state any time
curl "$API_URL/rooms/F3K9QX" -H "x-api-key: $API_KEY"

# 5b. Or check every room a player has joined, to show a waiting/
# in-progress/done list without fetching each one's full guess history
curl "$API_URL/players/alice-device-uuid/rooms" -H "x-api-key: $API_KEY"
# => {"rooms": [{"code": "F3K9QX", "started": true, "is_complete": false, ...}]}

# 6. The creator closes the room outright - this deletes everything, not
# just their own membership; everyone else's next call against F3K9QX
# (poll, guess, whatever) now 404s exactly like the code never existed
curl -X DELETE "$API_URL/rooms/F3K9QX" -H "x-api-key: $API_KEY" \
  -d '{"player_id": "host-device-uuid"}'
# => 204 No Content
```

**Debugging:** in **dev only**, sending `X-Debug-Answer: true` returns the secret answer in the
response's `answer` field (`null` otherwise, and always `null` in prod regardless of the header -
checked server-side against `STAGE`, not something a client can force). Honored on `POST /rooms`,
`GET /rooms/{code}`, and `POST /rooms/{code}/start` - i.e. every endpoint that returns a room's
full state, not just the one that happens to generate the answer, so any player (not only whoever
created the room) can reveal it by sending the header on a plain poll.

```bash
curl -X POST "$API_URL/rooms" -H "x-api-key: $API_KEY" -H "X-Debug-Answer: true" \
  -d '{"mode": "competitive", "player_id": "host-device-uuid", "display_name": "Host"}'
# => {"code": "F3K9QX", "answer": [3, 1, 4, 2], ...}   (dev only)

curl "$API_URL/rooms/F3K9QX" -H "x-api-key: $API_KEY" -H "X-Debug-Answer: true"
# => {"code": "F3K9QX", "answer": [3, 1, 4, 2], ...}   (dev only, same answer, anyone can ask)
```

**Scoring rule** (`src/app/utils/scoring.py`): `correct_spot` counts exact index matches;
`colors_correct` is a multiset intersection between the guess and the answer, so duplicate values
only count as many times as they actually appear in the answer - not just "is this value present
anywhere." `colors_correct` always includes the `correct_spot` matches (it's not a separate "wrong
spot" count).

**Errors** map to: `404` room not found, `403` you haven't joined this room (or you're not its
creator, for `/start`), `409` room full / already started / not your turn / room not started yet
(coop) / you, the player, or the room already finished or hit `max_guesses`, `400` bad request body
or a guess that doesn't match the room's `sequence_length`/`color_pool_size`/`allow_repeats`.

## Authentication

Every route except `GET /health`, `GET /docs` and `GET /openapi.json` is behind a Lambda authorizer (`src/app/authorizer.py`,
`template.yaml`'s `HttpApi.Auth`) that checks the `x-api-key` header against the value deployed as
`ApiKeyValue` for that stage. This is a **shared secret, not per-user identity** — there is no
Cognito, no login, no concept of "which user" made a request anywhere in this API (the `player_id`
in request bodies is just an opaque, client-generated, anonymous identifier). It exists only to
keep the API from being wide open to random internet traffic.

**Why a Lambda authorizer and not a "real" API Gateway API key/usage plan:** usage plans and API
keys are a REST API (v1) feature and API Gateway does not support them on HTTP APIs (v2), which
this project uses for its lower cost/latency. A Lambda authorizer checking a shared-secret header
is the standard replacement.

On the **deployed** API, a request with a missing or wrong `x-api-key` is rejected by API Gateway
(via the authorizer) before your Lambda code ever runs. See the "Local development" section above
for how this differs when running under `sam local`.

## Extending with a new resource

1. Add Pydantic models in `src/app/models/` - one for each request body and one for
   each response (including list wrappers like `{"things": [...]}`).
2. Add a repository in `src/app/repository/` (copy `rooms_repository.py` as a starting point).
3. Add a `Router` in `src/app/handlers/` with your routes.
4. Register it in `src/app/main.py` via `app.include_router(...)`.
5. Add a DynamoDB table (or GSI) for it in `template.yaml`, and grant the function
   a `DynamoDBCrudPolicy` for it.
6. Add tests under `tests/unit/`, following the existing `rooms` tests as a template.
7. Add each route to `ROUTES` in `src/app/openapi_spec.py`, run `make openapi`, and
   commit the updated `openapi.json`.
8. Add requests for it to the Bruno collection.

## Notes / possible follow-ups

- **Abandoned rooms**: if a competitive room never fills or a player never finishes, the room just
  expires via TTL - there's no "declare a winner from partial results" logic, by design.
- `boto3` isn't pinned in `src/requirements.txt` because the Lambda Python runtime already
  provides it; pin it there if you need a specific version.
