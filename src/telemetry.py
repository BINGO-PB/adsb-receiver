"""Raspberry Pi telemetry.

Everything is collected with **one** SSH command that dumps the relevant files
and statuses in labelled sections; parsing happens locally, which keeps the
round trip short and makes the result easy to test.
"""

import logging
from datetime import datetime, timezone
from typing import Any

from src.pi_client import PiClient

logger = logging.getLogger(__name__)

# Sections are introduced by a "==NAME" line. Keep this POSIX sh only.
TELEMETRY_COMMAND = "; ".join(
    [
        'echo "==UPTIME"; cat /proc/uptime',
        'echo "==LOAD"; cat /proc/loadavg',
        'echo "==MEM"; grep -E "^(MemTotal|MemAvailable):" /proc/meminfo',
        'echo "==DISK"; df -kP /',
        'echo "==TEMP"; cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null || echo unknown',
        'echo "==THROTTLED"; vcgencmd get_throttled 2>/dev/null || echo unknown',
        'echo "==KERNEL"; uname -r',
        'echo "==MODEL"; cat /proc/device-tree/model 2>/dev/null; echo',
        'echo "==SERVICE"; systemctl is-active dump1090-fa 2>/dev/null || true',
        'echo "==WATCHDOG"; systemctl is-active adsb-watchdog 2>/dev/null || true',
        (
            'echo "==DONGLE"; for d in /sys/bus/usb/devices/*; do '
            '[ -r "$d/idVendor" ] && echo "$(cat $d/idVendor):$(cat $d/idProduct)"; '
            "done"
        ),
        'echo "==JOURNAL"; sudo -n journalctl -u dump1090-fa -n 5 --no-pager -o cat 2>/dev/null || true',
    ]
)


def _now() -> str:
    """ISO-8601 timestamp in UTC."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean(line: str) -> str:
    """Strip NULs (device-tree strings) and surrounding whitespace."""
    return line.replace("\x00", "").strip()


def sections(stdout: str) -> dict[str, list[str]]:
    """Split the command output into ``{"SECTION": [lines]}``."""
    result: dict[str, list[str]] = {}
    current: str | None = None

    for raw in stdout.splitlines():
        line = _clean(raw)
        if not line:
            continue
        if line.startswith("=="):
            current = line[2:].strip().upper()
            result[current] = []
        elif current is not None:
            result[current].append(line)
    return result


def _first(lines: list[str] | None, default: str = "") -> str:
    """First non-empty line of a section."""
    for line in lines or []:
        if line:
            return line
    return default


def _float(value: Any) -> float | None:
    """Best-effort float conversion."""
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _digits(value: str) -> int | None:
    """Parse ``MemTotal:  948124 kB`` style values."""
    token = value.strip().split()[0] if value.strip() else ""
    try:
        return int(token)
    except ValueError:
        return None


def _throttled(raw: str) -> dict[str, Any]:
    """Decode ``throttled=0x50000`` (vcgencmd bit field)."""
    info: dict[str, Any] = {"raw": raw or None, "known": False}
    if not raw.startswith("throttled="):
        return info

    try:
        bits = int(raw.split("=", 1)[1], 16)
    except ValueError:
        return info

    info.update(
        known=True,
        bits=bits,
        under_voltage=bool(bits & 0x1),
        freq_capped=bool(bits & 0x2),
        throttled=bool(bits & 0x4),
        soft_temp_limit=bool(bits & 0x8),
        under_voltage_occurred=bool(bits & 0x10000),
        throttled_occurred=bool(bits & 0x40000),
    )
    return info


def parse_telemetry(stdout: str) -> dict[str, Any]:
    """Turn the collector output into the JSON served by the web UI."""
    data = sections(stdout)

    uptime = _float(_first(data.get("UPTIME")).split()[0] if data.get("UPTIME") else None)
    load = [
        value
        for value in (_float(part) for part in _first(data.get("LOAD")).split()[:3])
        if value is not None
    ]

    memory: dict[str, int] = {}
    for line in data.get("MEM", []):
        key, _, value = line.partition(":")
        parsed = _digits(value)
        if parsed is not None:
            memory[key.strip()] = parsed

    mem_total = memory.get("MemTotal", 0)
    mem_available = memory.get("MemAvailable", 0)
    mem_used = max(mem_total - mem_available, 0)

    disk: dict[str, Any] = {}
    disk_lines = data.get("DISK", [])
    if len(disk_lines) >= 2:
        parts = disk_lines[1].split()
        if len(parts) >= 3:
            disk_total = _digits(parts[1]) or 0
            disk_used = _digits(parts[2]) or 0
            disk = {
                "used_mb": round(disk_used / 1024),
                "total_mb": round(disk_total / 1024),
                "percent": round(disk_used * 100 / disk_total, 1) if disk_total else None,
            }

    temperature = _float(_first(data.get("TEMP"), "unknown"))
    if temperature is not None and temperature > 200:
        temperature = round(temperature / 1000, 1)

    usb_ids = [line.lower() for line in data.get("DONGLE", [])]

    return {
        "reachable": True,
        "collected_at": _now(),
        "model": _first(data.get("MODEL"), "unknown"),
        "kernel": _first(data.get("KERNEL"), "unknown"),
        "uptime_seconds": round(uptime, 1) if uptime is not None else None,
        "load": load,
        "memory": {
            "used_mb": round(mem_used / 1024),
            "total_mb": round(mem_total / 1024),
            "percent": round(mem_used * 100 / mem_total, 1) if mem_total else None,
        },
        "disk": disk,
        "cpu_temp_c": temperature,
        "throttled": _throttled(_first(data.get("THROTTLED"), "unknown")),
        "dump1090": _first(data.get("SERVICE"), "unknown"),
        "watchdog": _first(data.get("WATCHDOG"), "unknown"),
        "dongle_present": bool(usb_ids),
        "usb_ids": usb_ids,
        "journal": data.get("JOURNAL", []),
    }


class TelemetryService:
    """Collect telemetry over SSH, degrading gracefully when the Pi is away."""

    def __init__(self, client: PiClient) -> None:
        """Initialize the service."""
        self.client = client

    async def collect(self) -> dict[str, Any]:
        """Return the current telemetry (never raises)."""
        try:
            stdout, stderr, code = await self.client.run(TELEMETRY_COMMAND, timeout=25)
        except Exception as e:
            logger.warning(f"Telemetry failed: {e}")
            return {"reachable": False, "error": str(e), "collected_at": _now()}

        telemetry = parse_telemetry(stdout)
        if code != 0 and stderr.strip():
            telemetry["warning"] = stderr.strip()[-300:]
        return telemetry
