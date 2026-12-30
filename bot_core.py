"""Диалог кошелька путешественника без привязки к транспорту Telegram.

Класс WalletBot принимает текст и callback-данные, а возвращает Reply с текстом
и рядами inline-кнопок. Благодаря этому весь сценарий проверяется офлайн,
без токена бота и без сети.
"""
from __future__ import annotations

from dataclasses import dataclass

from countries import country_label
from exceptions import WalletError
from travel_service import (
    STATE_DEST_COUNTRY,
    STATE_EXPENSE_CONFIRM,
    STATE_HOME_COUNTRY,
    STATE_MANUAL_RATE,
    STATE_NEW_RATE,
    STATE_RATE_CONFIRM,
    STATE_START_AMOUNT,
    TravelService,
)
from utils import (
    format_money,
    format_rate,
    format_stamp,
    is_amount,
    plural,
    rate_line,
    short,
    yes_no,
)




@dataclass(frozen=True)
class Button:
    """Inline-кнопка с подписью и callback-данными."""

    text: str
    data: str


@dataclass(frozen=True)
class Reply:
    """Ответ бота: текст и необязательные ряды кнопок."""

    text: str
    buttons: tuple[tuple[Button, ...], ...] = ()

    def button_texts(self) -> list[str]:
        """Подписи всех кнопок в порядке рядов."""
        return [button.text for row in self.buttons for button in row]


MENU_BUTTON = Button("🏠 Главное меню", "menu:home")

MAIN_MENU: tuple[tuple[Button, ...], ...] = (
    (Button("➕ Новое путешествие", "menu:new"), Button("🧳 Мои путешествия", "menu:trips")),
    (Button("💰 Баланс", "menu:balance"), Button("📜 История расходов", "menu:history")),
    (Button("🔁 Изменить курс", "menu:rate"), Button("❓ Помощь", "menu:help")),
)

EXPENSE_BUTTONS: tuple[tuple[Button, ...], ...] = (
    (Button("✅ Да, учесть", "exp:yes"), Button("❌ Нет", "exp:no")),
    (MENU_BUTTON,),
)

RATE_BUTTONS: tuple[tuple[Button, ...], ...] = (
    (Button("✅ Да, курс подходит", "rate:yes"), Button("✏️ Нет, введу свой", "rate:no")),
)

GREETING = (
    "Привет! Это финансовый помощник для поездок. Он создаёт кошельки по странам, "
    "конвертирует суммы по курсу exchangerate.host и записывает расходы.\n\n"
    "Первое путешествие открывает кнопка «Новое путешествие». Любая сумма, "
    "отправленная в диалог, считается расходом в валюте страны пребывания."
)

HELP_TEXT = (
    "Как работает кошелёк.\n"
    "1. Кнопка «Новое путешествие» спрашивает страну отправления и страну назначения.\n"
    "2. Бот берёт курс exchangerate.host и предлагает его. Свой курс тоже подходит.\n"
    "3. Начальная сумма вводится в домашней валюте, баланс сразу виден в двух валютах.\n"
    "4. Любое число в сообщении — расход в валюте пребывания, запись идёт после кнопки «Да».\n\n"
    "Команды дублируют меню. /newtrip, /switch, /balance, /history, /setrate."
)


