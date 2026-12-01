"""Pydantic-модели внутреннего контракта cv-worker → api (MASTER_PLAN §8.1, черновик v1).

Источник правды — contracts/events.schema.json, когда он будет согласован (пакет B).
До этого модели повторяют конверт из MASTER_PLAN §8.1 без расширений.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

EventType = Literal[
    "visit.entered",
    "visit.left",
    "yellow.detected",
    "yellow.resolved",
    "yellow.fixed",
    "parking.session_closed",
    "visit.uncertain",
    "plate.updated",
]

ID = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:\-]+$")


class Track(BaseModel):
    track_id: int | None = None
    bbox: list[float] | None = Field(None, min_length=4, max_length=4)


class Plate(BaseModel):
    status: Literal["read", "unreadable", "pending"]
    text: str | None = Field(None, max_length=32)
    raw: str | None = Field(None, max_length=64)
    confidence: float | None = Field(None, ge=0, le=1)
    votes: int | None = Field(None, ge=0)


class EvidenceRef(BaseModel):
    evidence_id: str = ID
    kind: Literal["frame", "plate_crop"]
    path: str = Field(min_length=1, max_length=512)
    sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    captured_at: AwareDatetime | None = None


class EventEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_: Literal["ulytau.event.v1"] = Field(alias="schema")
    event_id: str = ID
    type: EventType
    camera_id: str = ID
    camera_epoch: int = Field(ge=0)
    zone_id: str = ID
    zone_version: int = Field(ge=1)
    settings_version: int | None = Field(None, ge=1)
    visit_id: str = ID
    observed_at: AwareDatetime
    media_time_ms: int | None = None
    source_kind: Literal["live", "file"]
    time_scale: int = Field(1, ge=1, le=3600)
    # SYNTHETIC input declared by the operator (worker --synthetic): stored, shown and exported as such
    synthetic: bool = False
    track: Track | None = None
    plate: Plate | None = None
    evidence: list[EvidenceRef] = Field(default_factory=list, max_length=16)
    payload: dict[str, Any] = Field(default_factory=dict)


class EventBatch(BaseModel):
    events: list[dict[str, Any]] = Field(max_length=500)


class EventResult(BaseModel):
    event_id: str | None
    status: Literal["accepted", "duplicate", "rejected"]
    reason: str | None = None


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observation_id: str = ID
    camera_id: str = ID
    observed_at: AwareDatetime
    track_id: int | None = None
    visit_id: str | None = None
    plate: Plate
    evidence: list[EvidenceRef] = Field(default_factory=list, max_length=4)
    synthetic: bool = False


class ObservationBatch(BaseModel):
    observations: list[Observation] = Field(max_length=500)


class WorkerHealth(BaseModel):
    camera_id: str = ID
    camera_epoch: int = Field(ge=0)
    status: Literal["online", "degraded", "offline"] = "online"
    fps: float | None = None
    lag_ms: int | None = None
    gaps: int | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    reported_at: datetime | None = None
