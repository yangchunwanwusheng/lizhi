"""极简认证路由：注册、登录、获取当前用户、以及开源普惠一键体验登录。"""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from proofpilot.core.auth import (
    SHARED_DEMO_USERNAME,
    create_access_token,
    create_guest,
    get_required_user,
    hash_password,
    verify_password,
)
from proofpilot.core.db import User, get_db

router = APIRouter(prefix="/auth", tags=["Auth"])


class RegisterInput(BaseModel):
    username: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=6, max_length=128)
    display_name: str = Field(default="", max_length=80)


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


def _is_guest(user: User) -> bool:
    return bool(not user.is_admin and user.password_hash == "!" and re.fullmatch(r"guest-[0-9a-f]{32}", user.username))


def _user_payload(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name or user.username,
        "is_admin": bool(user.is_admin),
        "is_guest": _is_guest(user),
    }


@router.post("/register", status_code=201)
async def register(body: RegisterInput, db: AsyncSession = Depends(get_db)):
    if body.username == SHARED_DEMO_USERNAME:
        raise HTTPException(status_code=409, detail="此用户名已保留")
    exists = await db.scalar(select(User).where(User.username == body.username))
    if exists is not None:
        raise HTTPException(status_code=409, detail="用户名已存在")
    user = User(
        username=body.username,
        display_name=body.display_name or body.username,
        password_hash=hash_password(body.password),
        is_admin=False,
    )
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "用户名已存在") from None
    await db.refresh(user)
    return {"access_token": create_access_token(user), "token_type": "bearer", "user": _user_payload(user)}


@router.post("/claim", status_code=201)
async def claim(body: RegisterInput, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """只给当前体验身份设置账号。原有记录的所有者不变，不合并已有账号。"""
    if not _is_guest(user):
        raise HTTPException(403, "当前账号已经注册")
    if body.username in {SHARED_DEMO_USERNAME, user.username}:
        raise HTTPException(409, "此用户名已保留")
    try:
        saved = await db.execute(
            update(User)
            .where(
                User.id == user.id, User.username == user.username, User.password_hash == "!", User.is_admin.is_(False)
            )
            .values(
                username=body.username,
                display_name=body.display_name.strip() or body.username,
                password_hash=hash_password(body.password),
            )
        )
        if saved.rowcount != 1:
            raise HTTPException(409, "体验身份已发生变化，请重新登录")
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "用户名已存在，当前体验记录仍然保留") from None
    await db.refresh(user)
    return {"access_token": create_access_token(user), "token_type": "bearer", "user": _user_payload(user)}


@router.post("/login")
async def login(body: LoginInput, db: AsyncSession = Depends(get_db)):
    user = await db.scalar(select(User).where(User.username == body.username))
    if user is None or user.username == SHARED_DEMO_USERNAME or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    return {"access_token": create_access_token(user), "token_type": "bearer", "user": _user_payload(user)}


@router.post("/demo")
async def demo_login(db: AsyncSession = Depends(get_db)):
    """零门槛一键体验入口，便于开源用户与评委 3 秒进入工作台。"""
    user = await create_guest(db)
    return {"access_token": create_access_token(user), "token_type": "bearer", "user": _user_payload(user)}


@router.get("/me")
async def me(user: User = Depends(get_required_user)):
    return _user_payload(user)
