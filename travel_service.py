"""Логика кошелька путешественника: путешествия, курсы, балансы и расходы.

Сервис держит шаги диалога в базе, поэтому разговор продолжается после
перезапуска бота. Источник курсов подключается снаружи и подменяется
фиксированным снимком при офлайн-прогонах.
"""
from __future__ import annotations

from typing import Any

from countries import Country, find_country, known_countries
from database import TravelDatabase
from exceptions import CountryNotFoundError, UserInputError
from utils import parse_amount

STATE_IDLE = "IDLE"
STATE_HOME_COUNTRY = "HOME_COUNTRY"
STATE_DEST_COUNTRY = "DEST_COUNTRY"
STATE_RATE_CONFIRM = "RATE_CONFIRM"
STATE_MANUAL_RATE = "MANUAL_RATE"
STATE_START_AMOUNT = "START_AMOUNT"
STATE_EXPENSE_CONFIRM = "EXPENSE_CONFIRM"
STATE_NEW_RATE = "NEW_RATE"

COUNTRY_STATES = (STATE_HOME_COUNTRY, STATE_DEST_COUNTRY)


class TravelService:
    """Сценарии кошелька поверх базы и источника курсов."""

    def __init__(self, database: TravelDatabase, rates: Any) -> None:
        self.db = database
        self.rates = rates

    def close(self) -> None:
        """Освободить источник курсов, если он держит сессию."""
        closer = getattr(self.rates, "close", None)
        if callable(closer):
            closer()

    def reset_state(self, user_id: int) -> None:
        """Сбросить шаг диалога."""
        self.db.touch_user(user_id)
        self.db.set_state(user_id, STATE_IDLE, None)

    def state(self, user_id: int) -> tuple[str, dict[str, Any]]:
        """Текущий шаг диалога и его данные."""
        self.db.touch_user(user_id)
        return self.db.get_state(user_id)

    def begin_new_trip(self, user_id: int) -> None:
        """Начать создание путешествия с вопроса о стране отправления."""
        self.db.touch_user(user_id)
        self.db.set_state(user_id, STATE_HOME_COUNTRY, None)

    def submit_home_country(self, user_id: int, text: str) -> Country:
        """Принять страну отправления и перейти к стране назначения."""
        country = find_country(text)
        if country is None:
            raise CountryNotFoundError(
                f"Страна {text!r} не найдена. Примеры названий — {known_countries()}. "
                "Подойдёт и код страны, например CN."
            )
        self.db.set_home(user_id, country.name, country.currency)
        self.db.set_state(
            user_id,
            STATE_DEST_COUNTRY,
            {"from_country": country.name, "from_currency": country.currency},
        )
        return country

    def submit_destination_country(self, user_id: int, text: str) -> dict[str, Any]:
        """Принять страну назначения и запросить курс у сервиса."""
        _, payload = self.db.get_state(user_id)
        source = payload.get("from_currency")
        if not source:
            raise UserInputError("Создание путешествия прервано. Новое путешествие начинается с кнопки «Новое путешествие».")
        country = find_country(text)
        if country is None:
            raise CountryNotFoundError(
                f"Страна {text!r} не найдена. Примеры названий — {known_countries()}. "
                "Подойдёт и код страны, например IT."
            )
        if country.currency == source:
            raise UserInputError(
                f"У стран отправления и назначения одна валюта {source}, конвертация не нужна. "
                "Выбери страну с другой валютой."
            )
        rate = float(self.rates.rate(source, country.currency))
        payload.update(
            {
                "to_country": country.name,
                "to_currency": country.currency,
                "rate": rate,
                "rate_source": "api",
            }
        )
        self.db.set_state(user_id, STATE_RATE_CONFIRM, payload)
        return payload

    def accept_rate(self, user_id: int, accepted: bool) -> dict[str, Any]:
        """Согласиться с курсом сервиса или перейти к ручному вводу."""
        state, payload = self.db.get_state(user_id)
        if state != STATE_RATE_CONFIRM or "rate" not in payload:
            raise UserInputError("Предложенного курса сейчас нет. Путешествие начинается с кнопки «Новое путешествие».")
        if accepted:
            payload["rate_source"] = "api"
            self.db.set_state(user_id, STATE_START_AMOUNT, payload)
            return payload
        self.db.set_state(user_id, STATE_MANUAL_RATE, payload)
        return payload

    def submit_manual_rate(self, user_id: int, text: str) -> float:
        """Принять курс обменника: цена одной единицы валюты пребывания."""
        state, payload = self.db.get_state(user_id)
        if state != STATE_MANUAL_RATE:
            raise UserInputError("Ручной курс сейчас не ожидается. Путешествие начинается с кнопки «Новое путешествие».")
        entered = parse_amount(text)
        rate = 1.0 / entered
        payload.update({"rate": rate, "manual_rate": entered, "rate_source": "manual"})
        self.db.set_state(user_id, STATE_START_AMOUNT, payload)
        return rate


    def submit_start_amount(self, user_id: int, text: str) -> dict[str, Any]:
        """Создать путешествие с начальной суммой в домашней валюте."""
        state, payload = self.db.get_state(user_id)
        if state != STATE_START_AMOUNT:
            raise UserInputError("Начальная сумма сейчас не ожидается. Путешествие начинается с кнопки «Новое путешествие».")
        amount = parse_amount(text)
        rate = float(payload["rate"])
        trip_id = self.db.create_trip(
            user_id,
            title=f"{payload['from_country']} → {payload['to_country']}",
            from_country=payload["from_country"],
            from_currency=payload["from_currency"],
            to_country=payload["to_country"],
            to_currency=payload["to_currency"],
            rate=rate,
            rate_source=payload.get("rate_source", "api"),
            balance_from=amount,
            balance_to=amount * rate,
        )
        self.db.set_state(user_id, STATE_IDLE, None)
        return self.db.get_trip(trip_id)

    def preview_expense(self, user_id: int, text: str) -> dict[str, Any]:
        """Посчитать расход в двух валютах и запросить подтверждение."""
        trip = self.db.active_trip(user_id)
        if not trip:
            raise UserInputError(
                "Активного путешествия нет. Первое путешествие создаётся кнопкой «Новое путешествие»."
            )
        amount_to = parse_amount(text)
        balance_to = float(trip["balance_to"])
        if amount_to > balance_to + 1e-9:
            raise UserInputError(
                f"Расход {amount_to:.2f} {trip['to_currency']} больше остатка "
                f"{balance_to:.2f} {trip['to_currency']}. Курс меняется кнопкой «Изменить курс»."
            )
        rate = float(trip["rate"])
        payload = {
            "trip_id": int(trip["id"]),
            "amount_to": amount_to,
            "amount_from": amount_to / rate,
            "rate": rate,
        }
        self.db.set_state(user_id, STATE_EXPENSE_CONFIRM, payload)
        return payload

    def commit_expense(self, user_id: int, accepted: bool) -> dict[str, Any] | None:
        """Записать расход после подтверждения и обновить баланс."""
        state, payload = self.db.get_state(user_id)
        if state != STATE_EXPENSE_CONFIRM:
            raise UserInputError("Расхода, который ждёт подтверждения, сейчас нет.")
        self.db.set_state(user_id, STATE_IDLE, None)
        if not accepted:
            return None
        trip = self.db.get_trip(int(payload["trip_id"]))
        if not trip:
            raise UserInputError("Путешествие не найдено, возможно его удалили. Создай новое кнопкой «Новое путешествие».")
        amount_to = float(payload["amount_to"])
        amount_from = float(payload["amount_from"])
        self.db.update_trip(
            int(trip["id"]),
            balance_to=float(trip["balance_to"]) - amount_to,
            balance_from=float(trip["balance_from"]) - amount_from,
        )
        self.db.add_expense(
            int(trip["id"]),
            amount_to=amount_to,
            amount_from=amount_from,
            rate=float(trip["rate"]),
            note="расход в поездке",
        )
        return self.db.get_trip(int(trip["id"]))

    def tickets(self, user_id: int) -> list[dict[str, Any]]:
        """Все путешествия пользователя."""
        return self.db.list_trips(user_id)

    def active_trip(self, user_id: int) -> dict[str, Any]:
        """Активное путешествие или пустой словарь."""
        return self.db.active_trip(user_id)

    def balance(self, user_id: int) -> dict[str, Any]:
        """Остаток активного путешествия вместе с итогами расходов."""
        trip = self.db.active_trip(user_id)
        if not trip:
            return {}
        totals = self.db.expense_totals(int(trip["id"]))
        return {"trip": trip, "totals": totals}

    def history(self, user_id: int, limit: int = 10) -> dict[str, Any]:
        """История расходов активного путешествия."""
        trip = self.db.active_trip(user_id)
        if not trip:
            return {}
        return {
            "trip": trip,
            "expenses": self.db.list_expenses(int(trip["id"]), limit=limit),
            "totals": self.db.expense_totals(int(trip["id"])),
        }

    def switch_trip(self, user_id: int, value: str | int) -> dict[str, Any]:
        """Переключиться на путешествие по номеру в списке или по id."""
        trips = self.db.list_trips(user_id)
        if not trips:
            raise UserInputError("Путешествий пока нет. Первое путешествие создаётся кнопкой «Новое путешествие».")
        target: dict[str, Any] | None = None
        if isinstance(value, int):
            target = next((trip for trip in trips if int(trip["id"]) == value), None)
        else:
            text = (value or "").strip()
            if text.isdigit():
                number = int(text)
                if 1 <= number <= len(trips):
                    target = trips[number - 1]
        if target is None:
            raise UserInputError(
                f"Путешествие {value!r} не найдено. Номера в списке идут от 1 до {len(trips)}."
            )
        self.db.set_active_trip(user_id, int(target["id"]))
        return target

    def change_rate(self, user_id: int, value: str) -> dict[str, Any]:
        """Подменить курс активного путешествия для тестового сценария.

        Ввод читается как цена одной единицы валюты пребывания в домашней валюте,
        поэтому внутренний курс считается обратной величиной.
        """
        trip = self.db.active_trip(user_id)
        if not trip:
            raise UserInputError("Активного путешествия нет. Курс меняется внутри путешествия.")
        entered = parse_amount(value)
        rate = 1.0 / entered
        balance_to = float(trip["balance_to"])
        self.db.update_trip(
            int(trip["id"]),
            rate=rate,
            rate_source="manual",
            balance_from=balance_to / rate,
            balance_to=balance_to,
        )
        return self.db.get_trip(int(trip["id"]))


    def request_new_rate(self, user_id: int) -> dict[str, Any]:
        """Перевести диалог в шаг ввода нового курса."""
        trip = self.db.active_trip(user_id)
        if not trip:
            raise UserInputError("Активного путешествия нет. Курс меняется внутри путешествия.")
        self.db.set_state(user_id, STATE_NEW_RATE, {"trip_id": int(trip["id"])})
        return trip

    def submit_new_rate(self, user_id: int, text: str) -> dict[str, Any]:
        """Принять новый курс из шага STATE_NEW_RATE."""
        state, _ = self.db.get_state(user_id)
        if state != STATE_NEW_RATE:
            raise UserInputError("Новый курс сейчас не ожидается. Кнопка «Изменить курс» открывает этот шаг.")
        self.db.set_state(user_id, STATE_IDLE, None)
        return self.change_rate(user_id, text)

