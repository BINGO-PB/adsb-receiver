#!/usr/bin/env python3
"""ADS-B crash-recovery watchdog for the Raspberry Pi.

This file is not imported by the local application: it is copied to the
Raspberry Pi as ``/usr/local/sbin/adsb-watchdog`` and started by
``adsb-watchdog.service``. It uses the standard library only and works on
Python 3.7+, so it runs on a stock Raspberry Pi OS / Ubuntu image without
installing anything.

What it checks (every ``INTERVAL`` seconds):

1. the RTL-SDR dongle is enumerated (``/sys/bus/usb/devices``, by VID:PID);
2. ``dump1090-fa`` reports ``active``;
3. the SDR is really delivering **samples** (``samples_processed`` grows in the
   ``stats.json`` written by dump1090). A stuck decoder keeps reporting
   ``active`` while reading no samples, but with no aircraft in range the Beast
   port stays silent even though the samples keep flowing — so the Beast port
   is only a fallback (``DATA_SOURCE=auto``).

Recovery ladder, escalating while the failure persists:

1. ``systemctl restart dump1090-fa`` (at most ``RESTART_ATTEMPTS`` times);
2. USB reset of the dongle: toggle the ``authorized`` attribute so the
   kernel re-enumerates it (or ``uhubctl -a cycle`` when configured);
3. optional host reboot after ``REBOOT_AFTER`` consecutive failures
   (disabled unless ``ALLOW_REBOOT=1``).

Exit codes: 0 healthy, 1 unhealthy, 2 usage or runtime error.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

CONFIG_PATH = "/etc/adsb-watchdog.conf"
STATE_PATH = "/run/adsb-watchdog/state.json"

DEFAULTS: dict[str, str] = {
    # Service / data checks
    "SERVICE": "dump1090-fa",
    "HOST": "127.0.0.1",
    "PORT": "30005",
    "USB_IDS": "0bda:2832,0bda:2838,0bda:2831,0bda:2812",
    "INTERVAL": "30",
    "DATA_TIMEOUT": "10",
    "DATA_MIN_BYTES": "64",
    # auto: samples from STATS_PATH, falling back to the Beast port; stats:
    # samples only; port: bytes on the Beast port only (old behaviour).
    "DATA_SOURCE": "auto",
    "STATS_PATH": "/run/dump1090-fa/stats.json",
    # A healthy minute holds sample_rate x 60 samples (144 M at 2.4 MS/s); a
    # wedged dongle delivers none. Well below nominal on purpose.
    "DATA_MIN_SAMPLES": "1000000",
    # dump1090 rewrites stats.json about once a minute; a much older file means
    # the decoder itself hung.
    "STATS_MAX_AGE": "180",
    # Consecutive empty checks before acting. With DATA_SOURCE=stats an empty
    # window means the SDR stopped delivering samples, which is a real fault;
    # the Beast port (fallback) is silent whenever no aircraft are in range.
    "DATA_EMPTY_CHECKS": "3",
    "STARTUP_GRACE": "25",
    # dump1090 only publishes a full stats window after ~60 s, so the sample
    # check needs a longer warm-up than the service check.
    "DATA_STARTUP_GRACE": "150",
    # Recovery ladder
    "RESTART_ATTEMPTS": "2",
    "USB_RESET_ENABLED": "1",
    "USB_RESET_METHOD": "authorized",  # authorized | uhubctl | none
    "UHUBCTL_LOCATION": "",
    "USB_RESET_WAIT": "15",
    "SETTLE": "15",
    "ALLOW_REBOOT": "0",
    "REBOOT_AFTER": "10",
}

TRUTHY = {"1", "true", "yes", "on"}

# Set by --verbose (or VERBOSE=1): logs every individual check detail.
VERBOSE = False


def log(message: str) -> None:
    """Write one log line to stderr (journald captures it)."""
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
    print(f"{stamp} adsb-watchdog: {message}", file=sys.stderr, flush=True)


def debug(message: str) -> None:
    """Log per-cycle detail only when ``--verbose`` was requested."""
    if VERBOSE:
        log(message)


def truthy(value: str) -> bool:
    """Interpret a config value as a boolean."""
    return value.strip().lower() in TRUTHY


def as_int(config: dict[str, str], key: str) -> int:
    """Read an int from the config, falling back to the default on garbage."""
    try:
        return int(config[key].strip())
    except (KeyError, ValueError):
        return int(DEFAULTS[key])


def as_float(config: dict[str, str], key: str) -> float:
    """Read a float from the config, falling back to the default on garbage."""
    try:
        return float(config[key].strip())
    except (KeyError, ValueError):
        return float(DEFAULTS[key])


def parse_config(path: str | None) -> dict[str, str]:
    """Load a ``KEY = VALUE`` file on top of :data:`DEFAULTS`."""
    config = dict(DEFAULTS)
    if not path or not os.path.exists(path):
        return config

    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.readlines()
    except OSError as exc:
        log(f"cannot read {path}: {exc}; using built-in defaults")
        return config

    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.split(" #")[0].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        config[key.strip().upper()] = value
    return config


def privileged(
    argv: list[str],
    timeout: float = 30.0,
    stdin: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a command, prefixing ``sudo -n`` when not root."""
    command = list(argv)
    if os.geteuid() != 0:
        command = ["sudo", "-n", *command]
    try:
        return subprocess.run(
            command,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return subprocess.CompletedProcess(command, 127, "", str(exc))


def write_attribute(path: Path, value: str) -> bool:
    """Write a sysfs attribute, falling back to ``sudo tee``."""
    try:
        path.write_text(value + "\n", encoding="ascii")
        return True
    except PermissionError:
        result = privileged(["tee", str(path)], stdin=value + "\n")
        return result.returncode == 0
    except OSError as exc:
        log(f"cannot write {path}: {exc}")
        return False


def dongle_paths(config: dict[str, str]) -> list[Path]:
    """Return the sysfs paths of the enumerated RTL-SDR dongles."""
    wanted = {item.strip().lower() for item in config["USB_IDS"].split(",") if item.strip()}
    base = Path("/sys/bus/usb/devices")
    found: list[Path] = []

    try:
        entries = sorted(base.iterdir())
    except OSError as exc:
        log(f"cannot list {base}: {exc}")
        return found

    for entry in entries:
        try:
            vendor = (entry / "idVendor").read_text(encoding="ascii").strip().lower()
            product = (entry / "idProduct").read_text(encoding="ascii").strip().lower()
        except OSError:
            continue
        if f"{vendor}:{product}" in wanted:
            found.append(entry)
    return found


def service_state(config: dict[str, str]) -> str:
    """Return the ``systemctl is-active`` state of dump1090-fa."""
    result = privileged(["systemctl", "is-active", config["SERVICE"]], timeout=15)
    state = (result.stdout or "").strip()
    return state or "unknown"


def service_uptime(config: dict[str, str]) -> float | None:
    """Seconds since dump1090-fa became active, or None when unknown."""
    result = privileged(
        [
            "systemctl",
            "show",
            "-p",
            "ActiveEnterTimestampMonotonic",
            "--value",
            config["SERVICE"],
        ],
        timeout=15,
    )
    try:
        entered_us = int((result.stdout or "0").strip())
    except ValueError:
        return None
    if entered_us <= 0:
        return None
    try:
        boot_seconds = float(Path("/proc/uptime").read_text(encoding="ascii").split()[0])
    except (OSError, ValueError, IndexError):
        return None
    return boot_seconds - entered_us / 1_000_000.0


def read_stats(path: str) -> dict[str, object] | None:
    """Load ``stats.json`` written by dump1090-fa (None when unusable)."""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        debug(f"cannot read {path}: {exc}")
        return None
    return data if isinstance(data, dict) else None


def sample_windows(data: dict[str, object]) -> dict[str, int]:
    """Return ``samples_processed`` per stats window."""
    counts: dict[str, int] = {}
    for key in ("latest", "last1min", "last5min", "last15min", "total"):
        window = data.get(key)
        if not isinstance(window, dict):
            continue
        local = window.get("local")
        if not isinstance(local, dict):
            continue
        try:
            counts[key] = int(local.get("samples_processed", 0))
        except (TypeError, ValueError):
            continue
    # Older layouts keep the counter at the top level.
    try:
        if "samples_processed" in data:
            counts["total"] = int(data["samples_processed"])
    except (TypeError, ValueError):
        pass
    return counts


def read_stats_samples(path: str) -> int | None:
    """Return the highest ``samples_processed`` counter found in stats.json.

    dump1090-fa writes rolling windows (``latest``, ``last1min``, ``last5min``)
    plus a ``total`` block; the maximum is the least surprising summary.
    """
    data = read_stats(path)
    if data is None:
        return None
    counts = sample_windows(data)
    return max(counts.values()) if counts else None


def samples_flowing(config: dict[str, str]) -> bool:
    """True when dump1090 is reading samples from the SDR.

    dump1090 rewrites ``stats.json`` about once a minute, and a healthy minute
    always yields the same nominal count (sample rate x 60 s), so a delta test
    does not work. Two independent signals are used instead:

    * **level** — the completed minute holds at least ``DATA_MIN_SAMPLES``
      samples (a wedged dongle delivers none);
    * **freshness** — the file was rewritten within ``STATS_MAX_AGE`` seconds
      (a hung decoder stops writing it).

    Samples are counted whether or not any aircraft is in range, so a quiet
    site is not mistaken for a fault.
    """
    path = config["STATS_PATH"]
    try:
        age = time.time() - os.path.getmtime(path)
    except OSError as exc:
        debug(f"no stats file at {path} ({exc})")
        return False

    max_age = as_float(config, "STATS_MAX_AGE")
    if age > max_age:
        debug(f"stats file {path} is {age:.0f}s old (max {max_age:g}s)")
        return False

    data = read_stats(path)
    if data is None:
        return False

    counts = sample_windows(data)
    if not counts:
        debug(f"no samples_processed field in {path}")
        return False

    # Prefer the last completed minute; fall back to the best populated window.
    value = counts.get("last1min") or max(counts.values())
    needed = as_int(config, "DATA_MIN_SAMPLES")
    if value < needed:
        debug(f"only {value} samples_processed in the last minute (need {needed})")
        return False
    debug(f"{value} samples_processed in the last minute")
    return True


def data_flowing(config: dict[str, str]) -> bool:
    """True when the dongle is delivering data (see ``DATA_SOURCE``)."""
    source = config["DATA_SOURCE"].strip().lower()
    if source == "port":
        return bytes_on_port(config)
    if source == "stats":
        return samples_flowing(config)
    # auto: prefer the sample counter and fall back to the Beast port when the
    # stats file is unavailable (e.g. a unit without --write-json).
    if samples_flowing(config):
        return True
    return bytes_on_port(config)


def bytes_on_port(config: dict[str, str]) -> bool:
    """True when at least ``DATA_MIN_BYTES`` arrive on the Beast port."""
    needed = as_int(config, "DATA_MIN_BYTES")
    timeout = as_float(config, "DATA_TIMEOUT")
    deadline = time.monotonic() + timeout
    received = 0

    try:
        with socket.create_connection(
            (config["HOST"], as_int(config, "PORT")), timeout=timeout
        ) as sock:
            while received < needed and time.monotonic() < deadline:
                sock.settimeout(max(0.1, deadline - time.monotonic()))
                try:
                    chunk = sock.recv(4096)
                except socket.timeout:  # noqa: UP041 - Python 3.9 (bullseye) support
                    break
                if not chunk:
                    break
                received += len(chunk)
    except OSError as exc:
        debug(f"no data on {config['HOST']}:{config['PORT']} ({exc})")
        return False

    if received < needed:
        debug(
            f"only {received} byte(s) on {config['HOST']}:{config['PORT']} "
            f"in {timeout:g}s (need {needed})"
        )
        return False
    return True


@dataclass
class Status:
    """Result of one health check."""

    dongle: bool
    service: str
    data: bool
    uptime: float | None
    healthy: bool
    reason: str
    empty_checks: int = 0

    def as_dict(self) -> dict[str, object]:
        """Serialise the status for ``--status``."""
        return asdict(self)


def check(config: dict[str, str], empty_checks: int = 0) -> Status:
    """Run the three checks and summarise them.

    ``empty_checks`` is how many consecutive checks already came back without
    data; only ``DATA_EMPTY_CHECKS`` of them in a row make the receiver
    unhealthy, because the Beast port stays silent when no aircraft are in
    range.
    """
    paths = dongle_paths(config)
    state = service_state(config)
    active = state == "active"
    uptime = service_uptime(config)
    started_recently = uptime is not None and uptime < as_float(config, "STARTUP_GRACE")
    # The first stats window is only complete after ~60 s; until then an empty
    # counter says nothing about the dongle.
    warm_up = uptime is not None and uptime < as_float(config, "DATA_STARTUP_GRACE")

    data = False
    if active and not started_recently and not warm_up:
        data = data_flowing(config)
    empty = 0 if data else empty_checks + 1
    if not active or started_recently or warm_up:
        empty = 0
    no_data = empty >= as_int(config, "DATA_EMPTY_CHECKS")

    if not paths:
        reason = "RTL-SDR dongle not enumerated"
    elif not active:
        reason = f"{config['SERVICE']} is {state}"
    elif started_recently:
        reason = "service just started (startup grace)"
    elif warm_up:
        reason = "waiting for the first stats window"
    elif no_data:
        reason = f"service is active but no data in {empty} consecutive checks"
    elif empty:
        reason = f"no data yet ({empty}/{as_int(config, 'DATA_EMPTY_CHECKS')} checks)"
    else:
        reason = "ok"

    healthy = bool(paths) and active and not no_data
    return Status(
        dongle=bool(paths),
        service=state,
        data=data,
        uptime=None if uptime is None else round(uptime, 1),
        healthy=healthy,
        reason=reason,
        empty_checks=empty,
    )


@dataclass
class State:
    """Counters persisted between runs (tmpfs, cleared by a reboot)."""

    failures: int = 0
    restarts: int = 0
    usb_resets: int = 0
    empty_checks: int = 0

    @classmethod
    def load(cls, path: str) -> State:
        """Load the counters, starting fresh when the file is unusable."""
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
            return cls(
                failures=int(data.get("failures", 0)),
                restarts=int(data.get("restarts", 0)),
                usb_resets=int(data.get("usb_resets", 0)),
                empty_checks=int(data.get("empty_checks", 0)),
            )
        except (OSError, ValueError, TypeError, AttributeError):
            return cls()

    def save(self, path: str) -> None:
        """Persist the counters (best effort)."""
        try:
            target = Path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_suffix(".tmp")
            temporary.write_text(json.dumps(asdict(self)), encoding="utf-8")
            temporary.replace(target)
        except OSError as exc:
            log(f"cannot persist state to {path}: {exc}")


def restart_service(config: dict[str, str]) -> bool:
    """Restart dump1090-fa."""
    log(f"recovery: systemctl restart {config['SERVICE']}")
    result = privileged(["systemctl", "restart", config["SERVICE"]], timeout=60)
    if result.returncode != 0:
        log(f"restart failed: {(result.stderr or result.stdout).strip()}")
        return False
    return True


def reset_usb(config: dict[str, str]) -> bool:
    """Force the kernel to re-enumerate the RTL-SDR dongle."""
    if not truthy(config["USB_RESET_ENABLED"]):
        log("USB reset disabled by configuration")
        return False

    method = config["USB_RESET_METHOD"].strip().lower()
    if method == "uhubctl":
        return _reset_via_uhubctl(config)
    if method == "authorized":
        return _reset_via_authorized(config)

    log(f"unknown USB_RESET_METHOD={method!r}")
    return False


def _reset_via_uhubctl(config: dict[str, str]) -> bool:
    """Power-cycle one hub port with ``uhubctl``."""
    location = config["UHUBCTL_LOCATION"].strip()
    if not location:
        log("USB_RESET_METHOD=uhubctl needs UHUBCTL_LOCATION")
        return False

    log(f"recovery: uhubctl -a cycle -l {location}")
    result = privileged(["uhubctl", "-a", "cycle", "-l", location], timeout=60)
    if result.returncode != 0:
        log(f"uhubctl failed: {(result.stderr or result.stdout).strip()}")
        return False
    return bool(dongle_paths(config))


def _reset_via_authorized(config: dict[str, str]) -> bool:
    """Toggle ``authorized`` on the dongle and wait for re-enumeration."""
    paths = dongle_paths(config)
    if not paths:
        # Nothing to toggle: the device is not enumerated (cable, power or a
        # crashed hub). Only a port power cycle / reboot can help here.
        debug("cannot USB-reset: dongle not enumerated")
        return False

    for path in paths:
        authorized = path / "authorized"
        log(f"recovery: toggling {authorized}")
        if not write_attribute(authorized, "0"):
            return False
        time.sleep(1.0)
        if not write_attribute(authorized, "1"):
            return False

    deadline = time.monotonic() + as_float(config, "USB_RESET_WAIT")
    while time.monotonic() < deadline:
        if dongle_paths(config):
            log("dongle re-enumerated after USB reset")
            return True
        time.sleep(1.0)

    log(f"dongle did not come back within {as_float(config, 'USB_RESET_WAIT'):g}s")
    return False


def reboot_host(config: dict[str, str]) -> bool:
    """Reboot the Raspberry Pi (last resort, opt-in)."""
    log("recovery: rebooting the host (ALLOW_REBOOT=1 and REBOOT_AFTER reached)")
    result = privileged(["systemctl", "reboot"], timeout=30)
    return result.returncode == 0


def next_action(state: State, status: Status, config: dict[str, str]) -> str:
    """Pick the recovery step for the current failure."""
    if not status.dongle:
        return "usb_reset"
    if state.restarts < as_int(config, "RESTART_ATTEMPTS"):
        return "restart"
    return "usb_reset"


def recover(config: dict[str, str], state: State, status: Status) -> str:
    """Apply one recovery step and return what was done."""
    action = next_action(state, status, config)

    if action == "restart":
        state.restarts += 1
        restart_service(config)
        return action

    if action == "usb_reset":
        state.usb_resets += 1
        # After the reset the decoder must re-open the device, and the retry
        # budget for plain restarts is meaningful again.
        state.restarts = 0
        if reset_usb(config):
            restart_service(config)
        return action

    return "none"


def run_once(config: dict[str, str], state: State, settle: bool = True) -> Status:
    """Check, recover at most once, and re-check."""
    status = check(config, state.empty_checks)
    state.empty_checks = status.empty_checks
    if status.healthy:
        log("healthy" + ("" if status.reason == "ok" else f" ({status.reason})"))
        if state.failures:
            log(f"recovered after {state.failures} failed check(s)")
        state.failures = 0
        state.restarts = 0
        state.usb_resets = 0
        return status

    state.failures += 1
    summary = f"unhealthy ({status.reason}); consecutive failures={state.failures}"
    if state.failures == 1 or state.failures % 10 == 0:
        log(summary)
    else:
        debug(summary)

    if truthy(config["ALLOW_REBOOT"]) and state.failures >= as_int(config, "REBOOT_AFTER"):
        reboot_host(config)
        return status

    recover(config, state, status)

    if settle:
        time.sleep(as_float(config, "SETTLE"))
        status = check(config, state.empty_checks)
        state.empty_checks = status.empty_checks
        log(f"after recovery: {'healthy' if status.healthy else status.reason}")

    return status


def run_loop(config: dict[str, str]) -> int:
    """Watch forever, applying recovery when a check fails."""
    state = State.load(STATE_PATH)
    interval = as_float(config, "INTERVAL")
    log(
        "starting: "
        f"service={config['SERVICE']} port={config['HOST']}:{config['PORT']} "
        f"interval={interval:g}s usb_reset={config['USB_RESET_METHOD']}"
    )

    while True:
        try:
            run_once(config, state)
            state.save(STATE_PATH)
        except Exception as exc:  # keep the watchdog alive no matter what
            log(f"unexpected error: {exc!r}")
        time.sleep(interval)


def main(argv: list[str] | None = None) -> int:
    """Entry point."""
    parser = argparse.ArgumentParser(
        prog="adsb-watchdog",
        description="Keep the RTL-SDR dongle and dump1090-fa alive.",
    )
    parser.add_argument("--config", default=CONFIG_PATH, help="key=value config file")
    parser.add_argument(
        "--once",
        action="store_true",
        help="run a single check + recovery cycle and exit",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="print the current status as JSON and exit (0 healthy, 1 unhealthy)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="log details of every check (noisy, useful when debugging)",
    )
    args = parser.parse_args(argv)

    config = parse_config(args.config)
    state = State.load(STATE_PATH)

    global VERBOSE
    VERBOSE = args.verbose or truthy(config.get("VERBOSE", "0"))

    if args.status:
        status = check(config)
        print(json.dumps(status.as_dict()), flush=True)
        return 0 if status.healthy else 1

    if args.once:
        status = run_once(config, state)
        state.save(STATE_PATH)
        print(json.dumps(status.as_dict()), flush=True)
        return 0 if status.healthy else 1

    return run_loop(config)


if __name__ == "__main__":
    sys.exit(main())
