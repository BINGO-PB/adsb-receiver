"""Raspberry Pi connection and command execution via SSH."""

import asyncio
import logging
from typing import Any

import asyncssh

from src.config import Settings

logger = logging.getLogger(__name__)


class RaspberryConnection:
    """Manage SSH connection to Raspberry Pi."""

    def __init__(self, settings: Settings) -> None:
        """Initialize connection parameters."""
        self.settings = settings
        self.connection: asyncssh.SSHClientConnection | None = None

    async def connect(self) -> None:
        """Establish SSH connection to Raspberry Pi."""
        try:
            self.connection = await asyncssh.connect(
                self.settings.raspberry_host,
                port=self.settings.raspberry_port,
                username=self.settings.raspberry_username,
                client_keys=[str(self.settings.ssh_key_path)],
                known_hosts=None,
            )
            logger.info(
                f"Connected to {self.settings.raspberry_host}:"
                f"{self.settings.raspberry_port}"
            )
        except Exception as e:
            logger.error(f"Failed to connect to Raspberry Pi: {e}")
            raise

    async def disconnect(self) -> None:
        """Close SSH connection."""
        if self.connection:
            self.connection.close()
            await self.connection.wait_closed()
            logger.info("Disconnected from Raspberry Pi")

    async def execute_command(
        self, command: str, timeout: float | None = None
    ) -> tuple[str, str, int]:
        """
        Execute a command on Raspberry Pi.

        Args:
            command: Command to execute.
            timeout: Optional timeout in seconds (defaults to raspberry_timeout).
                Package management commands need a much larger value.

        Returns:
            Tuple of (stdout, stderr, return_code).
        """
        if not self.connection:
            raise RuntimeError("Not connected to Raspberry Pi")

        try:
            result = await asyncio.wait_for(
                self.connection.run(command),
                timeout=timeout or self.settings.raspberry_timeout,
            )
            stdout_str = result.stdout.decode() if isinstance(result.stdout, bytes) else (result.stdout or "")
            stderr_str = result.stderr.decode() if isinstance(result.stderr, bytes) else (result.stderr or "")
            return (
                stdout_str,
                stderr_str,
                result.exit_status or 0,
            )
        except asyncio.TimeoutError:
            logger.error(f"Command timeout: {command}")
            raise
        except Exception as e:
            logger.error(f"Command execution failed: {e}")
            raise

    async def __aenter__(self) -> "RaspberryConnection":
        """Context manager entry."""
        await self.connect()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        """Context manager exit."""
        await self.disconnect()
