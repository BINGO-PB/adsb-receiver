"""Tests for the crash-recovery watchdog (deployment + recovery ladder)."""

import base64
import json
import re
from pathlib import Path

import pytest

from src.config import Settings
from src.pi import adsb_watchdog as watchdog
from src.recovery import CONFIG_PATH, UNIT_PATH, WATCHDOG_PATH, WatchdogService

UPLOAD_RE = re.compile(r"printf '%s' '([A-Za-z0-9+/=]+)' \| base64 -d \| sudo tee (\S+)")


class FakeRaspberry:
    """Stub of RaspberryConnection that records commands and decodes uploads."""

    def __init__(
        self,
        sudo_ok: bool = True,
        active_state: str = "active",
        once_exit: int = 0,
        status_payload: dict[str, object] | None = None,
        **settings_kwargs: object,
    ) -> None:
        self.settings = Settings(_env_file=None, **settings_kwargs)
        self.commands: list[str] = []
        self.files: dict[str, str] = {}
        self.sudo_ok = sudo_ok
        self.active_state = active_state
        self.once_exit = once_exit
        self.status_payload = status_payload or {"healthy": True, "reason": "ok"}

    async def execute_command(
        self, command: str, timeout: float | None = None
    ) -> tuple[str, str, int]:
        self.commands.append(command)

        if command == "sudo -n true":
            return ("", "", 0) if self.sudo_ok else ("", "sudo: a password is required", 1)

        upload = UPLOAD_RE.search(command)
        if upload:
            self.files[upload.group(2)] = base64.b64decode(upload.group(1)).decode()
            return "", "", 0

        if command.startswith("test -f"):
            exists = WATCHDOG_PATH in self.files and UNIT_PATH in self.files
            return "", "", 0 if exists else 1

        if "is-active" in command:
            return f"{self.active_state}\n", "", 0 if self.active_state == "active" else 3

        if "--status" in command:
            healthy = bool(self.status_payload.get("healthy"))
            return json.dumps(self.status_payload) + "\n", "", 0 if healthy else 1

        if "--once" in command:
            return json.dumps(self.status_payload) + "\n", "watchdog log\n", self.once_exit

        return "", "", 0


@pytest.mark.asyncio
async def test_install_uploads_script_config_and_unit() -> None:
    """install() must ship the three files and (re)start the unit."""
    fake = FakeRaspberry()
    service = WatchdogService(fake)  # type: ignore[arg-type]

    assert await service.install() is True

    assert set(fake.files) == {WATCHDOG_PATH, CONFIG_PATH, UNIT_PATH}

    script = fake.files[WATCHDOG_PATH]
    assert script.startswith("#!/usr/bin/env python3")
    assert "--status" in script and "--once" in script
    assert "authorized" in script

    config = fake.files[CONFIG_PATH]
    assert "SERVICE = dump1090-fa" in config
    assert "PORT = 30005" in config
    assert "USB_IDS = 0bda:2832" in config
    assert "ALLOW_REBOOT = 0" in config  # reboot is opt-in

    unit = fake.files[UNIT_PATH]
    assert f"ExecStart={WATCHDOG_PATH} --config {CONFIG_PATH}" in unit
    assert "Restart=always" in unit
    assert "After=network-online.target" in unit
    # The watchdog must not wait for a unit it is supposed to fix.
    assert "dump1090-fa.service" not in unit

    joined = "\n".join(fake.commands)
    assert "systemctl daemon-reload" in joined
    assert "systemctl enable adsb-watchdog" in joined
    assert "systemctl restart adsb-watchdog" in joined


@pytest.mark.asyncio
async def test_config_follows_settings() -> None:
    """The rendered config must reflect the application settings."""
    fake = FakeRaspberry(
        recovery_interval=120,
        recovery_restart_attempts=4,
        rtlsdr_usb_ids="0bda:2838",
        recovery_allow_reboot=True,
        recovery_usb_reset_method="uhubctl",
    )
    service = WatchdogService(fake)  # type: ignore[arg-type]

    config = service.render_config()

    assert "INTERVAL = 120" in config
    assert "RESTART_ATTEMPTS = 4" in config
    assert "USB_IDS = 0bda:2838" in config
    assert "ALLOW_REBOOT = 1" in config
    assert "USB_RESET_METHOD = uhubctl" in config
    assert "DATA_SOURCE = auto" in config
    assert "STATS_PATH = /run/dump1090-fa/stats.json" in config


