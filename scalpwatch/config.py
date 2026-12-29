"""Single runtime config, fail closed for Telegram authorization."""
import json
import math
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    poll_seconds: float = 2
    idle_poll_seconds: float = 2
    market_timeout_seconds: float = 5
    max_quote_age_seconds: float = 15
    future_tolerance_seconds: float = 5
    max_backoff_seconds: float = 60
    telegram_poll_seconds: int = 15
    telegram_timeout_seconds: float = 25
    max_active_per_user: int = 20
    allowed_user_ids: tuple = ()
    database: str = "data/scalpwatch.sqlite3"

    def __post_init__(self):
        for name in ("poll_seconds", "idle_poll_seconds", "market_timeout_seconds",
                     "max_quote_age_seconds", "future_tolerance_seconds",
                     "max_backoff_seconds", "telegram_timeout_seconds"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError("Invalid config: " + name)
        if self.poll_seconds < 1 or self.idle_poll_seconds < self.poll_seconds:
            raise ValueError("Polling minimal 1 detik; idle >= aktif.")
        if type(self.telegram_poll_seconds) is not int or not 1 <= self.telegram_poll_seconds <= 50:
            raise ValueError("Telegram long-poll harus 1–50 detik.")
        if self.telegram_timeout_seconds <= self.telegram_poll_seconds:
            raise ValueError("Timeout HTTP Telegram harus melebihi long-poll.")
        if type(self.max_active_per_user) is not int or not 1 <= self.max_active_per_user <= 100:
            raise ValueError("max_active_per_user harus 1–100.")
        if not isinstance(self.allowed_user_ids, (tuple, list)) or any(
            type(v) is not int or v <= 0 for v in self.allowed_user_ids
        ):
            raise ValueError("allowed_user_ids: daftar ID numerik pengguna Telegram.")
        if not isinstance(self.database, str) or not self.database:
            raise ValueError("Database tidak valid.")

    @classmethod
    def load(cls, path):
        path = Path(path).resolve()
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["database"] = str(path.parent / raw.get("database", cls.database))
        return cls(**raw)
