"""Psychrometrics — pure functions, no I/O.

The recommender compares *specific enthalpy* of indoor vs outdoor air, not just
temperature: humid 24 °C outdoor air can carry more total heat (sensible +
latent) than dry 26 °C indoor air, in which case ventilating would make the
house harder to keep comfortable.

Formulas: Magnus (Sonntag 1990 coefficients) for saturation vapour pressure;
standard moist-air enthalpy approximation (ASHRAE Fundamentals, SI).
"""

from __future__ import annotations

import math

# Magnus coefficients over water (Sonntag 1990)
_MAGNUS_A = 17.62
_MAGNUS_B = 243.12  # °C


def saturation_vapor_pressure_hpa(temp_c: float) -> float:
    """Saturation vapour pressure over water, in hPa."""
    return 6.112 * math.exp(_MAGNUS_A * temp_c / (_MAGNUS_B + temp_c))


def dew_point_c(temp_c: float, rh: float) -> float:
    """Dew point in °C from dry-bulb temperature and relative humidity (%)."""
    rh = max(rh, 0.1)  # avoid log(0) for bone-dry readings
    gamma = math.log(rh / 100.0) + _MAGNUS_A * temp_c / (_MAGNUS_B + temp_c)
    return _MAGNUS_B * gamma / (_MAGNUS_A - gamma)


def humidity_ratio(temp_c: float, rh: float, pressure_hpa: float = 1013.25) -> float:
    """Mass of water vapour per mass of dry air (kg/kg)."""
    e = (rh / 100.0) * saturation_vapor_pressure_hpa(temp_c)
    return 0.622 * e / (pressure_hpa - e)


def specific_enthalpy_kj_kg(temp_c: float, rh: float,
                            pressure_hpa: float = 1013.25) -> float:
    """Specific enthalpy of moist air in kJ per kg of dry air.

    h = 1.006·T + w·(2501 + 1.86·T)  — sensible + latent heat.
    """
    w = humidity_ratio(temp_c, rh, pressure_hpa)
    return 1.006 * temp_c + w * (2501.0 + 1.86 * temp_c)


def cooling_potential_kj_kg(indoor_temp_c: float, indoor_rh: float,
                            outdoor_temp_c: float, outdoor_rh: float,
                            pressure_hpa: float = 1013.25) -> float:
    """How much cooler (per kg of exchanged air) the outdoor air is, in kJ/kg.

    Positive → ventilating cools the house; negative → it would heat/humidify.
    Rule of thumb: 1 kJ/kg ≈ 1 °C of dry-air temperature difference.
    """
    h_in = specific_enthalpy_kj_kg(indoor_temp_c, indoor_rh, pressure_hpa)
    h_out = specific_enthalpy_kj_kg(outdoor_temp_c, outdoor_rh, pressure_hpa)
    return h_in - h_out


# --- geometry helpers for cross-ventilation ---------------------------------

_ORIENTATION_DEG = {"N": 0, "NE": 45, "E": 90, "SE": 135,
                    "S": 180, "SW": 225, "W": 270, "NW": 315}


def orientation_deg(orientation: str) -> int:
    return _ORIENTATION_DEG[orientation]


def angle_between_deg(a_deg: float, b_deg: float) -> float:
    """Smallest angle between two compass bearings, 0–180."""
    d = abs(a_deg - b_deg) % 360
    return 360 - d if d > 180 else d


def are_opposing(orientation_a: str, orientation_b: str, min_angle: float = 135.0) -> bool:
    """True when two façades are far enough apart for cross-ventilation."""
    return angle_between_deg(orientation_deg(orientation_a),
                             orientation_deg(orientation_b)) >= min_angle


def faces_wind(orientation: str, wind_from_deg: float, max_angle: float = 67.5) -> bool:
    """True when a window's façade faces into the wind (windward side)."""
    return angle_between_deg(orientation_deg(orientation), wind_from_deg) <= max_angle
