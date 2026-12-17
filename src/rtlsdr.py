"""RTL-SDR device utilities and detection.

The functions here run on the host that has the dongle attached. The
crash-recovery watchdog that keeps the dongle alive on the Raspberry Pi is
``src/pi/adsb_watchdog.py``; this module covers the in-process cases used by
the health checks.
"""

import logging
import subprocess
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

USB_SYSFS = Path("/sys/bus/usb/devices")
# Common RTL2832U / RTL2838 based dongles.
DEFAULT_USB_IDS = ("0bda:2832", "0bda:2838", "0bda:2831", "0bda:2812")


def usb_reset_command(usb_ids: list[str]) -> str:
    """Build the shell snippet that toggles ``authorized`` on the dongles.

    Writing 0 detaches the interfaces while the device stays enumerated, so
    writing 1 right after forces a clean re-enumeration. Only devices whose
    VID:PID is in ``usb_ids`` are touched. A dongle that fell off the bus is
    not in sysfs and needs a port power cycle instead.
    """
    ids = " " + " ".join(usb_ids) + " "
    return (
        "for d in /sys/bus/usb/devices/*; do "
        '[ -r "$d/idVendor" ] || continue; '
        'id="$(cat $d/idVendor):$(cat $d/idProduct)"; '
        f'case "{ids}" in *" $id "*) '
        'echo 0 | sudo tee "$d/authorized" >/dev/null; '
        "sleep 1; "
        'echo 1 | sudo tee "$d/authorized" >/dev/null;; '
        "esac; done"
    )


class RTLSDRDevice:
    """Utilities for RTL-SDR device management."""

    @staticmethod
    def detect_devices() -> list[dict[str, Any]]:
        """
        Detect connected RTL-SDR devices.

        Returns:
            List of detected devices with their info.
        """
        try:
            result = subprocess.run(
                ["rtl_test", "-t"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            devices = []
            for line in result.stdout.split("\n"):
                if "Found" in line:
                    devices.append({"info": line.strip()})
            logger.info(f"Detected {len(devices)} RTL-SDR device(s)")
            return devices
        except FileNotFoundError:
            logger.error("rtl_test not found. Install librtlsdr-dev")
            return []
        except subprocess.TimeoutExpired:
            logger.error("rtl_test timeout")
            return []
        except Exception as e:
            logger.error(f"Error detecting RTL-SDR devices: {e}")
            return []

    @staticmethod
    def find_device_paths(usb_ids: tuple[str, ...] | list[str] | None = None) -> list[Path]:
        """
        Find the sysfs paths of the enumerated RTL-SDR dongles.

        Args:
            usb_ids: VID:PID pairs to look for (defaults to DEFAULT_USB_IDS).

        Returns:
            Sorted list of ``/sys/bus/usb/devices/<dev>`` paths.
        """
        wanted = {item.lower() for item in (usb_ids or DEFAULT_USB_IDS)}
        found: list[Path] = []

        try:
            entries = sorted(USB_SYSFS.iterdir())
        except OSError as e:
            logger.error(f"Cannot list {USB_SYSFS}: {e}")
            return found

        for entry in entries:
            try:
                vendor = (entry / "idVendor").read_text().strip().lower()
                product = (entry / "idProduct").read_text().strip().lower()
            except OSError:
                continue
            if f"{vendor}:{product}" in wanted:
                found.append(entry)
        return found

    @staticmethod
    def reset_usb_device(device_path: str | Path) -> bool:
        """
        Force a USB re-enumeration by toggling the ``authorized`` attribute.

        Writing 0 detaches the interfaces from their drivers while the device
        stays enumerated, so writing 1 afterwards brings it back cleanly. This
        works for a dongle that is present but stuck; a dongle that fell off
        the bus needs a port power cycle (``uhubctl``) or a reboot.

        Args:
            device_path: sysfs path, e.g. ``/sys/bus/usb/devices/1-1.4``.

        Returns:
            True when the attributes were toggled.
        """
        authorized = Path(device_path) / "authorized"
        if not authorized.exists():
            logger.error(f"Not a USB device sysfs path: {device_path}")
            return False

        try:
            authorized.write_text("0\n")
            time.sleep(1)
            authorized.write_text("1\n")
        except PermissionError:
            logger.error(f"Permission denied on {authorized}; run as root")
            return False
        except OSError as e:
            logger.error(f"USB reset failed for {device_path}: {e}")
            return False

        logger.info(f"USB device reset: {device_path}")
        return True

    @classmethod
    def reset_dongles(cls, usb_ids: tuple[str, ...] | list[str] | None = None) -> bool:
        """Reset every enumerated RTL-SDR dongle. See `reset_usb_device`."""
        paths = cls.find_device_paths(usb_ids)
        if not paths:
            logger.error("Cannot reset the RTL-SDR: dongle is not enumerated")
            return False
        return all(cls.reset_usb_device(path) for path in paths)

    @staticmethod
    def get_device_info(device_index: int = 0) -> dict[str, Any] | None:
        """
        Get information about a specific RTL-SDR device.

        Args:
            device_index: Index of the device.

        Returns:
            Device information or None if not found.
        """
        try:
            result = subprocess.run(
                ["rtl_test", "-t"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0:
                return {"index": device_index, "available": True}
            else:
                return None
        except Exception as e:
            logger.error(f"Error getting device info: {e}")
            return None
