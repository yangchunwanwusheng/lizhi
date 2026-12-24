"""极简安全认证：PBKDF2-HMAC-SHA256 + JWT HS256，内置零门槛体验登录支持。"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta

import jwt
from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from proofpilot.core.config import get_settings
from proofpilot.core.datetime import utc_now
from proofpilot.core.db import User, get_db


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000).hex()
    return f"pbkdf2_sha256${salt}${digest}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, salt, expected = stored_hash.split("$", 2)
    except ValueError:
        return False
    if scheme != "pbkdf2_sha256":
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000).hex()
    return hmac.compare_digest(actual, expected)


CLOCK_SLIP = 15  # 虚拟机和校时会让时钟往回跳几秒，刚签发的登录令牌不能因此被当成“未来的”


def create_access_token(user: User) -> str:
    settings = get_settings()
    now = utc_now()
    payload = {
        "sub": str(user.id),
        "username": user.username,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=settings.jwt_expire_hours)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


SHARED_DEMO_USERNAME = "demo"


async def create_guest(db: AsyncSession) -> User:
    """为本次体验建立独立的普通用户，仅凭会话令牌返回。"""
    user = User(
        username=f"guest-{secrets.token_hex(16)}",
        display_name="体验求职者",
        password_hash="!",
        is_admin=False,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def get_required_user(
    authorization: str = Header(default=""),
    db: AsyncSession = Depends(get_db),
) -> User:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="请先登录")
    token = authorization.removeprefix("Bearer ").strip()
    secret = get_settings().jwt_secret
    try:
        payload = jwt.decode(token, secret, algorithms=["HS256"], leeway=CLOCK_SLIP)
        user_id = int(payload["sub"])
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
        raise HTTPException(status_code=401, detail="登录状态已过期，请重新登录") from None
    user = await db.scalar(select(User).where(User.id == user_id))
    if user is None or user.username == SHARED_DEMO_USERNAME or payload.get("username") != user.username:
        raise HTTPException(status_code=401, detail="登录状态已失效，请重新登录")
    return user
