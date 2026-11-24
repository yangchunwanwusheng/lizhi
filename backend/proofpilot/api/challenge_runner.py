"""内部隔离执行的 HTTP 适配层（兼容 Docker 独立执行与本地子进程模式）。"""

from __future__ import annotations

import asyncio
import hmac
import os

import httpx
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from proofpilot.domain.challenges import TASKS
from proofpilot.domain.sandbox_runner import execute, lifespan

app = FastAPI(docs_url=None, redoc_url=None, lifespan=lifespan)
capacity = asyncio.Semaphore(4)


class Submission(BaseModel):
    task_id: str
    grade_version: str
    source: str = Field(min_length=1, max_length=20000)


@app.post("/evaluate")
async def evaluate(value: Submission, authorization: str = Header(default="")):
    secret = os.environ.get("CHALLENGE_RUNNER_TOKEN", "")
    if len(secret) < 32 or not hmac.compare_digest(authorization, f"Bearer {secret}"):
        raise HTTPException(401, "Unauthorized")
    task = TASKS.get(value.task_id)
    if not task or task["kind"] not in {"python", "sql"}:
        raise HTTPException(422, "Unknown executable task")
    if value.grade_version != task["grade_version"]:
        raise HTTPException(409, "题目判分版本不一致，未生成测试成绩")
    if capacity.locked():
        raise HTTPException(429, "执行队列繁忙，请稍后再试")
    async with capacity:
        try:
            return {**await execute(task, value.source), "grade_version": task["grade_version"]}
        except (httpx.HTTPError, ValueError, KeyError):
            raise HTTPException(503, "隔离执行暂不可用，未生成测试成绩") from None
