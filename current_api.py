"""Клиент exchangerate.host: курсы валют в реальном времени и конвертация.

Модуль повторяет точки доступа из урока — `/live` и `/convert` — и добавляет
служебный слой с повторами, понятными ошибками и журналом обращений без ключа.
"""
from __future__ import annotations

import time
from typing import Any, Iterable, Sequence

import requests

from exceptions import (
    APIConnectionError,
    APIResponseError,
    RateNotFoundError,
    UserInputError,
)
from utils import normalize_currency

BASE_URL = "https://api.exchangerate.host"
LIVE_ENDPOINT = BASE_URL + "/live"
CONVERT_ENDPOINT = BASE_URL + "/convert"

RETRY_PAUSES: tuple[float, ...] = (1.0, 2.0, 4.0)
RETRY_STATUSES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
DEFAULT_SYMBOLS: tuple[str, ...] = ("EUR", "GBP", "JPY")

ERROR_HINTS: dict[int, str] = {
    101: "ключ exchangerate.host отклонён, проверь значение CURRENCY_API_KEY",
    102: "ключ не активен, подтверждение почты после регистрации не завершено",
    103: "запрос отклонён тарифом сервиса курсов",
    104: "месячный лимит бесплатного тарифа исчерпан (100 запросов)",
    105: "тариф не поддерживает запрошенный ресурс",
    201: "в запросе не указана исходная валюта",
    202: "сервис не знает такой код валюты",
    404: "запрошенная возможность недоступна на текущем тарифе",
}


def _currency(code: str) -> str:
    try:
        return normalize_currency(code)
    except UserInputError as error:
        raise APIResponseError(str(error), error_code="bad_currency") from error


