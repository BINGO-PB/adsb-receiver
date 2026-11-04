"""Main application entry point."""

import asyncio
import logging

from src.config import get_settings
from src.dump1090 import Dump1090Service
from src.logging_config import setup_logging
from src.raspberry import RaspberryConnection

logger = logging.getLogger(__name__)


async def main() -> None:
    """Main application logic."""
    settings = get_settings()
    setup_logging(settings.log_level, settings.log_format)

    logger.info("Starting ADS-B Receiver application...")
    logger.info(f"Raspberry Pi: {settings.raspberry_host}:{settings.raspberry_port}")
    logger.info(f"Database: {settings.database_url}")

    try:
        async with RaspberryConnection(settings) as raspberry:
            logger.info("Connected to Raspberry Pi")

            # Initialize dump1090-fa
            dump1090 = Dump1090Service(raspberry)

            if not await dump1090.is_installed():
                logger.info("dump1090-fa not installed, installing...")
                if await dump1090.install():
                    logger.info("Installation successful")
                else:
                    logger.error("Installation failed")
                    return

            if not await dump1090.is_service_running():
                logger.info("Starting dump1090-fa service...")
                await dump1090.enable_service()
                await dump1090.start_service()

            status = await dump1090.is_service_running()
            logger.info(f"dump1090-fa running: {status}")

            logger.info("ADS-B Receiver ready")

    except Exception as e:
        logger.error(f"Application error: {e}", exc_info=True)
        raise


if __name__ == "__main__":
    asyncio.run(main())
