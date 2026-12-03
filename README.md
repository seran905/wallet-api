# Wallet API

A small HTTP service for moving money between accounts. Balances are stored as integer paise.

## Run

From the repository root, run `python3 wallet.py` with Python 3.10 or later. The API listens on `http://127.0.0.1:8000`. It uses only the Python standard library.

Run the tests with `python3 -m unittest -v`. They exercise a successful transfer, an overdrawn transfer that leaves both balances intact, and two competing transfers that conserve the combined balance.

## Endpoints

| Request | JSON body | Success |
| --- | --- | --- |
| `POST /accounts` | Empty | `201` with `account_id` and `balance_paise: 0` |
| `POST /accounts/{id}/deposits` | `{"amount_paise": 1000}` | `200` with the new `balance_paise` |
| `POST /transfers` | `{"from_account_id": "...", "to_account_id": "...", "amount_paise": 300}` | `204` with an empty body |
| `GET /accounts/{id}/balance` | Empty | `200` with `balance_paise` |

Amounts must be positive JSON integers. Invalid requests return `400`, unknown accounts return `404`, and insufficient funds returns `409`. These responses include an `error` message.

## Try it

With the server running, create two accounts, deposit 1,000 paise, and transfer 300 paise.

```sh
api=http://127.0.0.1:8000
source_id=$(curl -fsS -X POST "$api/accounts" | python3 -c 'import json, sys; print(json.load(sys.stdin)["account_id"])')
destination_id=$(curl -fsS -X POST "$api/accounts" | python3 -c 'import json, sys; print(json.load(sys.stdin)["account_id"])')

curl -fsS -H 'Content-Type: application/json' -d '{"amount_paise":1000}' \
  "$api/accounts/$source_id/deposits"

curl -fsS -H 'Content-Type: application/json' \
  -d "{\"from_account_id\":\"$source_id\",\"to_account_id\":\"$destination_id\",\"amount_paise\":300}" \
  "$api/transfers"

curl -fsS "$api/accounts/$source_id/balance"       # 700 paise
curl -fsS "$api/accounts/$destination_id/balance"  # 300 paise
```

## One thing I’d change

All balance reads and writes use the same lock, so checking funds and updating both accounts happen together. Balances live in memory and reset on restart. I’d move them to SQLite and perform both updates in one database transaction so a completed transfer survives a restart.