@pytest.mark.asyncio
async def test_install_aborts_without_passwordless_sudo() -> None:
    """No sudo means no deployment and no partial files."""
    fake = FakeRaspberry(sudo_ok=False)
    service = WatchdogService(fake)  # type: ignore[arg-type]

    assert await service.install() is False
    assert fake.files == {}
    assert not any("base64" in command for command in fake.commands)


@pytest.mark.asyncio
async def test_install_fails_when_unit_does_not_start() -> None:
    """Files written but the unit inactive is still a failure."""
    fake = FakeRaspberry(active_state="failed")
    service = WatchdogService(fake)  # type: ignore[arg-type]

    assert await service.install() is False
    assert WATCHDOG_PATH in fake.files


@pytest.mark.asyncio
async def test_status_parses_watchdog_json() -> None:
    """status() must return the parsed JSON emitted by the watchdog."""
    payload = {"healthy": False, "reason": "RTL-SDR dongle not enumerated"}
    fake = FakeRaspberry(status_payload=payload)
    service = WatchdogService(fake)  # type: ignore[arg-type]

    assert await service.status() == payload


@pytest.mark.asyncio
async def test_status_handles_garbage_output() -> None:
    """Unparseable output must not raise."""
    fake = FakeRaspberry()
    fake.status_payload = {}
    service = WatchdogService(fake)  # type: ignore[arg-type]

    async def broken(command: str, timeout: float | None = None) -> tuple[str, str, int]:
        return "not json at all\n", "", 0

    fake.execute_command = broken  # type: ignore[method-assign]

    result = await service.status()
    assert result["healthy"] is False


@pytest.mark.asyncio
async def test_recover_once_returns_false_when_dongle_still_missing() -> None:
    """recover_once() mirrors the watchdog exit code."""
    fake = FakeRaspberry(once_exit=1, status_payload={"healthy": False})
    service = WatchdogService(fake)  # type: ignore[arg-type]

    assert await service.recover_once() is False
    assert any("--once" in command for command in fake.commands)


# --------------------------------------------------------------- watchdog logic
def test_parse_config_overrides_defaults(tmp_path: Path) -> None:
    """KEY = VALUE overrides the built-in defaults, quotes included."""
    path = tmp_path / "watchdog.conf"
    path.write_text(
        '# generated\nSERVICE = adsb-test\nINTERVAL = "90"\nUSB_IDS = 0bda:2838\n',
        encoding="utf-8",
    )

    config = watchdog.parse_config(str(path))

    assert config["SERVICE"] == "adsb-test"
    assert config["INTERVAL"] == "90"
    assert config["USB_IDS"] == "0bda:2838"
    assert config["PORT"] == watchdog.DEFAULTS["PORT"]


def test_parse_config_missing_file_uses_defaults() -> None:
    """A missing file is not an error."""
    assert watchdog.parse_config("/nonexistent/adsb-watchdog.conf") == watchdog.DEFAULTS


def make_status(dongle: bool, active: bool = True, data: bool = True) -> watchdog.Status:
    """Build a Status for the ladder tests."""
    return watchdog.Status(
        dongle=dongle,
        service="active" if active else "failed",
        data=data,
        uptime=120.0,
        healthy=dongle and active and data,
        reason="test",
    )


def test_restart_before_usb_reset() -> None:
    """A healthy dongle with a dead service is fixed by a restart first."""
    config = dict(watchdog.DEFAULTS)
    state = watchdog.State()

    assert watchdog.next_action(state, make_status(True, active=False), config) == "restart"

    state.restarts = int(config["RESTART_ATTEMPTS"])
    assert watchdog.next_action(state, make_status(True, active=False), config) == "usb_reset"


def test_missing_dongle_goes_straight_to_usb_reset() -> None:
    """No dongle in sysfs: restarting dump1090 cannot help."""
    config = dict(watchdog.DEFAULTS)

    assert watchdog.next_action(watchdog.State(), make_status(False), config) == "usb_reset"


