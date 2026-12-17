"""Local web UI for the ADS-B receiver.

Serves a single page (``src/web_static/index.html``) plus a small JSON API:

* ``/api/status``    - device telemetry, feed state and database counters
* ``/api/aircraft``  - live positions (falls back to the last stored positions)
* ``/api/reports``   - the latest rows written to the database
* ``/health``        - compact health summary (kept for monitoring scripts)

Run with ``python -m src.webapp`` (the page is served on ``LOCAL_PORT``).
"""

import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aiohttp import web

from src import __version__
from src.adsb_source import AircraftSource
from src.config import Settings, get_settings
from src.ingest import IngestionService
from src.logging_config import setup_logging
from src.pi_client import PiClient
from src.store import AircraftStore
from src.telemetry import TelemetryService

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "web_static"


def _now() -> str:
    """ISO-8601 timestamp in UTC."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AppState:
    """Services and caches shared by the request handlers."""

    def __init__(self, settings: Settings) -> None:
        """Wire the services (no I/O happens here)."""
        self.settings = settings
        self.started_at = _now()
        self.client = PiClient(settings)
        self.telemetry_service = TelemetryService(self.client)
        self.source = AircraftSource(settings, self.client)
        self.store = AircraftStore(settings.database_url, settings.database_echo)
        self.ingest = IngestionService(settings, self.source, self.store)
        self.telemetry: dict[str, Any] = {
            "reachable": None,
            "collected_at": None,
            "error": "waiting for the first sample",
        }
        self.tasks: list[asyncio.Task[None]] = []


STATE_KEY: "web.AppKey[AppState]" = web.AppKey("state", AppState)


def _state(request: web.Request) -> AppState:
    """Typed access to the shared state."""
    return request.app[STATE_KEY]


# --------------------------------------------------------------------- handlers
async def handle_index(request: web.Request) -> web.FileResponse:
    """Serve the single-page UI."""
    return web.FileResponse(STATIC_DIR / "index.html")


async def _database_status(state: AppState) -> dict[str, Any]:
    """Database counters, or the error that prevents them."""
    try:
        stats = await state.store.stats()
    except Exception as e:
        return {"ok": False, "error": str(e)[:300]}
    return {"ok": True, **stats}


async def handle_status(request: web.Request) -> web.Response:
    """Telemetry + feed + database, everything the page needs in one call."""
    state = _state(request)
    last = state.ingest.last

    return web.json_response(
        {
            "app": {
                "version": __version__,
                "started_at": state.started_at,
                "server_time": _now(),
            },
            "config": {
                "raspberry_host": state.settings.raspberry_host,
                "ingest_interval": state.settings.ingest_interval,
                "telemetry_interval": state.settings.telemetry_interval,
                "reports_limit": state.settings.reports_default_limit,
                "receiver_latitude": state.settings.receiver_latitude,
                "receiver_longitude": state.settings.receiver_longitude,
            },
            "device": state.telemetry,
            "adsb": {
                "ok": last.get("ok", False),
                "source": last.get("source"),
                "count": last.get("count", 0),
                "positions": last.get("positions", 0),
                "inserted": last.get("inserted", 0),
                "updated_at": last.get("updated_at"),
                "error": last.get("error"),
                "db_error": last.get("db_error"),
                "receiver": last.get("receiver"),
            },
            "database": await _database_status(state),
        }
    )


async def handle_aircraft(request: web.Request) -> web.Response:
    """Live positions; the last stored ones when the feed is unreachable."""
    state = _state(request)
    last = state.ingest.last

    if last.get("ok"):
        return web.json_response(
            {
                "aircraft": last.get("aircraft", []),
                "updated_at": last.get("updated_at"),
                "stale": False,
                "error": None,
            }
        )

    try:
        rows = await state.store.latest_positions()
    except Exception:
        rows = []

    return web.json_response(
        {
            "aircraft": rows,
            "updated_at": last.get("updated_at"),
            "stale": True,
            "error": last.get("error"),
        }
    )


async def handle_reports(request: web.Request) -> web.Response:
    """Latest rows of the aircraft history."""
    state = _state(request)
    try:
        limit = int(request.query.get("limit", str(state.settings.reports_default_limit)))
    except ValueError:
        limit = state.settings.reports_default_limit
    limit = max(1, min(limit, 1000))

    try:
        rows = await state.store.latest_reports(limit)
    except Exception as e:
        return web.json_response({"reports": [], "error": str(e)[:300]}, status=503)

    return web.json_response({"reports": rows, "count": len(rows), "limit": limit})


async def handle_health(request: web.Request) -> web.Response:
    """Compact health summary (used by scripts and the old README curl)."""
    state = _state(request)
    telemetry = state.telemetry
    database = await _database_status(state)

    services = {
        "raspberry": "healthy" if telemetry.get("reachable") else "unreachable",
        "dump1090-fa": telemetry.get("dump1090") or "unknown",
        "rtlsdr": "healthy" if telemetry.get("dongle_present") else "not found",
        "watchdog": telemetry.get("watchdog") or "unknown",
        "database": "healthy" if database.get("ok") else "error",
    }
    healthy = (
        services["raspberry"] == "healthy"
        and services["dump1090-fa"] == "active"
        and services["rtlsdr"] == "healthy"
        and database.get("ok", False)
    )
    return web.json_response({"status": "healthy" if healthy else "degraded", "services": services})


# ---------------------------------------------------------------- background work
async def _telemetry_loop(state: AppState) -> None:
    """Refresh the telemetry snapshot periodically."""
    interval = max(state.settings.telemetry_interval, 2)
    while True:
        try:
            state.telemetry = await state.telemetry_service.collect()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # pragma: no cover - defensive
            state.telemetry = {"reachable": False, "error": str(e), "collected_at": _now()}
        await asyncio.sleep(interval)


# ------------------------------------------------------------------ app lifecycle
async def _on_startup(app: web.Application) -> None:
    """Create the schema and start the background loops."""
    state: AppState = app[STATE_KEY]

    try:
        await state.store.ensure_schema()
        logger.info("Database schema ready")
    except Exception as e:
        logger.error(f"Database unavailable ({e}); the UI keeps running without history")

    state.tasks.append(asyncio.create_task(_telemetry_loop(state), name="telemetry"))
    if state.settings.ingest_enabled:
        state.tasks.append(asyncio.create_task(state.ingest.run(), name="ingest"))


async def _on_cleanup(app: web.Application) -> None:
    """Stop the loops and release connections."""
    state: AppState = app[STATE_KEY]

    for task in state.tasks:
        task.cancel()
    if state.tasks:
        await asyncio.gather(*state.tasks, return_exceptions=True)
    state.tasks.clear()

    await state.client.close()
    state.store.dispose()
    logger.info("Web server stopped")


def create_app(settings: Settings, state: AppState | None = None) -> web.Application:
    """Build the aiohttp application (``state`` is injectable for tests)."""
    app = web.Application()
    app[STATE_KEY] = state or AppState(settings)

    app.router.add_get("/", handle_index)
    app.router.add_get("/health", handle_health)
    app.router.add_get("/api/health", handle_health)
    app.router.add_get("/api/status", handle_status)
    app.router.add_get("/api/aircraft", handle_aircraft)
    app.router.add_get("/api/reports", handle_reports)
    app.router.add_static("/static", STATIC_DIR)

    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)
    return app


async def serve(settings: Settings | None = None, init_logging: bool = True) -> None:
    """Run the web server until cancelled."""
    settings = settings or get_settings()
    if init_logging:
        setup_logging(settings.log_level, settings.log_format)

    app = create_app(settings)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, settings.local_host, settings.local_port)
    await site.start()

    host = "localhost" if settings.local_host in {"0.0.0.0", ""} else settings.local_host
    logger.info(f"Web UI available at http://{host}:{settings.local_port}")

    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(serve())
