from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .service import RadarService, SCAN_BATCH_SIZE
from .storage import utc_now
from .version import SERVICE_VERSION, runtime_metadata


def _read_scan_interval_minutes() -> int:
    try:
        value = int(os.environ.get("RADAR_SCAN_INTERVAL_MINUTES", "360"))
    except (TypeError, ValueError):
        return 360
    return min(10080, max(60, value))


service: RadarService | None = None
SCAN_INTERVAL_MINUTES = _read_scan_interval_minutes()
SCHEDULER_ENABLED = os.environ.get("RADAR_SCHEDULER_ENABLED", "1").strip().lower() not in {"0", "false", "no", "off"}
scheduler_state: dict = {
    "status": "starting",
    "next_run_at": None,
    "last_started_at": None,
    "last_finished_at": None,
    "last_scan_id": None,
    "last_error": None,
    "retry_after": None,
}
WEB_ROOT = Path(__file__).resolve().parents[1] / "web"


def _get_service() -> RadarService:
    if service is None:
        raise HTTPException(status_code=503, detail="机会雷达后台正在启动或尚未就绪")
    return service


def _parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def _latest_scan_with_sources() -> dict | None:
    return next(
        (
            scan for scan in _get_service().store.list_scans(100)
            if int(scan.get("source_count") or 0) > 0 and scan.get("status") != "skipped"
        ),
        None,
    )


