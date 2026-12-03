import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    database_path: Path
    api_key: str = field(repr=False)

    def __post_init__(self) -> None:
        if len(self.api_key) < 32 or not all("!" <= char <= "~" for char in self.api_key):
            raise ValueError("WALLET_API_KEY must contain at least 32 printable ASCII characters without spaces")

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_path=Path(os.getenv("WALLET_DATABASE_PATH", "wallet.sqlite3")),
            api_key=os.getenv("WALLET_API_KEY", ""),
        )
