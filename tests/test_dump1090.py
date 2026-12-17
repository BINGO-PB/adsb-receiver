"""Tests for the dump1090-fa installation flow."""

from typing import Any

import pytest

from src.config import Settings
from src.dump1090 import Dump1090Service


class FakeRaspberry:
    """Stub of RaspberryConnection recording executed commands."""

    def __init__(
        self,
        installed: bool = False,
        os_id: str = "debian",
        codename: str = "bookworm",
        sudo_ok: bool = True,
        generated_unit: bool = True,
        default_write_json: bool = False,
    ) -> None:
        self.settings = Settings(_env_file=None)
        self.commands: list[str] = []
        self.installed = installed
        self.os_id = os_id
        self.codename = codename
        self.sudo_ok = sudo_ok
        self.generated_unit = generated_unit
        self.default_write_json = default_write_json

    async def execute_command(
        self, command: str, timeout: float | None = None
    ) -> tuple[str, str, int]:
        self.commands.append(command)
        if command.startswith("test -f"):
            return "", "", 0 if self.generated_unit else 1
        if "grep -qs" in command and "write-json" in command:
            return ("yes\n" if self.default_write_json else "no\n"), "", 0
        if "os-release" in command:
            return f"{self.os_id} {self.codename}\n", "", 0
        if "dpkg-query" in command:
            return ("install ok installed" if self.installed else ""), "", 0
        if "command -v dump1090-fa" in command:
            return "/usr/bin/dump1090-fa", "", 0 if self.installed else 1
        if command == "sudo -n true":
            return ("", "", 0) if self.sudo_ok else ("", "sudo: a password is required", 1)
        if command.endswith("dpkg -i /tmp/flightaware-apt-repository.deb"):
            self.installed = True
        if "install -m 0755" in command:
            self.installed = True
        return "", "", 0


@pytest.mark.asyncio
async def test_debian_uses_flightaware_repository_package() -> None:
    """On Debian the repo must come from the official .deb, not a `deb` line."""
    fake = FakeRaspberry(os_id="debian", codename="bookworm")
    service = Dump1090Service(fake)  # type: ignore[arg-type]

    assert await service.install() is True

    joined = "\n".join(fake.commands)
    assert "flightaware-apt-repository_1.3_all.deb" in joined
    assert "apt-get update" in joined
    assert "dump1090-fa" in joined
    # The dead repository URL must never be used again.
    assert "raspberry-pi/piaware/pool" not in joined
    # No source build on Debian.
    assert "make -C" not in joined


@pytest.mark.asyncio
async def test_ubuntu_builds_from_source() -> None:
    """Ubuntu (jammy) has no FlightAware dist, so the source build is used."""
    fake = FakeRaspberry(os_id="ubuntu", codename="jammy")
    service = Dump1090Service(fake)  # type: ignore[arg-type]

    assert await service.install() is True

    joined = "\n".join(fake.commands)
    assert "github.com/flightaware/dump1090" in joined
    assert "RTLSDR=yes" in joined and "BLADERF=no" in joined
    assert "SOAPYSDR=no" in joined
    assert "/usr/local/bin/dump1090-fa" in joined
    assert "--quiet" in joined
    assert "--net-bo-port 30005" in joined
    assert "/etc/systemd/system/dump1090-fa.service" in joined
    assert "systemctl daemon-reload" in joined
    # The JSON output feeds the local web UI; /run is recreated by systemd.
    assert "--write-json /run/dump1090-fa" in joined
    assert "RuntimeDirectory=dump1090-fa" in joined
    # The FlightAware .deb must not be attempted there.
    assert "flightaware-apt-repository_1.3_all.deb" not in joined


@pytest.mark.asyncio
async def test_install_skipped_when_already_installed() -> None:
    """Installation must be idempotent."""
    fake = FakeRaspberry(installed=True)
    service = Dump1090Service(fake)  # type: ignore[arg-type]

    assert await service.install() is True
    assert not any("apt-get install" in cmd for cmd in fake.commands)


@pytest.mark.asyncio
async def test_install_fails_without_passwordless_sudo() -> None:
    """Without NOPASSWD sudo the install aborts before touching packages."""
    fake = FakeRaspberry(sudo_ok=False)
    service = Dump1090Service(fake)  # type: ignore[arg-type]

    assert await service.install() is False
    assert "apt-get" not in "\n".join(fake.commands)


@pytest.mark.asyncio
async def test_service_commands_use_configured_name() -> None:
    """Service management must use DUMP1090_SERVICE_NAME."""
    fake = FakeRaspberry()
    service = Dump1090Service(fake)  # type: ignore[arg-type]

    await service.start_service()
    await service.enable_service()
    joined = "\n".join(fake.commands)
    assert "systemctl start dump1090-fa" in joined
    assert "systemctl enable dump1090-fa" in joined


def test_repo_url_points_to_flightaware() -> None:
    """Default repository package URL must stay on flightaware.com."""
    settings = Settings(_env_file=None)
    url: Any = settings.dump1090_repo_deb_url
    assert url.startswith("https://www.flightaware.com/adsb/piaware/files/packages/")
    assert url.endswith(".deb")


@pytest.mark.asyncio
async def test_ensure_json_output_rewrites_generated_unit() -> None:
    """Source installs gain --write-json and the /run directory."""
    fake = FakeRaspberry(installed=True)
    service = Dump1090Service(fake)  # type: ignore[arg-type]

    assert await service.ensure_json_output() is True

    joined = "\n".join(fake.commands)
    assert "--write-json /run/dump1090-fa" in joined
    assert "install -d -m 0755 /run/dump1090-fa" in joined
    assert "systemctl daemon-reload" in joined


@pytest.mark.asyncio
async def test_ensure_json_output_gives_up_on_package_unit() -> None:
    """A FlightAware unit cannot be rewritten: warn and do not touch it."""
    fake = FakeRaspberry(installed=True, generated_unit=False, default_write_json=False)
    service = Dump1090Service(fake)  # type: ignore[arg-type]

    assert await service.ensure_json_output() is False
    assert not any("daemon-reload" in command for command in fake.commands)
    assert not any("install -d" in command for command in fake.commands)


@pytest.mark.asyncio
async def test_ensure_json_output_accepts_package_with_flag() -> None:
    """A package unit that already enables --write-json needs no change."""
    fake = FakeRaspberry(installed=True, generated_unit=False, default_write_json=True)
    service = Dump1090Service(fake)  # type: ignore[arg-type]

    assert await service.ensure_json_output() is True
    assert not any("install -d" in command for command in fake.commands)
