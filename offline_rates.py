"""Фиксированный снимок курсов для офлайн-прогонов и самопроверки.

Живой exchangerate.host требует ключ и тратит месячный лимит, поэтому для
демонстрационных прогонов и проверок используется JSON-снимок курсов с той же
парой методов rate() и convert(), что и у CurrencyAPI.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from exceptions import RateNotFoundError
from utils import normalize_currency


class FixtureRates:
    """Курсы из JSON-снимка, значения заданы относительно базовой валюты."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise RateNotFoundError(
                f"нет файла снимка курсов {self.path}. Причина: файл не создан или удалён."
            ) from error
        except ValueError as error:
            raise RateNotFoundError(f"снимок курсов {self.path} не разобран как JSON") from error
        base = normalize_currency(raw.get("base", "USD"))
        rates = raw.get("rates") or {}
        self.captured_at = str(raw.get("captured_at") or "")
        self.note = str(raw.get("note") or "")
        self._rates: dict[str, float] = {}
        for code, value in rates.items():
            try:
                self._rates[normalize_currency(code)] = float(value)
            except (TypeError, ValueError):
                continue
        self._rates.setdefault(base, 1.0)
        if len(self._rates) < 2:
            raise RateNotFoundError(f"в снимке курсов {self.path} меньше двух валют")
        self.base = base

    def codes(self) -> list[str]:
        """Все коды валют в снимке."""
        return sorted(self._rates)

    def rate(self, from_currency: str, to_currency: str) -> float:
        """Сколько единиц to_currency даёт одна единица from_currency."""
        source = normalize_currency(from_currency)
        target = normalize_currency(to_currency)
        if source == target:
            return 1.0
        for code in (source, target):
            if code not in self._rates:
                raise RateNotFoundError(
                    f"в снимке курсов нет валюты {code}. "
                    f"Доступные коды: {', '.join(self.codes())}."
                )
        return self._rates[target] / self._rates[source]

    def quotes(self, base: str, symbols: Iterable[str]) -> dict[str, float]:
        """Курсы набора валют из снимка."""
        result: dict[str, float] = {}
        for code in symbols:
            try:
                result[normalize_currency(code)] = self.rate(base, code)
            except RateNotFoundError:
                continue
        return result


    def convert(self, amount: float, from_currency: str, to_currency: str) -> float:
        """Пересчитать сумму по курсу снимка."""
        return float(amount) * self.rate(from_currency, to_currency)

    def describe(self) -> str:
        """Короткое описание источника курсов."""
        stamp = self.captured_at or "без даты"
        return f"фиксированный снимок курсов от {stamp} (база {self.base})"

    def close(self) -> None:
        """Совместимость с CurrencyAPI, ресурсов не держит."""

    def snapshot(self) -> dict[str, Any]:
        """Словарь с валютами снимка для отчётов."""
        return {"base": self.base, "rates": dict(self._rates), "captured_at": self.captured_at}
