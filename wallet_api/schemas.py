from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

# JSON clients using IEEE 754 can represent every integer through this limit.
MAX_BALANCE_PAISE = 2**53 - 1


class DepositRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount_paise: Annotated[int, Field(strict=True, gt=0, le=MAX_BALANCE_PAISE)]


class TransferRequest(DepositRequest):
    from_account_id: UUID
    to_account_id: UUID


class BalanceResponse(BaseModel):
    balance_paise: int


class AccountResponse(BalanceResponse):
    account_id: str


class ErrorResponse(BaseModel):
    error: str
    message: str
