"""Tests for the dump1090 feed parser and the ingestion filter."""

import pytest

from src.adsb_source import number, parse_aircraft_json, parse_stats
from src.config import Settings
from src.ingest import IngestionService

PAYLOAD = {
    "now": 1700000000.5,
    "messages": 12345,
    "aircraft": [
        {
            "hex": "a1b2c3",
            "flight": "AZU1234 ",
            "lat": -22.91,
            "lon": -43.16,
            "alt_baro": 12000,
            "gs": 420.5,
            "track": 87.3,
            "baro_rate": -640,
            "seen": 0.2,
            "squawk": "1234",
        },
        {
            "hex": "d4e5f6",
            "lat": -22.5,
            "lon": -43.5,
            "alt_baro": "ground",
            "geom_rate": 0,
        },
        {"hex": "", "lat": 1.0},  # no ICAO: discarded
        {"lat": 1.0},  # no hex: discarded
        "lixo",  # not a dict: discarded
    ],
}


def test_parse_aircraft_json_normalises_fields() -> None:
    """dump1090 field names become the UI shape."""
    aircraft = parse_aircraft_json(PAYLOAD)

    assert len(aircraft) == 2

    first = aircraft[0]
    assert first["icao"] == "A1B2C3"
    assert first["callsign"] == "AZU1234"
    assert first["latitude"] == -22.91
    assert first["altitude"] == 12000.0
    assert first["velocity"] == 420.5
    assert first["heading"] == 87.3
    assert first["vertical_rate"] == -640.0
    assert first["on_ground"] is False
    assert first["squawk"] == "1234"

    second = aircraft[1]
    assert second["on_ground"] is True
    assert second["altitude"] is None  # "ground" is not a number
    assert second["vertical_rate"] == 0.0  # falls back to geom_rate
    assert second["callsign"] is None


def test_parse_aircraft_json_accepts_json_text() -> None:
    """The raw bytes of aircraft.json are parsed as well."""
    assert len(parse_aircraft_json('{"aircraft": [{"hex": "abc123"}]}')) == 1


def test_parse_aircraft_json_rejects_wrong_shape() -> None:
    """A non-object payload is a feed error, not an empty list."""
    with pytest.raises(ValueError):
        parse_aircraft_json([])


def test_parse_stats_reads_the_window() -> None:
    """The decoder statistics explain an empty map."""
    payload = {
        "last1min": {
            "start": 100.0,
            "end": 160.0,
            "messages": 0,
            "local": {
                "samples_processed": 144048128,
                "samples_dropped": 0,
                "accepted": [0],
                "bad": 6083643,
                "unknown_icao": 606202,
                "noise": -32.1,
                "gain_db": 49.6,
            },
        }
    }

    stats = parse_stats(payload)

    assert stats["window_seconds"] == 60.0
    assert stats["messages_accepted"] == 0
    assert stats["bad"] == 6083643
    assert stats["noise_db"] == -32.1
    assert stats["gain_db"] == 49.6
    assert stats["samples_dropped"] == 0


def test_parse_stats_rejects_payload_without_window() -> None:
    """A malformed stats.json is an error, not zeros."""
    with pytest.raises(ValueError):
        parse_stats({"aircraft": []})


def test_number_handles_dump1090_quirks() -> None:
    """Numbers, numeric strings and the 'ground' marker."""
    assert number(12) == 12.0
    assert number("12.5") == 12.5
    assert number("ground") is None
    assert number(None) is None
    assert number(True) is None


class FakeSource:
    """Feed stub returning a fixed list of aircraft."""

    def __init__(self, aircraft: list[dict[str, object]]) -> None:
        self.aircraft = aircraft
        self.calls = 0

    async def fetch(self) -> dict[str, object]:
        self.calls += 1
        return {
            "aircraft": self.aircraft,
            "fetched_at": "2026-01-01T00:00:00+00:00",
            "source": "test",
        }


