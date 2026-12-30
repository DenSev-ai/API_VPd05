"""Разбор и оформление сумм, курсов и отметок времени.

Все суммы бот принимает в свободной форме («1 500,50», «100 CNY», «$99.9»),
а печатает в едином виде с пробелом между тысячами.
"""
from __future__ import annotations

import re
from datetime import datetime

from exceptions import UserInputError

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
TIME_FORMAT_RU = "%d.%m.%Y %H:%M"

_CURRENCY_TOKENS = re.compile(
    r"(?i)(rub|rur|usd|eur|gbp|jpy|cny|rmb|kzt|try|thb|uah|byn|chf|pln|czk|inr|aed|gel|amd|"
    r"руб\w*|рубл\w*|доллар\w*|евро|юан\w*|йен\w*|тенге|лир\w*|[₽$€¥£₸₺₾])"
)
_LETTERS = re.compile(r"[A-Za-zА-Яа-яЁё]")
_NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?")


def parse_amount(raw: str) -> float:
    """Превратить текст пользователя в положительное число."""
    text = (raw or "").strip()
    if not text:
        raise UserInputError("Пустая сумма. Нужно число, например 1500 или 99,90.")
    cleaned = text.replace("\u00a0", " ").replace("\u202f", " ")
    cleaned = _CURRENCY_TOKENS.sub(" ", cleaned)
    if _LETTERS.search(cleaned):
        raise UserInputError(f"Сумма {text!r} не похожа на число. Примеры — 1500, 99,90, 1 200.50.")
    cleaned = cleaned.replace(" ", "")
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    else:
        cleaned = cleaned.replace(",", ".")
    if not _NUMBER.fullmatch(cleaned):
        raise UserInputError(f"Сумма {text!r} не похожа на число. Примеры — 1500, 99,90, 1 200.50.")
    value = float(cleaned)
    if value <= 0:
        raise UserInputError("Сумма должна быть больше нуля.")
    if value > 1_000_000_000_000:
        raise UserInputError("Слишком большая сумма для учебного кошелька.")
    return value


def is_amount(text: str) -> bool:
    """Проверка, что строка целиком является суммой."""
    try:
        parse_amount(text)
    except UserInputError:
        return False
    return True


def normalize_currency(code: str) -> str:
    """Привести код валюты к трём заглавным буквам."""
    value = (code or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", value):
        raise UserInputError(f"Код валюты {code!r} должен состоять из трёх букв, например USD.")
    return value


def format_money(amount: float, currency: str = "") -> str:
    """Сумма с пробелом между тысячами и двумя знаками после запятой."""
    text = f"{amount:,.2f}".replace(",", " ")
    return f"{text} {currency}".strip()


def format_rate(value: float) -> str:
    """Курс без лишних нулей, с точностью по величине значения."""
    if value >= 100:
        digits = 2
    elif value >= 1:
        digits = 4
    else:
        digits = 6
    text = f"{value:.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def rate_line(rate: float, source: str, target: str) -> str:
    """Строка курса в прямом и обратном направлении."""
    direct = f"1 {source} = {format_rate(rate)} {target}"
    if rate <= 0:
        return direct
    return f"{direct} (1 {target} = {format_rate(1 / rate)} {source})"


def now_stamp() -> str:
    """Отметка времени для записи в базу."""
    return datetime.now().strftime(TIME_FORMAT)


def format_stamp(value: str) -> str:
    """Отметка времени из базы в вид «30.12.2026 13:20»."""
    try:
        parsed = datetime.strptime(value, TIME_FORMAT)
    except (TypeError, ValueError):
        return value or ""
    return parsed.strftime(TIME_FORMAT_RU)


def short(text: str, limit: int = 60) -> str:
    """Обрезать длинный текст для кнопки или строки истории."""
    value = " ".join((text or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def plural(count: int, one: str, few: str, many: str) -> str:
    """Склонение существительного по числу, например «1 запись», «2 записи»."""
    value = abs(int(count)) % 100
    if 11 <= value <= 14:
        return many
    value %= 10
    if value == 1:
        return one
    if 2 <= value <= 4:
        return few
    return many


YES_WORDS = frozenset({"да", "ага", "ок", "окей", "yes", "y", "подходит", "верно"})
NO_WORDS = frozenset({"нет", "неа", "no", "n", "не подходит", "неверно"})


def yes_no(text: str) -> bool | None:
    """Прочитать ответ «да» или «нет», иначе None."""
    key = " ".join((text or "").split()).casefold().strip(" .,!?")
    if key in YES_WORDS:
        return True
    if key in NO_WORDS:
        return False
    return None


