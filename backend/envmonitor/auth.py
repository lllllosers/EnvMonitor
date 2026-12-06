import hashlib
import secrets
from datetime import timedelta
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, or_, select, text
from sqlalchemy.orm import Session

from .db import DbSession
from .models import LoginSession, Role, User, now

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 256
LIFETIME = timedelta(hours=12)
hasher = PasswordHasher()
dummy_hash = hasher.hash(secrets.token_urlsafe(24))
router = APIRouter(prefix="/auth", tags=["登录"])


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    new_password: str = Field(max_length=MAX_PASSWORD_LENGTH)
    confirm_password: str = Field(max_length=MAX_PASSWORD_LENGTH)


class Account(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    username: str
    role: Role


def same_origin(request: Request) -> None:
    # Vite preserves the browser Host when proxying, and FastAPI validates the host.
    origin = request.headers.get("origin")
    if origin != f"{request.url.scheme}://{request.headers['host']}":
        raise HTTPException(status_code=403, detail="请求来源无效，请从 EnvMonitor 工作台打开页面。")


def cookie_name(request: Request) -> str:
    return "envmonitor_test_session" if request.app.state.profile == "test" else "envmonitor_session"


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def require_token(request: Request) -> str:
    token = request.cookies.get(cookie_name(request))
    if not token:
        raise HTTPException(status_code=401, detail="请先登录。")
    return token


SessionToken = Annotated[str, Depends(require_token)]


def current_user(token: SessionToken, db: DbSession) -> User:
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


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def validate_new_password(password: str) -> None:
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ValueError(f"密码长度须为 {MIN_PASSWORD_LENGTH} 到 {MAX_PASSWORD_LENGTH} 个字符。")


def replace_password(db: Session, user: User, password: str) -> None:
    # Callers lock the same user row used by login, so old credentials cannot issue a later session.
    user.password_hash = hasher.hash(password)
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    db.commit()


def expired_cookie(request: Request) -> Response:
    response = Response(status_code=204)
    response.delete_cookie(cookie_name(request), httponly=True, samesite="strict")
    return response


@router.post("/login", dependencies=[Depends(same_origin)])
def login(data: Credentials, request: Request, response: Response, db: DbSession) -> Account:
    username = data.username.strip()
    source = request.client.host if request.client else "unknown"
    with request.app.state.login_limits.attempt(source, username.casefold()):
        user = db.scalar(select(User).where(User.username == username).with_for_update())
        valid = verify_password(user.password_hash if user else dummy_hash, data.password)
        if user is None or not valid:
            raise HTTPException(status_code=401, detail="用户名或密码错误。")

    if hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hasher.hash(data.password)
    expired = (LoginSession.user_id == user.id) & (LoginSession.expires_at <= now())
    previous = request.cookies.get(cookie_name(request))
    prior_or_expired = or_(expired, LoginSession.token_hash == token_hash(previous)) if previous else expired
    db.execute(delete(LoginSession).where(prior_or_expired))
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
    return expired_cookie(request)


@router.post("/password", status_code=204, dependencies=[Depends(same_origin)])
def change_password(data: PasswordChange, request: Request, token: SessionToken, db: DbSession) -> Response:
    user_id = db.scalar(select(LoginSession.user_id).where(LoginSession.token_hash == token_hash(token)))
    user = db.get(User, user_id, with_for_update=True) if user_id else None
    # Recheck the session after the lock: a concurrent password reset may have revoked it.
    if user is None or db.scalar(select(LoginSession.token_hash).where(
        LoginSession.token_hash == token_hash(token), LoginSession.expires_at > now()
    )) is None:
        raise HTTPException(status_code=401, detail="请先登录。")
    if not verify_password(user.password_hash, data.current_password):
        raise HTTPException(status_code=400, detail="原密码不正确。")
    try:
        validate_new_password(data.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if data.new_password != data.confirm_password:
        raise HTTPException(status_code=422, detail="两次输入的新密码不一致。")
    replace_password(db, user, data.new_password)
    return expired_cookie(request)


def initialize_admin(db: Session, username: str, password: str) -> None:
    validate_new_password(password)
    # Serialize simultaneous first-run attempts inside this database.
    db.execute(text("SELECT pg_advisory_xact_lock(177421001)"))
    if db.scalar(select(User.id).where(User.role == Role.ADMIN).limit(1)):
        raise ValueError("管理员已存在，初始化未覆盖任何账号。")
    if db.scalar(select(User.id).where(User.username == username)):
        raise ValueError("用户名已存在。")
    db.add(User(username=username, password_hash=hasher.hash(password), role=Role.ADMIN))
    db.commit()


def reset_admin_password(db: Session, username: str, password: str) -> None:
    validate_new_password(password)
    user = db.scalar(select(User).where(User.username == username, User.role == Role.ADMIN).with_for_update())
    if user is None:
        raise ValueError("未找到该管理员账号，请核对用户名和数据库。")
    replace_password(db, user, password)
