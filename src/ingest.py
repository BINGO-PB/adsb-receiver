"""Poll the live aircraft feed and record the history in the database.

A row is written only when the aircraft actually moved (``INGEST_MIN_DELTA``)
or when the last stored row is older than ``INGEST_MAX_AGE``; without that,
a busy receiver would write tens of thousands of identical rows per hour.
"""

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any

from src.adsb_source import AircraftSource
from src.config import Settings
from src.geo import relative_position
from src.store import AircraftStore

logger = logging.getLogger(__name__)


def _now() -> str:
    """ISO-8601 timestamp in UTC."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class IngestionService:
    """Keep ``last`` (live snapshot) and the database in sync with dump1090."""

    def __init__(
        self,
        settings: Settings,
        source: AircraftSource,
        store: AircraftStore,
    ) -> None:
        """Initialize the service."""
        self.settings = settings
        self.source = source
        self.store = store
        self.last: dict[str, Any] = {
            "ok": False,
            "aircraft": [],
            "count": 0,
            "positions": 0,
            "inserted": 0,
            "updated_at": None,
            "source": None,
            "error": None,
            "db_error": None,
            "receiver": None,
        }
        # icao -> (lat, lon, monotonic timestamp of the last stored row)
        self._seen: dict[str, tuple[float, float, float]] = {}

    # ------------------------------------------------------------------ filter
    def add_relative_position(self, aircraft: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Fill ``distance_km`` and ``azimuth`` from the receiver position.

        Values stay ``None`` when the receiver coordinates are not configured
        or the aircraft has no decoded position yet.
        """
        location = self.settings.receiver_location
        if location is None:
            return aircraft
        receiver_lat, receiver_lon = location
        for item in aircraft:
            position = relative_position(
                receiver_lat, receiver_lon, item.get("latitude"), item.get("longitude")
            )
            if position is None:
                item["distance_km"] = None
                item["azimuth"] = None
            else:
                item["distance_km"], item["azimuth"] = position
        return aircraft

    def rows_to_store(
        self, aircraft: list[dict[str, Any]], now: float | None = None
    ) -> list[dict[str, Any]]:
        """Keep only the aircraft that should produce a new database row."""
        moment = now if now is not None else time.monotonic()
        delta = self.settings.ingest_min_delta
        max_age = self.settings.ingest_max_age
        rows: list[dict[str, Any]] = []

        for item in aircraft:
            latitude = item.get("latitude")
            longitude = item.get("longitude")
            if latitude is None or longitude is None:
                continue  # no position: nothing worth plotting

            key = str(item["icao"])
            previous = self._seen.get(key)
            if previous is not None:
                prev_lat, prev_lon, stored_at = previous
                moved = abs(latitude - prev_lat) + abs(longitude - prev_lon)
                if moved < delta and (moment - stored_at) < max_age:
                    continue

            self._seen[key] = (latitude, longitude, moment)
            rows.append(item)

        cutoff = moment - max(max_age * 10, 600)
        self._seen = {key: value for key, value in self._seen.items() if value[2] >= cutoff}
        return rows

    # -------------------------------------------------------------------- poll
    async def poll(self) -> int:
        """Fetch the feed, update the snapshot and store new rows."""
        try:
            snapshot = await self.source.fetch()
        except Exception as e:
            self.last.update(ok=False, error=str(e), updated_at=_now())
            logger.warning(f"Aircraft feed unavailable: {e}")
            return 0

        aircraft = self.add_relative_position(snapshot["aircraft"])
        self.last.update(
            ok=True,
            error=None,
            source=snapshot.get("source"),
            aircraft=aircraft,
            count=len(aircraft),
            positions=sum(1 for item in aircraft if item.get("latitude") is not None),
            updated_at=snapshot.get("fetched_at") or _now(),
            inserted=0,
            receiver_location=self.settings.receiver_location,
        )

        rows = self.rows_to_store(aircraft)
        try:
            inserted = await self.store.insert_reports(rows)
        except Exception as e:
            self.last.update(db_error=str(e)[:300], inserted=0)
            logger.warning(f"Cannot store reports: {e}")
            return 0

        self.last.update(db_error=None, inserted=inserted)
        await self._refresh_receiver_stats()
        return inserted

    async def _refresh_receiver_stats(self) -> None:
        """Keep the decoder statistics for the UI (best effort)."""
        try:
            self.last["receiver"] = await self.source.fetch_stats()
        except Exception as e:
            self.last["receiver"] = {"error": str(e)[:200]}

    async def run(self) -> None:
        """Poll forever (cancelled when the web server stops)."""
        interval = max(self.settings.ingest_interval, 2)
        logger.info(f"Ingestion started (every {interval}s)")
        while True:
            try:
                await self.poll()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # pragma: no cover - defensive
                logger.error(f"Ingestion error: {e}")
            await asyncio.sleep(interval)
