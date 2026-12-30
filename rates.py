"""Выбор источника курсов: живой exchangerate.host или снимок курсов."""
from __future__ import annotations

from typing import Any

from config import Settings
from current_api import CurrencyAPI
from exceptions import ConfigError
from offline_rates import FixtureRates


def make_rates(settings: Settings, *, offline: bool = False,
               allow_fixture: bool = True) -> Any:
    """Собрать источник курсов по настройкам.

    Флаг offline и отсутствие ключа включают снимок курсов. Если ключ есть и
    офлайн не запрошен, бот ходит в живой сервис exchangerate.host.
    """
    if offline:
        return FixtureRates(settings.fixture_path)
    if settings.currency_api_key:
        return CurrencyAPI(
            settings.currency_api_key,
            timeout=settings.api_timeout,
            retries=settings.api_retries,
        )
    if allow_fixture:
        return FixtureRates(settings.fixture_path)
    raise ConfigError(
        "нет ключа CURRENCY_API_KEY. Ключ выдаёт exchangerate.host на бесплатном "
        "тарифе, файл .env лежит рядом с кодом."
    )


def describe_rates(rates: Any) -> str:
    """Название источника курсов для отчётов."""
    if isinstance(rates, FixtureRates):
        return rates.describe()
    return "живой exchangerate.host, точки доступа /live и /convert"
