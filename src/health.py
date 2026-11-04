"""Health check service."""

import logging
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from src.models import HealthCheck
from src.raspberry import RaspberryConnection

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
            stdout, stderr, code = await self.raspberry.execute_command(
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
        """Check RTL-SDR device availability."""
        try:
            stdout, stderr, code = await self.raspberry.execute_command(
                "lsusb | grep -i RTL"
            )
            is_healthy = code == 0 and len(stdout) > 0
            status = "healthy" if is_healthy else "not found"
            logger.info(f"RTL-SDR health check: {status}")
            return {"service": "rtlsdr", "healthy": is_healthy, "status": status}
        except Exception as e:
            logger.error(f"RTL-SDR health check error: {e}")
            return {"service": "rtlsdr", "healthy": False, "status": str(e)}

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
                logger.info("Attempting to recover RTL-SDR...")
                _, _, code = await self.raspberry.execute_command(
                    "sudo usb_reset 0"
                )
                return code == 0
            else:
                logger.warning(f"Unknown service for recovery: {service}")
                return False
        except Exception as e:
            logger.error(f"Recovery failed for {service}: {e}")
            return False
