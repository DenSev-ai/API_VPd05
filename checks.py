"""Самопроверка проекта по критериям задания без сети и без токенов.

Каждая проверка изолирована, базы создаются во временных папках, ответы
exchangerate.host подменяются заглушкой. Код возврата 0 означает, что прошли
все проверки.
"""
from __future__ import annotations

import argparse
import tempfile
from pathlib import Path
from typing import Any, Callable

from bot_core import MAIN_MENU, WalletBot
from config import PROJECT_DIR
from console import saved_output, setup as setup_console
from countries import currency_of, find_country
from current_api import CONVERT_ENDPOINT, LIVE_ENDPOINT, CurrencyAPI
from database import TravelDatabase
from exceptions import (
    APIConnectionError,
    APIResponseError,
    DatabaseError,
    CountryNotFoundError,
    RateNotFoundError,
    UserInputError,
)
from offline_rates import FixtureRates
from travel_service import TravelService
from utils import format_money, format_rate, is_amount, parse_amount, plural, yes_no

FIXTURE = PROJECT_DIR / "docs" / "rates_fixture.json"
CHECKS: list[tuple[str, Callable[[], None]]] = []
TEMP_DIRS: list[tempfile.TemporaryDirectory] = []


def check(title: str) -> Callable[[Callable[[], None]], Callable[[], None]]:
    """Зарегистрировать проверку по названию."""

    def wrap(func: Callable[[], None]) -> Callable[[], None]:
        CHECKS.append((title, func))
        return func

    return wrap


def fresh_rates() -> FixtureRates:
    return FixtureRates(FIXTURE)


def fresh_service(rates: Any = None) -> TravelService:
    folder = tempfile.TemporaryDirectory()
    TEMP_DIRS.append(folder)
    database = TravelDatabase(Path(folder.name) / "checks.db")
    return TravelService(database, rates or fresh_rates())


def make_trip(service: TravelService, user_id: int, home: str = "Россия",
              destination: str = "Китай", amount: str = "4000") -> dict[str, Any]:
    """Быстрое создание путешествия по курсу снимка."""
    service.begin_new_trip(user_id)
    service.submit_home_country(user_id, home)
    service.submit_destination_country(user_id, destination)
    service.accept_rate(user_id, True)
    return service.submit_start_amount(user_id, amount)


def close_to(left: float, right: float, tolerance: float = 1e-6) -> bool:
    return abs(float(left) - float(right)) <= tolerance * max(1.0, abs(float(right)))


class FakeResponse:
    """Ответ HTTP-сессии с нужным статусом и телом."""

    def __init__(self, status_code: int, payload: Any = None) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> Any:
        if self._payload is None:
            raise ValueError("тело ответа не JSON")
        return self._payload


