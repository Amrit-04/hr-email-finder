"""REST API endpoints for HR Email Finder."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from hr_email_finder import __version__
from hr_email_finder.app import get_app_config, get_pipeline, get_provider, get_repo
from hr_email_finder.config import AppConfig
from hr_email_finder.db.migrations import CURRENT_SCHEMA_VERSION
from hr_email_finder.db.repositories import Repository
from hr_email_finder.models import (
    ContactRecord,
    DiscoveryStageEvent,
    PatchContactRequest,
    ProviderStatusResponse,
    PublicSettingsResponse,
    SaveContactRequest,
    SearchCompanyRequest,
    SearchExecutionResponse,
    SearchHistoryRecord,
    SearchPersonRequest,
    SettingsPayload,
)
from hr_email_finder.pipeline.demo_data import seed_demo_data
from hr_email_finder.pipeline.discovery import DiscoveryPipeline
from hr_email_finder.providers.base import SearchProvider

api_router = APIRouter(prefix="/api", tags=["api"])


def _safe_csv_cell(value: object) -> str:
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@"):
        return "'" + text
    return text


@api_router.get("/health")
async def health(repo: Repository = Depends(get_repo)) -> dict[str, object]:
    stats = repo.get_overview_stats()
    return {
        "status": "ok",
        "version": __version__,
        "schema_version": CURRENT_SCHEMA_VERSION,
        "db_connected": True,
        "stats": stats,
    }


@api_router.get("/providers/status", response_model=ProviderStatusResponse)
async def providers_status(
    provider: SearchProvider = Depends(get_provider),
) -> ProviderStatusResponse:
    return await provider.health_check()


@api_router.post("/search/person", response_model=SearchExecutionResponse)
async def search_person(
    payload: SearchPersonRequest,
    pipeline: DiscoveryPipeline = Depends(get_pipeline),
) -> SearchExecutionResponse:
    return await pipeline.find_person(payload)


@api_router.post("/search/company", response_model=SearchExecutionResponse)
async def search_company(
    payload: SearchCompanyRequest,
    pipeline: DiscoveryPipeline = Depends(get_pipeline),
) -> SearchExecutionResponse:
    return await pipeline.find_company_recruiters(payload)


@api_router.get("/search/stream")
async def search_stream(
    mode: str = Query(default="company"),
    company_name: str = Query(min_length=1, max_length=160),
    person_name: str | None = Query(default=None, max_length=160),
    company_domain: str | None = Query(default=None, max_length=255),
    location: str = Query(default="India", max_length=120),
    department: str | None = Query(default=None, max_length=120),
    pipeline: DiscoveryPipeline = Depends(get_pipeline),
) -> StreamingResponse:
    """Stream real-time discovery stages and final results via Server-Sent Events."""
    queue: asyncio.Queue[tuple[str, str] | None] = asyncio.Queue()

    async def on_progress(event: DiscoveryStageEvent) -> None:
        await queue.put(("stage", event.model_dump_json()))

    async def runner() -> None:
        try:
            if mode == "person" and person_name and person_name.strip():
                req = SearchPersonRequest(
                    company_name=company_name,
                    person_name=person_name,
                    company_domain=company_domain or None,
                    location=location,
                    department=department or None,
                )
                result = await pipeline.find_person(req, on_progress=on_progress)
            else:
                req_c = SearchCompanyRequest(
                    company_name=company_name,
                    company_domain=company_domain or None,
                    location=location,
                    department=department or None,
                )
                result = await pipeline.find_company_recruiters(req_c, on_progress=on_progress)
            await queue.put(("complete", result.model_dump_json()))
        except Exception as exc:
            await queue.put(("error_event", json.dumps({"error": str(exc)})))
        finally:
            await queue.put(None)

    async def event_generator() -> AsyncIterator[str]:
        task = asyncio.create_task(runner())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                ev_name, payload_json = item
                yield f"event: {ev_name}\ndata: {payload_json}\n\n"
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@api_router.get("/contacts", response_model=list[ContactRecord])
async def list_contacts(
    company: str | None = None,
    status: str | None = None,
    email_type: str | None = None,
    saved_only: bool = False,
    include_demo: bool = True,
    q: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    repo: Repository = Depends(get_repo),
) -> list[ContactRecord]:
    return repo.list_contacts(
        company=company,
        status=status,
        email_type=email_type,
        saved_only=saved_only,
        include_demo=include_demo,
        search_query=q,
        limit=limit,
        offset=offset,
    )


@api_router.get("/contacts/{contact_id}", response_model=ContactRecord)
async def get_contact(
    contact_id: int,
    repo: Repository = Depends(get_repo),
) -> ContactRecord:
    contact = repo.get_contact(contact_id)
    if contact is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    return contact


@api_router.post("/contacts/{contact_id}/save", response_model=ContactRecord)
async def save_contact(
    contact_id: int,
    payload: SaveContactRequest | None = None,
    repo: Repository = Depends(get_repo),
) -> ContactRecord:
    body = payload or SaveContactRequest()
    updated = repo.save_contact(
        contact_id,
        notes=body.notes,
        outreach_status=body.outreach_status,
        follow_up_date=body.follow_up_date,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    return updated


@api_router.patch("/contacts/{contact_id}", response_model=ContactRecord)
async def patch_contact(
    contact_id: int,
    payload: PatchContactRequest,
    repo: Repository = Depends(get_repo),
) -> ContactRecord:
    updated = repo.update_contact(
        contact_id,
        notes=payload.notes,
        outreach_status=payload.outreach_status,
        follow_up_date=payload.follow_up_date,
        designation=payload.designation,
        department=payload.department,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    return updated


@api_router.delete("/contacts/{contact_id}/save")
async def unsave_contact(
    contact_id: int,
    repo: Repository = Depends(get_repo),
) -> dict[str, object]:
    if repo.get_contact(contact_id) is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    removed = repo.unsave_contact(contact_id)
    return {"saved": False, "removed": removed, "contact_id": contact_id}


@api_router.get("/search/history", response_model=list[SearchHistoryRecord])
async def search_history(
    limit: int = Query(default=50, ge=1, le=200),
    repo: Repository = Depends(get_repo),
) -> list[SearchHistoryRecord]:
    return repo.list_search_history(limit=limit)


@api_router.get("/search/history/{history_id}/contacts", response_model=list[ContactRecord])
async def search_history_contacts(
    history_id: int,
    repo: Repository = Depends(get_repo),
) -> list[ContactRecord]:
    return repo.get_search_history_contacts(history_id)


@api_router.delete("/search/history/{history_id}")
async def delete_search_history(
    history_id: int,
    repo: Repository = Depends(get_repo),
) -> dict[str, bool]:
    deleted = repo.delete_search_history(history_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Search history entry not found")
    return {"deleted": True}


@api_router.get("/export/csv")
async def export_csv(
    saved_only: bool = False,
    company: str | None = None,
    status: str | None = None,
    history_id: int | None = None,
    repo: Repository = Depends(get_repo),
) -> StreamingResponse:
    if history_id is not None:
        contacts = repo.get_search_history_contacts(history_id)
    else:
        contacts = repo.list_contacts(
            company=company, status=status, saved_only=saved_only, limit=1000
        )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Name",
            "Designation",
            "Department",
            "Company",
            "Company Domain",
            "Location",
            "Email",
            "Email Type",
            "Verification Status",
            "Confidence Score",
            "Confidence Reason",
            "Profile URL",
            "Primary Source URL",
            "Saved",
            "Outreach Status",
            "Follow-Up Date",
            "Notes",
        ]
    )
    for c in contacts:
        primary_src = c.sources[0].source_url if c.sources else ""
        writer.writerow(
            [
                _safe_csv_cell(c.name),
                _safe_csv_cell(c.designation),
                _safe_csv_cell(c.department),
                _safe_csv_cell(c.company_name),
                _safe_csv_cell(c.company_domain or ""),
                _safe_csv_cell(c.location),
                _safe_csv_cell(c.email or ""),
                _safe_csv_cell(c.email_type.value),
                _safe_csv_cell(c.verification_status.value),
                c.confidence_score,
                _safe_csv_cell(c.confidence_reason),
                _safe_csv_cell(c.profile_url or ""),
                _safe_csv_cell(primary_src),
                "Yes" if c.is_saved else "No",
                _safe_csv_cell(c.saved_info.outreach_status.value if c.saved_info else ""),
                _safe_csv_cell(c.saved_info.follow_up_date if c.saved_info else ""),
                _safe_csv_cell(c.saved_info.notes if c.saved_info else ""),
            ]
        )

    buf.seek(0)
    filename = "hr_saved_contacts.csv" if saved_only else "hr_contacts_export.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@api_router.get("/settings", response_model=PublicSettingsResponse)
async def get_settings(
    repo: Repository = Depends(get_repo),
    cfg: AppConfig = Depends(get_app_config),
) -> PublicSettingsResponse:
    return repo.get_public_settings(cfg)


@api_router.put("/settings", response_model=PublicSettingsResponse)
async def update_settings(
    payload: SettingsPayload,
    repo: Repository = Depends(get_repo),
    cfg: AppConfig = Depends(get_app_config),
) -> PublicSettingsResponse:
    return repo.save_settings(payload, cfg)


@api_router.post("/demo/seed")
async def load_demo_data(repo: Repository = Depends(get_repo)) -> dict[str, int]:
    return seed_demo_data(repo)
