"""Checked against published psychrometric reference values."""

import pytest

from breeze import physics as ph


def test_saturation_vapor_pressure_known_points():
    # Standard reference values (hPa): 6.11 @ 0°C, ~23.4 @ 20°C, ~42.4 @ 30°C
    assert ph.saturation_vapor_pressure_hpa(0) == pytest.approx(6.11, abs=0.02)
    assert ph.saturation_vapor_pressure_hpa(20) == pytest.approx(23.4, abs=0.2)
    assert ph.saturation_vapor_pressure_hpa(30) == pytest.approx(42.4, abs=0.3)


def test_dew_point_known_points():
    # 20°C @ 50% RH → dew point ≈ 9.3°C ; 30°C @ 70% → ≈ 24.0°C
    assert ph.dew_point_c(20, 50) == pytest.approx(9.3, abs=0.2)
    assert ph.dew_point_c(30, 70) == pytest.approx(24.0, abs=0.3)
    # at saturation dew point equals temperature
    assert ph.dew_point_c(15, 100) == pytest.approx(15.0, abs=0.05)


def test_enthalpy_known_points():
    # ASHRAE-style reference: 20°C/50% ≈ 38.5 kJ/kg ; 30°C/70% ≈ 78 kJ/kg
    assert ph.specific_enthalpy_kj_kg(20, 50) == pytest.approx(38.5, abs=0.5)
    assert ph.specific_enthalpy_kj_kg(30, 70) == pytest.approx(78.0, abs=1.0)
    # dry air: enthalpy ≈ 1.006·T
    assert ph.specific_enthalpy_kj_kg(25, 0) == pytest.approx(25.15, abs=0.01)


def test_cooling_potential_humid_outdoor_air_can_be_worse():
    # Indoor 26°C/45%. Outdoor 24°C but very humid (95%) → *negative* potential:
    # the "cooler" outdoor air actually carries more total heat.
    assert ph.cooling_potential_kj_kg(26, 45, 24, 95) < 0
    # Same 24°C outdoor but dry (40%) → clearly positive.
    assert ph.cooling_potential_kj_kg(26, 45, 24, 40) > 5


def test_cooling_potential_sign_and_rule_of_thumb():
    # Dry air both sides: potential ≈ temperature difference in kJ/kg
    assert ph.cooling_potential_kj_kg(28, 0, 20, 0) == pytest.approx(8.0, abs=0.1)


def test_opposing_orientations():
    assert ph.are_opposing("N", "S")
    assert ph.are_opposing("NE", "SW")
    assert ph.are_opposing("N", "SE")   # 135° apart still counts
    assert not ph.are_opposing("N", "E")
    assert not ph.are_opposing("S", "SW")


def test_faces_wind():
    assert ph.faces_wind("N", 0)
    assert ph.faces_wind("N", 350)
    assert ph.faces_wind("NW", 300)
    assert not ph.faces_wind("S", 0)
