"""Jinja2 & HTMX dashboard UI routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from hr_email_finder.app import get_app_config, get_provider, get_repo
from hr_email_finder.config import AppConfig
from hr_email_finder.db.repositories import Repository
from hr_email_finder.models import OutreachStatus, SettingsPayload
from hr_email_finder.pipeline.demo_data import seed_demo_data
from hr_email_finder.providers.base import SearchProvider

ui_router = APIRouter(include_in_schema=False)


def _templates(request: Request) -> Jinja2Templates:
    tpl: Jinja2Templates = request.app.state.templates
    return tpl


@ui_router.get("/", response_class=HTMLResponse)
async def overview_page(
    request: Request,
    repo: Repository = Depends(get_repo),
    provider: SearchProvider = Depends(get_provider),
) -> HTMLResponse:
    stats = repo.get_overview_stats()
    recent_searches = repo.list_search_history(limit=8)
    provider_status = await provider.health_check()
    usage = repo.get_provider_usage_summary()
    return _templates(request).TemplateResponse(
        request=request,
        name="overview.html",
        context={
            "active_nav": "overview",
            "stats": stats,
            "recent_searches": recent_searches,
            "provider_status": provider_status,
            "usage": usage,
        },
    )


@ui_router.get("/find", response_class=HTMLResponse)
async def find_contacts_page(
    request: Request,
    history_id: int | None = None,
    repo: Repository = Depends(get_repo),
    provider: SearchProvider = Depends(get_provider),
    cfg: AppConfig = Depends(get_app_config),
) -> HTMLResponse:
    settings = repo.get_public_settings(cfg)
    provider_status = await provider.health_check()
    contacts = (
        repo.get_search_history_contacts(history_id)
        if history_id is not None
        else repo.list_contacts(limit=50)
    )
    return _templates(request).TemplateResponse(
        request=request,
        name="find.html",
        context={
            "active_nav": "find",
            "settings": settings,
            "provider_status": provider_status,
            "contacts": contacts,
            "history_id": history_id,
        },
    )


@ui_router.get("/saved", response_class=HTMLResponse)
async def saved_contacts_page(
    request: Request,
    q: str | None = None,
    repo: Repository = Depends(get_repo),
) -> HTMLResponse:
    contacts = repo.list_contacts(saved_only=True, search_query=q, limit=250)
    return _templates(request).TemplateResponse(
        request=request,
        name="saved.html",
        context={
            "active_nav": "saved",
            "contacts": contacts,
            "q": q or "",
            "outreach_statuses": [s.value for s in OutreachStatus],
        },
    )


@ui_router.get("/history", response_class=HTMLResponse)
async def search_history_page(
    request: Request,
    repo: Repository = Depends(get_repo),
) -> HTMLResponse:
    history = repo.list_search_history(limit=100)
    return _templates(request).TemplateResponse(
        request=request,
        name="history.html",
        context={
            "active_nav": "history",
            "history": history,
        },
    )


@ui_router.get("/settings", response_class=HTMLResponse)
async def settings_page(
    request: Request,
    saved: bool = False,
    repo: Repository = Depends(get_repo),
    provider: SearchProvider = Depends(get_provider),
    cfg: AppConfig = Depends(get_app_config),
) -> HTMLResponse:
    settings = repo.get_public_settings(cfg)
    provider_status = await provider.health_check()
    return _templates(request).TemplateResponse(
        request=request,
        name="settings.html",
        context={
            "active_nav": "settings",
            "settings": settings,
            "provider_status": provider_status,
            "saved_banner": saved,
        },
    )


@ui_router.post("/settings", response_class=HTMLResponse)
async def settings_submit(
    request: Request,
    freellmapi_base_url: str = Form("http://127.0.0.1:3001"),
    freellmapi_api_key: str = Form(""),
    clear_api_key: bool = Form(False),
    freellmapi_model: str = Form("gemini-2.5-flash"),
    search_engine: str = Form("auto"),
    max_results_per_query: int = Form(8),
    cache_enabled: bool = Form(False),
    cache_ttl_hours: int = Form(24),
    default_location: str = Form("India"),
    enable_llm_extraction: bool = Form(False),
    enable_grounding_fallback: bool = Form(False),
    repo: Repository = Depends(get_repo),
    cfg: AppConfig = Depends(get_app_config),
) -> RedirectResponse:
    key_to_save: str | None
    if clear_api_key:
        key_to_save = ""
    elif freellmapi_api_key.strip():
        key_to_save = freellmapi_api_key.strip()
    else:
        key_to_save = None  # preserve existing key

    payload = SettingsPayload(
        freellmapi_base_url=freellmapi_base_url,
        freellmapi_api_key=key_to_save,
        freellmapi_model=freellmapi_model,
        search_engine=search_engine,
        max_results_per_query=max(1, min(25, max_results_per_query)),
        cache_enabled=cache_enabled,
        cache_ttl_hours=max(1, min(720, cache_ttl_hours)),
        default_location=default_location,
        enable_llm_extraction=enable_llm_extraction,
        enable_grounding_fallback=enable_grounding_fallback,
    )
    repo.save_settings(payload, cfg)
    return RedirectResponse(url="/settings?saved=1", status_code=303)


@ui_router.get("/ui/contacts/{contact_id}/drawer", response_class=HTMLResponse)
async def contact_drawer(
    request: Request,
    contact_id: int,
    repo: Repository = Depends(get_repo),
) -> HTMLResponse:
    contact = repo.get_contact(contact_id)
    if contact is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    return _templates(request).TemplateResponse(
        request=request,
        name="partials/contact_drawer.html",
        context={
            "contact": contact,
            "outreach_statuses": [s.value for s in OutreachStatus],
        },
    )


@ui_router.post("/ui/contacts/{contact_id}/toggle-save", response_class=HTMLResponse)
async def toggle_save_button(
    request: Request,
    contact_id: int,
    repo: Repository = Depends(get_repo),
) -> HTMLResponse:
    contact = repo.get_contact(contact_id)
    if contact is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    if contact.is_saved:
        repo.unsave_contact(contact_id)
    else:
        repo.save_contact(contact_id)
    updated = repo.get_contact(contact_id)
    assert updated is not None
    return _templates(request).TemplateResponse(
        request=request,
        name="partials/save_button.html",
        context={"contact": updated},
    )


@ui_router.post("/ui/demo/seed")
async def ui_seed_demo(repo: Repository = Depends(get_repo)) -> RedirectResponse:
    seed_demo_data(repo)
    return RedirectResponse(url="/find", status_code=303)
