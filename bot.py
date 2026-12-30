"""Телеграм-обёртка диалога кошелька на pyTelegramBotAPI.

Транспорт живёт отдельно от сценариев. Любой шаг диалога приходит из WalletBot,
а этот модуль превращает Reply в сообщение с inline-клавиатурой.
"""
from __future__ import annotations

import argparse
import logging
import sys
import threading
import time
from pathlib import Path
from typing import Sequence


import telebot
from telebot import types

from bot_core import Reply, WalletBot
from config import load_settings
from console import setup as setup_console
from database import TravelDatabase
from exceptions import ConfigError, WalletError
from rates import describe_rates, make_rates
from travel_service import TravelService

LOGGER = logging.getLogger("travel_wallet")


class Activity:
    """Отметка последнего сообщения, по ней бот останавливается сам."""

    def __init__(self) -> None:
        self._last = time.monotonic()

    def touch(self) -> None:
        """Запомнить момент активности."""
        self._last = time.monotonic()

    def idle_seconds(self) -> float:
        """Сколько секунд прошло с последнего сообщения."""
        return time.monotonic() - self._last



def build_markup(reply: Reply) -> types.InlineKeyboardMarkup | None:
    """Inline-клавиатура из рядов кнопок ответа."""
    if not reply.buttons:
        return None
    markup = types.InlineKeyboardMarkup()
    for row in reply.buttons:
        markup.row(*[types.InlineKeyboardButton(text=button.text, callback_data=button.data)
                     for button in row])
    return markup


def build_bot(token: str, wallet: WalletBot, activity: Activity | None = None) -> telebot.TeleBot:
    """Собрать бота и зарегистрировать обработчики."""
    bot = telebot.TeleBot(token, parse_mode=None)

    def answer(chat_id: int, reply: Reply) -> None:
        bot.send_message(chat_id, reply.text, reply_markup=build_markup(reply))

    @bot.message_handler(content_types=["text"])
    def on_text(message: types.Message) -> None:
        user_id = int(message.from_user.id)
        if activity is not None:
            activity.touch()
        LOGGER.info("текст от %s: %r", user_id, (message.text or "")[:40])
        try:
            reply = wallet.handle_message(user_id, message.text or "")
        except WalletError as error:
            LOGGER.warning("шаг диалога не выполнен: %s", error)
            reply = Reply(f"Шаг не выполнен. Причина: {error}")
        LOGGER.info("сообщение от %s обработано, ответ %s знаков", user_id, len(reply.text))
        answer(int(message.chat.id), reply)


    @bot.callback_query_handler(func=lambda call: True)
    def on_callback(call: types.CallbackQuery) -> None:
        user_id = int(call.from_user.id)
        if activity is not None:
            activity.touch()
        try:
            reply = wallet.handle_callback(user_id, call.data or "")
        except WalletError as error:
            LOGGER.warning("кнопка не обработана: %s", error)
            reply = Reply(f"Кнопка не сработала. Причина: {error}")
        LOGGER.info("кнопка %s от %s обработана", call.data, user_id)
        try:
            bot.answer_callback_query(call.id)
        except telebot.apihelper.ApiTelegramException:
            LOGGER.debug("ответ на callback не доставлен")
        if call.message is not None:
            answer(int(call.message.chat.id), reply)

    return bot



def _configure_logging(log_file: str) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if log_file:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=handlers, force=True)


def _stop_reason(activity: Activity, args: argparse.Namespace, started: float) -> str:
    """Проверить условия остановки опроса."""
    if args.stop_file and Path(args.stop_file).exists():
        return "файл остановки"
    if args.run_seconds and time.monotonic() - started >= args.run_seconds:
        return "таймер работы"
    if args.idle_stop and activity.idle_seconds() >= args.idle_stop:
        return "тишина в чате"
    return ""


def _poll_with_limits(bot: telebot.TeleBot, activity: Activity, args: argparse.Namespace) -> None:
    """Опрос Telegram с остановкой по таймеру или файлу-флагу."""
    worker = threading.Thread(
        target=bot.infinity_polling,
        kwargs={"skip_pending": False, "timeout": args.polling_timeout},
        daemon=True,
    )
    worker.start()
    started = time.monotonic()
    while not _stop_reason(activity, args, started):
        time.sleep(0.5)
    bot.stop_polling()
    worker.join(timeout=10)
    print(f"Опрос остановлен, время работы {time.monotonic() - started:.0f} с.")


