"""Контрольный пересчёт суммы на стороне API (MASTER_PLAN §8.1: API отклоняет событие при расхождении).

Формула — MASTER_PLAN §5.3 / ARCHITECTURE.md (Smart Parking):
    D = exit_ms − entry_ms;  B = max(0, D − F);  amount = 0 если B == 0, иначе R × ceil(B / 3 600 000)
Без промежуточного округления длительности.

Каноническая реализация — domain/tariff.py (Codex). Когда её сигнатура будет опубликована
в contracts/, эта функция будет заменена вызовом domain.tariff (см. внутреннюю документацию). Тесты обеих
реализаций идут по одной таблице из PDF.
"""
from __future__ import annotations

from dataclasses import dataclass

HOUR_MS = 3_600_000


@dataclass(frozen=True)
class TariffResult:
    duration_ms: int
    paid_ms: int
    amount_kzt: int


def compute(duration_ms: int, free_ms: int, rate_kzt: int) -> TariffResult:
    if duration_ms < 0:
        raise ValueError("negative_duration")
    paid = max(0, duration_ms - free_ms)
    amount = 0 if paid == 0 else rate_kzt * (-(-paid // HOUR_MS))  # ceil без float
    return TariffResult(duration_ms=duration_ms, paid_ms=paid, amount_kzt=amount)
