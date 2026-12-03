"""Конфигурация API. Все секреты — только из окружения / .env, не из БД и не из кода."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, Field

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="UV_", env_file=".env", extra="ignore")

    # Хранилище
    data_dir: Path = REPO_ROOT / "data"
    database_url: str = ""  # пусто → sqlite:///{data_dir}/ulytau.sqlite3

    # Веб
    public_base_url: str = "http://localhost:5173"  # для ссылок в письмах
    # None — автоматически: Secure, если UV_PUBLIC_BASE_URL начинается с https://; true/false — явно
    cookie_secure: bool | None = None
    session_ttl_hours: int = 12
    timezone: str = "Asia/Almaty"
    default_locale: str = "ru"
    serve_web_dist: bool = True
    # Интерактивная схема API (/api/docs, /api/openapi.json). Для онлайн-показа без прокси-фильтра — false.
    api_docs: bool = True
    # Режим интерфейса экземпляра: both — оба кейса; yellow / parking — отдельный стенд одного кейса.
    ui_module: Literal["both", "yellow", "parking"] = "both"
    # Имя cookie сессии: у двух экземпляров на одном хосте (разные порты) должны различаться —
    # браузер не разделяет cookie по порту.
    session_cookie: str = Field("uv_session", pattern=r"^[A-Za-z0-9_]{1,32}$")

    # Внутренний канал cv-worker → api
    worker_token: str = ""  # пусто → /internal/v1 отключён

    # SMTP (P0 внешний канал)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_starttls: bool = True
    smtp_ssl: bool = False
    smtp_timeout_s: float = 20.0
    # Пароль SMTP из файла (0600) — в окружении процесса остаётся только путь, не секрет
    smtp_password_file: str = ""
    # Разрешённые адреса получателей через запятую; пусто — без ограничения. Остальным письма не отправляются.
    smtp_allowed_recipients: str = ""  # сетевой таймаут SMTP: зависший сервер не блокирует очередь надолго
    delivery_poll_s: float = 2.0
    delivery_max_attempts: int = 5
    delivery_enabled: bool = True  # false: collect outbox for review without background sending
    delivery_not_before: AwareDatetime | None = None  # event time, not time of queue insertion
    delivery_camera_ids: str = ""  # optional exact camera allowlist for controlled acceptance

    # Хранение кадров: 0 — не удалять автоматически (решение владельца данных/УЦТ).
    # N > 0 — кадры старше N дней удаляются с диска раз в 6 ч (кроме непроверенных карточек «зафиксировано»).
    evidence_retention_days: int = 0
    # Письма по СИНТЕТИЧЕСКИМ/тестовым записям: по умолчанию не отправляются; true — отправляются с пометкой в теме и тексте
    deliver_synthetic: bool = False
    # Панель демонстрации (M19): JSON со списком разрешённых сценариев; пусто — панель без сценариев.
    # Письма по событиям камер этих сценариев не отправляются никогда.
    demo_scenarios: str = ""

    # Источники LIVE (шлюз MediaMTX на стенде): RTSP/RTSPS, HLS (.m3u8), iPhone (RTMP-публикация).
    # Адреса с паролями — только в data/live (0600), не в БД и не в ответах API.
    mediamtx_bin: str = str(Path.home() / "Projects/ulytau-tools/mediamtx-1.21.4/mediamtx")
    gateway_rtsp_port: int = 8554      # слушает только 127.0.0.1 (читает воркер)
    gateway_rtmp_port: int = 1935      # публикация iPhone: адрес текущей сети, только при источнике «iPhone»
    gateway_guard_port: int | None = None  # фильтр HLS (127.0.0.1); по умолчанию порт RTSP шлюза + 1
    # Защита от SSRF: частные сети (камеры в локальной сети) — по явному решению владельца сервера;
    # 127.0.0.0/8 — только для автотестов.
    sources_allow_private: bool = False
    sources_allow_loopback: bool = False

    # Начальный администратор (scripts/seed_admin)
    admin_username: str = "admin"
    admin_password: str = ""

    @property
    def db_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{self.data_dir / 'ulytau.sqlite3'}"

    @property
    def evidence_dir(self) -> Path:
        return self.data_dir / "evidence"

    @property
    def snapshot_dir(self) -> Path:
        return self.data_dir / "snapshots"

    @property
    def secure_cookies(self) -> bool:
        """За HTTPS cookie сессии всегда Secure: явный флаг или https-адрес публикации."""
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.public_base_url.lower().startswith("https://")

    def smtp_secret(self) -> str:
        if self.smtp_password_file:
            return Path(self.smtp_password_file).read_text(encoding="utf-8").strip("\r\n")
        return self.smtp_password

    def recipient_allowed(self, address: str) -> bool:
        allowed = {a.strip().lower() for a in self.smtp_allowed_recipients.split(",") if a.strip()}
        return not allowed or address.strip().lower() in allowed

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)


@lru_cache
def get_settings() -> Settings:
    return Settings()
