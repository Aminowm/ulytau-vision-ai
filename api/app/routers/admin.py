"""Настройки Y/P, получатели оповещений, пользователи."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from .. import serialize
from ..db import get_db
from ..errors import ApiError
from ..models import ROLES, AuditLog, AuthSession, Recipient, User
from ..security import ADMIN, hash_password, require_roles, current_session
from ..services import settings_store

router = APIRouter(tags=["admin"])

READ_SETTINGS = require_roles("admin", "operator", "inspector", "presenter")


def _settings_out(rec) -> dict:
    return {"value": rec.value, "version": rec.version, "updated_at": serialize.iso(rec.updated_at)}


@router.get("/settings/{key}")
def get_settings_(key: Literal["yellow", "parking"], db: Session = Depends(get_db), _u: User = Depends(READ_SETTINGS)):
    return _settings_out(settings_store.get(db, key))


@router.put("/settings/{key}")
def put_settings(
    key: Literal["yellow", "parking"], body: dict, db: Session = Depends(get_db), user: User = Depends(ADMIN)
):
    try:
        rec = settings_store.put(db, key, body, user.id)
    except ValueError as e:  # pydantic.ValidationError — подкласс ValueError
        raise ApiError(422, "validation", "errors.validation", str(e)[:500]) from e
    db.add(AuditLog(user_id=user.id, action=f"settings.{key}", object_type="settings", object_id=key,
                    details={"version": rec.version, "value": rec.value}))
    db.commit()
    return _settings_out(rec)


# ───────────────────────── Получатели ─────────────────────────


class RecipientIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    module: Literal["yellow", "parking"]
    channel: Literal["email"] = "email"  # Telegram — P1
    address: EmailStr
    locale: Literal["ru", "kk"] = "ru"
    user_id: int | None = None
    is_active: bool = True


@router.get("/recipients")
def list_recipients(db: Session = Depends(get_db), _u: User = Depends(ADMIN)):
    return {"items": [serialize.recipient(r) for r in db.query(Recipient).order_by(Recipient.id)]}


def _check_user_link(db: Session, body: RecipientIn) -> None:
    if body.user_id is None:
        return
    u = db.get(User, body.user_id)
    if u is None or u.role != "recipient" or body.module != "parking":
        raise ApiError(422, "recipient_user_invalid")


@router.post("/recipients", status_code=201)
def create_recipient(body: RecipientIn, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    _check_user_link(db, body)
    r = Recipient(**body.model_dump())
    db.add(r)
    db.flush()
    db.add(AuditLog(user_id=user.id, action="recipient.create", object_type="recipient", object_id=str(r.id)))
    db.commit()
    return serialize.recipient(r)


@router.patch("/recipients/{rid}")
def patch_recipient(rid: int, body: RecipientIn, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    r = db.get(Recipient, rid)
    if r is None:
        raise ApiError(404, "not_found")
    _check_user_link(db, body)
    for k, v in body.model_dump().items():
        setattr(r, k, v)
    db.add(AuditLog(user_id=user.id, action="recipient.update", object_type="recipient", object_id=str(r.id)))
    db.commit()
    return serialize.recipient(r)


@router.delete("/recipients/{rid}")
def delete_recipient(rid: int, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    r = db.get(Recipient, rid)
    if r is None:
        raise ApiError(404, "not_found")
    # Мягко: история доставок ссылается на получателя
    r.is_active = False
    db.add(AuditLog(user_id=user.id, action="recipient.disable", object_type="recipient", object_id=str(r.id)))
    db.commit()
    return {"ok": True}


# ───────────────────────── Пользователи ─────────────────────────


class UserIn(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_.\-]+$")
    password: str = Field(min_length=10, max_length=256)
    role: Literal["admin", "operator", "inspector", "recipient", "presenter"]
    display_name: str = Field("", max_length=128)
    email: EmailStr | None = None
    locale: Literal["ru", "kk"] = "ru"


class UserPatch(BaseModel):
    password: str | None = Field(None, min_length=10, max_length=256)
    role: Literal["admin", "operator", "inspector", "recipient", "presenter"] | None = None
    display_name: str | None = Field(None, max_length=128)
    email: EmailStr | None = None
    locale: Literal["ru", "kk"] | None = None
    is_active: bool | None = None


@router.get("/users")
def list_users(db: Session = Depends(get_db), _u: User = Depends(ADMIN)):
    return {"items": [serialize.user(u) for u in db.query(User).order_by(User.id)], "roles": list(ROLES)}


@router.post("/users", status_code=201)
def create_user(body: UserIn, db: Session = Depends(get_db), admin: User = Depends(ADMIN)):
    if db.query(User).filter(User.username == body.username).one_or_none():
        raise ApiError(409, "username_taken")
    data = body.model_dump()
    u = User(password_hash=hash_password(data.pop("password")), **data)
    db.add(u)
    db.flush()
    db.add(AuditLog(user_id=admin.id, action="user.create", object_type="user", object_id=str(u.id),
                    details={"role": u.role}))
    db.commit()
    return serialize.user(u)


@router.patch("/users/{uid}")
def patch_user(uid: int, body: UserPatch, db: Session = Depends(get_db), admin: User = Depends(ADMIN),
               sess: AuthSession = Depends(current_session)):
    u = db.get(User, uid)
    if u is None:
        raise ApiError(404, "not_found")
    data = body.model_dump(exclude_unset=True)
    if u.id == admin.id and (data.get("is_active") is False or data.get("role", "admin") != "admin"):
        raise ApiError(422, "cannot_demote_self")
    revoke = "password" in data or data.get("is_active") is False or ("role" in data and data["role"] != u.role)
    if "password" in data:
        u.password_hash = hash_password(data.pop("password"))
    for k, v in data.items():
        setattr(u, k, v)
    if revoke and u.id != admin.id:
        # Смена пароля, роли или отключение завершает все сессии пользователя
        db.query(AuthSession).filter(AuthSession.user_id == u.id).delete()
    elif "password" in body.model_fields_set and u.id == admin.id:
        # Свой пароль (например, после раскрытия): завершить все прочие сессии, текущую сохранить
        db.query(AuthSession).filter(AuthSession.user_id == u.id, AuthSession.id != sess.id).delete()
    db.add(AuditLog(user_id=admin.id, action="user.update", object_type="user", object_id=str(u.id),
                    details={**{k: v for k, v in data.items()}, "sessions_revoked": bool(revoke)}))
    db.commit()
    return serialize.user(u)