class CurrencyAPI:
    """Тонкая обёртка над exchangerate.host с повторами и журналом."""

    def __init__(self, access_key: str, *, timeout: float = 15.0, retries: int = 3,
                 session: requests.Session | None = None,
                 live_endpoint: str = LIVE_ENDPOINT,
                 convert_endpoint: str = CONVERT_ENDPOINT,
                 pause: Any = time.sleep) -> None:
        if not (access_key or "").strip():
            raise ValueError("не передан ключ exchangerate.host")
        self._access_key = access_key.strip()
        self._timeout = timeout
        self._retries = max(0, int(retries))
        self._session = session or requests.Session()
        self._live_endpoint = live_endpoint
        self._convert_endpoint = convert_endpoint
        self._pause = pause
        self.call_log: list[dict[str, Any]] = []

    def __enter__(self) -> "CurrencyAPI":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """Закрыть HTTP-сессию."""
        self._session.close()

    def _log(self, endpoint: str, status: int | None, pauses: Sequence[float]) -> None:
        self.call_log.append({"endpoint": endpoint, "status": status, "pauses": list(pauses)})

    def _status_message(self, status: int) -> str:
        if status == 401:
            return ("сервис курсов отклонил ключ, статус 401. Возможные причины — "
                    "ключ не указан, скопирован с лишними знаками или отозван.")
        if status == 403:
            return "сервис курсов закрыл доступ к ресурсу, статус 403"
        if status == 429:
            return "сервис курсов ограничил частоту запросов, статус 429"
        if status >= 500:
            return f"сервис курсов вернул серверную ошибку, статус {status}"
        return f"сервис курсов вернул статус {status}"

    def _check_success(self, payload: Any, status: int) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise APIResponseError("ответ сервиса курсов не разобран как JSON-объект",
                                   status_code=status)
        if payload.get("success") is False:
            error = payload.get("error") or {}
            code = error.get("code") if isinstance(error, dict) else None
            info = error.get("info") if isinstance(error, dict) else None
            hint = ERROR_HINTS.get(code) if isinstance(code, int) else None
            message = hint or f"сервис курсов вернул ошибку {info or 'без описания'}"
            raise APIResponseError(message, status_code=status, error_code=code)
        return payload

    def _request(self, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        query = dict(params)
        query["access_key"] = self._access_key
        pauses: list[float] = []
        status: int | None = None
        reason = "нет ответа"
        for attempt in range(self._retries + 1):
            try:
                response = self._session.get(endpoint, params=query, timeout=self._timeout)
            except requests.RequestException as error:
                reason = type(error).__name__
            else:
                status = response.status_code
                if status == 200:
                    try:
                        payload = response.json()
                    except ValueError as error:
                        self._log(endpoint, status, pauses)
                        raise APIResponseError("ответ сервиса курсов не разобран как JSON",
                                               status_code=status) from error
                    self._log(endpoint, status, pauses)
                    return self._check_success(payload, status)
                reason = self._status_message(status)
                if status not in RETRY_STATUSES:
                    self._log(endpoint, status, pauses)
                    raise APIResponseError(reason, status_code=status)
            if attempt < self._retries:
                pause = RETRY_PAUSES[min(attempt, len(RETRY_PAUSES) - 1)]
                pauses.append(pause)
                self._pause(pause)
        self._log(endpoint, status, pauses)
        raise APIConnectionError(
            f"сервис курсов не ответил после {self._retries + 1} попыток. Причина: {reason}"
        )

    @staticmethod
    def _quote_value(payload: dict[str, Any], source: str, target: str) -> float | None:
        quotes = payload.get("quotes")
        if not isinstance(quotes, dict):
            return None
        for key in (f"{source}{target}", f"{source}/{target}"):
            value = quotes.get(key)
            if isinstance(value, (int, float)):
                return float(value)
        value = quotes.get(target)
        if isinstance(value, (int, float)):
            return float(value)
        return None

    @staticmethod
    def _converted_value(payload: dict[str, Any]) -> float | None:
        result = payload.get("result")
        if isinstance(result, (int, float)):
            return float(result)
        info = payload.get("info")
        query = payload.get("query")
        quote = info.get("quote") if isinstance(info, dict) else None
        amount = query.get("amount") if isinstance(query, dict) else None
        if isinstance(quote, (int, float)):
            if isinstance(amount, (int, float)):
                return float(quote) * float(amount)
            return float(quote)
        return None

    def get_current_rate(self, default: str = "USD",
                         currencies: Iterable[str] | None = None) -> dict[str, Any]:
        """Курсы набора валют относительно базовой, точка доступа /live."""
        source = _currency(default)
        symbols = [_currency(item) for item in (currencies or DEFAULT_SYMBOLS)]
        if not symbols:
            raise APIResponseError("пустой список целевых валют", error_code="bad_currency")
        return self._request(
            self._live_endpoint,
            {"source": source, "currencies": ",".join(symbols)},
        )

    def quotes(self, base: str, symbols: Iterable[str]) -> dict[str, float]:
        """Курсы набора валют одним запросом, удобно для таблиц в консоли."""
        codes = [_currency(item) for item in symbols]
        payload = self.get_current_rate(default=base, currencies=codes)
        result: dict[str, float] = {}
        for code in codes:
            value = self._quote_value(payload, _currency(base), code)
            if value:
                result[code] = value
        return result


    def convert_currency(self, amount: float, from_currency: str,
                         to_currency: str) -> dict[str, Any]:
        """Точка доступа /convert из урока."""
        try:
            value = float(amount)
        except (TypeError, ValueError) as error:
            raise APIResponseError("сумма для конвертации не является числом",
                                   error_code="bad_amount") from error
        if value <= 0:
            raise APIResponseError("сумма для конвертации должна быть больше нуля",
                                   error_code="bad_amount")
        return self._request(
            self._convert_endpoint,
            {
                "from": _currency(from_currency),
                "to": _currency(to_currency),
                "amount": f"{value:.2f}",
            },
        )

    def rate(self, from_currency: str, to_currency: str) -> float:
        """Сколько единиц to_currency даёт одна единица from_currency."""
        source = _currency(from_currency)
        target = _currency(to_currency)
        if source == target:
            return 1.0
        payload = self.get_current_rate(default=source, currencies=(target,))
        value = self._quote_value(payload, source, target)
        if value and value > 0:
            return value
        payload = self.convert_currency(1.0, source, target)
        value = self._converted_value(payload)
        if value and value > 0:
            return value
        raise RateNotFoundError(
            f"сервис курсов не отдал пару {source}/{target}. Возможные причины — "
            "валюта не поддерживается или тариф закрыл конвертацию."
        )

    def convert(self, amount: float, from_currency: str, to_currency: str) -> float:
        """Пересчитать сумму по курсу сервиса."""
        source = _currency(from_currency)
        target = _currency(to_currency)
        if source == target:
            return float(amount)
        try:
            payload = self.convert_currency(amount, source, target)
        except APIResponseError:
            return float(amount) * self.rate(source, target)
        value = self._converted_value(payload)
        if value is None:
            return float(amount) * self.rate(source, target)
        return float(value)


def get_current_rate(default: str = "USD",
                     currencies: list[str] | None = None) -> dict[str, Any]:
    """Функция из урока, курсы валют по ключу из .env."""
    from config import load_settings

    settings = load_settings(require_api=True)
    with CurrencyAPI(settings.currency_api_key, timeout=settings.api_timeout,
                     retries=settings.api_retries) as api:
        return api.get_current_rate(default=default, currencies=currencies or DEFAULT_SYMBOLS)


def convert_currency(amount: float, from_currency: str, to_currency: str) -> dict[str, Any]:
    """Функция из урока, конвертация суммы по ключу из .env."""
    from config import load_settings

    settings = load_settings(require_api=True)
    with CurrencyAPI(settings.currency_api_key, timeout=settings.api_timeout,
                     retries=settings.api_retries) as api:
        return api.convert_currency(amount, from_currency, to_currency)