class FakeSession:
    """Сессия requests, отдающая заранее заданные ответы."""

    def __init__(self, responses: list[FakeResponse]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.closed = False

    def get(self, url: str, params: dict[str, Any] | None = None,
            timeout: float | None = None) -> FakeResponse:
        self.calls.append({"url": url, "params": dict(params or {}), "timeout": timeout})
        if not self.responses:
            raise AssertionError("запрошен лишний ответ заглушки")
        return self.responses.pop(0)

    def close(self) -> None:
        self.closed = True


@check("сумма 1500 разобрана")
def check_amount_plain() -> None:
    assert parse_amount("1500") == 1500.0


@check("сумма с пробелом и запятой разобрана")
def check_amount_spaces() -> None:
    assert parse_amount("1 500,50") == 1500.5


@check("сумма со знаком валюты разобрана")
def check_amount_symbol() -> None:
    assert parse_amount("$99.9") == 99.9
    assert parse_amount("100 CNY") == 100.0


@check("текст не считается суммой")
def check_amount_text() -> None:
    assert is_amount("Абв") is False
    assert is_amount("50") is True


@check("ноль и отрицательная сумма отклонены")
def check_amount_limits() -> None:
    for value in ("0", "-5", ""):
        try:
            parse_amount(value)
        except UserInputError:
            continue
        raise AssertionError(f"значение {value!r} должно быть отклонено")


@check("сумма печатается с пробелом между тысячами")
def check_money_format() -> None:
    assert format_money(2400, "CNY") == "2 400.00 CNY"


@check("курс печатается без лишних нулей")
def check_rate_format() -> None:
    assert format_rate(92.5) == "92.5"
    assert format_rate(1.0) == "1"


@check("склонение подписей по числу записей")
def check_plural() -> None:
    assert plural(1, "запись", "записи", "записей") == "запись"
    assert plural(3, "запись", "записи", "записей") == "записи"
    assert plural(12, "запись", "записи", "записей") == "записей"


@check("ответ «да» и «нет» распознаётся")
def check_yes_no() -> None:
    assert yes_no("Да") is True
    assert yes_no("нет.") is False
    assert yes_no("Москва") is None




@check("страна находится по русскому названию")
def check_country_ru() -> None:
    country = find_country("Россия")
    assert country is not None and country.code == "RU" and country.currency == "RUB"


@check("страна находится строчными буквами")
def check_country_lower() -> None:
    country = find_country("италия")
    assert country is not None and country.currency == "EUR"


@check("страна находится по коду ISO")
def check_country_iso() -> None:
    country = find_country("CN")
    assert country is not None and country.name == "Китай"


@check("неизвестная страна не находится")
def check_country_unknown() -> None:
    assert find_country("Атлантида") is None
    assert currency_of("Китай") == "CNY"


@check("снимок курсов отдаёт пару RUB/CNY")
def check_fixture_rate() -> None:
    rates = fresh_rates()
    assert close_to(rates.rate("RUB", "CNY"), 7.25 / 92.5)
    assert close_to(rates.convert(1000, "RUB", "CNY"), 1000 * 7.25 / 92.5)


@check("снимок курсов не знает выдуманную валюту")
def check_fixture_missing() -> None:
    try:
        fresh_rates().rate("RUB", "QQQ")
    except RateNotFoundError:
        return
    raise AssertionError("ожидалась ошибка RateNotFoundError")


@check("схема базы создаёт три таблицы")
def check_db_schema() -> None:
    service = fresh_service()
    counts = service.db.counts()
    assert set(counts) == {"users", "trips", "expenses"}
    assert counts == {"users": 0, "trips": 0, "expenses": 0}


@check("путешествие сохраняется и становится активным")
def check_db_trip() -> None:
    service = fresh_service()
    trip = make_trip(service, 101)
    active = service.active_trip(101)
    assert active["id"] == trip["id"]
    assert service.db.counts()["trips"] == 1


@check("удаление пользователя уносит путешествия и расходы")
def check_db_cascade() -> None:
    service = fresh_service()
    make_trip(service, 102)
    service.preview_expense(102, "10")
    service.commit_expense(102, True)
    assert service.db.counts() == {"users": 1, "trips": 1, "expenses": 1}
    service.db.delete_user_data(102)
    assert service.db.counts() == {"users": 0, "trips": 0, "expenses": 0}


@check("неизвестное поле путешествия не обновляется")
def check_db_fields() -> None:
    service = fresh_service()
    trip = make_trip(service, 103)
    try:
        service.db.update_trip(int(trip["id"]), wrong_field=1)
    except DatabaseError:
        return
    raise AssertionError("ожидалась ошибка DatabaseError")


@check("создание путешествия даёт баланс в двух валютах")
def check_trip_balance() -> None:
    service = fresh_service()
    rate = fresh_rates().rate("RUB", "CNY")
    trip = make_trip(service, 201)
    assert close_to(trip["balance_from"], 4000.0)
    assert close_to(trip["balance_to"], 4000.0 * rate)
    assert trip["rate_source"] == "api"


@check("расход пересчитывается в домашнюю валюту")
def check_expense_preview() -> None:
    service = fresh_service()
    trip = make_trip(service, 202)
    preview = service.preview_expense(202, "50")
    assert close_to(preview["amount_to"], 50.0)
    assert close_to(preview["amount_from"], 50.0 / float(trip["rate"]))


@check("подтверждение расхода уменьшает баланс")
def check_expense_commit() -> None:
    service = fresh_service()
    trip = make_trip(service, 203)
    service.preview_expense(203, "50")
    service.commit_expense(203, True)
    after = service.active_trip(203)
    assert close_to(after["balance_to"], float(trip["balance_to"]) - 50.0)
    assert after["balance_from"] < trip["balance_from"]
    assert service.db.expense_totals(int(trip["id"]))["count"] == 1


@check("отказ от расхода не меняет баланс")
def check_expense_cancel() -> None:
    service = fresh_service()
    trip = make_trip(service, 204)
    service.preview_expense(204, "50")
    result = service.commit_expense(204, False)
    after = service.active_trip(204)
    assert result is None
    assert close_to(after["balance_to"], trip["balance_to"])
    assert service.db.expense_totals(int(trip["id"]))["count"] == 0


@check("расход больше остатка отклонён")
def check_expense_limit() -> None:
    service = fresh_service()
    make_trip(service, 205, amount="100")
    try:
        service.preview_expense(205, "999999")
    except UserInputError:
        return
    raise AssertionError("ожидалась ошибка UserInputError")


@check("история возвращает записи с временем")
def check_history() -> None:
    service = fresh_service()
    make_trip(service, 206)
    service.preview_expense(206, "50")
    service.commit_expense(206, True)
    history = service.history(206)
    assert len(history["expenses"]) == 1
    assert len(history["expenses"][0]["created_at"]) == 19


@check("ручной курс заменяет курс сервиса")
def check_manual_rate() -> None:
    service = fresh_service()
    make_trip(service, 207, home="Россия", destination="Италия", amount="200000")
    updated = service.change_rate(207, "95")
    assert close_to(updated["rate"], 1 / 95)
    assert updated["rate_source"] == "manual"
    assert close_to(updated["balance_from"], float(updated["balance_to"]) * 95)


@check("шаг ручного курса создаёт путешествие")
def check_manual_flow() -> None:
    service = fresh_service()
    user = 208
    service.begin_new_trip(user)
    service.submit_home_country(user, "Россия")
    service.submit_destination_country(user, "Италия")
    service.accept_rate(user, False)
    service.submit_manual_rate(user, "95")
    trip = service.submit_start_amount(user, "200000")
    assert close_to(trip["rate"], 1 / 95)
    assert trip["rate_source"] == "manual"
    assert close_to(trip["balance_to"], 200000 / 95)



@check("переключение путешествия по номеру")
def check_switch_trip() -> None:
    service = fresh_service()
    first = make_trip(service, 209, destination="Китай")
    second = make_trip(service, 209, home="Россия", destination="Италия", amount="1000")
    switched = service.switch_trip(209, "1")
    assert switched["id"] == first["id"]
    back = service.switch_trip(209, "2")
    assert back["id"] == second["id"]


@check("второй пользователь не видит чужие путешествия")
def check_user_isolation() -> None:
    service = fresh_service()
    make_trip(service, 210)
    other = make_trip(service, 211, destination="Италия")
    assert service.active_trip(210)["id"] != other["id"]
    assert len(service.tickets(210)) == 1
    assert len(service.tickets(211)) == 1


@check("неизвестная страна даёт понятную ошибку")
def check_unknown_country() -> None:
    service = fresh_service()
    service.begin_new_trip(212)
    try:
        service.submit_home_country(212, "Атлантида")
    except CountryNotFoundError as error:
        assert "не найдена" in str(error)
        return
    raise AssertionError("ожидалась ошибка CountryNotFoundError")


@check("одинаковая валюта стран отклонена")
def check_same_currency() -> None:
    service = fresh_service()
    service.begin_new_trip(213)
    service.submit_home_country(213, "Италия")
    try:
        service.submit_destination_country(213, "Германия")
    except UserInputError as error:
        assert "одна валюта" in str(error)
        return
    raise AssertionError("ожидалась ошибка UserInputError")


@check("приветствие /start показывает меню")
def check_start() -> None:
    service = fresh_service()
    bot = WalletBot(service)
    reply = bot.handle_message(301, "/start")
    assert "финансовый помощник" in reply.text
    assert len(reply.button_texts()) == 6
    assert "Новое путешествие" in " ".join(reply.button_texts())


@check("кнопка нового путешествия просит страну")
def check_new_trip_button() -> None:
    service = fresh_service()
    bot = WalletBot(service)
    reply = bot.handle_callback(302, "menu:new")
    assert "Страна отправления" in reply.text


@check("диалог создаёт путешествие за пять шагов")
def check_dialog_flow() -> None:
    service = fresh_service()
    bot = WalletBot(service)
    user = 303
    assert "Начали новое путешествие" in bot.handle_message(user, "/newtrip").text
    assert "Россия" in bot.handle_message(user, "Россия").text
    quote = bot.handle_message(user, "Китай")
    assert "Курс сервиса" in quote.text
    assert {item.data for row in quote.buttons for item in row} >= {"rate:yes", "rate:no"}
    assert "Курс принят" in bot.handle_callback(user, "rate:yes").text
    created = bot.handle_message(user, "4000")
    assert "создано" in created.text and "CNY" in created.text


@check("число до создания путешествия даёт подсказку")
def check_number_without_trip() -> None:
    service = fresh_service()
    bot = WalletBot(service)
    reply = bot.handle_message(304, "500")
    assert "Новое путешествие" in reply.text


@check("диалог подтверждает расход кнопками")
def check_dialog_expense() -> None:
    service = fresh_service()
    bot = WalletBot(service)
    user = 305
    make_trip(service, user)
    preview = bot.handle_message(user, "50")
    assert "Учесть как расход" in preview.text
    assert {item.data for row in preview.buttons for item in row} >= {"exp:yes", "exp:no"}
    assert "Расход учтён" in bot.handle_callback(user, "exp:yes").text


@check("отказ в диалоге оставляет баланс прежним")
def check_dialog_cancel() -> None:
    service = fresh_service()
    bot = WalletBot(service)
    user = 306
    make_trip(service, user)
    bot.handle_message(user, "50")
    reply = bot.handle_callback(user, "exp:no")
    assert "баланс прежний" in reply.text


@check("команда /balance печатает две валюты")
def check_dialog_balance() -> None:
    service = fresh_service()
    bot = WalletBot(service)
    user = 307
    make_trip(service, user)
    reply = bot.handle_message(user, "/balance")
    assert "RUB" in reply.text and "CNY" in reply.text
    assert "Остаток" in reply.text


@check("команда /history печатает записи")
def check_dialog_history() -> None:
    service = fresh_service()
    bot = WalletBot(service)
    user = 308
    make_trip(service, user)
    bot.handle_message(user, "50")
    bot.handle_callback(user, "exp:yes")
    reply = bot.handle_message(user, "/history")
    assert "История расходов" in reply.text
    assert "Всего 1 запись" in reply.text



@check("команда /switch показывает список путешествий")
def check_dialog_switch() -> None:
    service = fresh_service()
    bot = WalletBot(service)
    reply = bot.handle_message(309, "/switch")
    assert "Путешествий пока нет" in reply.text
    make_trip(service, 309)
    reply = bot.handle_message(309, "/switch")
    assert "Мои путешествия" in reply.text
    assert any(item.data.startswith("trip:") for row in reply.buttons for item in row)


@check("команда /setrate меняет курс")
def check_dialog_setrate() -> None:
    service = fresh_service()
    bot = WalletBot(service)
    user = 310
    make_trip(service, user)
    reply = bot.handle_message(user, "/setrate 12")
    assert "Курс обновлён" in reply.text
    assert close_to(service.active_trip(user)["rate"], 1 / 12)



@check("неизвестная команда и кнопка не ломают диалог")
def check_dialog_unknown() -> None:
    service = fresh_service()
    bot = WalletBot(service)
    assert "не знакома" in bot.handle_message(311, "/nonsense").text
    assert "не распознана" in bot.handle_callback(311, "unknown:data").text


@check("слово «да» принимает курс без кнопки")
def check_text_yes_rate() -> None:
    service = fresh_service()
    bot = WalletBot(service)
    user = 320
    bot.handle_message(user, "/newtrip")
    bot.handle_message(user, "Россия")
    bot.handle_message(user, "Китай")
    reply = bot.handle_message(user, "да")
    assert "Курс принят" in reply.text
    created = bot.handle_message(user, "4000")
    assert "создано" in created.text


@check("слово «нет» отменяет расход без кнопки")
def check_text_no_expense() -> None:
    service = fresh_service()
    bot = WalletBot(service)
    user = 321
    make_trip(service, user)
    bot.handle_message(user, "50")
    reply = bot.handle_message(user, "нет")
    assert "баланс прежний" in reply.text



@check("ключ уходит в параметрах запроса")
def check_api_request() -> None:
    session = FakeSession([FakeResponse(200, {"success": True, "source": "USD",
                                              "quotes": {"USDEUR": 0.92}})])
    api = CurrencyAPI("test-key", session=session, retries=0, pause=lambda pause: None)
    payload = api.get_current_rate(default="USD", currencies=["EUR"])
    call = session.calls[0]
    assert call["url"] == LIVE_ENDPOINT
    assert call["params"]["access_key"] == "test-key"
    assert call["params"]["source"] == "USD"
    assert call["params"]["currencies"] == "EUR"
    assert payload["quotes"]["USDEUR"] == 0.92
    assert api.call_log[0]["status"] == 200


@check("курс читается из quotes")
def check_api_rate() -> None:
    session = FakeSession([FakeResponse(200, {"success": True, "quotes": {"RUBCNY": 0.0784}})])
    api = CurrencyAPI("test-key", session=session, retries=0, pause=lambda pause: None)
    assert close_to(api.rate("RUB", "CNY"), 0.0784, tolerance=1e-4)


@check("повтор после 503 приводит к успеху")
def check_api_retry() -> None:
    session = FakeSession([
        FakeResponse(503, {"success": False}),
        FakeResponse(200, {"success": True, "quotes": {"USDEUR": 0.92}}),
    ])
    pauses: list[float] = []
    api = CurrencyAPI("test-key", session=session, retries=2, pause=pauses.append)
    payload = api.get_current_rate(default="USD", currencies=["EUR"])
    assert payload["success"] is True
    assert pauses == [1.0]
    assert len(session.calls) == 2
    assert api.call_log[-1]["status"] == 200


@check("статус 401 объясняет ошибку ключа")
def check_api_401() -> None:
    session = FakeSession([FakeResponse(401, {"success": False})])
    api = CurrencyAPI("bad-key", session=session, retries=0, pause=lambda pause: None)
    try:
        api.get_current_rate(default="USD", currencies=["EUR"])
    except APIResponseError as error:
        assert error.status_code == 401
        assert "401" in str(error)
        return
    raise AssertionError("ожидалась ошибка APIResponseError")


@check("ошибка 101 объясняет проблему ключа")
def check_api_error_code() -> None:
    payload = {"success": False, "error": {"code": 101, "type": "invalid_access_key",
                                           "info": "You have not supplied a valid API Access Key."}}
    session = FakeSession([FakeResponse(200, payload)])
    api = CurrencyAPI("bad-key", session=session, retries=0, pause=lambda pause: None)
    try:
        api.get_current_rate(default="USD", currencies=["EUR"])
    except APIResponseError as error:
        assert error.error_code == 101
        assert "CURRENCY_API_KEY" in str(error)
        return
    raise AssertionError("ожидалась ошибка APIResponseError")


@check("недоступная сеть даёт ошибку соединения")
def check_api_connection() -> None:
    import requests

    class BrokenSession(FakeSession):
        def get(self, url, params=None, timeout=None):
            raise requests.ConnectionError("нет сети")

    api = CurrencyAPI("test-key", session=BrokenSession([]), retries=1,
                      pause=lambda pause: None)
    try:
        api.get_current_rate(default="USD", currencies=["EUR"])
    except APIConnectionError as error:
        assert "2 попыток" in str(error)
        return
    raise AssertionError("ожидалась ошибка APIConnectionError")


@check("конвертация читает поле result")
def check_api_convert() -> None:
    session = FakeSession([FakeResponse(200, {"success": True, "result": 92.0})])
    api = CurrencyAPI("test-key", session=session, retries=0, pause=lambda pause: None)
    value = api.convert(100, "USD", "EUR")
    assert close_to(value, 92.0)
    assert session.calls[0]["url"] == CONVERT_ENDPOINT
    assert session.calls[0]["params"]["amount"] == "100.00"


@check("конструктор отклоняет пустой ключ")
def check_api_empty_key() -> None:
    try:
        CurrencyAPI("")
    except ValueError:
        return
    raise AssertionError("ожидалась ошибка ValueError")


@check("клавиатура собирается из рядов кнопок")
def check_keyboard() -> None:
    from bot import build_markup
    from bot_core import Reply

    markup = build_markup(Reply("Главное меню.", MAIN_MENU))
    assert markup is not None
    assert len(markup.keyboard) == 3
    assert markup.keyboard[0][0].callback_data == "menu:new"
    assert build_markup(Reply("без кнопок")) is None


@check("таймер активности считает секунды")
def check_activity() -> None:
    from bot import Activity

    activity = Activity()
    assert activity.idle_seconds() >= 0
    activity.touch()
    assert activity.idle_seconds() < 1



@check("файлы проекта на месте")
def check_files() -> None:
    required = [
        "main.py", "bot.py", "bot_core.py", "cli.py", "checks.py", "config.py",
        "console.py", "countries.py", "current_api.py", "database.py", "demo_dialog.py",
        "exceptions.py", "offline_rates.py", "rates.py", "travel_service.py", "utils.py",
        "requirements.txt", ".env.example", ".gitignore", "README.md",
        "docs/rates_fixture.json",
    ]
    missing = [name for name in required if not (PROJECT_DIR / name).exists()]
    assert not missing, f"нет файлов {missing}"


@check(".env.example перечисляет ключи без значений")
def check_env_example() -> None:
    text = (PROJECT_DIR / ".env.example").read_text(encoding="utf-8")
    for name in ("CURRENCY_API_KEY=", "TELEGRAM_BOT_TOKEN="):
        assert name in text, f"в .env.example нет строки {name}"


@check(".gitignore закрывает .env и базу")
def check_gitignore() -> None:
    lines = {line.strip() for line in
             (PROJECT_DIR / ".gitignore").read_text(encoding="utf-8").splitlines()}
    assert ".env" in lines
    assert "venv/" in lines
    assert "*.db" in lines


def run() -> int:
    """Прогнать все проверки и вернуть код возврата."""
    setup_console()
    print(f"Самопроверка проекта, проверок в списке {len(CHECKS)}")
    print()
    failed: list[tuple[str, str]] = []
    passed = 0
    for title, func in CHECKS:
        try:
            func()
        except Exception as error:  # проверка не должна ронять весь прогон
            reason = f"{type(error).__name__}: {error}"
            failed.append((title, reason))
            print(f"  ПРОВАЛ  {title} — {reason}")
        else:
            passed += 1
            print(f"  ok      {title}")
    for folder in TEMP_DIRS:
        folder.cleanup()
    print()
    print(f"Итог: пройдено {passed} из {len(CHECKS)}")
    if failed:
        print("Не пройдены:")
        for title, reason in failed:
            print(f"  {title} — {reason}")
        return 1
    print("Все проверки прошли.")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Самопроверка проекта")
    parser.add_argument("--save", default="", help="дублировать вывод в файл UTF-8")
    options = parser.parse_args()
    if options.save:
        with saved_output(options.save):
            raise SystemExit(run())
    raise SystemExit(run())







