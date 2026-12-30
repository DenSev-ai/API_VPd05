"""Справочник стран и валют для кошелька путешественника.

Поиск страны идёт по коду ISO, русскому названию и списку псевдонимов,
поэтому бот понимает и «Китай», и «CN», и «china».
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Country:
    """Страна, её название и денежная единица."""

    code: str
    name: str
    currency: str
    aliases: tuple[str, ...] = ()


COUNTRIES: tuple[Country, ...] = (
    Country("RU", "Россия", "RUB", ("рф", "russia", "russian federation", "ru")),
    Country("BY", "Беларусь", "BYN", ("белоруссия", "belarus", "by")),
    Country("KZ", "Казахстан", "KZT", ("kazakhstan", "kz")),
    Country("GE", "Грузия", "GEL", ("georgia", "ge")),
    Country("AM", "Армения", "AMD", ("armenia", "am")),
    Country("AZ", "Азербайджан", "AZN", ("azerbaijan", "az")),
    Country("US", "США", "USD", ("америка", "usa", "united states", "us")),
    Country("CA", "Канада", "CAD", ("canada", "ca")),
    Country("MX", "Мексика", "MXN", ("mexico", "mx")),
    Country("BR", "Бразилия", "BRL", ("brazil", "br")),
    Country("AR", "Аргентина", "ARS", ("argentina", "ar")),
    Country("GB", "Великобритания", "GBP", ("англия", "британия", "uk", "united kingdom", "gb")),
    Country("DE", "Германия", "EUR", ("germany", "de")),
    Country("FR", "Франция", "EUR", ("france", "fr")),
    Country("IT", "Италия", "EUR", ("italy", "it")),
    Country("ES", "Испания", "EUR", ("spain", "es")),
    Country("PT", "Португалия", "EUR", ("portugal", "pt")),
    Country("GR", "Греция", "EUR", ("greece", "gr")),
    Country("NL", "Нидерланды", "EUR", ("голландия", "netherlands", "nl")),
    Country("AT", "Австрия", "EUR", ("austria", "at")),
    Country("CH", "Швейцария", "CHF", ("switzerland", "ch")),
    Country("PL", "Польша", "PLN", ("poland", "pl")),
    Country("CZ", "Чехия", "CZK", ("czechia", "cz")),
    Country("RS", "Сербия", "RSD", ("serbia", "rs")),
    Country("TR", "Турция", "TRY", ("turkey", "tr")),
    Country("AE", "ОАЭ", "AED", ("эмираты", "uae", "emirates", "ae")),
    Country("IL", "Израиль", "ILS", ("israel", "il")),
    Country("EG", "Египет", "EGP", ("egypt", "eg")),
    Country("TH", "Таиланд", "THB", ("тайланд", "thailand", "th")),
    Country("VN", "Вьетнам", "VND", ("vietnam", "vn")),
    Country("CN", "Китай", "CNY", ("china", "cn")),
    Country("JP", "Япония", "JPY", ("japan", "jp")),
    Country("KR", "Южная Корея", "KRW", ("корея", "korea", "kr")),
    Country("IN", "Индия", "INR", ("india", "in")),
    Country("ID", "Индонезия", "IDR", ("indonesia", "id")),
    Country("MY", "Малайзия", "MYR", ("malaysia", "my")),
    Country("SG", "Сингапур", "SGD", ("singapore", "sg")),
    Country("AU", "Австралия", "AUD", ("australia", "au")),
    Country("NZ", "Новая Зеландия", "NZD", ("new zealand", "nz")),
    Country("ZA", "ЮАР", "ZAR", ("южная африка", "south africa", "za")),
)

_INDEX: dict[str, Country] = {}


def _build_index() -> None:
    for country in COUNTRIES:
        _INDEX[country.code.casefold()] = country
        _INDEX[country.name.casefold()] = country
        for alias in country.aliases:
            _INDEX.setdefault(alias.casefold(), country)


_build_index()


def _normalize(text: str) -> str:
    return " ".join((text or "").replace("ё", "е").split()).casefold().strip(" .,!?-")


def find_country(text: str) -> Country | None:
    """Найти страну по коду, названию или псевдониму."""
    key = _normalize(text).replace("ё", "е")
    if not key:
        return None
    country = _INDEX.get(key)
    if country is not None:
        return country
    if len(key) >= 4:
        for name, candidate in _INDEX.items():
            if name.startswith(key):
                return candidate
    return None


def currency_of(text: str) -> str | None:
    """Код валюты страны или None, если страна не найдена."""
    country = find_country(text)
    return country.currency if country else None


def country_label(country: Country) -> str:
    """Строка вида «Китай (CNY)» для сообщений бота."""
    return f"{country.name} ({country.currency})"


def known_countries(limit: int = 8) -> str:
    """Короткое перечисление стран для подсказки."""
    names = [country.name for country in COUNTRIES[:limit]]
    return ", ".join(names)
