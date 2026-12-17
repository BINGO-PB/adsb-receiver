"""Tests for the local web UI endpoints."""

from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer

from src.config import Settings
from src.webapp import create_app

LIVE_AIRCRAFT = {
    "icao": "ABC123",
    "callsign": "TST1234",
    "latitude": -22.9,
    "longitude": -43.2,
    "altitude": 12000.0,
    "velocity": 420.0,
    "heading": 87.0,
    "vertical_rate": -640.0,
    "on_ground": False,
}


class FakeStore:
    """In-memory stand-in for :class:`src.store.AircraftStore`."""

    async def ensure_schema(self) -> None:
        return None

    async def stats(self) -> dict[str, Any]:
        return {
            "rows": 3,
            "aircraft": 2,
            "first_seen": "2026-01-01T00:00:00",
            "last_seen": "2026-01-01T00:05:00",
        }

    async def latest_reports(self, limit: int = 100) -> list[dict[str, Any]]:
        return [
            {
                "id": 3,
                "icao": "ABC123",
                "callsign": "TST1234",
                "latitude": -22.9,
                "longitude": -43.2,
                "altitude": 12000.0,
                "velocity": 420.0,
                "heading": 87.0,
                "vertical_rate": -640.0,
                "created_at": "2026-01-01T00:05:00",
                "updated_at": "2026-01-01T00:05:00",
            }
        ][:limit]

    async def latest_positions(self) -> list[dict[str, Any]]:
        return [dict(LIVE_AIRCRAFT, icao="OLD1")]

    def dispose(self) -> None:
        return None


class FakeTelemetry:
    async def collect(self) -> dict[str, Any]:
        return {
            "reachable": True,
            "dump1090": "active",
            "watchdog": "active",
            "dongle_present": True,
            "cpu_temp_c": 48.2,
        }


class FakeIngest:
    def __init__(self, ok: bool = True) -> None:
        self.last: dict[str, Any] = {
            "ok": ok,
            "aircraft": [LIVE_AIRCRAFT],
            "count": 1,
            "positions": 1,
            "inserted": 1,
            "updated_at": "2026-01-01T00:05:00+00:00",
            "source": "ssh:/run/dump1090-fa/aircraft.json",
            "error": None if ok else "aircraft.json is empty",
            "db_error": None,
        }

    async def run(self) -> None:
        return None


class FakeClient:
    async def close(self) -> None:
        return None


def make_state(ok: bool = True) -> Any:
    """Build a state object with every external dependency faked."""
    return SimpleNamespace(
        settings=Settings(_env_file=None),
        started_at="2026-01-01T00:00:00+00:00",
        client=FakeClient(),
        telemetry_service=FakeTelemetry(),
        store=FakeStore(),
        ingest=FakeIngest(ok),
        telemetry={
            "reachable": True,
            "dump1090": "active",
            "watchdog": "active",
            "dongle_present": True,
        },
        tasks=[],
    )


async def get_json(app: Any, path: str) -> tuple[int, dict[str, Any]]:
    """GET ``path`` and decode the JSON body."""
    async with TestClient(TestServer(app)) as client:
        response = await client.get(path)
        return response.status, await response.json()


@pytest.mark.asyncio
async def test_status_combines_device_feed_and_database() -> None:
    """``/api/status`` is the single call the page needs."""
    app = create_app(Settings(_env_file=None), state=make_state())

    status, payload = await get_json(app, "/api/status")

    assert status == 200
    assert payload["device"]["dump1090"] == "active"
    assert payload["adsb"]["count"] == 1
    assert payload["adsb"]["source"].startswith("ssh:")
    assert payload["database"] == {
        "ok": True,
        "rows": 3,
        "aircraft": 2,
        "first_seen": "2026-01-01T00:00:00",
        "last_seen": "2026-01-01T00:05:00",
    }
    assert payload["app"]["version"]


@pytest.mark.asyncio
async def test_reports_returns_latest_rows() -> None:
    """``/api/reports`` mirrors the newest database rows."""
    app = create_app(Settings(_env_file=None), state=make_state())

    status, payload = await get_json(app, "/api/reports?limit=10")

    assert status == 200
    assert payload["count"] == 1
    assert payload["reports"][0]["icao"] == "ABC123"


@pytest.mark.asyncio
async def test_reports_clamps_invalid_limit() -> None:
    """A garbage ``limit`` falls back to the configured default."""
    app = create_app(Settings(_env_file=None), state=make_state())

    status, payload = await get_json(app, "/api/reports?limit=abc")

    assert status == 200
    assert payload["limit"] == Settings(_env_file=None).reports_default_limit


@pytest.mark.asyncio
async def test_aircraft_uses_the_live_snapshot() -> None:
    """With a healthy feed the live positions are returned as fresh."""
    app = create_app(Settings(_env_file=None), state=make_state())

    status, payload = await get_json(app, "/api/aircraft")

    assert status == 200
    assert payload["stale"] is False
    assert payload["aircraft"][0]["icao"] == "ABC123"


@pytest.mark.asyncio
async def test_aircraft_falls_back_to_database_when_feed_is_down() -> None:
    """Without a feed the map still shows the last known positions."""
    app = create_app(Settings(_env_file=None), state=make_state(ok=False))

    status, payload = await get_json(app, "/api/aircraft")

    assert status == 200
    assert payload["stale"] is True
    assert payload["aircraft"][0]["icao"] == "OLD1"
    assert "aircraft.json" in payload["error"]


@pytest.mark.asyncio
async def test_health_endpoint_summarises_services() -> None:
    """``/health`` keeps working for scripts and the README example."""
    state = make_state()
    app = create_app(Settings(_env_file=None), state=state)

    async with TestClient(TestServer(app)) as client:
        response = await client.get("/health")
        payload = await response.json()

    assert payload["status"] == "healthy"
    assert payload["services"]["dump1090-fa"] == "active"
    assert payload["services"]["rtlsdr"] == "healthy"
    assert payload["services"]["database"] == "healthy"


@pytest.mark.asyncio
async def test_index_page_is_served() -> None:
    """The single page ships with the Leaflet/OSM map."""
    app = create_app(Settings(_env_file=None), state=make_state())

    async with TestClient(TestServer(app)) as client:
        response = await client.get("/")
        body = await response.text()

    assert response.status == 200
    assert "OpenStreetMap" in body
    assert "leaflet" in body.lower()
    assert "/api/reports" in body
