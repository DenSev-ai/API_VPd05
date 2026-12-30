"""Настройки проекта, значения читаются из .env через python-dotenv."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from exceptions import ConfigError

PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_TIMEOUT = 15.0
DEFAULT_RETRIES = 3
DEFAULT_DB_NAME = "travel_wallet.db"
DEFAULT_FIXTURE = PROJECT_DIR / "docs" / "rates_fixture.json"

load_dotenv(PROJECT_DIR / ".env")


def _text(name: str, default: str = "") -> str:
    return (os.getenv(name) or "").strip() or default


def _number(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as error:
        raise ConfigError(f"{name} должно быть числом, получено {raw!r}") from error


def _integer(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as error:
        raise ConfigError(f"{name} должно быть целым числом, получено {raw!r}") from error


@dataclass(frozen=True)
class Settings:
    """Все настройки запуска в одном объекте."""

    currency_api_key: str
    telegram_bot_token: str
    db_path: Path
    api_timeout: float
    api_retries: int
    fixture_path: Path
    log_file: str


def load_settings(*, require_api: bool = False, require_telegram: bool = False) -> Settings:
    """Собрать настройки из окружения и проверить обязательные значения.

    Ключ сервиса курсов читается из CURRENCY_API_KEY, токен бота — из
    TELEGRAM_BOT_TOKEN. Путь к базе задаёт TRAVEL_DB_PATH, по умолчанию файл
    travel_wallet.db лежит рядом с кодом.
    """
    api_key = _text("CURRENCY_API_KEY")
    token = _text("TELEGRAM_BOT_TOKEN")
    db_path = Path(_text("TRAVEL_DB_PATH", str(PROJECT_DIR / DEFAULT_DB_NAME)))
    if not db_path.is_absolute():
        db_path = (PROJECT_DIR / db_path).resolve()
    fixture = Path(_text("RATES_FIXTURE_PATH", str(DEFAULT_FIXTURE)))
    if not fixture.is_absolute():
        fixture = (PROJECT_DIR / fixture).resolve()

    missing = []
    if require_api and not api_key:
        missing.append("CURRENCY_API_KEY")
    if require_telegram and not token:
        missing.append("TELEGRAM_BOT_TOKEN")
    if missing:
        raise ConfigError(
            "не заданы переменные окружения " + ", ".join(missing)
            + ". Файл .env лежит рядом с кодом, образец — .env.example."
        )

    return Settings(
        currency_api_key=api_key,
        telegram_bot_token=token,
        db_path=db_path,
        api_timeout=_number("CURRENCY_API_TIMEOUT", DEFAULT_TIMEOUT),
        api_retries=_integer("CURRENCY_API_RETRIES", DEFAULT_RETRIES),
        fixture_path=fixture,
        log_file=_text("BOT_LOG_FILE"),
    )


def mask(secret: str) -> str:
    """Показать только длину секрета, без первых и последних знаков."""
    value = (secret or "").strip()
    if not value:
        return "не задан"
    return f"задан, {len(value)} знаков"
