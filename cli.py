"""Консольные команды проекта: курсы, конвертация и демонстрационный прогон.

Команды проверяют клиента exchangerate.host и сценарий кошелька без Telegram.
При отсутствии ключа работа идёт по фиксированному снимку курсов, источник
печатается первой строкой.
"""
from __future__ import annotations

import argparse
import tempfile
from pathlib import Path
from typing import Any, Sequence

from config import load_settings, mask
from console import saved_output, setup as setup_console
from database import TravelDatabase
from exceptions import WalletError
from rates import describe_rates, make_rates
from travel_service import TravelService
from utils import format_money, normalize_currency, rate_line

DEMO_BASE = "RUB"
DEMO_SYMBOLS = ("USD", "EUR", "GBP", "CNY", "JPY", "KZT")
DEMO_CONVERSIONS: tuple[tuple[float, str, str], ...] = (
    (100.0, "USD", "EUR"),
    (1000.0, "RUB", "CNY"),
    (200000.0, "RUB", "EUR"),
    (100.0, "CNY", "RUB"),
    (100.0, "USD", "ZWL"),
)
DEMO_USER = 700000001


def cmd_rate(rates: Any, base: str, symbols: Sequence[str]) -> int:
    """Таблица курсов для набора валют."""
    source = normalize_currency(base)
    codes = [normalize_currency(item) for item in symbols if item.strip()]
    table = rates.quotes(source, codes)
    print(f"Курсы относительно {source}, валют в запросе {len(codes)}")
    for code in codes:
        value = table.get(code)
        if value is None:
            print(f"{code}: курс не получен, сервис не отдал пару")
        else:
            print(f"{code}: {rate_line(float(value), source, code)}")
    return 0


def cmd_convert(rates: Any, amount: float, source: str, target: str) -> int:
    """Конвертация одной суммы."""
    from_currency = normalize_currency(source)
    to_currency = normalize_currency(target)
    result = rates.convert(amount, from_currency, to_currency)
    rate = rates.rate(from_currency, to_currency)
    print(f"{format_money(amount, from_currency)} = {format_money(float(result), to_currency)}")
    print(f"Расчёт по курсу {rate_line(float(rate), from_currency, to_currency)}")
    return 0


def _wallet_scenario(rates: Any) -> None:
    """Прогон сценария кошелька на временной базе."""
    with tempfile.TemporaryDirectory() as folder:
        database = TravelDatabase(Path(folder) / "demo_wallet.db")
        service = TravelService(database, rates)
        print("\nКошелёк, создание путешествия Россия → Китай")
        service.begin_new_trip(DEMO_USER)
        home = service.submit_home_country(DEMO_USER, "Россия")
        quote = service.submit_destination_country(DEMO_USER, "Китай")
        print(f"Домашняя валюта {home.currency}, курс предложен сервисом")
        print(f"{rate_line(float(quote['rate']), 'RUB', 'CNY')}")
        service.accept_rate(DEMO_USER, True)
        trip = service.submit_start_amount(DEMO_USER, "4000")
        print(f"Путешествие #{trip['id']} «{trip['title']}» создано")
        print(f"Стартовый баланс {format_money(float(trip['balance_from']), trip['from_currency'])}"
              f" = {format_money(float(trip['balance_to']), trip['to_currency'])}")
        preview = service.preview_expense(DEMO_USER, "50")
        print(f"Расход {format_money(float(preview['amount_to']), trip['to_currency'])}"
              f" = {format_money(float(preview['amount_from']), trip['from_currency'])}")
        service.commit_expense(DEMO_USER, True)
        after = service.active_trip(DEMO_USER)
        print(f"Остаток {format_money(float(after['balance_to']), after['to_currency'])}"
              f" = {format_money(float(after['balance_from']), after['from_currency'])}")
        history = service.history(DEMO_USER)
        for row in history["expenses"]:
            print(f"История {row['created_at']} — "
                  f"{format_money(float(row['amount_to']), trip['to_currency'])} = "
                  f"{format_money(float(row['amount_from']), trip['from_currency'])}")
        print(f"Записей в базе: {database.counts()}")
        service.close()