def _short_poll(bot: telebot.TeleBot, activity: Activity, args: argparse.Namespace) -> None:
    """Опрос короткими запросами, устойчивый к обрывам соединения.

    Длинный опрос держит соединение открытым, и часть сетей рвёт его. Короткий
    запрос раз в секунду переживает обрыв и повторяет попытку.
    """
    offset: int | None = None
    started = time.monotonic()
    last_beat = started
    polls = 0
    errors = 0
    while True:
        reason = _stop_reason(activity, args, started)
        if reason:
            print(f"Причина остановки — {reason}.")
            break
        try:
            updates = bot.get_updates(offset=offset, limit=20, timeout=1,
                                      long_polling_timeout=10)
        except Exception as error:  # сеть или Telegram недоступны
            errors += 1
            LOGGER.warning("опрос прерван, %s, повтор через 2 с", type(error).__name__)
            time.sleep(2)
            continue
        polls += 1
        if updates:
            offset = updates[-1].update_id + 1
            for update in updates:
                kind = ("кнопка" if update.callback_query
                        else "сообщение" if update.message else "другое")
                LOGGER.info("обновление %s, тип %s", update.update_id, kind)
            bot.process_new_updates(updates)
        else:
            time.sleep(1)

        if time.monotonic() - last_beat >= 60:
            last_beat = time.monotonic()
            LOGGER.info("опрос активен, запросов %s, обрывов %s", polls, errors)

    print(f"Опрос остановлен, обрывов соединения {errors}, "
          f"время работы {time.monotonic() - started:.0f} с.")




def main(argv: Sequence[str] | None = None) -> int:
    """Запуск бота: python main.py [--offline] [--db путь] [--log-file путь]."""
    setup_console()
    parser = argparse.ArgumentParser(
        prog="main.py", description="Финансовый помощник путешественника в Telegram")
    parser.add_argument("--offline", action="store_true",
                        help="курсы берутся из снимка docs/rates_fixture.json")
    parser.add_argument("--db", default="", help="путь к файлу SQLite")
    parser.add_argument("--log-file", default="", help="файл журнала работы бота")
    parser.add_argument("--polling-timeout", type=int, default=30,
                        help="таймаут длинного опроса Telegram в секундах")
    parser.add_argument("--idle-stop", type=int, default=0,
                        help="остановиться после N секунд без сообщений")
    parser.add_argument("--run-seconds", type=int, default=0,
                        help="остановиться через N секунд работы")
    parser.add_argument("--stop-file", default="",
                        help="остановиться, когда появится файл-флаг")
    parser.add_argument("--short-poll", action="store_true",
                        help="опрос короткими запросами вместо длинного")



    args = parser.parse_args(list(argv) if argv is not None else None)

    _configure_logging(args.log_file or load_settings().log_file)

    try:
        settings = load_settings(require_telegram=True)
    except ConfigError as error:
        print(f"Бот не запущен. Причина: {error}")
        return 1

    try:
        rates = make_rates(settings, offline=args.offline)
    except ConfigError as error:
        print(f"Бот не запущен. Причина: {error}")
        return 1

    db_path = args.db or str(settings.db_path)
    try:
        database = TravelDatabase(db_path)
    except WalletError as error:
        print(f"База не открыта. Причина: {error}")
        return 1

    service = TravelService(database, rates)
    wallet = WalletBot(service)
    activity = Activity()
    bot = build_bot(settings.telegram_bot_token, wallet, activity)

    print(f"База данных: {db_path}")
    print(f"Источник курсов: {describe_rates(rates)}")
    print("Бот запущен, ожидаю сообщения в Telegram. Остановка — Ctrl+C.")
    LOGGER.info("старт опроса Telegram")

    try:
        if args.short_poll:
            _short_poll(bot, activity, args)
        elif args.idle_stop or args.run_seconds or args.stop_file:
            _poll_with_limits(bot, activity, args)
        else:
            bot.infinity_polling(skip_pending=False, timeout=args.polling_timeout)


    except KeyboardInterrupt:
        print("Остановлено вручную.")
    except telebot.apihelper.ApiTelegramException as error:
        print(f"Telegram отклонил запрос. Причина: {error}")
        return 1
    finally:
        service.close()
        LOGGER.info("опрос остановлен")
    return 0

