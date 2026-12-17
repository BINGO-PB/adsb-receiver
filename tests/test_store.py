"""Tests for the aircraft history store (SQLite, no PostgreSQL needed)."""

from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError

from src.store import AircraftStore


def report(**overrides: object) -> dict[str, object]:
    """Build one report as produced by the ingestion service."""
    base: dict[str, object] = {
        "icao": "ABC123",
        "callsign": "TST1234",
        "latitude": -22.9,
        "longitude": -43.2,
        "altitude": 12000.0,
        "velocity": 420.0,
        "heading": 87.0,
        "vertical_rate": -640.0,
        "distance_km": 12.5,
        "azimuth": 231.4,
    }
    base.update(overrides)
    return base


@pytest.mark.asyncio
async def test_insert_and_query(tmp_path: Path) -> None:
    """Rows are stored newest-first and positions are de-duplicated by ICAO."""
    store = AircraftStore(f"sqlite:///{tmp_path / 'adsb.db'}")
    await store.ensure_schema()

    assert await store.insert_reports([report()]) == 1
    assert (
        await store.insert_reports(
            [report(latitude=-22.95), report(icao="DEF456", latitude=-23.0, longitude=-44.0)]
        )
        == 2
    )
    assert await store.insert_reports([]) == 0

    latest = await store.latest_reports(2)
    assert [row["icao"] for row in latest] == ["DEF456", "ABC123"]
    assert latest[1]["latitude"] == -22.95
    assert latest[0]["created_at"] is not None

    positions = await store.latest_positions()
    assert {row["icao"] for row in positions} == {"ABC123", "DEF456"}
    by_icao = {row["icao"]: row for row in positions}
    assert by_icao["ABC123"]["latitude"] == -22.95  # the newest row wins

    stats = await store.stats()
    assert stats["rows"] == 3
    assert stats["aircraft"] == 2
    assert stats["first_seen"] is not None
    assert stats["last_seen"] is not None

    store.dispose()


@pytest.mark.asyncio
async def test_distance_and_azimuth_roundtrip(tmp_path: Path) -> None:
    """Distance/azimuth relative to the receiver are stored and read back."""
    store = AircraftStore(f"sqlite:///{tmp_path / 'adsb.db'}")
    await store.ensure_schema()

    await store.insert_reports([report(distance_km=42.75, azimuth=118.0)])

    row = (await store.latest_reports(1))[0]
    assert row["distance_km"] == 42.75
    assert row["azimuth"] == 118.0
    assert row["altitude"] == 12000.0

    store.dispose()


@pytest.mark.asyncio
async def test_ensure_schema_adds_new_columns_to_an_old_table(tmp_path: Path) -> None:
    """An existing table without the new columns is migrated in place."""
    import sqlite3

    path = tmp_path / "old.db"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE aircraft_reports ("
            "id INTEGER PRIMARY KEY, icao_address VARCHAR(6) NOT NULL, "
            "callsign VARCHAR(8), latitude FLOAT, longitude FLOAT, altitude FLOAT, "
            "velocity FLOAT, heading FLOAT, vertical_rate FLOAT, "
            "created_at DATETIME, updated_at DATETIME)"
        )

    store = AircraftStore(f"sqlite:///{path}")
    await store.ensure_schema()
    await store.insert_reports([report(distance_km=5.0, azimuth=90.0)])

    row = (await store.latest_reports(1))[0]
    assert row["distance_km"] == 5.0
    assert row["azimuth"] == 90.0

    store.dispose()


@pytest.mark.asyncio
async def test_stats_on_empty_table(tmp_path: Path) -> None:
    """An empty database reports zeroes, not an error."""
    store = AircraftStore(f"sqlite:///{tmp_path / 'empty.db'}")
    await store.ensure_schema()

    stats = await store.stats()

    assert stats == {"rows": 0, "aircraft": 0, "first_seen": None, "last_seen": None}
    assert await store.latest_reports() == []
    assert await store.latest_positions() == []
    store.dispose()


@pytest.mark.asyncio
async def test_unreachable_database_raises(tmp_path: Path) -> None:
    """A broken URL surfaces as an exception the API turns into a 503."""
    store = AircraftStore(f"sqlite:///{tmp_path / 'missing' / 'dir' / 'adsb.db'}")

    with pytest.raises(OperationalError):
        await store.ensure_schema()
    store.dispose()
