"""SQLite-хранилище пользователей, путешествий, балансов и расходов.

Модуль повторяет схему из урока (database.py) и хранит состояние диалога,
чтобы шаги создания путешествия переживали перезапуск бота.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from exceptions import DatabaseError
from utils import now_stamp

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id       INTEGER PRIMARY KEY,
    home_country  TEXT,
    home_currency TEXT,
    active_trip_id INTEGER,
    state         TEXT NOT NULL DEFAULT 'IDLE',
    payload       TEXT,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trips (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    title         TEXT NOT NULL,
    from_country  TEXT NOT NULL,
    from_currency TEXT NOT NULL,
    to_country    TEXT NOT NULL,
    to_currency   TEXT NOT NULL,
    rate          REAL NOT NULL,
    rate_source   TEXT NOT NULL DEFAULT 'api',
    balance_from  REAL NOT NULL,
    balance_to    REAL NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS expenses (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id     INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    amount_to   REAL NOT NULL,
    amount_from REAL NOT NULL,
    rate        REAL NOT NULL,
    note        TEXT,
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_trips_user ON trips(user_id);
CREATE INDEX IF NOT EXISTS idx_expenses_trip ON expenses(trip_id);
"""

EDITABLE_TRIP_FIELDS = frozenset({"rate", "rate_source", "balance_from", "balance_to"})


