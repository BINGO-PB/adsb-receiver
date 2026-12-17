"""Main application entry point."""

import asyncio
import logging

from src.config import Settings, get_settings
from src.dump1090 import Dump1090Service
from src.logging_config import setup_logging
from src.raspberry import RaspberryConnection
from src.recovery import UNIT_NAME, WatchdogService
from src.webapp import serve

logger = logging.getLogger(__name__)


async def provision(settings: Settings) -> None:
    """Install/start dump1090-fa and deploy the crash-recovery watchdog."""
    async with RaspberryConnection(settings) as raspberry:
        logger.info("Connected to Raspberry Pi")

        dump1090 = Dump1090Service(raspberry)

        if not await dump1090.is_installed():
            logger.info("dump1090-fa not installed, installing...")
            if not await dump1090.install():
                logger.error("Installation failed")
                return
            logger.info("Installation successful")

        # The web UI reads decoded positions from aircraft.json, which needs
        # --write-json in the unit (only possible for source installs).
        json_ready = await dump1090.ensure_json_output()

        if not await dump1090.is_service_running():
            logger.info("Starting dump1090-fa service...")
            await dump1090.enable_service()
            await dump1090.start_service()
        elif json_ready:
            # Apply the (possibly rewritten) unit so --write-json takes effect.
            await dump1090.restart_service()

        logger.info(f"dump1090-fa running: {await dump1090.is_service_running()}")

        # The watchdog runs on the Pi, so the dongle is recovered even when
        # this management host is not connected.
        if settings.recovery_enabled:
            watchdog = WatchdogService(raspberry)
            if await watchdog.install():
                logger.info(
                    f"Crash recovery active: service restart + USB reset (unit {UNIT_NAME})"
                )
            else:
                logger.warning("Crash recovery watchdog could not be deployed")


async def main() -> None:
    """Provision the Pi, then serve the local web UI."""
    settings = get_settings()
    setup_logging(settings.log_level, settings.log_format)

    logger.info("Starting ADS-B Receiver application...")
    logger.info(f"Raspberry Pi: {settings.raspberry_host}:{settings.raspberry_port}")
    logger.info(f"Database: {settings.database_url}")

    try:
        await provision(settings)
    except Exception as e:
        # The web UI is still useful when the Pi is unreachable, so do not
        # abort: it reports the problem in the page instead.
        logger.error(f"Provisioning failed: {e}", exc_info=True)

    if settings.web_enabled:
        logger.info("Starting the local web UI...")
        await serve(settings, init_logging=False)
    else:
        logger.info("ADS-B Receiver ready (web UI disabled)")


if __name__ == "__main__":
    asyncio.run(main())
