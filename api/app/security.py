"""Пароли (Argon2id), сессии в HttpOnly cookie, CSRF (заголовок X-CSRF-Token), проверка ролей."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, Request
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .errors import ApiError
from .models import AuthSession, User, utcnow

SESSION_COOKIE = "uv_session"  # по умолчанию; фактическое имя — cookie_name()


def cookie_name() -> str:
    return get_settings().session_cookie
CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

_ph = PasswordHasher()  # argon2id по умолчанию


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


# Хеш-заглушка, чтобы время ответа при неизвестном логине совпадало с неверным паролем.
_DUMMY_HASH = _ph.hash(secrets.token_hex(16))


def _token_id(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db: Session, user: User) -> tuple[str, AuthSession]:
    token = secrets.token_urlsafe(32)
    sess = AuthSession(
        id=_token_id(token),
        user_id=user.id,
        csrf_token=secrets.token_urlsafe(24),
        expires_at=utcnow() + timedelta(hours=get_settings().session_ttl_hours),
    )
    db.add(sess)
    db.commit()
    return token, sess


def authenticate(db: Session, username: str, password: str) -> User | None:
    user = db.query(User).filter(User.username == username).one_or_none()
    if user is None or not user.is_active:
        verify_password(_DUMMY_HASH, password)
        return None
    if not verify_password(user.password_hash, password):
        return None
    if _ph.check_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
        db.commit()
    return user


def current_session(request: Request, db: Session = Depends(get_db)) -> AuthSession:
    token = request.cookies.get(cookie_name())
    if not token:
        raise ApiError(401, "unauthorized")
    sess = db.get(AuthSession, _token_id(token))
    if sess is None or sess.expires_at < utcnow() or not sess.user.is_active:
        raise ApiError(401, "unauthorized")
    if request.method not in SAFE_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(sent, sess.csrf_token):
            raise ApiError(403, "csrf")
    return sess


def current_user(sess: AuthSession = Depends(current_session)) -> User:
    return sess.user


def require_roles(*roles: str):
    allowed = set(roles)

    def dep(user: User = Depends(current_user)) -> User:
        if user.role not in allowed:
            raise ApiError(403, "forbidden")
        return user

    return dep


# Сокращения для маршрутов
ADMIN = require_roles("admin")
STAFF = require_roles("admin", "operator", "presenter")  # оператор, администратор, ведущий показа (чтение)
VIEW_YELLOW = require_roles("admin", "operator", "inspector", "presenter")
DEMO = require_roles("admin", "presenter")  # управление демонстрацией только своего стенда
ANY_USER = current_user
