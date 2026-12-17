"""Reconnecting SSH client for the Raspberry Pi, used by the web UI.

The web server keeps one connection open for the whole process; both the
telemetry collector and the aircraft feed use it. A dropped link (Wi-Fi
roaming, watchdog reboot) is recovered on the next command.
"""

import asyncio
import logging

from src.config import Settings
from src.raspberry import RaspberryConnection

logger = logging.getLogger(__name__)


class PiClient:
    """Lazily (re)connect to the Raspberry Pi and run commands."""

    def __init__(self, settings: Settings) -> None:
        """Initialize the client."""
        self.settings = settings
        self._connection: RaspberryConnection | None = None
        self._lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        """True when there is an open SSH connection."""
        connection = self._connection
        return (
            connection is not None
            and connection.connection is not None
            and not connection.connection.is_closed()
        )

    async def _ensure(self) -> RaspberryConnection:
        """Return a live connection, opening a new one when needed."""
        if self.connected and self._connection is not None:
            return self._connection

        connection = RaspberryConnection(self.settings)
        await connection.connect()
        self._connection = connection
        return connection

    async def run(self, command: str, timeout: float | None = None) -> tuple[str, str, int]:
        """Run a command, reconnecting once if the link went away."""
        async with self._lock:
            connection = await self._ensure()
        try:
            return await connection.execute_command(command, timeout=timeout)
        except Exception:
            # Drop the connection so the next call reconnects from scratch.
            await self.close()
            raise

    async def close(self) -> None:
        """Close the SSH connection (idempotent)."""
        async with self._lock:
            connection, self._connection = self._connection, None

        if connection is None:
            return
        try:
            await connection.disconnect()
        except Exception as e:  # pragma: no cover - best effort
            logger.debug(f"Error closing the SSH connection: {e}")
