"""Dump1090 service installation and management."""

import logging

from src.raspberry import RaspberryConnection

logger = logging.getLogger(__name__)


class Dump1090Service:
    """Manage dump1090-fa service on Raspberry Pi."""

    def __init__(self, raspberry: RaspberryConnection) -> None:
        """Initialize service manager."""
        self.raspberry = raspberry

    async def is_installed(self) -> bool:
        """Check if dump1090-fa is installed."""
        try:
            stdout, _, code = await self.raspberry.execute_command(
                "which dump1090-fa"
            )
            return code == 0
        except Exception as e:
            logger.error(f"Error checking dump1090-fa installation: {e}")
            return False

    async def install(self) -> bool:
        """Install dump1090-fa (idempotent)."""
        if await self.is_installed():
            logger.info("dump1090-fa already installed")
            return True

        try:
            logger.info("Installing dump1090-fa...")
            _, _, code = await self.raspberry.execute_command(
                "sudo apt-get update && sudo apt-get install -y dump1090-fa"
            )
            if code == 0:
                logger.info("dump1090-fa installed successfully")
                return True
            else:
                logger.error("Failed to install dump1090-fa")
                return False
        except Exception as e:
            logger.error(f"Installation error: {e}")
            return False

    async def start_service(self) -> bool:
        """Start dump1090-fa service."""
        try:
            _, _, code = await self.raspberry.execute_command(
                "sudo systemctl start dump1090-fa"
            )
            if code == 0:
                logger.info("dump1090-fa service started")
                return True
            else:
                logger.error("Failed to start dump1090-fa")
                return False
        except Exception as e:
            logger.error(f"Error starting service: {e}")
            return False

    async def stop_service(self) -> bool:
        """Stop dump1090-fa service."""
        try:
            _, _, code = await self.raspberry.execute_command(
                "sudo systemctl stop dump1090-fa"
            )
            if code == 0:
                logger.info("dump1090-fa service stopped")
                return True
            else:
                logger.error("Failed to stop dump1090-fa")
                return False
        except Exception as e:
            logger.error(f"Error stopping service: {e}")
            return False

    async def is_service_running(self) -> bool:
        """Check if dump1090-fa service is running."""
        try:
            _, _, code = await self.raspberry.execute_command(
                "sudo systemctl is-active dump1090-fa"
            )
            return code == 0
        except Exception as e:
            logger.error(f"Error checking service status: {e}")
            return False

    async def enable_service(self) -> bool:
        """Enable dump1090-fa to start on boot."""
        try:
            _, _, code = await self.raspberry.execute_command(
                "sudo systemctl enable dump1090-fa"
            )
            if code == 0:
                logger.info("dump1090-fa enabled to start on boot")
                return True
            else:
                logger.error("Failed to enable dump1090-fa")
                return False
        except Exception as e:
            logger.error(f"Error enabling service: {e}")
            return False
