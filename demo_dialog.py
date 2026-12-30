"""Офлайн-прогон диалога кошелька без Telegram и без сети.

Сценарий проходит через те же обработчики, что и живой бот, и складывает
расшифровку в docs/bot_dialog_demo.txt, а содержимое базы — в
docs/database_dump.txt.
"""
from __future__ import annotations

import argparse
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from bot_core import Reply, WalletBot
from config import PROJECT_DIR, load_settings
from console import setup as setup_console
from database import TravelDatabase
from exceptions import WalletError
from offline_rates import FixtureRates
from travel_service import TravelService

USER = 700000001
SECOND_USER = 700000002

SCRIPT: tuple[tuple[str, int, str], ...] = (
    ("message", USER, "/start"),
    ("callback", USER, "menu:new"),
    ("message", USER, "Россия"),
    ("message", USER, "Китай"),
    ("callback", USER, "rate:yes"),
    ("message", USER, "4000"),
    ("message", USER, "50"),
    ("callback", USER, "exp:yes"),
    ("message", USER, "20"),
    ("callback", USER, "exp:no"),
    ("message", USER, "1200"),
    ("message", USER, "/balance"),
    ("message", USER, "/history"),
    ("message", USER, "/newtrip"),
    ("message", USER, "Россия"),
    ("message", USER, "Италия"),
    ("callback", USER, "rate:no"),
    ("message", USER, "95"),
    ("message", USER, "200000"),
    ("message", USER, "/switch"),
    ("callback", USER, "trip:1"),
    ("message", USER, "/setrate 12"),
    ("message", USER, "/balance"),
    ("message", USER, "абв"),
    ("message", USER, "/nonsense"),
    ("message", SECOND_USER, "/start"),
    ("message", SECOND_USER, "/balance"),
)


class Transcript:
    """Расшифровка диалога с выводом на экран и в файл."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.labels: dict[str, str] = {}

    def write(self, text: str = "") -> None:
        self.lines.append(text)
        print(text)

    def user(self, user_id: int, text: str) -> None:
        self.write(f"Пользователь {user_id}: {text}")

    def press(self, user_id: int, data: str) -> None:
        label = self.labels.get(data, data)
        self.write(f"Пользователь {user_id} нажал кнопку «{label}» ({data})")

    def bot(self, reply: Reply) -> None:
        for index, line in enumerate(reply.text.splitlines() or [""]):
            if not line:
                self.write("")
                continue
            self.write(("Бот: " if index == 0 else "     ") + line)

        for row in reply.buttons:
            self.write("     Кнопки: " + " | ".join(f"{item.text} → {item.data}" for item in row))
        for row in reply.buttons:
            for item in row:
                self.labels[item.data] = item.text
        self.write("")

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(self.lines) + "\n", encoding="utf-8")


def run_script(wallet: WalletBot, transcript: Transcript) -> None:
    """Пройти сценарий шаг за шагом."""
    for kind, user_id, value in SCRIPT:
        if kind == "message":
            transcript.user(user_id, value)
            reply = wallet.handle_message(user_id, value)
        else:
            transcript.press(user_id, value)
            reply = wallet.handle_callback(user_id, value)
        transcript.bot(reply)


def dump_text(database: TravelDatabase) -> str:
    """Содержимое базы в текстовом виде."""
    snapshot = database.dump()
    lines = [f"Снимок базы {database.path}", ""]
    for table, rows in snapshot.items():
        lines.append(f"[{table}] строк {len(rows)}")
        for row in rows:
            lines.append("  " + "; ".join(f"{name}={value}" for name, value in row.items()))
        lines.append("")
    return "\n".join(lines)


def build_rates(settings: Any, *, live: bool) -> Any:
    """Источник курсов для прогона: снимок по умолчанию, живой API по флагу."""
    if not live:
        return FixtureRates(settings.fixture_path)
    from rates import make_rates

    return make_rates(settings, offline=False, allow_fixture=False)


def main(argv: Sequence[str] | None = None) -> int:
    """Запуск офлайн-прогона диалога."""
    setup_console()
    parser = argparse.ArgumentParser(
        prog="demo_dialog.py", description="Прогон диалога кошелька без Telegram")
    parser.add_argument("--out", default=str(PROJECT_DIR / "docs" / "bot_dialog_demo.txt"),
                        help="файл расшифровки диалога")
    parser.add_argument("--dump", default=str(PROJECT_DIR / "docs" / "database_dump.txt"),
                        help="файл снимка базы")
    parser.add_argument("--db", default="", help="файл базы, по умолчанию временный")
    parser.add_argument("--live", action="store_true",
                        help="курсы из живого exchangerate.host, нужен ключ в .env")
    args = parser.parse_args(list(argv) if argv is not None else None)

    temp_dir: tempfile.TemporaryDirectory[str] | None = None
    service: TravelService | None = None
    try:
        settings = load_settings()
        rates = build_rates(settings, live=args.live)
        if args.db:
            db_path = Path(args.db)
        else:
            temp_dir = tempfile.TemporaryDirectory()
            db_path = Path(temp_dir.name) / "dialog_demo.db"
        database = TravelDatabase(db_path)
        service = TravelService(database, rates)
        wallet = WalletBot(service)

        transcript = Transcript()
        transcript.write("Прогон диалога кошелька путешественника без Telegram.")
        transcript.write(f"Дата прогона — {datetime.now().strftime('%d.%m.%Y %H:%M')}")
        describe = getattr(rates, "describe", None)
        transcript.write("Источник курсов — "
                         + (describe() if callable(describe)
                            else "живой exchangerate.host"))
        transcript.write(f"Файл базы — {db_path}")
        transcript.write("")
        run_script(wallet, transcript)

        out_path = Path(args.out)
        transcript.save(out_path)
        dump_path = Path(args.dump)
        dump_path.parent.mkdir(parents=True, exist_ok=True)
        dump_path.write_text(dump_text(database) + "\n", encoding="utf-8")
        print(f"Расшифровка диалога сохранена: {out_path}")
        print(f"Снимок базы сохранён: {dump_path}")
        return 0
    except WalletError as error:
        print(f"Прогон не выполнен. Причина: {error}")
        return 1
    finally:
        if service is not None:
            service.close()
        if temp_dir is not None:
            temp_dir.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())