def test_recovery_resets_the_restart_budget_after_usb_reset() -> None:
    """After re-enumeration the service needs a restart again."""
    config = dict(watchdog.DEFAULTS, USB_RESET_ENABLED="0")
    state = watchdog.State(restarts=int(config["RESTART_ATTEMPTS"]), failures=3)

    action = watchdog.recover(config, state, make_status(False))

    assert action == "usb_reset"
    assert state.restarts == 0
    assert state.usb_resets == 1


def test_state_roundtrip(tmp_path: Path) -> None:
    """Counters survive a save/load cycle (used across loop iterations)."""
    path = tmp_path / "run" / "state.json"
    watchdog.State(failures=3, restarts=1, usb_resets=2, empty_checks=2).save(str(path))

    loaded = watchdog.State.load(str(path))

    assert (loaded.failures, loaded.restarts, loaded.usb_resets) == (3, 1, 2)
    assert loaded.empty_checks == 2


def test_state_load_ignores_corrupt_file(tmp_path: Path) -> None:
    """A truncated state file must not crash the watchdog."""
    path = tmp_path / "state.json"
    path.write_text("{not json", encoding="utf-8")

    assert watchdog.State.load(str(path)) == watchdog.State()


def test_usb_reset_command_only_touches_rtlsdr_ids() -> None:
    """The health-check fallback must not reset unrelated USB devices."""
    from src.rtlsdr import usb_reset_command

    command = usb_reset_command(["0bda:2832", "0bda:2838"])

    assert 'case " 0bda:2832 0bda:2838 " in' in command
    assert 'echo 0 | sudo tee "$d/authorized"' in command
    assert 'echo 1 | sudo tee "$d/authorized"' in command
    assert "usb-devices" not in command  # the old, broken command


# ------------------------------------------------- health: samples vs. frames
def write_stats(path: Path, samples: int, bad: int = 0) -> None:
    """Write a stats.json shaped like the one dump1090-fa produces."""
    path.write_text(
        json.dumps(
            {
                "latest": {"local": {"samples_processed": 0, "bad": bad}},
                "last1min": {"local": {"samples_processed": samples, "bad": bad}},
                "total": {"local": {"samples_processed": samples, "bad": bad}},
            }
        ),
        encoding="utf-8",
    )


def test_read_stats_samples_takes_the_highest_window(tmp_path: Path) -> None:
    """Window rotation must not make the counter jump backwards."""
    path = tmp_path / "stats.json"
    path.write_text(
        json.dumps(
            {
                "latest": {"local": {"samples_processed": 0}},
                "last1min": {"local": {"samples_processed": 144048128}},
                "last5min": {"local": {"samples_processed": 720000000}},
                "total": {"local": {"samples_processed": 5000}},
            }
        ),
        encoding="utf-8",
    )

    assert watchdog.read_stats_samples(str(path)) == 720000000


def test_read_stats_samples_accepts_legacy_layout(tmp_path: Path) -> None:
    """Some builds keep the counter at the top level."""
    path = tmp_path / "stats.json"
    path.write_text(json.dumps({"samples_processed": 4242}), encoding="utf-8")

    assert watchdog.read_stats_samples(str(path)) == 4242


def test_read_stats_samples_missing_or_broken(tmp_path: Path) -> None:
    """A missing or corrupt file is reported as unknown, not as zero."""
    broken = tmp_path / "stats.json"
    broken.write_text("{not json", encoding="utf-8")

    assert watchdog.read_stats_samples(str(tmp_path / "absent.json")) is None
    assert watchdog.read_stats_samples(str(broken)) is None


def test_samples_flowing_accepts_a_healthy_minute(tmp_path: Path) -> None:
    """A full minute of samples means the dongle is alive, aircraft or not."""
    path = tmp_path / "stats.json"
    write_stats(path, 144048128)
    config = dict(watchdog.DEFAULTS, STATS_PATH=str(path))

    assert watchdog.samples_flowing(config) is True


