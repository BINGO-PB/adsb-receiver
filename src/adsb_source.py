"""Live aircraft feed from dump1090.

dump1090-fa publishes JSON with *decoded* positions (callsign, altitude,
ground speed, track), which spares us from decoding Beast frames and CPR
ourselves. The file is either read over SSH (default, works without exposing
any port) or fetched over HTTP when ``DUMP1090_JSON_URL`` is configured.
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiohttp

from src.config import Settings
from src.pi_client import PiClient

logger = logging.getLogger(__name__)


def _now() -> str:
    """ISO-8601 timestamp in UTC."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def number(value: Any) -> float | None:
    """Return a float for numbers and numeric strings, None otherwise.

    dump1090 uses ``"alt_baro": "ground"`` for aircraft on the ground.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def parse_aircraft_json(payload: Any) -> list[dict[str, Any]]:
    """Normalise dump1090's ``aircraft`` array into the UI shape."""
    if isinstance(payload, (str, bytes)):
        payload = json.loads(payload)

    if not isinstance(payload, dict):
        raise ValueError("aircraft.json: expected a JSON object")

    raw_aircraft = payload.get("aircraft") or []
    if not isinstance(raw_aircraft, list):
        raise ValueError("aircraft.json: 'aircraft' is not a list")

    result: list[dict[str, Any]] = []
    for item in raw_aircraft:
        if not isinstance(item, dict):
            continue

        icao = str(item.get("hex") or "").strip().upper()
        if not icao:
            continue

        altitude_raw = item.get("alt_baro")
        on_ground = isinstance(altitude_raw, str) and altitude_raw.strip().lower() == "ground"

        vertical_rate = number(item.get("baro_rate"))
        if vertical_rate is None:
            vertical_rate = number(item.get("geom_rate"))

        callsign = str(item.get("flight") or "").strip()

        result.append(
            {
                "icao": icao,
                "callsign": callsign or None,
                "latitude": number(item.get("lat")),
                "longitude": number(item.get("lon")),
                "altitude": number(altitude_raw),
                "on_ground": on_ground,
                "velocity": number(item.get("gs")),
                "heading": number(item.get("track")),
                "vertical_rate": vertical_rate,
                "seen": number(item.get("seen")),
                "squawk": item.get("squawk"),
            }
        )
    return result


def parse_stats(payload: Any) -> dict[str, Any]:
    """Flatten the interesting fields of dump1090's ``stats.json``.

    ``messages_accepted`` is the number of frames that passed the CRC in the
    last minute: 0 with millions of ``bad`` frames means the front end is
    receiving noise (saturated, no antenna, or a power problem), not that the
    software is broken.
    """
    if isinstance(payload, (str, bytes)):
        payload = json.loads(payload)

    window = payload.get("last1min") if isinstance(payload, dict) else None
    if not isinstance(window, dict):
        raise ValueError("stats.json: missing 'last1min'")

    local = window.get("local") or {}
    accepted = local.get("accepted") or [0]
    if isinstance(accepted, list):
        accepted_total = sum(int(value) for value in accepted)
    else:
        accepted_total = int(accepted)

    def _num(value: Any) -> float | None:
        return float(value) if isinstance(value, (int, float)) else None

    return {
        "window_seconds": round(float(window.get("end") or 0) - float(window.get("start") or 0), 1),
        "messages_accepted": accepted_total,
        "messages": int(window.get("messages") or 0),
        "bad": int(local.get("bad") or 0),
        "unknown_icao": int(local.get("unknown_icao") or 0),
        "samples_dropped": int(local.get("samples_dropped") or 0),
        "noise_db": _num(local.get("noise")),
        "gain_db": _num(local.get("gain_db")),
        "updated_at": _now(),
    }


class AircraftSource:
    """Fetch and normalise the live aircraft list."""

    def __init__(self, settings: Settings, client: PiClient) -> None:
        """Initialize the source."""
        self.settings = settings
        self.client = client
        self.last_source = "unknown"

    async def fetch(self) -> dict[str, Any]:
        """Return ``{"aircraft": [...], "now": ..., "source": ...}``."""
        payload = await self._load()
        aircraft = parse_aircraft_json(payload)
        return {
            "aircraft": aircraft,
            "now": payload.get("now"),
            "messages": payload.get("messages"),
            "source": self.last_source,
            "fetched_at": _now(),
        }

    async def fetch_stats(self) -> dict[str, Any]:
        """Read dump1090's receiver statistics (decoder health)."""
        stats_path = Path(self.settings.dump1090_json_path).parent / "stats.json"
        stdout, _stderr, code = await self.client.run(f"sudo -n cat '{stats_path}'", timeout=20)
        if code != 0 or not stdout.strip():
            stdout, _stderr, code = await self.client.run(f"cat '{stats_path}'", timeout=20)
        if code != 0 or not stdout.strip():
            raise RuntimeError(f"cannot read {stats_path} (exit {code})")
        return parse_stats(stdout)

    async def _load(self) -> dict[str, Any]:
        """Read aircraft.json from the configured URL or path."""
        if self.settings.dump1090_json_url:
            return await self._load_http()

        self.last_source = f"ssh:{self.settings.dump1090_json_path}"
        return await self._load_ssh()

    async def _load_http(self) -> dict[str, Any]:
        """Fetch ``/data/aircraft.json`` directly over HTTP."""
        url = self.settings.dump1090_json_url
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url) as response:
                response.raise_for_status()
                payload = await response.json(content_type=None)
        if not isinstance(payload, dict):
            raise RuntimeError(f"unexpected payload from {url}")
        return payload

    async def _load_ssh(self) -> dict[str, Any]:
        """Read the JSON file on the Pi (root-only, hence the sudo attempt)."""
        path = self.settings.dump1090_json_path
        stdout, stderr, code = await self.client.run(f"sudo -n cat '{path}'", timeout=20)
        if code != 0 or not stdout.strip():
            stdout, stderr, code = await self.client.run(f"cat '{path}'", timeout=20)
        if code != 0:
            raise RuntimeError(stderr.strip() or f"cannot read {path} (exit {code})")
        if not stdout.strip():
            raise RuntimeError(f"{path} is empty")

        try:
            payload = json.loads(stdout)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"invalid JSON from {path}: {e}") from e
        if not isinstance(payload, dict):
            raise RuntimeError(f"unexpected payload from {path}")
        return payload
