# color-pattern API

**Early scaffold.** The real data model/endpoints haven't been designed yet - this ships a
placeholder `Pattern` CRUD resource purely to prove the DynamoDB connection and deploy pipeline
end-to-end. Expect `src/app/models/pattern.py`, `patterns_repository.py`, and `handlers/patterns.py`
to be replaced once the actual domain is designed (see "Extending with a new resource" below).

## Stack

- **AWS SAM** — infrastructure as code (`template.yaml`) and local dev tooling
- **API Gateway HTTP API** — single `ANY /{proxy+}` route into one Lambda function
- **AWS Lambda Powertools** — request routing (`Router`), structured logging, tracing
- **Pydantic v2** — request validation and response models
- **DynamoDB** — single table, on-demand billing, partition key `id`
- **A Lambda authorizer checking a shared-secret `x-api-key` header** (see "Authentication" below —
  this is *not* Cognito, there's no per-user identity in this API at all)
- **pytest + moto** — unit tests against a mocked DynamoDB, no AWS account needed

## Project layout

```
template.yaml           SAM/CloudFormation template
samconfig.toml          Saved SAM CLI deploy parameters (dev + prod stacks)
src/
  requirements.txt      Runtime dependencies bundled into the Lambda package
  app/
    main.py             API Lambda entrypoint: wires the router, logging, tracing,
                         global exception handling
    authorizer.py        Auth Lambda entrypoint: checks x-api-key against ApiKeyValue
    exceptions.py        Domain-level exceptions (e.g. PatternNotFoundError)
    handlers/
      patterns.py         Route handlers for /patterns (placeholder CRUD resource)
    models/
      pattern.py          Pydantic request/response models
    repository/
      patterns_repository.py  DynamoDB access, isolated from HTTP concerns
    utils/
      pagination.py       Opaque next_token encode/decode helpers
tests/
  conftest.py             Shared fixtures (moto-backed DynamoDB table)
  unit/                   Repository, handler, and authorizer tests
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
(read in `src/app/handlers/patterns.py`) redirects it to **DynamoDB Local** instead — a Docker
container that emulates DynamoDB. `env.local.json` sets that (and a fixed local API key) only for
`sam local` runs; deployed environments never set `DYNAMODB_ENDPOINT_URL`.

```bash
make local-db        # starts DynamoDB Local in Docker (docker-compose.yml), on :8000
make local-db-init   # creates the "color-pattern-local" table (safe to re-run)
make local           # builds with --use-container and starts the API on :3000
```

Leave that running, then in another terminal:

```bash
curl -s -X POST http://127.0.0.1:3000/patterns \
  -H "Content-Type: application/json" -H "x-api-key: local-dev-key" \
  -d '{"name": "Widget", "description": "A small widget"}'

curl -s http://127.0.0.1:3000/patterns -H "x-api-key: local-dev-key"
```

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

## API

| Method | Path             | Auth required | Description                            |
|--------|------------------|----------------|-----------------------------------------|
| GET    | `/health`        | No             | Liveness + what's actually deployed     |
| POST   | `/patterns`      | Yes            | Create a pattern (placeholder resource) |
| GET    | `/patterns`      | Yes            | List patterns (`?limit=&next_token=`)   |
| GET    | `/patterns/{id}` | Yes            | Get a single pattern                    |
| PUT    | `/patterns/{id}` | Yes            | Partially update a pattern              |
| DELETE | `/patterns/{id}` | Yes            | Delete a pattern                        |

```bash
curl "$API_URL/health"
# {"status": "ok", "version": "ac3ff2f", "stage": "dev"}
```

`version` is the git commit SHA that was checked out when you last ran `make deploy` (with a
`-dirty` suffix if the working tree had uncommitted changes at deploy time). It's deliberately
unauthenticated, since monitoring/uptime tools and deploy scripts shouldn't need credentials just
to check liveness.

Example authenticated calls:

```bash
curl -X POST "$API_URL/patterns" -H "x-api-key: $API_KEY" -d '{"name": "Widget"}'
curl "$API_URL/patterns" -H "x-api-key: $API_KEY"
curl "$API_URL/patterns/<id>" -H "x-api-key: $API_KEY"
```

## Authentication

Every route except `GET /health` is behind a Lambda authorizer (`src/app/authorizer.py`,
`template.yaml`'s `HttpApi.Auth`) that checks the `x-api-key` header against the value deployed as
`ApiKeyValue` for that stage. This is a **shared secret, not per-user identity** — there is no
Cognito, no login, no concept of "which user" made a request anywhere in this API. It exists only
to keep the API from being wide open to random internet traffic.

**Why a Lambda authorizer and not a "real" API Gateway API key/usage plan:** usage plans and API
keys are a REST API (v1) feature and API Gateway does not support them on HTTP APIs (v2), which
this project uses for its lower cost/latency. A Lambda authorizer checking a shared-secret header
is the standard replacement.

On the **deployed** API, a request with a missing or wrong `x-api-key` is rejected by API Gateway
(via the authorizer) before your Lambda code ever runs. See the "Local development" section above
for how this differs when running under `sam local`.

## Extending with a new resource

1. Add a Pydantic model in `src/app/models/`.
2. Add a repository in `src/app/repository/` (copy `patterns_repository.py` as a starting point).
3. Add a `Router` in `src/app/handlers/` with your routes.
4. Register it in `src/app/main.py` via `app.include_router(...)`.
5. Add a DynamoDB table (or GSI) for it in `template.yaml`, and grant the function
   a `DynamoDBCrudPolicy` for it.
6. Add tests under `tests/unit/`, following the existing `patterns` tests as a template.

## Notes / things to harden before production

- `list_patterns` uses a DynamoDB `Scan`, which is fine for a boilerplate/small table but doesn't
  scale — switch to `Query` against a GSI once you have real access patterns.
- The `Pattern` model/`/patterns` routes are a placeholder to prove the DB connection works — the
  real data model still needs to be designed.
- `boto3` isn't pinned in `src/requirements.txt` because the Lambda Python runtime already
  provides it; pin it there if you need a specific version.