async def _run_scheduled_scan(source_ids: list[str]) -> None:
    if _get_service().is_scanning:
        scheduler_state["status"] = "waiting"
        scheduler_state["retry_after"] = (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(timespec="seconds")
        return

    scheduler_state["status"] = "running"
    scheduler_state["last_started_at"] = utc_now()
    scheduler_state["last_error"] = None
    try:
        result = await asyncio.to_thread(_get_service().scan_now, source_ids, max_sources=SCAN_BATCH_SIZE)
        scheduler_state["last_scan_id"] = result.get("id")
        scheduler_state["last_finished_at"] = result.get("finished_at") or utc_now()
        errors = result.get("errors") or []
        scheduler_state["last_error"] = f"{len(errors)} 个来源访问失败或受限" if errors else None
        if result.get("status") == "skipped":
            scheduler_state["retry_after"] = (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(timespec="seconds")
            scheduler_state["status"] = "waiting"
        else:
            scheduler_state["retry_after"] = None
            scheduler_state["status"] = result.get("status", "unknown")
    except Exception as exc:
        scheduler_state["last_finished_at"] = utc_now()
        scheduler_state["last_error"] = f"{type(exc).__name__}: {exc}"[:600]
        scheduler_state["retry_after"] = (datetime.now(timezone.utc) + timedelta(minutes=60)).isoformat(timespec="seconds")
        scheduler_state["status"] = "failed"


def _next_scan_at(latest: dict | None, now: datetime | None = None) -> datetime:
    current = now or datetime.now(timezone.utc)
    schedules = _source_schedules(current)
    due_at = min((_parse_timestamp(item["next_run_at"]) for item in schedules), default=current + timedelta(minutes=SCAN_INTERVAL_MINUTES))
    retry_after = _parse_timestamp(scheduler_state.get("retry_after"))
    return max(due_at, retry_after) if retry_after else due_at


def _source_schedules(now=None):
    from .scheduling import load_schedule
    current_service = _get_service()
    return load_schedule(current_service.store, current_service.sources, now, SCAN_INTERVAL_MINUTES)


async def _scheduler_loop() -> None:
    if not SCHEDULER_ENABLED:
        scheduler_state["status"] = "disabled"
        return

    last_maintenance_day = None
    while True:
        now = datetime.now(timezone.utc)
        # Resume a persisted source queue before creating a new scheduled scan.
        # A process restart must continue at the first unfinished source, not strand the tail.
        try:
            pending_scans = await asyncio.to_thread(_get_service().pending_scan_ids, 1)
            if pending_scans:
                scheduler_state["status"] = "resuming"
                resumed = await asyncio.to_thread(_get_service().resume_pending_scans, 1, max_sources=SCAN_BATCH_SIZE)
                if resumed:
                    result = resumed[-1]
                    scheduler_state["last_scan_id"] = result.get("id")
                    scheduler_state["last_finished_at"] = result.get("finished_at") or utc_now()
                    scheduler_state["status"] = result.get("status", "unknown")
                await asyncio.sleep(1)
                continue
        except Exception as exc:
            scheduler_state["last_error"] = f"scan resume: {type(exc).__name__}: {exc}"[:600]
        if last_maintenance_day != now.date():
            try:
                if await asyncio.to_thread(_get_service().maintain_sources):
                    last_maintenance_day = now.date()
            except Exception as exc:
                scheduler_state["last_error"] = f"source maintenance: {type(exc).__name__}: {exc}"[:600]
                last_maintenance_day = now.date()
        try:
            edition_result = await asyncio.to_thread(_get_service().scan_due_edition_watches)
            if edition_result.get("errors"):
                scheduler_state["last_edition_watch_error"] = f"{len(edition_result['errors'])} 个下一届追踪查询失败"
            elif edition_result.get("processed"):
                scheduler_state["last_edition_watch_at"] = utc_now()
                scheduler_state["last_edition_watch_count"] = edition_result.get("hits", 0)
        except Exception as exc:
            scheduler_state["last_edition_watch_error"] = f"{type(exc).__name__}: {exc}"[:400]
        latest = _latest_scan_with_sources()
        due_at = _next_scan_at(latest, now)

        if due_at <= now:
            source_ids = [item["source_id"] for item in _source_schedules(now) if item["due"]]
            if source_ids:
                await _run_scheduled_scan(source_ids)
                await asyncio.sleep(2)
                continue
            due_at = now + timedelta(minutes=1)

        scheduler_state["next_run_at"] = due_at.isoformat(timespec="seconds")
        if scheduler_state["status"] not in {"running", "disabled"}:
            scheduler_state["status"] = "waiting"
        await asyncio.sleep(min(60.0, max(1.0, (due_at - now).total_seconds())))


def _scheduler_snapshot() -> dict:
    latest = _latest_scan_with_sources()
    currently_scanning = _get_service().is_scanning
    next_run = None if currently_scanning or scheduler_state.get("status") == "running" else _next_scan_at(latest)
    latest_errors = (latest or {}).get("errors") or []
    last_error = scheduler_state.get("last_error")
    if not last_error and latest_errors:
        last_error = f"{len(latest_errors)} 个来源访问失败或受限"
    status = "disabled" if not SCHEDULER_ENABLED else "scanning" if currently_scanning else scheduler_state["status"]
    return {
        "enabled": SCHEDULER_ENABLED,
        "interval_minutes": SCAN_INTERVAL_MINUTES,
        "status": status,
        "next_run_at": next_run.isoformat(timespec="seconds") if next_run else None,
        "last_started_at": scheduler_state.get("last_started_at") or (latest or {}).get("started_at"),
        "last_finished_at": scheduler_state.get("last_finished_at") or (latest or {}).get("finished_at"),
        "last_scan_id": scheduler_state.get("last_scan_id") or (latest or {}).get("id"),
        "last_scan_status": (latest or {}).get("status"),
        "last_error": last_error,
        "sleep_catch_up_sources": sum(1 for item in _source_schedules() if item.get("due") and item.get("overdue_minutes", 0) >= item.get("interval_minutes", 360)),
        "last_edition_watch_at": scheduler_state.get("last_edition_watch_at"),
        "last_edition_watch_count": scheduler_state.get("last_edition_watch_count", 0),
        "last_edition_watch_error": scheduler_state.get("last_edition_watch_error"),
    }


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global service
    service = RadarService()
    task = asyncio.create_task(_scheduler_loop()) if SCHEDULER_ENABLED else None
    if not SCHEDULER_ENABLED:
        scheduler_state["status"] = "disabled"
    try:
        yield
    finally:
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        if service is not None:
            service.close()
            service = None


app = FastAPI(title="Personal Timeline Opportunity Radar", version=SERVICE_VERSION, lifespan=lifespan)


class FollowRequest(BaseModel):
    opportunity_ids: list[str] = Field(max_length=500)


class ScanRequest(BaseModel):
    source_ids: list[str] | None = None


class ReviewRequest(BaseModel):
    status: Literal["pending", "accepted", "rejected"]
    note: str = Field(default="", max_length=2000)



class ApplicationStatusRequest(BaseModel):
    status: Literal["not_applied", "applied_pending", "accepted", "rejected"]
    note: str = Field(default="", max_length=2000)


class OpportunityDateRequest(BaseModel):
    kind: Literal["registration_start", "deadline", "result_date"]
    date: str | None = None


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(WEB_ROOT / "index.html")


@app.get("/api/health")
def health():
    current_service = _get_service()
    return {
        "ok": True,
        "now": utc_now(),
        "database": str(current_service.store.path),
        **runtime_metadata(current_service),
    }


@app.get("/api/stats")
def stats():
    return _get_service().store.counts()


@app.get("/api/version")
def version():
    return runtime_metadata(_get_service())


@app.get("/api/scheduler")
def scheduler():
    return _scheduler_snapshot()


@app.get("/api/scheduler/sources")
def source_schedules():
    return _source_schedules()


@app.get("/api/sources")
def sources():
    return _get_service().store.list_sources()


@app.get("/api/source-candidates")
def source_candidates(limit: int = Query(default=100, ge=1, le=500)):
    from .source_discovery import list_candidates
    return list_candidates(_get_service().store, limit)


@app.get("/api/coverage")
def coverage():
    from .coverage import coverage_report, actual_coverage
    current_service = _get_service()
    since = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(timespec="seconds")
    report = coverage_report(current_service.sources, current_service.store.list_sources())
    report["actual_last_7_days"] = actual_coverage(current_service.store.list_coverage_attempts(since))
    report["actual_last_7_days"]["since"] = since
    return report


@app.post('/api/follows')
def follow(payload: FollowRequest):
    from .reminders import follow_opportunities
    return {'added': follow_opportunities(_get_service().store, payload.opportunity_ids)}


@app.get('/api/reminders')
def reminders():
    from .reminders import active_reminders
    return active_reminders(_get_service().store)


@app.get("/api/edition-watches")
def edition_watches():
    from .reminders import edition_watch_snapshot
    return edition_watch_snapshot(_get_service().store)


@app.get("/api/reminders/pending-notifications")
def pending_reminder_notifications():
    from .reminders import pending_notifications
    return pending_notifications(_get_service().store)


class NotificationAckRequest(BaseModel):
    notification_keys: list[str] = Field(max_length=200)


@app.post("/api/reminders/acknowledge")
def acknowledge_reminder_notifications(payload: NotificationAckRequest):
    from .reminders import acknowledge_notifications
    return {"acknowledged": acknowledge_notifications(_get_service().store, payload.notification_keys)}


@app.get("/api/diagnostics")
def diagnostics():
    current_service = _get_service()
    stale_after_minutes = max(SCAN_INTERVAL_MINUTES * 2, 720)
    return {
        **current_service.store.diagnostics(stale_after_minutes),
        "scheduler": _scheduler_snapshot(),
        "reminders": reminders(),
        "edition_watches": edition_watches(),
    }


@app.post("/api/scans", status_code=202)
def start_scan(background_tasks: BackgroundTasks, payload: ScanRequest | None = None):
    if _get_service().is_scanning:
        raise HTTPException(status_code=409, detail="已有扫描正在运行，请稍后刷新")
    source_ids = payload.source_ids if payload else None
    scan_id = _get_service().create_scan(source_ids)
    background_tasks.add_task(_get_service().run_scan, scan_id, source_ids, SCAN_BATCH_SIZE)
    return {"scan_id": scan_id, "status": "queued"}


@app.get("/api/scans")
def scans(limit: int = Query(default=20, ge=1, le=100)):
    return _get_service().store.list_scans(limit)


@app.get("/api/scans/{scan_id}")
def scan_detail(scan_id: str):
    result = _get_service().store.get_scan(scan_id)
    if not result:
        raise HTTPException(status_code=404, detail="Scan not found")
    return result


@app.get("/api/discoveries")
def discoveries(source_id: str | None = None, limit: int = Query(default=100, ge=1, le=500)):
    return _get_service().store.list_discoveries(source_id, limit)


@app.get("/api/catalog-leads")
def catalog_leads(limit: int = Query(default=100, ge=1, le=500)):
    return _get_service().store.list_catalog_leads(limit)


@app.get("/api/opportunities")
def opportunities(
    category: str | None = None,
    deadline_status: str | None = None,
    review_status: str | None = None,
    q: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    include_history: bool = False,
):
    return _get_service().store.list_opportunities(
        category, deadline_status, review_status, q, limit, offset, include_history=include_history
    )


@app.get("/api/opportunities/{opportunity_id}")
def opportunity_detail(opportunity_id: str):
    result = _get_service().store.get_opportunity(opportunity_id)
    if not result:
        raise HTTPException(status_code=404,detail="Opportunity not found")
    return result


@app.get("/api/benchmark")
def benchmark():
    from .benchmark import evaluate
    return evaluate(_get_service().store.path)


@app.patch("/api/opportunities/{opportunity_id}/review")
def review_opportunity(opportunity_id: str, payload: ReviewRequest):
    result = _get_service().store.review_opportunity(opportunity_id, payload.status, payload.note)
    if not result:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    return result


@app.patch("/api/opportunities/{opportunity_id}/application")
def update_application_status(opportunity_id: str, payload: ApplicationStatusRequest):
    try:
        result = _get_service().store.update_application_status(opportunity_id, payload.status, payload.note)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not result:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    return result


@app.patch("/api/opportunities/{opportunity_id}/dates")
def update_opportunity_date(opportunity_id: str, payload: OpportunityDateRequest):
    try:
        result = _get_service().store.update_opportunity_date(opportunity_id, payload.kind, payload.date)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid date or date kind") from exc
    if not result:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    return result