class TravelDatabase:
    """Операции чтения и записи поверх одного файла SQLite."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        try:
            connection = sqlite3.connect(self.path, timeout=10)
        except sqlite3.Error as error:
            raise DatabaseError(f"база {self.path} не открыта. Причина: {error}") from error
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def initialize(self) -> None:
        """Создать таблицы и индексы, повторный вызов безопасен."""
        try:
            with closing(self._connect()) as connection:
                connection.executescript(SCHEMA)
                connection.commit()
        except sqlite3.Error as error:
            raise DatabaseError(f"схема базы не создана. Причина: {error}") from error

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any]:
        return dict(row) if row is not None else {}

    def touch_user(self, user_id: int) -> None:
        """Завести запись пользователя, если её ещё нет."""
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT OR IGNORE INTO users (user_id, state, created_at) VALUES (?, 'IDLE', ?)",
                (int(user_id), now_stamp()),
            )

    def get_user(self, user_id: int) -> dict[str, Any]:
        """Все поля пользователя или пустой словарь."""
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM users WHERE user_id = ?", (int(user_id),)
            ).fetchone()
        return self._row(row)

    def set_home(self, user_id: int, country: str, currency: str) -> None:
        """Запомнить домашнюю страну и валюту пользователя."""
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "UPDATE users SET home_country = ?, home_currency = ? WHERE user_id = ?",
                (country, currency, int(user_id)),
            )

    def set_state(self, user_id: int, state: str, payload: dict[str, Any] | None = None) -> None:
        """Сохранить шаг диалога и его данные."""
        raw = json.dumps(payload, ensure_ascii=False) if payload else None
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "UPDATE users SET state = ?, payload = ? WHERE user_id = ?",
                (state, raw, int(user_id)),
            )

    def get_state(self, user_id: int) -> tuple[str, dict[str, Any]]:
        """Шаг диалога и данные шага."""
        user = self.get_user(user_id)
        raw = user.get("payload") or ""
        payload: dict[str, Any] = {}
        if raw:
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = {}
        return (user.get("state") or "IDLE"), payload

    def create_trip(self, user_id: int, *, title: str, from_country: str,
                    from_currency: str, to_country: str, to_currency: str,
                    rate: float, rate_source: str, balance_from: float,
                    balance_to: float) -> int:
        """Добавить путешествие и сделать его активным."""
        self.touch_user(user_id)
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                "INSERT INTO trips (user_id, title, from_country, from_currency, to_country,"
                " to_currency, rate, rate_source, balance_from, balance_to, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (int(user_id), title, from_country, from_currency, to_country, to_currency,
                 float(rate), rate_source, float(balance_from), float(balance_to), now_stamp()),
            )
            trip_id = int(cursor.lastrowid)
            connection.execute(
                "UPDATE users SET active_trip_id = ? WHERE user_id = ?", (trip_id, int(user_id))
            )
        return trip_id

    def get_trip(self, trip_id: int) -> dict[str, Any]:
        """Путешествие по идентификатору."""
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT * FROM trips WHERE id = ?", (int(trip_id),)).fetchone()
        return self._row(row)

    def list_trips(self, user_id: int) -> list[dict[str, Any]]:
        """Все путешествия пользователя в порядке создания."""
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM trips WHERE user_id = ? ORDER BY id", (int(user_id),)
            ).fetchall()
        return [dict(row) for row in rows]

    def active_trip(self, user_id: int) -> dict[str, Any]:
        """Активное путешествие пользователя или пустой словарь."""
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT t.* FROM trips t JOIN users u ON u.active_trip_id = t.id"
                " WHERE u.user_id = ?",
                (int(user_id),),
            ).fetchone()
        return self._row(row)

    def set_active_trip(self, user_id: int, trip_id: int) -> None:
        """Переключить активное путешествие."""
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "UPDATE users SET active_trip_id = ? WHERE user_id = ?", (int(trip_id), int(user_id))
            )

    def update_trip(self, trip_id: int, **fields: Any) -> None:
        """Обновить курс или баланс путешествия."""
        unknown = set(fields) - EDITABLE_TRIP_FIELDS
        if unknown:
            raise DatabaseError(f"поля {sorted(unknown)} не обновляются в таблице trips")
        if not fields:
            return
        assignments = ", ".join(f"{name} = ?" for name in fields)
        values = list(fields.values()) + [int(trip_id)]
        with closing(self._connect()) as connection, connection:
            connection.execute(f"UPDATE trips SET {assignments} WHERE id = ?", tuple(values))

    def add_expense(self, trip_id: int, *, amount_to: float, amount_from: float,
                    rate: float, note: str = "") -> int:
        """Записать расход в валюте страны пребывания."""
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                "INSERT INTO expenses (trip_id, amount_to, amount_from, rate, note, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (int(trip_id), float(amount_to), float(amount_from), float(rate),
                 note or "", now_stamp()),
            )
            return int(cursor.lastrowid)

    def list_expenses(self, trip_id: int, limit: int = 10) -> list[dict[str, Any]]:
        """Последние расходы путешествия, новые сверху."""
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM expenses WHERE trip_id = ? ORDER BY id DESC LIMIT ?",
                (int(trip_id), int(limit)),
            ).fetchall()
        return [dict(row) for row in rows]

    def expense_totals(self, trip_id: int) -> dict[str, Any]:
        """Сумма расходов в обеих валютах и их количество."""
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS count, COALESCE(SUM(amount_to), 0) AS total_to,"
                " COALESCE(SUM(amount_from), 0) AS total_from"
                " FROM expenses WHERE trip_id = ?",
                (int(trip_id),),
            ).fetchone()
        data = self._row(row)
        return {
            "count": int(data.get("count") or 0),
            "total_to": float(data.get("total_to") or 0.0),
            "total_from": float(data.get("total_from") or 0.0),
        }

    def delete_user_data(self, user_id: int) -> None:
        """Удалить пользователя вместе с путешествиями и расходами."""
        with closing(self._connect()) as connection, connection:
            connection.execute("UPDATE users SET active_trip_id = NULL WHERE user_id = ?",
                               (int(user_id),))
            connection.execute("DELETE FROM users WHERE user_id = ?", (int(user_id),))

    def counts(self) -> dict[str, int]:
        """Количество записей в каждой таблице."""
        result: dict[str, int] = {}
        with closing(self._connect()) as connection:
            for table in ("users", "trips", "expenses"):
                row = connection.execute(f"SELECT COUNT(*) AS total FROM {table}").fetchone()
                result[table] = int(row["total"])
        return result

    def dump(self) -> dict[str, list[dict[str, Any]]]:
        """Содержимое всех таблиц для отчёта о базе."""
        snapshot: dict[str, list[dict[str, Any]]] = {}
        with closing(self._connect()) as connection:
            for table in ("users", "trips", "expenses"):
                rows = connection.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
                snapshot[table] = [dict(row) for row in rows]
        return snapshot


