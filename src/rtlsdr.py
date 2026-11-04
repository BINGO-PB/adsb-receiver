"""RTL-SDR device utilities and detection."""

import logging
import subprocess
from typing import Any

logger = logging.getLogger(__name__)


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
    async def reset_usb_device(device_path: str) -> bool:
        """
        Reset USB device via software.

        Args:
            device_path: Path to USB device (e.g., /dev/bus/usb/001/002).

        Returns:
            True if reset successful, False otherwise.
        """
        try:
            result = subprocess.run(
                ["sudo", "usb-devices", "-R", device_path],
                capture_output=True,
                timeout=10,
            )
            if result.returncode == 0:
                logger.info(f"USB device reset successful: {device_path}")
                return True
            else:
                logger.error(f"Failed to reset USB device: {device_path}")
                return False
        except Exception as e:
            logger.error(f"Error resetting USB device: {e}")
            return False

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
