"""Database models and ORM setup."""

from datetime import datetime
from typing import Any

from sqlalchemy import Column, DateTime, Float, Integer, String, create_engine
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    """Base class for ORM models."""

    pass


class AircraftReport(Base):
    """Aircraft position report model."""

    __tablename__ = "aircraft_reports"

    id = Column(Integer, primary_key=True)
    icao_address = Column(String(6), nullable=False, index=True)
    callsign = Column(String(8), nullable=True)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    altitude = Column(Float, nullable=True)
    velocity = Column(Float, nullable=True)
    heading = Column(Float, nullable=True)
    vertical_rate = Column(Float, nullable=True)
    # Relative to the receiver position (see RECEIVER_LATITUDE/LONGITUDE).
    distance_km = Column(Float, nullable=True)
    azimuth = Column(Float, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    def __repr__(self) -> str:
        """String representation."""
        return (
            f"AircraftReport(icao={self.icao_address}, "
            f"callsign={self.callsign}, "
            f"lat={self.latitude}, lon={self.longitude})"
        )


class HealthCheck(Base):
    """Health check status model."""

    __tablename__ = "health_checks"

    id = Column(Integer, primary_key=True)
    service_name = Column(String(100), nullable=False)
    status = Column(String(20), nullable=False)
    message = Column(String(500), nullable=True)
    checked_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    def __repr__(self) -> str:
        """String representation."""
        return f"HealthCheck(service={self.service_name}, status={self.status})"


async def init_db(database_url: str) -> None:
    """Initialize database with async engine."""
    engine: AsyncEngine = create_async_engine(
        database_url,
        echo=False,
        future=True,
    )

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    await engine.dispose()


def get_sync_engine(database_url: str) -> Any:
    """Get synchronous engine for migrations."""
    return create_engine(database_url)


async def get_async_session(
    database_url: str,
) -> sessionmaker[Any]:
    """Get async session factory."""
    engine: AsyncEngine = create_async_engine(
        database_url,
        echo=False,
        future=True,
    )
    return sessionmaker(  # type: ignore
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
        future=True,
    )
