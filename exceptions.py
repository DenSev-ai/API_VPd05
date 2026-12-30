"""Исключения проекта «Финансовый помощник путешественника».

Каждый класс несёт свой уровень ответственности, поэтому бот различает
ошибку настройки, ошибку сервиса курсов и ошибку ввода пользователя.
"""
from __future__ import annotations


class WalletError(Exception):
    """Базовое исключение проекта."""


class ConfigError(WalletError):
    """Не заполнены обязательные переменные файла .env."""


class UserInputError(WalletError):
    """Текст пользователя не удалось разобрать."""


class CountryNotFoundError(UserInputError):
    """Страна отсутствует в справочнике."""


class CurrencyAPIError(WalletError):
    """Базовая ошибка работы с exchangerate.host."""


class APIConnectionError(CurrencyAPIError):
    """Сервис курсов не ответил после всех повторов."""


class APIResponseError(CurrencyAPIError):
    """Сервис курсов вернул ошибку в ответе."""

    def __init__(self, message: str, *, status_code: int | None = None,
                 error_code: int | str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code


class RateNotFoundError(CurrencyAPIError):
    """В ответе сервиса нет запрошенной валютной пары."""


class DatabaseError(WalletError):
    """Ошибка чтения или записи SQLite."""
