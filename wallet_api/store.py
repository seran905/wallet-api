import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from http import HTTPStatus
from pathlib import Path
from uuid import uuid4

from .schemas import MAX_BALANCE_PAISE


class WalletError(Exception):
    def __init__(self, status: HTTPStatus, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code


class WalletStore:
    def __init__(self, path: Path):
        self.path = path.absolute()

    def _connect(self, *, create: bool = False) -> sqlite3.Connection:
        mode = "rwc" if create else "rw"
        return sqlite3.connect(
            f"{self.path.as_uri()}?mode={mode}", uri=True, timeout=5, autocommit=True,
        )

    @contextmanager
    def _write_transaction(self) -> Iterator[sqlite3.Connection]:
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            finally:
                if db.in_transaction:
                    db.execute("ROLLBACK")

    def initialize(self) -> None:
        with closing(self._connect(create=True)) as db:
            journal_mode, = db.execute("PRAGMA journal_mode = WAL").fetchone()
            if journal_mode != "wal":
                raise RuntimeError("The wallet database requires write-ahead logging")

        with self._write_transaction() as db:
            version, = db.execute("PRAGMA user_version").fetchone()
            if version == 1:
                return
            if version != 0:
                raise RuntimeError(f"Unsupported wallet schema version {version}")
            db.execute(f"""
                CREATE TABLE accounts (
                    account_id TEXT PRIMARY KEY,
                    balance_paise INTEGER NOT NULL
                        CHECK (balance_paise BETWEEN 0 AND {MAX_BALANCE_PAISE})
                ) STRICT
            """)
            db.execute("""
                CREATE TABLE idempotency_records (
                    request_key TEXT PRIMARY KEY,
                    request_data TEXT NOT NULL,
                    response_data TEXT NOT NULL
                ) STRICT
            """)
            db.execute("PRAGMA user_version = 1")

    def check_health(self) -> None:
        with closing(self._connect()) as db:
            db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone()

    @staticmethod
    def _get_balance(db: sqlite3.Connection, account_id: str) -> int:
        row = db.execute(
            "SELECT balance_paise FROM accounts WHERE account_id = ?", (account_id,)
        ).fetchone()
        if row is None:
            raise WalletError(HTTPStatus.NOT_FOUND, "account_not_found", "Account not found")
        return row[0]

    def balance(self, account_id: str) -> int:
        with closing(self._connect()) as db:
            return self._get_balance(db, account_id)

    def _execute_once[T](
        self,
        key: str,
        request_details: tuple,
        apply: Callable[[sqlite3.Connection], T],
    ) -> T:
        request_data = json.dumps(request_details, separators=(",", ":"))
        with self._write_transaction() as db:
            previous = db.execute(
                "SELECT request_data, response_data FROM idempotency_records WHERE request_key = ?",
                (key,),
            ).fetchone()
            if previous is not None:
                previous_request, previous_response = previous
                if previous_request != request_data:
                    raise WalletError(
                        HTTPStatus.CONFLICT, "idempotency_conflict",
                        "This idempotency key was already used for a different request",
                    )
                return json.loads(previous_response)

            result = apply(db)
            db.execute(
                "INSERT INTO idempotency_records VALUES (?, ?, ?)",
                (key, request_data, json.dumps(result)),
            )
            return result

    def create_account(self, key: str) -> str:
        def create(db: sqlite3.Connection) -> str:
            account_id = uuid4().hex
            db.execute("INSERT INTO accounts VALUES (?, 0)", (account_id,))
            return account_id

        return self._execute_once(key, ("create_account",), create)

    @staticmethod
    def _set_balance(db: sqlite3.Connection, account_id: str, balance: int) -> None:
        if balance > MAX_BALANCE_PAISE:
            raise WalletError(HTTPStatus.CONFLICT, "balance_limit", "Account balance limit exceeded")
        db.execute("UPDATE accounts SET balance_paise = ? WHERE account_id = ?", (balance, account_id))

    def deposit(self, key: str, account_id: str, amount: int) -> int:
        def deposit_amount(db: sqlite3.Connection) -> int:
            balance = self._get_balance(db, account_id) + amount
            self._set_balance(db, account_id, balance)
            return balance

        return self._execute_once(key, ("deposit", account_id, amount), deposit_amount)

    def transfer(self, key: str, source: str, destination: str, amount: int) -> None:
        if source == destination:
            raise WalletError(HTTPStatus.BAD_REQUEST, "same_account", "Use two different accounts")

        def move_funds(db: sqlite3.Connection) -> None:
            source_balance = self._get_balance(db, source)
            destination_balance = self._get_balance(db, destination)
            if source_balance < amount:
                raise WalletError(HTTPStatus.CONFLICT, "insufficient_funds", "Insufficient funds")
            self._set_balance(db, source, source_balance - amount)
            self._set_balance(db, destination, destination_balance + amount)

        self._execute_once(key, ("transfer", source, destination, amount), move_funds)
