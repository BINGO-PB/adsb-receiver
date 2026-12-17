"""Tests for the Raspberry Pi telemetry parser."""

from src.telemetry import parse_telemetry, sections

SAMPLE = "\n".join(
    [
        "==UPTIME",
        "12345.67 20000.00",
        "==LOAD",
        "0.52 0.41 0.38 2/189 12345",
        "==MEM",
        "MemTotal:         948124 kB",
        "MemAvailable:     600000 kB",
        "==DISK",
        "Filesystem     1024-blocks     Used Available Capacity Mounted on",
        "/dev/root         30430232 12345678  16564554      43% /",
        "==TEMP",
        "48200",
        "==THROTTLED",
        "throttled=0x50000",
        "==KERNEL",
        "5.15.0-1114-raspi",
        "==MODEL",
        "Raspberry Pi 3 Model B Plus Rev 1.3\x00",
        "==SERVICE",
        "activating",
        "==WATCHDOG",
        "active",
        "==DONGLE",
        "0424:2514",
        "1b6b:0002",
        "==JOURNAL",
        "rtlsdr: no supported devices found",
        "",
    ]
)


def test_sections_split_on_headers() -> None:
    """Sections keep their lines and drop the empty ones."""
    parsed = sections(SAMPLE)

    assert parsed["KERNEL"] == ["5.15.0-1114-raspi"]
    assert parsed["DONGLE"] == ["0424:2514", "1b6b:0002"]
    assert parsed["JOURNAL"] == ["rtlsdr: no supported devices found"]


def test_parse_telemetry_full_sample() -> None:
    """Every metric is converted to the shape used by the web UI."""
    telemetry = parse_telemetry(SAMPLE)

    assert telemetry["reachable"] is True
    assert telemetry["kernel"] == "5.15.0-1114-raspi"
    # NUL bytes from /proc/device-tree must not leak into the JSON.
    assert telemetry["model"] == "Raspberry Pi 3 Model B Plus Rev 1.3"
    assert telemetry["uptime_seconds"] == 12345.7
    assert telemetry["load"] == [0.52, 0.41, 0.38]

    assert telemetry["memory"] == {"used_mb": 340, "total_mb": 926, "percent": 36.7}
    assert telemetry["disk"] == {"used_mb": 12056, "total_mb": 29717, "percent": 40.6}

    # millidegrees from thermal_zone0
    assert telemetry["cpu_temp_c"] == 48.2

    throttled = telemetry["throttled"]
    assert throttled["known"] is True
    assert throttled["throttled"] is False  # 0x50000: nothing happening now
    assert throttled["throttled_occurred"] is True
    assert throttled["under_voltage_occurred"] is True

    assert telemetry["dump1090"] == "activating"
    assert telemetry["watchdog"] == "active"
    assert telemetry["dongle_present"] is True
    assert telemetry["usb_ids"] == ["0424:2514", "1b6b:0002"]
    assert telemetry["journal"] == ["rtlsdr: no supported devices found"]


def test_parse_telemetry_without_dongle() -> None:
    """A missing dongle must surface as ``dongle_present`` false."""
    telemetry = parse_telemetry("==DONGLE\n==SERVICE\nactive\n")

    assert telemetry["dongle_present"] is False
    assert telemetry["usb_ids"] == []
    assert telemetry["dump1090"] == "active"
    assert telemetry["cpu_temp_c"] is None
    assert telemetry["throttled"]["known"] is False


def test_parse_telemetry_garbage_does_not_raise() -> None:
    """Unexpected output still produces a usable payload."""
    telemetry = parse_telemetry("lixo\n==TEMP\nunknown\n==THROTTLED\nunknown\n")

    assert telemetry["reachable"] is True
    assert telemetry["cpu_temp_c"] is None
    assert telemetry["model"] == "unknown"
    assert telemetry["memory"]["percent"] is None
