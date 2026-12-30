"""Точка входа бота: python main.py.

Запуск читает .env, собирает источник курсов, открывает базу и включает опрос
Telegram. Консольные проверки клиента курсов живут в cli.py.
"""
from bot import main

if __name__ == "__main__":
    raise SystemExit(main())
