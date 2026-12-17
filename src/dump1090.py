"""Dump1090 service installation and management.

dump1090-fa can be installed in two ways, depending on the host OS:

* Debian / Raspberry Pi OS: FlightAware APT repository, registered by the
  ``flightaware-apt-repository`` package. Hand-writing the ``deb`` line does not
  work: the old URL (``flightaware.com/raspberry-pi/piaware/pool``) answers
  **404** and there is no signing key, so apt reports
  ``Unable to locate package dump1090-fa``.
* Ubuntu (e.g. 22.04 "jammy"): FlightAware only publishes Debian/Raspbian dists
  (bullseye/bookworm/trixie) and the armhf package links against
  ``libbladeRF.so.1``, ``libLimeSuite.so.20.10-1`` and ``libSoapySDR.so.0.7``,
  which do not exist on jammy. In that case the source is built with the
  RTL-SDR backend only.
"""

import asyncio
import logging
from pathlib import Path

from src.raspberry import RaspberryConnection

logger = logging.getLogger(__name__)

REPO_DEB_PATH = "/tmp/flightaware-apt-repository.deb"
SOURCE_TARBALL = "https://github.com/flightaware/dump1090/archive/refs/tags/v11.1.tar.gz"
SOURCE_DIR = "/tmp/dump1090-build"
BUILD_BINARY = f"{SOURCE_DIR}/dump1090"
INSTALL_BINARY = "/usr/local/bin/dump1090-fa"
APT_ENV = "sudo DEBIAN_FRONTEND=noninteractive APT_LISTCHANGES_FRONTEND=none"
APT_OPTS = "-o DPkg::Lock::Timeout=300"

# Codenames published by the FlightAware repository (dists/).
FLIGHTAWARE_DISTS = {"bullseye", "bookworm", "trixie"}

# Build dependencies for the source install (RTL-SDR backend only).
BUILD_PACKAGES = "build-essential pkg-config libncurses-dev libusb-1.0-0-dev librtlsdr-dev"


