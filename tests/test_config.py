"""Tests for configuration module."""

from src.config import Settings, get_settings


def test_settings_defaults() -> None:
    """Test settings with defaults."""
    settings = Settings()
    assert settings.raspberry_host == "192.168.1.100"
    assert settings.raspberry_port == 22
    assert settings.dump1090_port == 30005


def test_settings_cached() -> None:
    """Test settings are cached."""
    settings1 = get_settings()
    settings2 = get_settings()
    assert settings1 is settings2
