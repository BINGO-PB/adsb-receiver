"""Tests for the geodesic helpers used to store distance/azimuth."""

import pytest

from src.geo import azimuth_deg, distance_km, relative_position

RECEIVER = (-7.211805, -35.908170)


def test_distance_to_itself_is_zero() -> None:
    """Same point: zero distance."""
    assert distance_km(*RECEIVER, *RECEIVER) == pytest.approx(0.0, abs=1e-9)


def test_distance_one_degree_of_longitude_at_the_equator() -> None:
    """1° of longitude at the equator is ~111.2 km."""
    assert distance_km(0.0, 0.0, 0.0, 1.0) == pytest.approx(111.19, abs=0.05)


def test_distance_is_symmetric() -> None:
    """Haversine must not depend on the argument order."""
    a = distance_km(*RECEIVER, -7.0, -35.5)
    b = distance_km(-7.0, -35.5, *RECEIVER)
    assert a == pytest.approx(b, rel=1e-12)


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ((1.0, 0.0), 0.0),  # due north
        ((0.0, 1.0), 90.0),  # due east
        ((-1.0, 0.0), 180.0),  # due south
        ((0.0, -1.0), 270.0),  # due west
    ],
)
def test_azimuth_cardinal_directions(target: tuple[float, float], expected: float) -> None:
    """North/east/south/west map to 0/90/180/270 degrees (from the equator)."""
    assert azimuth_deg(0.0, 0.0, *target) == pytest.approx(expected, abs=1e-9)


def test_azimuth_off_the_equator_is_slightly_off_cardinal() -> None:
    """A great circle between two points on the same parallel is not exactly E/W."""
    azimuth = azimuth_deg(*RECEIVER, -7.211805, -34.908170)

    assert azimuth == pytest.approx(90.0, abs=0.2)
    assert azimuth > 90.0  # southern hemisphere: the arc bows south


def test_relative_position_rounds_values() -> None:
    """Storage gets a 2-decimal distance and a 1-decimal azimuth."""
    result = relative_position(*RECEIVER, -7.0, -35.5)

    assert result is not None
    distance, azimuth = result
    assert distance == round(distance, 2)
    assert azimuth == round(azimuth, 1)
    assert 0.0 <= azimuth < 360.0


def test_relative_position_without_coordinates() -> None:
    """No decoded position means no relative position."""
    assert relative_position(*RECEIVER, None, None) is None
    assert relative_position(*RECEIVER, -7.0, None) is None
