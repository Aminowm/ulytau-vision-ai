from __future__ import annotations

import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import serialize
from ..config import get_settings
from ..db import get_db
from ..errors import ApiError
from ..models import AuthSession, User
from ..security import authenticate, cookie_name, create_session, current_session

router = APIRouter(prefix="/auth", tags=["auth"])

# Простое ограничение перебора паролей: 10 неудачных попыток за 5 минут с одного IP+логина.
_FAILS: dict[str, deque[float]] = defaultdict(deque)
_WINDOW_S, _MAX_FAILS = 300, 10


_MAX_KEYS = 10_000  # верхняя граница памяти счётчика при переборе случайных логинов


def _prune(now: float) -> None:
    for k in [k for k, q in _FAILS.items() if not q or now - q[-1] > _WINDOW_S]:
        del _FAILS[k]
    while len(_FAILS) >= _MAX_KEYS:  # место для нового ключа; самые старые ключи (dict сохраняет порядок вставки)
        del _FAILS[next(iter(_FAILS))]


def _throttled(key: str) -> bool:
    now = time.monotonic()
    if len(_FAILS) > _MAX_KEYS // 2:
        _prune(now)
    q = _FAILS.get(key)
    if not q:
        return False
    while q and now - q[0] > _WINDOW_S:
        q.popleft()
    return len(q) >= _MAX_FAILS


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)
    locale: str | None = Field(None, pattern="^(ru|kk)$")


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    key = f"{request.client.host if request.client else '-'}:{body.username}"
    if _throttled(key):
        raise ApiError(429, "too_many_attempts")
    user = authenticate(db, body.username, body.password)
    if user is None:
        _FAILS[key].append(time.monotonic())
        raise ApiError(401, "bad_credentials")
    _FAILS.pop(key, None)
    if body.locale and body.locale != user.locale:
        user.locale = body.locale
        db.commit()
    token, sess = create_session(db, user)
    s = get_settings()
    response.set_cookie(
        cookie_name(),
        token,
        httponly=True,
        secure=s.secure_cookies,
        samesite="lax",
        max_age=s.session_ttl_hours * 3600,
        path="/",
    )
    return {"user": serialize.user(user), "csrf_token": sess.csrf_token}


@router.post("/logout")
def logout(response: Response, sess: AuthSession = Depends(current_session), db: Session = Depends(get_db)):
    obj = db.get(AuthSession, sess.id)
    if obj:
        db.delete(obj)
        db.commit()
    response.delete_cookie(cookie_name(), path="/")
    return {"ok": True}


@router.get("/me")
def me(sess: AuthSession = Depends(current_session)):
    return {"user": serialize.user(sess.user), "csrf_token": sess.csrf_token}


class LocaleIn(BaseModel):
    locale: str = Field(pattern="^(ru|kk)$")


@router.put("/me/locale")
def set_locale(body: LocaleIn, sess: AuthSession = Depends(current_session), db: Session = Depends(get_db)):
    u = db.get(User, sess.user_id)
    assert u is not None
    u.locale = body.locale
    db.commit()
    return {"user": serialize.user(u)}
