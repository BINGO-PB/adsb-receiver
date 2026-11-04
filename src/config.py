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

    # dump1090-fa Configuration
    dump1090_port: int = 30005
    dump1090_service_name: str = "dump1090-fa"
    dump1090_install_path: str = "/opt/dump1090-fa"

    # Local Application
    local_host: str = "0.0.0.0"
    local_port: int = 8080
    enable_health_check: bool = True
    health_check_interval: int = 60

    # PostgreSQL Database
    database_url: str = "postgresql+psycopg://adsb:adsb@localhost:5432/adsb"
    database_echo: bool = False
    database_pool_size: int = 5

    # RTL-SDR Configuration
    rtlsdr_device_index: int = 0
    rtlsdr_frequency: int = 1090000000
    rtlsdr_sample_rate: int = 2000000
    rtlsdr_gain: int = 0

    # Logging
    log_level: str = "INFO"
    log_format: str = "json"

    # Recovery
    usb_reset_enabled: bool = True
    usb_reset_delay: int = 5

    @property
    def ssh_key_path(self) -> Path:
        """Return expanded SSH key path."""
        return Path(self.raspberry_ssh_key_path).expanduser()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
