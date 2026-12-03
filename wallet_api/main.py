import logging
import sqlite3
from contextlib import asynccontextmanager
from hmac import compare_digest
from http import HTTPStatus
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Header, Response, Security
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader

from .config import Settings
from .schemas import AccountResponse, BalanceResponse, DepositRequest, ErrorResponse, TransferRequest
from .store import WalletError, WalletStore

logger = logging.getLogger(__name__)
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
IdempotencyKey = Annotated[str, Header(
    alias="Idempotency-Key",
    min_length=1,
    max_length=128,
    pattern=r"^[A-Za-z0-9._:-]+$",
    description="A unique key for this write. Reuse the same key when retrying it.",
)]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings.from_env()
    store = WalletStore(settings.database_path)
    expected_key = settings.api_key.encode("ascii")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store.initialize()
        yield

    app = FastAPI(title="Wallet API", version="0.2.0", lifespan=lifespan)

    @app.exception_handler(WalletError)
    async def wallet_error_handler(request, error: WalletError):
        headers = {"WWW-Authenticate": "APIKey"} if error.status == HTTPStatus.UNAUTHORIZED else None
        return JSONResponse(
            status_code=error.status,
            content={"error": error.code, "message": str(error)},
            headers=headers,
        )

    @app.exception_handler(sqlite3.OperationalError)
    async def database_error_handler(request, error: sqlite3.OperationalError):
        code = getattr(error, "sqlite_errorcode", 0) & 0xFF
        if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return JSONResponse(
                status_code=503,
                content={"error": "database_busy", "message": "Retry with the same idempotency key"},
                headers={"Retry-After": "1"},
            )
        logger.error("Wallet database operation failed", exc_info=error)
        return JSONResponse(
            status_code=500,
            content={"error": "internal_error", "message": "An internal error occurred"},
        )

    def authenticate(api_key: Annotated[str | None, Security(api_key_header)]) -> None:
        if api_key is None or not compare_digest(api_key.encode(), expected_key):
            raise WalletError(HTTPStatus.UNAUTHORIZED, "unauthorized", "A valid API key is required")

    router = APIRouter(dependencies=[Depends(authenticate)], responses={
        401: {"model": ErrorResponse, "description": "Missing or invalid API key"},
    })
    account_not_found = {404: {"model": ErrorResponse, "description": "Account not found"}}
    write_errors = {
        409: {"model": ErrorResponse, "description": "Write conflicts with existing state"},
        503: {"model": ErrorResponse, "description": "Database busy. Retry with the same key."},
    }

    @app.get("/healthz", response_model=dict[str, str], responses={
        503: {"description": "Wallet database unavailable"},
    })
    def health() -> dict[str, str] | Response:
        try:
            store.check_health()
        except sqlite3.Error:
            logger.exception("Wallet database health check failed")
            return JSONResponse(status_code=503, content={"status": "unavailable"})
        return {"status": "ok"}

    @router.post("/accounts", status_code=201, responses=write_errors)
    def create_account(key: IdempotencyKey) -> AccountResponse:
        return AccountResponse(account_id=store.create_account(key), balance_paise=0)

    @router.get("/accounts/{account_id}/balance", responses=account_not_found)
    def read_balance(account_id: UUID) -> BalanceResponse:
        return BalanceResponse(balance_paise=store.balance(account_id.hex))

    @router.post("/accounts/{account_id}/deposits", responses=account_not_found | write_errors)
    def deposit(account_id: UUID, deposit: DepositRequest, key: IdempotencyKey) -> BalanceResponse:
        return BalanceResponse(
            balance_paise=store.deposit(key, account_id.hex, deposit.amount_paise)
        )

    @router.post("/transfers", status_code=204, responses={
        **account_not_found,
        **write_errors,
        400: {"model": ErrorResponse, "description": "Source and destination are the same"},
    })
    def transfer(transfer: TransferRequest, key: IdempotencyKey) -> Response:
        store.transfer(
            key, transfer.from_account_id.hex, transfer.to_account_id.hex, transfer.amount_paise
        )
        return Response(status_code=204)

    app.include_router(router)
    return app
