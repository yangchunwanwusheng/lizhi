"""ProofPilot 2.0 独立 FastAPI 应用入口。"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from proofpilot import __version__
from proofpilot.api.routers import approach, auth, casefile, coach, dossier, live_audio, live_check, mind, workbench
from proofpilot.api.routers import duel as duel_router
from proofpilot.api.routers import echo as echo_router
from proofpilot.api.routers import preparation as preparation_router
from proofpilot.api.routers import proofpilot as proofpilot_router
from proofpilot.api.routers import sample as sample_router
from proofpilot.api.routers import studio as studio_router
from proofpilot.core.config import get_settings
from proofpilot.core.db import db_manager
from proofpilot.core.errors import DomainError, domain_error_handler
from proofpilot.domain import cloud_speech, mind_sandbox, mind_words, prep, relay, revocations, sandbox_runner
from proofpilot.domain import live_check as live_checks
from proofpilot.domain.answer_preparation import PreparedAnswers
from proofpilot.domain.repository_queue import RepositoryQueue


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db_manager.initialize()
    mind_sandbox.configure()
    try:
        await db_manager.create_tables()
        await revocations.reconcile()
        async with sandbox_runner.lifespan(_app):
            yield
    finally:
        try:
            await live_checks.release()
            await prep.release()
            await relay.release()
            await mind_words.release()
            await _app.state.repositories.release()
            await _app.state.prepared_answers.release()
            await cloud_speech.release()
        finally:
            await db_manager.close()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="ProofPilot (砺知) 2.0 API",
        version=__version__,
        description="Evidence-Driven Adaptive Engineering Mastery & Counterfactual Interview Agent powered by openJiuwen",
        lifespan=lifespan,
    )
    app.state.prepared_answers = PreparedAnswers()
    app.state.repositories = RepositoryQueue()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Preparation-State"],
    )
    app.add_exception_handler(DomainError, domain_error_handler)
    app.include_router(approach.router, prefix="/api")
    app.include_router(casefile.router, prefix="/api")
    app.include_router(coach.router, prefix="/api")
    app.include_router(dossier.router, prefix="/api")
    app.include_router(live_audio.router, prefix="/api")
    app.include_router(live_check.router, prefix="/api")
    app.include_router(mind.router, prefix="/api")
    app.include_router(sample_router.router, prefix="/api")
    app.include_router(duel_router.router, prefix="/api")
    app.include_router(echo_router.router, prefix="/api")
    app.include_router(auth.router, prefix="/api")
    app.include_router(preparation_router.router, prefix="/api")
    app.include_router(proofpilot_router.router, prefix="/api")
    app.include_router(studio_router.router, prefix="/api")
    app.include_router(workbench.router, prefix="/api")

    @app.get("/api/system/health")
    async def health():
        return {"status": "ok", "version": __version__}

    @app.get("/api/system/ready")
    async def ready():
        s = get_settings()
        state = getattr(app.state, "workflow_state", "configured" if s.jiuwen_configured else "offline")
        return {
            "status": "ready",
            "version": __version__,
            "database": "postgresql" if s.database_url.startswith("postgresql") else "sqlite",
            "llm_configured": s.llm_configured,
            "llm_model": s.llm_model if s.llm_configured else None,
            "workflow_state": state,
            "jiuwen_configured": s.jiuwen_configured and state in {"ready", "configured"},
            "sandbox_mode": s.sandbox_mode,
            "workbench_demo_enabled": s.workbench_demo_enabled,
        }

    return app


app = create_app()
