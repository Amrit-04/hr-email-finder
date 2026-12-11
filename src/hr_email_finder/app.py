"""Application container and dependency helpers."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from hr_email_finder.config import AppConfig, get_config, resolve_db_path
from hr_email_finder.db import Database, Repository, run_migrations
from hr_email_finder.pipeline.discovery import DiscoveryPipeline
from hr_email_finder.providers.base import SearchProvider
from hr_email_finder.providers.freellmapi import FreeLLMAPIProvider
from hr_email_finder.providers.public_http import PublicWebFetcher
from hr_email_finder.validation.email_validator import EmailValidator

PACKAGE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = PACKAGE_DIR / "templates"
STATIC_DIR = PACKAGE_DIR / "static"


def get_repo(request: Request) -> Repository:
    repo: Repository = request.app.state.repo
    return repo


def get_provider(request: Request) -> SearchProvider:
    provider: SearchProvider = request.app.state.provider
    return provider


def get_pipeline(request: Request) -> DiscoveryPipeline:
    pipeline: DiscoveryPipeline = request.app.state.pipeline
    return pipeline


def get_app_config(request: Request) -> AppConfig:
    cfg: AppConfig = request.app.state.config
    return cfg


def create_app(
    *,
    config: AppConfig | None = None,
    db_path: Path | str | None = None,
    provider: SearchProvider | None = None,
    validator: EmailValidator | None = None,
    fetcher: PublicWebFetcher | None = None,
) -> FastAPI:
    """Create and wire the FastAPI application."""
    cfg = config or get_config()
    resolved_path = db_path if db_path is not None else resolve_db_path(cfg)
    db = Database(resolved_path)
    run_migrations(db)
    repo = Repository(db)

    active_provider = provider or FreeLLMAPIProvider(repo, base_config=cfg)
    active_validator = validator or EmailValidator()
    active_fetcher = fetcher or PublicWebFetcher(timeout_sec=min(cfg.request_timeout_sec, 10.0))
    pipeline = DiscoveryPipeline(
        repo,
        active_provider,
        fetcher=active_fetcher,
        validator=active_validator,
        base_config=cfg,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        db.close()

    app = FastAPI(
        title="HR Email Finder",
        version="0.1.0",
        description="Local-first public HR & recruiter contact discovery tool.",
        lifespan=lifespan,
    )

    app.state.config = cfg
    app.state.db = db
    app.state.repo = repo
    app.state.provider = active_provider
    app.state.pipeline = pipeline
    app.state.templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    from hr_email_finder.routes_api import api_router
    from hr_email_finder.routes_ui import ui_router

    app.include_router(api_router)
    app.include_router(ui_router)
    return app
