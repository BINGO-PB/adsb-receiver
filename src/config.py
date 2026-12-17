"""Configuration management using pydantic-settings."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from settings.toml."""

    model_config = SettingsConfigDict(
        env_file="settings.toml",
        env_file_encoding="utf-8",
        extra="allow",
    )

    # Raspberry Pi SSH Connection
    raspberry_host: str = "192.168.1.100"
    raspberry_port: int = 22
    raspberry_username: str = "pi"
    raspberry_ssh_key_path: str = "~/.ssh/id_rsa"
    raspberry_timeout: int = 30
    # apt-get update/install can take minutes on a Raspberry Pi
    raspberry_apt_timeout: int = 300

    # dump1090-fa Configuration
    dump1090_port: int = 30005
    dump1090_service_name: str = "dump1090-fa"
    dump1090_install_path: str = "/opt/dump1090-fa"
    # Official .deb that registers the FlightAware APT repository and its GPG key.
    # Hand-writing the "deb" line does not work: the old URL
    # (flightaware.com/raspberry-pi/piaware/pool) answers 404.
    dump1090_repo_deb_url: str = (
        "https://www.flightaware.com/adsb/piaware/files/packages/pool/piaware/f/"
        "flightaware-apt-repository/flightaware-apt-repository_1.3_all.deb"
    )

    # Local Application
    local_host: str = "0.0.0.0"
    local_port: int = 8080
    enable_health_check: bool = True
    health_check_interval: int = 60

    # Local web UI + ingestion (see docs/web-ui.md)
    web_enabled: bool = True
    ingest_enabled: bool = True
    ingest_interval: int = 10
    telemetry_interval: int = 10
    reports_default_limit: int = 100
    # dump1090 aircraft.json: local path on the Pi, or an HTTP URL (takes
    # precedence) such as http://192.168.10.2:8080/data/aircraft.json
    dump1090_json_path: str = "/run/dump1090-fa/aircraft.json"
    dump1090_json_url: str = ""
    # Receiver position: used to store each aircraft distance/azimuth and to
    # let dump1090 decode local (CPR) positions. None disables both.
    receiver_latitude: float | None = None
    receiver_longitude: float | None = None
    # Store a new row only when the aircraft moved this much (degrees)...
    ingest_min_delta: float = 0.0005
    # ...or when the last stored row for it is older than this (seconds).
    ingest_max_age: int = 60

    # PostgreSQL Database
    database_url: str = "postgresql+psycopg://adsb:adsb@localhost:5432/adsb"
    database_echo: bool = False
    database_pool_size: int = 5

    # RTL-SDR Configuration
    rtlsdr_device_index: int = 0
    rtlsdr_frequency: int = 1090000000
    rtlsdr_sample_rate: int = 2000000
    # 0 = do not pass --gain and let dump1090 pick automatically (which uses
    # the maximum, 49.6 dB). With a real antenna that saturates the ADC, so a
    # moderate gain is the safer default.
    rtlsdr_gain: int = 20
    # VID:PID pairs used to find the dongle in /sys/bus/usb/devices
    rtlsdr_usb_ids: str = "0bda:2832,0bda:2838,0bda:2831,0bda:2812"

    # Logging
    log_level: str = "INFO"
    log_format: str = "json"

    # Crash recovery (watchdog deployed on the Raspberry Pi)
    recovery_enabled: bool = True
    recovery_interval: int = 30
    recovery_data_timeout: int = 10
    # auto: samples_processed from stats.json, falling back to the Beast port;
    # stats: samples only; port: bytes on the Beast port only.
    # The sample counter keeps growing with no aircraft in range, so it never
    # reports a false "no data" on a quiet site.
    recovery_data_source: str = "auto"
    # A healthy minute holds sample_rate x 60 samples (144 M at 2.4 MS/s); a
    # wedged dongle delivers none. The default is well below nominal on purpose.
    recovery_data_min_samples: int = 1_000_000
    # dump1090 rewrites stats.json about once a minute.
    recovery_stats_max_age: int = 180
    # Warm-up for the sample check: the first complete window takes ~60 s.
    recovery_data_startup_grace: int = 150
    # Consecutive empty checks before treating the decoder as stuck.
    recovery_data_empty_checks: int = 3
    recovery_startup_grace: int = 25
    recovery_restart_attempts: int = 2
    # authorized (toggle the sysfs authorized attribute) | uhubctl | none
    recovery_usb_reset_method: str = "authorized"
    recovery_uhubctl_location: str = ""
    recovery_settle: int = 15
    recovery_allow_reboot: bool = False
    recovery_reboot_after: int = 10

    # Recovery
    usb_reset_enabled: bool = True
    usb_reset_delay: int = 5

    @property
    def ssh_key_path(self) -> Path:
        """Return expanded SSH key path."""
        return Path(self.raspberry_ssh_key_path).expanduser()

    @property
    def rtlsdr_usb_id_list(self) -> list[str]:
        """Return the configured dongle identifiers as a normalised list."""
        return [item.strip().lower() for item in self.rtlsdr_usb_ids.split(",") if item.strip()]

    @property
    def receiver_location(self) -> tuple[float, float] | None:
        """Return ``(lat, lon)`` of the receiver, or None when unset."""
        if self.receiver_latitude is None or self.receiver_longitude is None:
            return None
        return (self.receiver_latitude, self.receiver_longitude)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
