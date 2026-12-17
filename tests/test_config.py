"""Tests for configuration module."""

from src.config import Settings, get_settings


def test_settings_defaults() -> None:
    """Test settings with defaults."""
    # Ignore settings.toml so the test really checks the code defaults.
    settings = Settings(_env_file=None)
    assert settings.raspberry_host == "192.168.1.100"
    assert settings.raspberry_port == 22
    assert settings.dump1090_port == 30005
    assert settings.raspberry_apt_timeout == 300


def test_recovery_defaults() -> None:
    """Crash recovery is on, but rebooting the Pi is opt-in."""
    settings = Settings(_env_file=None)
    assert settings.recovery_enabled is True
    assert settings.recovery_usb_reset_method == "authorized"
    assert settings.recovery_allow_reboot is False
    assert settings.recovery_restart_attempts == 2
    assert settings.rtlsdr_usb_id_list == [
        "0bda:2832",
        "0bda:2838",
        "0bda:2831",
        "0bda:2812",
    ]


def test_settings_cached() -> None:
    """Test settings are cached."""
    settings1 = get_settings()
    settings2 = get_settings()
    assert settings1 is settings2
