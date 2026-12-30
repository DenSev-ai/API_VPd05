"""Телеграм-обёртка диалога кошелька на pyTelegramBotAPI.

Транспорт живёт отдельно от сценариев. Любой шаг диалога приходит из WalletBot,
а этот модуль превращает Reply в сообщение с inline-клавиатурой.
"""
from __future__ import annotations

import argparse
import logging
import sys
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


def build_markup(reply: Reply) -> types.InlineKeyboardMarkup | None:
    """Inline-клавиатура из рядов кнопок ответа."""
    if not reply.buttons:
        return None
    markup = types.InlineKeyboardMarkup()
    for row in reply.buttons:
        markup.row(*[types.InlineKeyboardButton(text=button.text, callback_data=button.data)
                     for button in row])
    return markup


def build_bot(token: str, wallet: WalletBot) -> telebot.TeleBot:
    """Собрать бота и зарегистрировать обработчики."""
    bot = telebot.TeleBot(token, parse_mode=None)

    def answer(chat_id: int, reply: Reply) -> None:
        bot.send_message(chat_id, reply.text, reply_markup=build_markup(reply))

    @bot.message_handler(content_types=["text"])
    def on_text(message: types.Message) -> None:
        user_id = int(message.from_user.id)
        try:
            reply = wallet.handle_message(user_id, message.text or "")
        except WalletError as error:
            LOGGER.warning("шаг диалога не выполнен: %s", error)
            reply = Reply(f"Шаг не выполнен. Причина: {error}")
        answer(int(message.chat.id), reply)

    @bot.callback_query_handler(func=lambda call: True)
    def on_callback(call: types.CallbackQuery) -> None:
        user_id = int(call.from_user.id)
        try:
            reply = wallet.handle_callback(user_id, call.data or "")
        except WalletError as error:
            LOGGER.warning("кнопка не обработана: %s", error)
            reply = Reply(f"Кнопка не сработала. Причина: {error}")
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
    bot = build_bot(settings.telegram_bot_token, wallet)

    print(f"База данных: {db_path}")
    print(f"Источник курсов: {describe_rates(rates)}")
    print("Бот запущен, ожидаю сообщения в Telegram. Остановка — Ctrl+C.")
    LOGGER.info("старт опроса Telegram")

    try:
        bot.infinity_polling(skip_pending=True, timeout=args.polling_timeout)
    except KeyboardInterrupt:
        print("Остановлено вручную.")
    except telebot.apihelper.ApiTelegramException as error:
        print(f"Telegram отклонил запрос. Причина: {error}")
        return 1
    finally:
        service.close()
        LOGGER.info("опрос остановлен")
    return 0
