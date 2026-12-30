"""Настройка консоли проекта.

При перенаправлении stdout в файл Python берёт кодировку локали, и кириллица
превращается в знаки вопроса. Функция setup() один раз за процесс переключает
перенаправленные stdout и stderr на UTF-8.
"""
from __future__ import annotations

import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

_configured = False


def setup() -> None:
    """Переключить перенаправленные stdout и stderr на UTF-8."""
    global _configured
    if _configured:
        return
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty() and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    _configured = True


class _Tee:
    """Поток, который пишет и в консоль, и в файл."""

    def __init__(self, stream, handle) -> None:
        self._stream = stream
        self._handle = handle

    def write(self, text: str) -> int:
        self._stream.write(text)
        self._handle.write(text)
        return len(text)

    def flush(self) -> None:
        self._stream.flush()
        self._handle.flush()

    def isatty(self) -> bool:
        return False

    def reconfigure(self, **kwargs: object) -> None:
        """Совместимость с настройкой кодировки, менять нечего."""


@contextmanager
def saved_output(path: str | Path) -> Iterator[Path]:
    """Дублировать stdout в файл UTF-8, чтобы прогон сохранился без искажений."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle = open(target, "w", encoding="utf-8")
    original = sys.stdout
    sys.stdout = _Tee(original, handle)  # type: ignore[assignment]
    try:
        yield target
    finally:
        sys.stdout = original
        handle.close()

