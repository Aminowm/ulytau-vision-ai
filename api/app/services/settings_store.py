"""Версионированные настройки Y и P (PDF §6: задаются в настройках, а не в коде)."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..models import SettingsRecord, SettingsVersion, utcnow


class YellowSettings(BaseModel):
    threshold_s: int = Field(120, ge=1, le=86_400)  # N, PDF: 120 с на защите
    fix_window_s: int = Field(60, ge=1, le=86_400)  # время на устранение, PDF: 1 мин


class ParkingSettings(BaseModel):
    free_min: float = Field(15, ge=0, le=24 * 60)  # бесплатное время, PDF: 15 мин
    rate_kzt: int = Field(100, ge=0, le=1_000_000)  # за каждый полный/неполный час, PDF: 100 ₸
    time_scale: int = Field(1, ge=1, le=3600)  # ускорение для демо (PDF P §7), по умолчанию 1
    capacity: int | None = Field(None, ge=1, le=10_000)  # P1: оценка свободных мест


MODELS: dict[str, type[BaseModel]] = {"yellow": YellowSettings, "parking": ParkingSettings}


def get(db: Session, key: str, *, commit: bool = True) -> SettingsRecord:
    rec = db.get(SettingsRecord, key)
    if rec is None:
        value = MODELS[key]().model_dump()
        rec = SettingsRecord(key=key, value=value, version=1)
        db.add(rec)
        db.add(SettingsVersion(key=key, version=1, value=value))
        if commit:
            db.commit()
        else:
            db.flush()
    return rec


def put(db: Session, key: str, value: dict[str, Any], user_id: int | None) -> SettingsRecord:
    validated = MODELS[key](**value).model_dump()
    rec = get(db, key)
    if validated == rec.value:
        return rec
    rec.value = validated
    rec.version += 1
    rec.updated_at = utcnow()
    rec.updated_by = user_id
    db.add(SettingsVersion(key=key, version=rec.version, value=validated, created_by=user_id))
    db.commit()
    return rec


def get_version(db: Session, key: str, version: int) -> dict[str, Any] | None:
    v = db.get(SettingsVersion, (key, version))
    return v.value if v else None
