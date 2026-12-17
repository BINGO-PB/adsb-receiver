"""Health check service."""

import logging
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from src.models import HealthCheck
from src.raspberry import RaspberryConnection
from src.recovery import CONFIG_PATH, WATCHDOG_PATH
from src.rtlsdr import usb_reset_command

logger = logging.getLogger(__name__)


class HealthCheckService:
    """Monitor service health and perform recovery actions."""

    def __init__(
        self,
        raspberry: RaspberryConnection,
        db_session: AsyncSession,
    ) -> None:
        """Initialize health check service."""
        self.raspberry = raspberry
        self.db_session = db_session

    async def check_dump1090(self) -> dict[str, bool | str]:
        """Check dump1090-fa service health."""
        try:
            _, _, code = await self.raspberry.execute_command(
                "sudo systemctl is-active dump1090-fa"
            )
            is_healthy = code == 0
            status = "healthy" if is_healthy else "unhealthy"
            logger.info(f"dump1090-fa health check: {status}")
            return {"service": "dump1090-fa", "healthy": is_healthy, "status": status}
        except Exception as e:
            logger.error(f"dump1090-fa health check error: {e}")
            return {"service": "dump1090-fa", "healthy": False, "status": str(e)}

    async def check_rtlsdr(self) -> dict[str, bool | str]:
        """Check RTL-SDR device availability by VID:PID.

        Matching the USB identifiers is more reliable than grepping ``lsusb``
        for "RTL": some kernels label the dongle only as "Realtek".
        """
        usb_ids = self.raspberry.settings.rtlsdr_usb_id_list
        try:
            stdout, _, code = await self.raspberry.execute_command("lsusb")
            if code != 0:
                return {"service": "rtlsdr", "healthy": False, "status": "lsusb failed"}

            output = stdout.lower()
            missing = [usb_id for usb_id in usb_ids if usb_id not in output]
            is_healthy = not missing
            status = "healthy" if is_healthy else f"not found ({', '.join(missing)})"
            logger.info(f"RTL-SDR health check: {status}")
            return {"service": "rtlsdr", "healthy": is_healthy, "status": status}
        except Exception as e:
            logger.error(f"RTL-SDR health check error: {e}")
            return {"service": "rtlsdr", "healthy": False, "status": str(e)}

    async def check_data_flow(self, window: int = 5, min_bytes: int = 64) -> dict[str, bool | str]:
        """Check that dump1090 is actually sending data on the Beast port.

        ``systemctl is-active`` only proves the process exists: a decoder that
        lost the dongle stays "active" while sending nothing.
        """
        port = self.raspberry.settings.dump1090_port
        command = f"timeout {window} nc 127.0.0.1 {port} 2>/dev/null | head -c {min_bytes} | wc -c"
        try:
            stdout, _, _ = await self.raspberry.execute_command(command, timeout=window + 10)
            received = int((stdout.strip() or "0").split()[0])
            is_healthy = received >= min_bytes
            status = "flowing" if is_healthy else f"no data ({received} bytes in {window}s)"
            logger.info(f"Data flow check: {status}")
            return {"service": "data", "healthy": is_healthy, "status": status}
        except Exception as e:
            logger.error(f"Data flow check error: {e}")
            return {"service": "data", "healthy": False, "status": str(e)}

    async def record_health_check(
        self,
        service_name: str,
        status: str,
        message: str | None = None,
    ) -> None:
        """Record health check result in database."""
        try:
            health_record = HealthCheck(
                service_name=service_name,
                status=status,
                message=message,
                checked_at=datetime.utcnow(),
            )
            self.db_session.add(health_record)
            await self.db_session.commit()
            logger.debug(f"Health check recorded: {service_name}={status}")
        except Exception as e:
            logger.error(f"Error recording health check: {e}")
            await self.db_session.rollback()

    async def perform_recovery(self, service: str) -> bool:
        """
        Perform recovery action for failed service.

        Args:
            service: Service name to recover.

        Returns:
            True if recovery successful.
        """
        try:
            if service == "dump1090-fa":
                logger.info("Attempting to recover dump1090-fa...")
                _, _, code = await self.raspberry.execute_command(
                    "sudo systemctl restart dump1090-fa"
                )
                return code == 0
            elif service == "rtlsdr":
                return await self.recover_rtlsdr()
            else:
                logger.warning(f"Unknown service for recovery: {service}")
                return False
        except Exception as e:
            logger.error(f"Recovery failed for {service}: {e}")
            return False

    async def _watchdog_installed(self) -> bool:
        """Check whether the crash-recovery watchdog is on the Pi."""
        _, _, code = await self.raspberry.execute_command(f"test -x {WATCHDOG_PATH}")
        return code == 0

    async def recover_rtlsdr(self) -> bool:
        """Recover the dongle: watchdog when available, sysfs toggle otherwise."""
        logger.info("Attempting to recover the RTL-SDR...")

        if await self._watchdog_installed():
            stdout, stderr, code = await self.raspberry.execute_command(
                f"sudo {WATCHDOG_PATH} --once --config {CONFIG_PATH}",
                timeout=self.raspberry.settings.recovery_data_timeout
                + self.raspberry.settings.recovery_settle
                + 60,
            )
            logger.info(f"watchdog --once (exit {code}): {stdout.strip()[:300]}")
            if stderr.strip():
                logger.info(f"watchdog: {stderr.strip()[-600:]}")
            return code == 0

        logger.warning(
            "Watchdog not installed; falling back to a sysfs USB reset. "
            "Deploy it permanently with `python -m src.main`."
        )
        _, stderr, code = await self.raspberry.execute_command(
            usb_reset_command(self.raspberry.settings.rtlsdr_usb_id_list), timeout=60
        )
        if code != 0:
            logger.error(f"USB reset failed (exit {code}): {stderr.strip()[-300:]}")
            return False

        await self.raspberry.execute_command(
            f"sudo systemctl restart {self.raspberry.settings.dump1090_service_name}"
        )
        return True