def test_samples_flowing_rejects_a_wedged_dongle(tmp_path: Path) -> None:
    """No samples in the last minute is the fault the watchdog must catch."""
    path = tmp_path / "stats.json"
    write_stats(path, 0)
    config = dict(watchdog.DEFAULTS, STATS_PATH=str(path))

    assert watchdog.samples_flowing(config) is False


def test_samples_flowing_rejects_a_stale_stats_file(tmp_path: Path) -> None:
    """A hung decoder stops rewriting stats.json; old file means unhealthy."""
    import os
    import time

    path = tmp_path / "stats.json"
    write_stats(path, 144048128)
    old = time.time() - 3600
    os.utime(path, (old, old))
    config = dict(watchdog.DEFAULTS, STATS_PATH=str(path))

    assert watchdog.samples_flowing(config) is False


def test_samples_flowing_without_stats_file(tmp_path: Path) -> None:
    """A missing stats.json is reported as not flowing (auto falls back)."""
    config = dict(watchdog.DEFAULTS, STATS_PATH=str(tmp_path / "absent.json"))

    assert watchdog.samples_flowing(config) is False


def test_data_flowing_prefers_samples(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """auto uses the sample counter and does not fall back when it works."""
    path = tmp_path / "stats.json"
    write_stats(path, 144048128)
    called = {"port": False}

    def fake_port(_config: dict[str, str]) -> bool:
        called["port"] = True
        return False

    monkeypatch.setattr(watchdog, "bytes_on_port", fake_port)
    config = dict(watchdog.DEFAULTS, STATS_PATH=str(path), DATA_SOURCE="auto")

    assert watchdog.data_flowing(config) is True
    assert called["port"] is False


def test_data_flowing_auto_falls_back_to_beast_port(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without stats.json (unit without --write-json) the Beast port is used."""
    monkeypatch.setattr(watchdog, "samples_flowing", lambda _config: False)
    monkeypatch.setattr(watchdog, "bytes_on_port", lambda _config: True)
    config = dict(watchdog.DEFAULTS, DATA_SOURCE="auto")

    assert watchdog.data_flowing(config) is True


def test_data_flowing_port_mode_skips_samples(monkeypatch: pytest.MonkeyPatch) -> None:
    """DATA_SOURCE=port keeps the historical behaviour."""
    monkeypatch.setattr(watchdog, "samples_flowing", lambda _config: True)
    monkeypatch.setattr(watchdog, "bytes_on_port", lambda _config: False)
    config = dict(watchdog.DEFAULTS, DATA_SOURCE="port")

    assert watchdog.data_flowing(config) is False


def fake_health(
    monkeypatch: pytest.MonkeyPatch, uptime: float, flowing: bool = False
) -> dict[str, str]:
    """Stub the system probes so ``check()`` can be tested in isolation."""
    monkeypatch.setattr(watchdog, "dongle_paths", lambda _config: [Path("/dev/fake")])
    monkeypatch.setattr(watchdog, "service_state", lambda _config: "active")
    monkeypatch.setattr(watchdog, "service_uptime", lambda _config: uptime)
    monkeypatch.setattr(watchdog, "data_flowing", lambda _config: flowing)
    return dict(watchdog.DEFAULTS)


def test_check_ignores_empty_windows_during_the_warm_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first stats window takes ~60 s; empty counts must not accumulate."""
    config = fake_health(monkeypatch, uptime=40.0)

    status = watchdog.check(config, empty_checks=2)

    assert status.healthy is True
    assert status.empty_checks == 0
    assert "stats window" in status.reason


def test_check_counts_empty_windows_after_the_warm_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Once warmed up, DATA_EMPTY_CHECKS consecutive empty checks fail."""
    config = fake_health(monkeypatch, uptime=600.0)

    status = watchdog.check(config, empty_checks=2)

    assert status.healthy is False
    assert status.empty_checks == 3
    assert "no data" in status.reason


def test_check_is_healthy_when_samples_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    """Samples flowing is the only requirement once warmed up."""
    config = fake_health(monkeypatch, uptime=600.0, flowing=True)

    status = watchdog.check(config, empty_checks=2)

    assert status.healthy is True
    assert status.empty_checks == 0
