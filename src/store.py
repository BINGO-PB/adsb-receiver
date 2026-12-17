"""Aircraft history stored in the database.

SQLAlchemy is used in **synchronous** mode and the calls are dispatched to a
worker thread: all the heavy lifting of the web UI stays in the event loop and
``sqlalchemy.ext.asyncio`` (greenlet) is not needed here.
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Engine, create_engine, func, inspect, select, text
from sqlalchemy.orm import Session

from src.models import AircraftReport, Base

logger = logging.getLogger(__name__)


def row_to_dict(report: AircraftReport) -> dict[str, Any]:
    """Serialise one report for the JSON API."""
    return {
        "id": report.id,
        "icao": report.icao_address,
        "callsign": report.callsign,
        "latitude": report.latitude,
        "longitude": report.longitude,
        "altitude": report.altitude,
        "velocity": report.velocity,
        "heading": report.heading,
        "vertical_rate": report.vertical_rate,
        "distance_km": report.distance_km,
        "azimuth": report.azimuth,
        "created_at": report.created_at.isoformat() if report.created_at else None,
        "updated_at": report.updated_at.isoformat() if report.updated_at else None,
    }


class AircraftStore:
    """Persist and query aircraft reports."""

    def __init__(self, database_url: str, echo: bool = False) -> None:
        """Create the engine (connections are lazy)."""
        self.database_url = database_url
        self.engine: Engine = create_engine(
            database_url,
            echo=echo,
            pool_pre_ping=True,
            future=True,
        )

    # ------------------------------------------------------------------ schema
    async def ensure_schema(self) -> None:
        """Create the tables if they do not exist."""
        await asyncio.to_thread(self._create_schema)

    def _create_schema(self) -> None:
        Base.metadata.create_all(self.engine)
        self._add_missing_columns()

    def _add_missing_columns(self) -> None:
        """Add columns introduced after the table was created (lightweight migration)."""
        inspector = inspect(self.engine)
        table = AircraftReport.__tablename__
        if not inspector.has_table(table):
            return
        existing = {column["name"] for column in inspector.get_columns(table)}
        for column in AircraftReport.__table__.columns:
            if column.name in existing:
                continue
            ddl_type = column.type.compile(dialect=self.engine.dialect)
            logger.info(f"Adding column {table}.{column.name} ({ddl_type})")
            with self.engine.begin() as connection:
                connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column.name} {ddl_type}"))

    # ------------------------------------------------------------------ writes
    async def insert_reports(self, reports: list[dict[str, Any]]) -> int:
        """Insert one row per report; returns how many were written."""
        if not reports:
            return 0
        return await asyncio.to_thread(self._insert_reports, reports)

    def _insert_reports(self, reports: list[dict[str, Any]]) -> int:
        now = datetime.now(timezone.utc).replace(tzinfo=None)  # naive UTC column
        with Session(self.engine) as session:
            for item in reports:
                session.add(
                    AircraftReport(
                        icao_address=item["icao"],
                        callsign=item.get("callsign"),
                        latitude=item.get("latitude"),
                        longitude=item.get("longitude"),
                        altitude=item.get("altitude"),
                        velocity=item.get("velocity"),
                        heading=item.get("heading"),
                        vertical_rate=item.get("vertical_rate"),
                        distance_km=item.get("distance_km"),
                        azimuth=item.get("azimuth"),
                        created_at=now,
                        updated_at=now,
                    )
                )
            session.commit()
        return len(reports)

    # ------------------------------------------------------------------- reads
    async def latest_reports(self, limit: int = 100) -> list[dict[str, Any]]:
        """Most recent rows, newest first."""
        return await asyncio.to_thread(self._latest_reports, limit)

    def _latest_reports(self, limit: int) -> list[dict[str, Any]]:
        stmt = select(AircraftReport).order_by(AircraftReport.id.desc()).limit(limit)
        with Session(self.engine) as session:
            return [row_to_dict(row) for row in session.scalars(stmt)]

    async def latest_positions(self) -> list[dict[str, Any]]:
        """Last known position of every aircraft that ever reported one."""
        return await asyncio.to_thread(self._latest_positions)

    def _latest_positions(self) -> list[dict[str, Any]]:
        last_ids: Any = (
            select(func.max(AircraftReport.id))
            .where(AircraftReport.latitude.is_not(None))
            .where(AircraftReport.longitude.is_not(None))
            .group_by(AircraftReport.icao_address)
        )
        stmt: Any = (
            select(AircraftReport)
            .where(AircraftReport.id.in_(last_ids))
            .order_by(AircraftReport.updated_at.desc())
        )
        with Session(self.engine) as session:
            return [row_to_dict(row) for row in session.scalars(stmt)]

    async def stats(self) -> dict[str, Any]:
        """Row/aircraft counters and the covered time range."""
        return await asyncio.to_thread(self._stats)

    def _stats(self) -> dict[str, Any]:
        stmt: Any = select(
            func.count(AircraftReport.id),
            func.count(func.distinct(AircraftReport.icao_address)),
            func.min(AircraftReport.created_at),
            func.max(AircraftReport.created_at),
        )
        with Session(self.engine) as session:
            rows, aircraft, first_seen, last_seen = session.execute(stmt).one()

        return {
            "rows": int(rows or 0),
            "aircraft": int(aircraft or 0),
            "first_seen": first_seen.isoformat() if first_seen else None,
            "last_seen": last_seen.isoformat() if last_seen else None,
        }

    # ----------------------------------------------------------------- cleanup
    def dispose(self) -> None:
        """Release the connection pool."""
        self.engine.dispose()