def cmd_demo(settings: Any, rates: Any) -> int:
    """Полный демонстрационный прогон."""
    print(f"Ключ exchangerate.host: {mask(settings.currency_api_key)}")
    print(f"\nТаблица курсов, база {DEMO_BASE}")
    table = rates.quotes(DEMO_BASE, DEMO_SYMBOLS)
    for code in DEMO_SYMBOLS:
        value = table.get(code)
        if value is None:
            print(f"{code}: курс не получен")
        else:
            print(f"{code}: {rate_line(float(value), DEMO_BASE, code)}")

    print("\nКонвертация сумм")
    for amount, source, target in DEMO_CONVERSIONS:
        try:
            result = rates.convert(amount, source, target)
        except WalletError as error:
            print(f"{format_money(amount, source)} в {target} не пересчитано. Причина: {error}")
            continue
        print(f"{format_money(amount, source)} = {format_money(float(result), target)}")

    _wallet_scenario(rates)
    print("\nДемонстрационный прогон завершён.")
    return 0


def cmd_dump(path: str) -> int:
    """Печать содержимого базы для отчёта."""
    database = TravelDatabase(path)
    snapshot = database.dump()
    print(f"Файл базы: {path}")
    for table, rows in snapshot.items():
        print(f"\n[{table}] строк {len(rows)}")
        for row in rows:
            print("  " + "; ".join(f"{name}={value}" for name, value in row.items()))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Разбор аргументов и запуск выбранной команды."""
    setup_console()
    parser = argparse.ArgumentParser(
        prog="cli.py", description="Консольные команды кошелька путешественника")
    parser.add_argument("command", nargs="?", default="demo",
                        choices=["rate", "convert", "demo", "dump"],
                        help="rate, convert, demo или dump")
    parser.add_argument("--base", default="USD", help="базовая валюта для команды rate")
    parser.add_argument("--symbols", default="EUR,GBP,JPY,CNY,KZT",
                        help="список валют через запятую")
    parser.add_argument("--amount", type=float, default=100.0, help="сумма для конвертации")
    parser.add_argument("--from", dest="source", default="USD", help="исходная валюта")
    parser.add_argument("--to", dest="target", default="EUR", help="целевая валюта")
    parser.add_argument("--offline", action="store_true",
                        help="только снимок курсов docs/rates_fixture.json")
    parser.add_argument("--db", default="", help="файл базы для команды dump")
    parser.add_argument("--save", default="", help="дублировать вывод в файл UTF-8")
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.save:
        with saved_output(args.save):
            return _execute(args)
    return _execute(args)


def _execute(args: argparse.Namespace) -> int:
    """Выполнить выбранную команду с уже разобранными аргументами."""
    rates: Any = None
    try:
        settings = load_settings()
        if args.command == "dump":
            path = args.db or str(settings.db_path)
            if not Path(path).exists():
                print(f"Файл базы {path} не найден. Его создаёт первый запуск бота.")
                return 1
            return cmd_dump(path)
        rates = make_rates(settings, offline=args.offline)
        print(f"Источник курсов: {describe_rates(rates)}")
        if args.command == "rate":
            return cmd_rate(rates, args.base, args.symbols.split(","))
        if args.command == "convert":
            return cmd_convert(rates, args.amount, args.source, args.target)
        return cmd_demo(settings, rates)
    except WalletError as error:
        print(f"Команда не выполнена. Причина: {error}")
        return 1
    except ValueError as error:
        print(f"Команда не выполнена. Причина: {error}")
        return 1
    finally:
        closer = getattr(rates, "close", None)
        if callable(closer):
            closer()



if __name__ == "__main__":
    raise SystemExit(main())