class WalletBot:
    """Сценарии диалога кошелька."""

    def __init__(self, service: TravelService) -> None:
        self.service = service

    def handle_message(self, user_id: int, text: str) -> Reply:
        """Обработать текст сообщения."""
        raw = (text or "").strip()
        if not raw:
            return Reply("Пустое сообщение. Список команд открывает /help.", MAIN_MENU)
        if raw.startswith("/"):
            return self._command(user_id, raw)
        state, _ = self.service.state(user_id)
        if state == STATE_HOME_COUNTRY:
            return self._home_country(user_id, raw)
        if state == STATE_DEST_COUNTRY:
            return self._destination_country(user_id, raw)
        if state == STATE_MANUAL_RATE:
            return self._manual_rate(user_id, raw)
        if state == STATE_START_AMOUNT:
            return self._start_amount(user_id, raw)
        if state == STATE_NEW_RATE:
            return self._new_rate(user_id, raw)
        answer = yes_no(raw)
        if answer is not None and state == STATE_RATE_CONFIRM:
            return self._rate_decision(user_id, answer)
        if answer is not None and state == STATE_EXPENSE_CONFIRM:
            return self._expense_commit(user_id, answer)
        if state == STATE_RATE_CONFIRM and not is_amount(raw):
            return Reply("Курс ждёт ответа. Подойдут кнопки ниже или слово «да».",
                         RATE_BUTTONS + ((MENU_BUTTON,),))
        if state == STATE_EXPENSE_CONFIRM and not is_amount(raw):
            return Reply("Расход ждёт подтверждения. Подойдут кнопки ниже или слово «да».",
                         EXPENSE_BUTTONS)
        if is_amount(raw):
            return self._expense_preview(user_id, raw)

        return Reply(
            f"Сообщение «{short(raw)}» не распознано. Нужна сумма, страна или команда.",
            MAIN_MENU,
        )

    def handle_callback(self, user_id: int, data: str) -> Reply:
        """Обработать нажатие inline-кнопки."""
        value = (data or "").strip()
        if value in ("", "menu:home"):
            return self._menu(user_id)
        if value == "menu:new":
            return self._new_trip(user_id)
        if value == "menu:trips":
            return self._trips(user_id)
        if value == "menu:balance":
            return self._balance(user_id)
        if value == "menu:history":
            return self._history(user_id)
        if value == "menu:rate":
            return self._set_rate(user_id, [])
        if value == "menu:help":
            self.service.reset_state(user_id)
            return Reply(HELP_TEXT, MAIN_MENU)
        if value == "rate:yes":
            return self._rate_decision(user_id, True)
        if value == "rate:no":
            return self._rate_decision(user_id, False)
        if value == "exp:yes":
            return self._expense_commit(user_id, True)
        if value == "exp:no":
            return self._expense_commit(user_id, False)
        if value.startswith("trip:"):
            return self._trip_button(user_id, value[5:])
        return Reply(f"Кнопка «{short(value, 30)}» не распознана.", MAIN_MENU)

    def _menu(self, user_id: int) -> Reply:
        self.service.reset_state(user_id)
        return Reply("Главное меню.", MAIN_MENU)

    def _command(self, user_id: int, raw: str) -> Reply:
        parts = raw.split()
        name = parts[0].lstrip("/").lower().split("@")[0]
        args = parts[1:]
        if name in ("start", "menu"):
            self.service.reset_state(user_id)
            return Reply(GREETING, MAIN_MENU)
        if name == "help":
            self.service.reset_state(user_id)
            return Reply(HELP_TEXT, MAIN_MENU)
        if name == "newtrip":
            return self._new_trip(user_id)
        if name == "switch":
            return self._switch(user_id, args)
        if name == "balance":
            return self._balance(user_id)
        if name == "history":
            return self._history(user_id)
        if name == "setrate":
            return self._set_rate(user_id, args)
        return Reply(f"Команда /{name} не знакома. Список команд открывает /help.", MAIN_MENU)

    def _new_trip(self, user_id: int) -> Reply:
        self.service.begin_new_trip(user_id)
        return Reply(
            "Начали новое путешествие.\n"
            "Страна отправления задаёт домашнюю валюту. Подойдёт название или код, "
            "например Россия или RU.",
            ((MENU_BUTTON,),),
        )

    def _home_country(self, user_id: int, text: str) -> Reply:
        try:
            country = self.service.submit_home_country(user_id, text)
        except WalletError as error:
            return Reply(f"{error}\n\nПовтори страну отправления.", ((MENU_BUTTON,),))
        return Reply(
            f"Страна отправления — {country_label(country)}.\n"
            "Теперь страна назначения, например Китай или CN.",
            ((MENU_BUTTON,),),
        )

    def _destination_country(self, user_id: int, text: str) -> Reply:
        try:
            payload = self.service.submit_destination_country(user_id, text)
        except WalletError as error:
            return Reply(f"{error}\n\nПовтори страну назначения.", ((MENU_BUTTON,),))
        rate = float(payload["rate"])
        return Reply(
            f"{payload['from_country']} → {payload['to_country']}.\n"
            f"Курс сервиса — {rate_line(rate, payload['from_currency'], payload['to_currency'])}.\n"
            "Курс подходит?",
            RATE_BUTTONS + ((MENU_BUTTON,),),
        )

    def _rate_decision(self, user_id: int, accepted: bool) -> Reply:
        try:
            payload = self.service.accept_rate(user_id, accepted)
        except WalletError as error:
            return Reply(str(error), MAIN_MENU)
        source = payload["from_currency"]
        target = payload["to_currency"]
        if accepted:
            return Reply(
                f"Курс принят — {rate_line(float(payload['rate']), source, target)}.\n"
                f"Начальная сумма в {source}?"
            )
        return Reply(f"Свой курс — сколько {source} даёт 1 {target}. Пример — 95.")


    def _manual_rate(self, user_id: int, text: str) -> Reply:
        try:
            rate = self.service.submit_manual_rate(user_id, text)
        except WalletError as error:
            return Reply(f"{error}\n\nПовтори курс числом, например 9.2.")
        _, payload = self.service.state(user_id)
        source = payload["from_currency"]
        target = payload["to_currency"]
        return Reply(
            f"Курс обменника — 1 {target} = {format_rate(1 / rate)} {source}.\n"
            f"В расчётах бот держит {rate_line(rate, source, target)}.\n"
            f"Начальная сумма в {source}?"
        )


    def _start_amount(self, user_id: int, text: str) -> Reply:
        try:
            trip = self.service.submit_start_amount(user_id, text)
        except WalletError as error:
            return Reply(f"{error}\n\nПовтори начальную сумму в домашней валюте.")
        return Reply(
            f"Путешествие «{trip['title']}» создано.\n"
            f"Курс — {rate_line(float(trip['rate']), trip['from_currency'], trip['to_currency'])}.\n"
            f"Остаток — {format_money(float(trip['balance_to']), trip['to_currency'])} "
            f"или {format_money(float(trip['balance_from']), trip['from_currency'])}.\n"
            "Каждое число в сообщении считается расходом в валюте пребывания.",
            MAIN_MENU,
        )

    def _expense_preview(self, user_id: int, text: str) -> Reply:
        try:
            payload = self.service.preview_expense(user_id, text)
        except WalletError as error:
            return Reply(str(error), MAIN_MENU)
        trip = self.service.active_trip(user_id)
        if not trip:
            return Reply("Активное путешествие пропало. Новое путешествие открывает кнопка ниже.", MAIN_MENU)
        return Reply(
            f"{format_money(float(payload['amount_to']), trip['to_currency'])} = "
            f"{format_money(float(payload['amount_from']), trip['from_currency'])}.\n"
            "Учесть как расход?",
            EXPENSE_BUTTONS,
        )

    def _expense_commit(self, user_id: int, accepted: bool) -> Reply:
        try:
            trip = self.service.commit_expense(user_id, accepted)
        except WalletError as error:
            return Reply(str(error), MAIN_MENU)
        if trip is None:
            return Reply("Сумма не записана, баланс прежний.", MAIN_MENU)
        return Reply(
            f"Расход учтён.\n"
            f"Остаток — {format_money(float(trip['balance_to']), trip['to_currency'])} "
            f"или {format_money(float(trip['balance_from']), trip['from_currency'])}.",
            MAIN_MENU,
        )

    def _balance(self, user_id: int) -> Reply:
        data = self.service.balance(user_id)
        if not data:
            return Reply(
                "Активного путешествия нет. Первое путешествие открывает кнопка «Новое путешествие».",
                MAIN_MENU,
            )
        trip = data["trip"]
        totals = data["totals"]
        lines = [
            f"Путешествие «{trip['title']}».",
            f"Курс — {rate_line(float(trip['rate']), trip['from_currency'], trip['to_currency'])}.",
            f"Остаток — {format_money(float(trip['balance_to']), trip['to_currency'])} "
            f"или {format_money(float(trip['balance_from']), trip['from_currency'])}.",
            f"Потрачено {format_money(float(totals['total_to']), trip['to_currency'])} "
            f"({format_money(float(totals['total_from']), trip['from_currency'])}), "
            f"{totals['count']} {plural(int(totals['count']), 'запись', 'записи', 'записей')}.",
        ]
        return Reply("\n".join(lines), MAIN_MENU)


    def _history(self, user_id: int, limit: int = 10) -> Reply:
        data = self.service.history(user_id, limit=limit)
        if not data:
            return Reply(
                "Активного путешествия нет. История появится после первого путешествия.",
                MAIN_MENU,
            )
        trip = data["trip"]
        expenses = data["expenses"]
        totals = data["totals"]
        if not expenses:
            return Reply(f"Расходов по путешествию «{trip['title']}» пока нет.", MAIN_MENU)
        lines = [f"История расходов, «{trip['title']}»."]
        for index, row in enumerate(expenses, 1):
            lines.append(
                f"{index}. {format_stamp(row['created_at'])} — "
                f"{format_money(float(row['amount_to']), trip['to_currency'])} = "
                f"{format_money(float(row['amount_from']), trip['from_currency'])}"
            )
        lines.append(
            f"Всего {totals['count']} "
            f"{plural(int(totals['count']), 'запись', 'записи', 'записей')} на "
            f"{format_money(float(totals['total_to']), trip['to_currency'])}."
        )

        return Reply("\n".join(lines), MAIN_MENU)

    def _trips(self, user_id: int) -> Reply:
        trips = self.service.tickets(user_id)
        if not trips:
            return Reply(
                "Путешествий пока нет. Первое путешествие открывает кнопка «Новое путешествие».",
                MAIN_MENU,
            )
        active = self.service.active_trip(user_id)
        active_id = int(active["id"]) if active else None
        lines = ["Мои путешествия."]
        buttons: list[tuple[Button, ...]] = []
        for index, trip in enumerate(trips, 1):
            mark = " — активное" if active_id == int(trip["id"]) else ""
            lines.append(
                f"{index}. {trip['title']}{mark}, остаток "
                f"{format_money(float(trip['balance_to']), trip['to_currency'])}"
            )
            buttons.append((Button(f"{index}. {short(trip['title'], 18)}", f"trip:{trip['id']}"),))
        buttons.append((MENU_BUTTON,))
        lines.append("Кнопка с номером переключает активное путешествие.")
        return Reply("\n".join(lines), tuple(buttons))

    def _switch(self, user_id: int, args: list[str]) -> Reply:
        if not args:
            return self._trips(user_id)
        try:
            trip = self.service.switch_trip(user_id, args[0])
        except WalletError as error:
            return Reply(str(error), MAIN_MENU)
        return self._balance_for(trip)

    def _set_rate(self, user_id: int, args: list[str]) -> Reply:
        if not args:
            try:
                trip = self.service.request_new_rate(user_id)
            except WalletError as error:
                return Reply(str(error), MAIN_MENU)
            return Reply(
                f"Текущий курс путешествия «{trip['title']}» — "
                f"{rate_line(float(trip['rate']), trip['from_currency'], trip['to_currency'])}.\n"
                f"Новый курс — сколько {trip['from_currency']} даёт 1 {trip['to_currency']}. "
                "Пример — /setrate 12"

            )
        return self._rate_value(user_id, args[0], command_style=True)

    def _new_rate(self, user_id: int, text: str) -> Reply:
        return self._rate_value(user_id, text, command_style=False)

    def _rate_value(self, user_id: int, text: str, *, command_style: bool) -> Reply:
        try:
            if command_style:
                self.service.reset_state(user_id)
                trip = self.service.change_rate(user_id, text)
            else:
                trip = self.service.submit_new_rate(user_id, text)
        except WalletError as error:
            return Reply(str(error), MAIN_MENU)
        return Reply(
            f"Курс обновлён — {rate_line(float(trip['rate']), trip['from_currency'], trip['to_currency'])}.\n"
            f"Остаток — {format_money(float(trip['balance_to']), trip['to_currency'])} "
            f"или {format_money(float(trip['balance_from']), trip['from_currency'])}.",
            MAIN_MENU,
        )

    def _trip_button(self, user_id: int, raw_id: str) -> Reply:
        if not raw_id.isdigit():
            return Reply("Кнопка путешествия не распознана.", MAIN_MENU)
        try:
            trip = self.service.switch_trip(user_id, int(raw_id))
        except WalletError as error:
            return Reply(str(error), MAIN_MENU)
        return self._balance_for(trip)

    def _balance_for(self, trip: dict) -> Reply:
        totals = self.service.db.expense_totals(int(trip["id"]))
        return Reply(
            f"Активное путешествие — «{trip['title']}».\n"
            f"Курс — {rate_line(float(trip['rate']), trip['from_currency'], trip['to_currency'])}.\n"
            f"Остаток — {format_money(float(trip['balance_to']), trip['to_currency'])} "
            f"или {format_money(float(trip['balance_from']), trip['from_currency'])}.\n"
            f"Потрачено {format_money(float(totals['total_to']), trip['to_currency'])} "
            f"({format_money(float(totals['total_from']), trip['from_currency'])}), "
            f"{totals['count']} {plural(int(totals['count']), 'запись', 'записи', 'записей')}.",
            MAIN_MENU,
        )






