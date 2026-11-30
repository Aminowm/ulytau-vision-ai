"""Нормализация ГРНЗ для поиска: латиница, верхний регистр, без пробелов и дефисов.

Это не валидатор формата РК (он в cv/plate/kz_format, Codex) — только ключ поиска,
чтобы оператор мог ввести номер кириллицей или с пробелами.
"""
from __future__ import annotations

import re

_CYR_TO_LAT = str.maketrans(
    {
        "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O",
        "Р": "P", "С": "C", "Т": "T", "Х": "X", "У": "Y", "І": "I", "Ү": "Y",
    }
)
_STRIP = re.compile(r"[\s\-_.·]+")


def normalize_plate(text: str | None) -> str | None:
    if text is None:
        return None
    s = _STRIP.sub("", text.upper()).translate(_CYR_TO_LAT)
    return s or None