class Dump1090Service:
    """Manage dump1090-fa service on Raspberry Pi."""

    def __init__(self, raspberry: RaspberryConnection) -> None:
        """Initialize service manager."""
        self.raspberry = raspberry

    @property
    def service_name(self) -> str:
        """Return the systemd unit name."""
        return self.raspberry.settings.dump1090_service_name

    def _apt_timeout(self) -> int:
        """Return the (long) timeout used for apt/dpkg operations."""
        return getattr(self.raspberry.settings, "raspberry_apt_timeout", 300)

    async def _run(self, step: str, command: str, timeout: float | None = None) -> bool:
        """Run one installation step, logging its output on failure."""
        logger.info(f"{step}: {command}")
        try:
            stdout, stderr, code = await self.raspberry.execute_command(command, timeout=timeout)
        except asyncio.TimeoutError:
            logger.error(
                f"{step} failed: timeout after {timeout or 'default'}s. "
                "Increase RASPBERRY_APT_TIMEOUT in settings.toml."
            )
            return False
        except Exception as e:
            logger.error(f"{step} failed: {e}")
            return False

        if code != 0:
            output = (stderr.strip() or stdout.strip() or "no output")[-800:]
            logger.error(f"{step} failed (exit {code}): {output}")
            return False

        logger.info(f"{step}: ok")
        return True

    async def is_installed(self) -> bool:
        """Check if dump1090-fa is installed."""
        try:
            stdout, _, _ = await self.raspberry.execute_command(
                "dpkg-query -W -f='${Status}' dump1090-fa 2>/dev/null || true"
            )
            if "install ok installed" in stdout:
                return True
            _, _, code = await self.raspberry.execute_command("command -v dump1090-fa")
            return code == 0
        except Exception as e:
            logger.error(f"Error checking dump1090-fa installation: {e}")
            return False

    async def _detect_platform(self) -> tuple[str, str]:
        """Return (distro id, codename) of the Raspberry Pi OS installation."""
        stdout, _, _ = await self.raspberry.execute_command(
            '. /etc/os-release 2>/dev/null; echo "${ID:-unknown} ${VERSION_CODENAME:-unknown}"'
        )
        parts = stdout.split()
        if len(parts) < 2:
            return "unknown", "unknown"
        return parts[0], parts[1]

    async def install(self) -> bool:
        """Install dump1090-fa (idempotent)."""
        if await self.is_installed():
            logger.info("dump1090-fa already installed")
            return True

        # sudo cannot prompt for a password over a non-interactive SSH session.
        if not await self._run("Checking passwordless sudo", "sudo -n true"):
            logger.error(
                "sudo requires a password on the Raspberry Pi. Configure NOPASSWD "
                "for the SSH user (see docs/installation.md) or install "
                "dump1090-fa manually."
            )
            return False

        os_id, codename = await self._detect_platform()
        logger.info(f"Remote platform: {os_id} ({codename})")

        if os_id in {"debian", "raspbian"} and codename in FLIGHTAWARE_DISTS:
            installed = await self._install_from_flightaware_repo()
        else:
            logger.warning(
                f"The FlightAware APT repository has no packages for "
                f"{os_id} {codename}; building dump1090-fa from source instead."
            )
            installed = await self._install_from_source()

        if not installed:
            return False

        if not await self.is_installed():
            logger.error("dump1090-fa installed but the binary was not found")
            return False

        logger.info("dump1090-fa installed successfully")
        return True

    async def _install_from_flightaware_repo(self) -> bool:
        """Install the FlightAware apt package (Debian / Raspberry Pi OS)."""
        timeout = self._apt_timeout()
        url = self.raspberry.settings.dump1090_repo_deb_url

        # Step 1: download the package that registers the repository + GPG key.
        download_cmd = (
            f"if command -v wget >/dev/null 2>&1; then wget -q -O {REPO_DEB_PATH} {url}; "
            f"else curl -fsSL -o {REPO_DEB_PATH} {url}; fi"
        )
        if not await self._run("Downloading FlightAware repository", download_cmd, 120):
            return False

        # Step 2: install it (dpkg may fail only on missing dependencies).
        if not await self._run(
            "Installing FlightAware repository",
            f"{APT_ENV} dpkg -i {REPO_DEB_PATH}",
            timeout,
        ) and not await self._run(
            "Resolving repository dependencies",
            f"{APT_ENV} apt-get install -y -f {APT_OPTS}",
            timeout,
        ):
            return False

        # Step 3: refresh package lists.
        if not await self._run(
            "Updating package lists", f"{APT_ENV} apt-get update {APT_OPTS}", timeout
        ):
            return False

        # Step 4: install dump1090-fa.
        if not await self._run(
            "Installing dump1090-fa",
            f"{APT_ENV} apt-get install -y {APT_OPTS} dump1090-fa",
            timeout,
        ):
            logger.error(
                f"Check `apt-cache policy dump1090-fa` on the Pi and whether {url} was downloaded."
            )
            return False

        return True

    async def _install_from_source(self) -> bool:
        """Build and install dump1090-fa from source (e.g. Ubuntu hosts)."""
        timeout = self._apt_timeout()

        # Step 1: build dependencies.
        if not await self._run(
            "Installing build dependencies",
            f"{APT_ENV} apt-get install -y {APT_OPTS} {BUILD_PACKAGES}",
            timeout,
        ):
            return False

        # Step 2: fetch and extract the source.
        fetch_cmd = (
            f"rm -rf {SOURCE_DIR} && mkdir -p {SOURCE_DIR} && "
            f"if command -v wget >/dev/null 2>&1; then "
            f"wget -q -O /tmp/dump1090.tar.gz {SOURCE_TARBALL}; "
            f"else curl -fsSL -o /tmp/dump1090.tar.gz {SOURCE_TARBALL}; fi && "
            f"tar xzf /tmp/dump1090.tar.gz -C {SOURCE_DIR} --strip-components=1"
        )
        if not await self._run("Downloading dump1090 source", fetch_cmd, 180):
            return False

        # Step 3: build with the RTL-SDR backend only (no bladeRF/LimeSDR/SoapySDR).
        build_cmd = (
            f"make -C {SOURCE_DIR} RTLSDR=yes BLADERF=no HACKRF=no LIMESDR=no "
            f"SOAPYSDR=no -j$(nproc)"
        )
        if not await self._run("Building dump1090-fa", build_cmd, timeout):
            return False

        # Step 4: install the binary and the systemd unit.
        if not await self._run(
            "Installing dump1090-fa binary",
            f"sudo install -m 0755 {BUILD_BINARY} {INSTALL_BINARY}",
            timeout,
        ):
            return False

        if not await self._write_systemd_unit():
            return False

        return await self._run("Reloading systemd", "sudo systemctl daemon-reload", 60)

    def _exec_args(self) -> str:
        """Return the dump1090-fa command line used by the generated unit."""
        settings = self.raspberry.settings
        json_dir = Path(settings.dump1090_json_path).parent
        args = [
            INSTALL_BINARY,
            "--quiet",
            f"--device-index {settings.rtlsdr_device_index}",
            "--net",
            f"--net-bo-port {settings.dump1090_port}",
            "--json-location-accuracy 1",
            # The local web UI reads decoded positions from this file.
            f"--write-json {json_dir}",
            "--write-json-every 1",
        ]
        if settings.rtlsdr_gain:
            args.insert(2, f"--gain {settings.rtlsdr_gain}")
        location = settings.receiver_location
        if location is not None:
            # Local CPR decoding and the "distance" column in the JSON files.
            args.append(f"--lat {location[0]}")
            args.append(f"--lon {location[1]}")
        return " ".join(args)

    async def _write_systemd_unit(self) -> bool:
        """Write a systemd unit for a source-installed dump1090-fa."""
        unit_path = f"/etc/systemd/system/{self.service_name}.service"
        unit = (
            "[Unit]\n"
            "Description=dump1090-fa ADS-B receiver (built from source)\n"
            "After=network.target\n"
            # An unstable dongle drops off the bus; never stop retrying.
            "StartLimitIntervalSec=0\n"
            "\n"
            "[Service]\n"
            "Type=simple\n"
            # systemd creates /run/dump1090-fa (tmpfs) on every start; the
            # --write-json target lives there.
            f"RuntimeDirectory={Path(self.raspberry.settings.dump1090_json_path).parent.name}\n"
            # Keep the last aircraft.json during a restart so the web UI can
            # show the previous snapshot instead of an error.
            "RuntimeDirectoryPreserve=yes\n"
            f"ExecStart={self._exec_args()}\n"
            "Restart=on-failure\n"
            "RestartSec=5\n"
            "\n"
            "[Install]\n"
            "WantedBy=multi-user.target\n"
        )
        # printf keeps the newlines; content is passed as an argument, not a format.
        write_cmd = f"printf '%s' '{unit}' | sudo tee {unit_path} > /dev/null"
        return await self._run("Writing systemd unit", write_cmd, 60)

    async def _log_recent_journal(self) -> None:
        """Log the last lines of the service journal (helps diagnose failures)."""
        try:
            stdout, _, _ = await self.raspberry.execute_command(
                f"sudo journalctl -u {self.service_name} -n 15 --no-pager", 60
            )
            if stdout.strip():
                logger.error(f"Recent {self.service_name} log:\n{stdout.strip()}")
        except Exception as e:
            logger.debug(f"Could not read journal: {e}")

    async def has_generated_unit(self) -> bool:
        """True when the unit was written by this app (source install)."""
        unit_path = f"/etc/systemd/system/{self.service_name}.service"
        _, _, code = await self.raspberry.execute_command(f"test -f {unit_path}")
        return code == 0

    async def ensure_json_output(self) -> bool:
        """
        Make dump1090 write ``aircraft.json`` (the local web UI's data source).

        Source installs use our own unit, so the flag is simply added and
        systemd is reloaded. A FlightAware package install ships its own unit;
        in that case the option has to be enabled by hand
        (``/etc/default/dump1090-fa``) or ``DUMP1090_JSON_URL`` must be used.
        """
        settings = self.raspberry.settings
        json_dir = str(Path(settings.dump1090_json_path).parent)

        if not await self.has_generated_unit():
            stdout, _, _ = await self.raspberry.execute_command(
                f"grep -qs 'write-json' /etc/default/{self.service_name} && echo yes || echo no"
            )
            if "yes" not in stdout:
                logger.warning(
                    f"The {self.service_name} unit is not managed by this app and "
                    "--write-json is not enabled, so the web UI will have no live "
                    f"data. Add `--write-json {json_dir}` to DECODER_OPTIONS in "
                    f"/etc/default/{self.service_name} (or set DUMP1090_JSON_URL "
                    "to the dump1090 HTTP port)."
                )
                return False
            return True

        if not await self._write_systemd_unit():
            return False
        if not await self._run(
            "Creating the JSON directory", f"sudo install -d -m 0755 {json_dir}", 60
        ):
            return False
        return await self._run("Reloading systemd", "sudo systemctl daemon-reload", 60)

    async def restart_service(self) -> bool:
        """Restart dump1090-fa (flag/unit changes need it)."""
        try:
            _, _, code = await self.raspberry.execute_command(
                f"sudo systemctl restart {self.service_name}"
            )
            if code == 0:
                logger.info("dump1090-fa restarted")
                return True
            logger.error("Failed to restart dump1090-fa")
            await self._log_recent_journal()
            return False
        except Exception as e:
            logger.error(f"Error restarting service: {e}")
            return False

    async def start_service(self) -> bool:
        """Start dump1090-fa service."""
        try:
            _, _, code = await self.raspberry.execute_command(
                f"sudo systemctl start {self.service_name}"
            )
            if code == 0 and await self.is_service_running():
                logger.info("dump1090-fa service started")
                return True
            logger.error("Failed to start dump1090-fa")
            await self._log_recent_journal()
            return False
        except Exception as e:
            logger.error(f"Error starting service: {e}")
            return False

    async def stop_service(self) -> bool:
        """Stop dump1090-fa service."""
        try:
            _, _, code = await self.raspberry.execute_command(
                f"sudo systemctl stop {self.service_name}"
            )
            if code == 0:
                logger.info("dump1090-fa service stopped")
                return True
            logger.error("Failed to stop dump1090-fa")
            return False
        except Exception as e:
            logger.error(f"Error stopping service: {e}")
            return False

    async def is_service_running(self) -> bool:
        """Check if dump1090-fa service is running."""
        try:
            _, _, code = await self.raspberry.execute_command(
                f"sudo systemctl is-active {self.service_name}"
            )
            return code == 0
        except Exception as e:
            logger.error(f"Error checking service status: {e}")
            return False

    async def enable_service(self) -> bool:
        """Enable dump1090-fa to start on boot."""
        try:
            _, _, code = await self.raspberry.execute_command(
                f"sudo systemctl enable {self.service_name}"
            )
            if code == 0:
                logger.info("dump1090-fa enabled to start on boot")
                return True
            logger.error("Failed to enable dump1090-fa")
            return False
        except Exception as e:
            logger.error(f"Error enabling service: {e}")
            return False
