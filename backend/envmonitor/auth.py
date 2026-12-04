import hashlib
import secrets
from datetime import timedelta
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from .db import DbSession
from .models import LoginSession, Role, User, now

LIFETIME = timedelta(hours=12)
hasher = PasswordHasher()
dummy_hash = hasher.hash(secrets.token_urlsafe(24))
router = APIRouter(prefix="/auth", tags=["登录"])


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


class Account(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    username: str
    role: Role


def same_origin(request: Request) -> None:
    # Vite preserves the browser Host when proxying, and FastAPI validates the host.
    origin = request.headers.get("origin")
    if origin != f"{request.url.scheme}://{request.headers['host']}":
        raise HTTPException(status_code=403, detail="请求来源无效，请从本机工作台打开页面。")


def cookie_name(request: Request) -> str:
    return "envmonitor_test_session" if request.app.state.profile == "test" else "envmonitor_session"


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def require_token(request: Request) -> str:
    token = request.cookies.get(cookie_name(request))
    if not token:
        raise HTTPException(status_code=401, detail="请先登录。")
    return token


def current_user(token: Annotated[str, Depends(require_token)], db: DbSession) -> User:
    user = db.scalar(select(User).join(LoginSession).where(
        LoginSession.token_hash == token_hash(token), LoginSession.expires_at > now()
    ))
    if user is None:
        raise HTTPException(status_code=401, detail="请先登录。")
    return user


def project_user(user: Annotated[User, Depends(current_user)]) -> User:
    if user.role not in (Role.ADMIN, Role.LAB):
        raise HTTPException(status_code=403, detail="当前账号无权访问项目。")
    return user


ProjectUser = Annotated[User, Depends(project_user)]


@router.post("/login", dependencies=[Depends(same_origin)])
def login(data: Credentials, request: Request, response: Response, db: DbSession) -> Account:
    user = db.scalar(select(User).where(User.username == data.username.strip()))
    try:
        valid = hasher.verify(user.password_hash if user else dummy_hash, data.password)
    except (VerificationError, InvalidHashError):
        valid = False
    if user is None or not valid:
        raise HTTPException(status_code=401, detail="用户名或密码错误。")

    if hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hasher.hash(data.password)
    db.execute(delete(LoginSession).where(LoginSession.expires_at <= now()))
    previous = request.cookies.get(cookie_name(request))
    if previous:
        db.execute(delete(LoginSession).where(LoginSession.token_hash == token_hash(previous)))
    token = secrets.token_urlsafe(32)
    db.add(LoginSession(token_hash=token_hash(token), user_id=user.id, expires_at=now() + LIFETIME))
    db.commit()
    response.set_cookie(cookie_name(request), token, max_age=int(LIFETIME.total_seconds()), httponly=True, samesite="strict")
    return Account.model_validate(user)


@router.get("/me")
def me(user: Annotated[User, Depends(current_user)]) -> Account:
    return Account.model_validate(user)


@router.post("/logout", status_code=204, dependencies=[Depends(same_origin)])
def logout(request: Request, db: DbSession) -> Response:
    token = request.cookies.get(cookie_name(request))
    if token:
        db.execute(delete(LoginSession).where(LoginSession.token_hash == token_hash(token)))
        db.commit()
    response = Response(status_code=204)
    response.delete_cookie(cookie_name(request), httponly=True, samesite="strict")
    return response


def initialize_admin(db: Session, username: str, password: str) -> None:
    # Serialize simultaneous first-run attempts inside this database.
    db.execute(text("SELECT pg_advisory_xact_lock(177421001)"))
    if db.scalar(select(User.id).where(User.role == Role.ADMIN).limit(1)):
        raise ValueError("管理员已存在，初始化未覆盖任何账号。")
    if db.scalar(select(User.id).where(User.username == username)):
        raise ValueError("用户名已存在。")
    db.add(User(username=username, password_hash=hasher.hash(password), role=Role.ADMIN))
    db.commit()