class FakeStore:
    """Store stub recording what would be written."""

    def __init__(self, fail: bool = False) -> None:
        self.written: list[list[dict[str, object]]] = []
        self.fail = fail

    async def insert_reports(self, reports: list[dict[str, object]]) -> int:
        if self.fail:
            raise RuntimeError("banco fora do ar")
        self.written.append(reports)
        return len(reports)


def make_service(
    aircraft: list[dict[str, object]],
    store: FakeStore | None = None,
    **settings_kwargs: object,
) -> tuple[IngestionService, FakeSource, FakeStore]:
    settings = Settings(
        _env_file=None, ingest_min_delta=0.001, ingest_max_age=60, **settings_kwargs
    )
    source = FakeSource(aircraft)
    fake_store = store or FakeStore()
    return IngestionService(settings, source, fake_store), source, fake_store  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_poll_stores_only_moving_aircraft() -> None:
    """Identical positions are skipped; movement produces a row."""
    plane = {"icao": "ABC123", "latitude": -22.0, "longitude": -43.0}
    service, source, store = make_service([plane])

    assert await service.poll() == 1
    assert await service.poll() == 0  # same position, inside ingest_max_age

    source.aircraft = [{"icao": "ABC123", "latitude": -22.01, "longitude": -43.0}]
    assert await service.poll() == 1
    assert sum(len(batch) for batch in store.written) == 2

    assert service.last["ok"] is True
    assert service.last["count"] == 1
    assert service.last["positions"] == 1
    assert service.last["inserted"] == 1


@pytest.mark.asyncio
async def test_poll_computes_distance_and_azimuth_from_the_receiver() -> None:
    """Stored rows carry distance and azimuth relative to the receiver."""
    service, _source, store = make_service(
        [{"icao": "ABC123", "latitude": -7.0, "longitude": -35.5}],
        receiver_latitude=-7.211805,
        receiver_longitude=-35.908170,
    )

    assert await service.poll() == 1

    row = store.written[0][0]
    assert 49.0 < row["distance_km"] < 53.0  # ~51 km to the north-east
    assert 0.0 < row["azimuth"] < 90.0
    assert service.last["aircraft"][0]["distance_km"] == row["distance_km"]


@pytest.mark.asyncio
async def test_poll_without_receiver_keeps_relative_fields_empty() -> None:
    """Without receiver coordinates nothing is invented."""
    service, _source, store = make_service(
        [{"icao": "ABC123", "latitude": -7.0, "longitude": -35.5}]
    )

    assert await service.poll() == 1

    row = store.written[0][0]
    assert "distance_km" not in row
    assert "azimuth" not in row


@pytest.mark.asyncio
async def test_poll_ignores_aircraft_without_position() -> None:
    """Only aircraft with lat/lon are worth storing."""
    service, _source, store = make_service([{"icao": "NOPOS", "latitude": None}])

    assert await service.poll() == 0
    assert sum(len(batch) for batch in store.written) == 0
    assert service.last["count"] == 1
    assert service.last["positions"] == 0


@pytest.mark.asyncio
async def test_poll_records_feed_error() -> None:
    """A dead feed is reported to the UI instead of raising."""

    class BrokenSource(FakeSource):
        async def fetch(self) -> dict[str, object]:
            raise RuntimeError("aircraft.json is empty")

    settings = Settings(_env_file=None)
    service = IngestionService(settings, BrokenSource([]), FakeStore())  # type: ignore[arg-type]

    assert await service.poll() == 0
    assert service.last["ok"] is False
    assert "aircraft.json is empty" in str(service.last["error"])


@pytest.mark.asyncio
async def test_poll_records_database_error() -> None:
    """A database outage must not stop the live feed."""
    service, _source, _store = make_service(
        [{"icao": "ABC123", "latitude": -22.0, "longitude": -43.0}],
        store=FakeStore(fail=True),
    )

    assert await service.poll() == 0
    assert service.last["ok"] is True  # feed is fine
    assert "banco fora do ar" in str(service.last["db_error"])
