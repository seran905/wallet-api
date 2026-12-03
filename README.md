# Wallet API

A single-instance FastAPI service for trusted backend callers. Balances are integer paise and persist in SQLite.

## Run locally

With Python 3.12+ and [uv](https://docs.astral.sh/uv/) installed, run this from the repository root.

```sh
export WALLET_API_KEY="$(openssl rand -hex 32)" && uv run --locked --no-dev uvicorn wallet_api.main:create_app --factory
```

Open [Swagger UI](http://127.0.0.1:8000/docs) for the OpenAPI contract. Use the same shell environment for requests. If you start the server in one terminal and send requests from another, export the same `WALLET_API_KEY` in both. Use `uv run --locked pytest -q` to run the tests.

| Setting | Default | Purpose |
| --- | --- | --- |
| `WALLET_API_KEY` | Required | Shared service credential of at least 32 printable ASCII characters without spaces |
| `WALLET_DATABASE_PATH` | `wallet.sqlite3` | Database file. Its parent directory must already exist and be writable. |

## HTTP API

Send `X-API-Key` on all wallet requests and a unique `Idempotency-Key` on every POST. Reuse the original key when retrying after a timeout. Keep keys unique across all write endpoints.

| Route | JSON body | Success |
| --- | --- | --- |
| `POST /accounts` | Empty | `201` with account ID and zero balance |
| `GET /accounts/{id}/balance` | Empty | `200` with `balance_paise` |
| `POST /accounts/{id}/deposits` | `{"amount_paise": 1000}` | `200` with the updated balance |
| `POST /transfers` | `{"from_account_id":"…","to_account_id":"…","amount_paise":300}` | `204` |
| `GET /healthz` | Empty | `200` when the database is readable. No key required. |

The API returns `400` for transfers to the same account, `401` for invalid credentials, `404` for missing accounts, and `422` for invalid inputs. Insufficient funds, a balance limit violation, or a key reused for a different write returns `409`. During database contention, `503` includes a `Retry-After` header. Amounts and balances are capped at 9,007,199,254,740,991 paise so common JSON clients can represent them exactly.

### Example

Run these commands with the server listening and the key set in your shell. The example uses Python to read the returned account IDs.

```sh
api=http://127.0.0.1:8000
key() { openssl rand -hex 16; }
create_account() {
  curl -fsS -X POST -H "X-API-Key: $WALLET_API_KEY" \
    -H "Idempotency-Key: $(key)" "$api/accounts" |
    python3 -c 'import json; import sys; print(json.load(sys.stdin)["account_id"])'
}

source_id=$(create_account)
destination_id=$(create_account)

curl -fsS -H "X-API-Key: $WALLET_API_KEY" -H "Idempotency-Key: $(key)" \
  -H 'Content-Type: application/json' -d '{"amount_paise":1000}' \
  "$api/accounts/$source_id/deposits"

transfer_key=$(key)
curl -fsS -H "X-API-Key: $WALLET_API_KEY" -H "Idempotency-Key: $transfer_key" \
  -H 'Content-Type: application/json' \
  -d "{\"from_account_id\":\"$source_id\",\"to_account_id\":\"$destination_id\",\"amount_paise\":300}" \
  "$api/transfers"

curl -fsS -H "X-API-Key: $WALLET_API_KEY" "$api/accounts/$source_id/balance"        # 700 paise
curl -fsS -H "X-API-Key: $WALLET_API_KEY" "$api/accounts/$destination_id/balance"   # 300 paise
```

## Project structure

```text
wallet_api/
  main.py          FastAPI routes, authentication, and error handling
  config.py        Environment-backed settings
  schemas.py       Request and response models
  store.py         SQLite schema, money movement, and idempotency
tests/
  test_api.py      HTTP integration tests against real SQLite files
pyproject.toml     Project and dependency metadata
uv.lock           Reproducible dependency resolution
```

A write uses `BEGIN IMMEDIATE` so competing writers wait before checking balances. A successful mutation and its idempotency response commit together, including both balance updates for a transfer. An identical retry returns the original response, even after a restart. Failed writes roll back and leave the key available. Successful keys are retained indefinitely.

## Deployment and one thing I’d change

Run on a single host with a persistent local volume. Put the service behind a TLS reverse proxy with request-size and rate limits, inject the key from a secret manager, and use SQLite-aware backups. The shared key grants access to every account, including deposits. Keep it with trusted backend callers that have already verified the funding source.

Before handling real funds, I’d add an append-only double-entry ledger for audit and reconciliation. The current balance table supports the take-home’s money-movement rules and the idempotency records support safe retries.
