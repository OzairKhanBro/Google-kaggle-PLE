"""Unit conversion helpers and a small dimension-checking quantity wrapper.

Dimensions are tracked as exponents of (mass, length, time, delta-temperature). ``Q`` refuses to add or
subtract quantities of different dimension, and refuses conversion between incompatible units
(the "unit error" failure class). Compound units are written like ``"kN/m"``, ``"kip-ft"``, ``"L/s"``;
atoms may carry a trailing power digit (``"ft2"``, ``"m3"``).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

__all__ = ["Q", "UnitError", "kip_to_kN", "kN_to_kip", "psf_to_kPa", "kPa_to_psf", "ft_to_m", "m_to_ft",
           "in_to_mm", "mm_to_in", "ksi_to_MPa", "MPa_to_ksi", "lb_to_kg", "kg_to_lb", "gpm_to_Ls"]


class UnitError(ValueError):
    """Raised for unknown units or dimensionally inconsistent operations."""


_FT, _LBF, _LB, _IN = 0.3048, 4.4482216152605, 0.45359237, 0.0254
_F = (1, 1, -2, 0)    # force
_P = (1, -1, -2, 0)   # pressure
_L = (0, 1, 0, 0)
_A = (0, 2, 0, 0)
_V = (0, 3, 0, 0)
_M = (1, 0, 0, 0)
_T = (0, 0, 1, 0)
_E = (1, 2, -2, 0)    # energy / moment
_W = (1, 2, -3, 0)    # power
_Q = (0, 3, -1, 0)    # volumetric flow
_D = (0, 0, 0, 1)     # temperature difference

# atom -> (dimension vector, factor to SI base units)
_ATOMS: dict[str, tuple[tuple[int, int, int, int], float]] = {
    "m": (_L, 1.0), "mm": (_L, 1e-3), "cm": (_L, 1e-2), "km": (_L, 1e3),
    "ft": (_L, _FT), "in": (_L, _IN), "yd": (_L, 0.9144), "mi": (_L, 1609.344),
    "m2": (_A, 1.0), "mm2": (_A, 1e-6), "cm2": (_A, 1e-4), "ft2": (_A, _FT**2), "in2": (_A, _IN**2),
    "m3": (_V, 1.0), "mm3": (_V, 1e-9), "cm3": (_V, 1e-6), "ft3": (_V, _FT**3), "in3": (_V, _IN**3),
    "m4": ((0, 4, 0, 0), 1.0), "mm4": ((0, 4, 0, 0), 1e-12), "in4": ((0, 4, 0, 0), _IN**4),
    "L": (_V, 1e-3), "gal": (_V, 0.003785411784),
    "N": (_F, 1.0), "kN": (_F, 1e3), "MN": (_F, 1e6), "lbf": (_F, _LBF), "kip": (_F, 1e3 * _LBF),
    "Pa": (_P, 1.0), "kPa": (_P, 1e3), "MPa": (_P, 1e6), "GPa": (_P, 1e9),
    "psf": (_P, _LBF / _FT**2), "ksf": (_P, 1e3 * _LBF / _FT**2),
    "psi": (_P, _LBF / _IN**2), "ksi": (_P, 1e3 * _LBF / _IN**2),
    "inWG": (_P, 249.08891),
    "kg": (_M, 1.0), "g": (_M, 1e-3), "lb": (_M, _LB), "tonne": (_M, 1e3),
    "s": (_T, 1.0), "min": (_T, 60.0), "h": (_T, 3600.0),
    "J": (_E, 1.0), "kJ": (_E, 1e3), "MJ": (_E, 1e6), "Btu": (_E, 1055.05585262),
    "W": (_W, 1.0), "kW": (_W, 1e3), "MW": (_W, 1e6), "hp": (_W, 745.69987158),
    "gpm": (_Q, 0.003785411784 / 60), "cfm": (_Q, _FT**3 / 60),
    "dC": (_D, 1.0), "dK": (_D, 1.0), "dF": (_D, 1 / 1.8),
    "rad": ((0, 0, 0, 0), 1.0),
}

_Dim = tuple[int, int, int, int]


def _parse(unit: str) -> tuple[list[str], list[str]]:
    """Split a unit string into numerator and denominator atom lists."""
    unit = unit.strip().replace("*", "-")
    if not unit:
        raise UnitError("empty unit")
    num_s, _, den_s = unit.partition("/")
    if "/" in den_s:
        raise UnitError(f"only one '/' allowed in unit {unit!r}")
    num = [a for a in num_s.split("-") if a]
    den = [a for a in den_s.split("-") if a] if den_s else []
    for a in num + den:
        if a not in _ATOMS:
            raise UnitError(f"unknown unit {a!r} in {unit!r}")
    if not num:
        raise UnitError(f"bad unit {unit!r}")
    return num, den


def _dim_factor(num: list[str], den: list[str]) -> tuple[_Dim, float]:
    dim = [0, 0, 0, 0]
    fac = 1.0
    for atoms, sign in ((num, 1), (den, -1)):
        for a in atoms:
            d, f = _ATOMS[a]
            for i in range(4):
                dim[i] += sign * d[i]
            fac *= f ** sign
    return (dim[0], dim[1], dim[2], dim[3]), fac


def _fmt(num: list[str], den: list[str]) -> str:
    num, den = list(num), list(den)
    for a in list(num):  # cancel identical atoms
        if a in den:
            num.remove(a)
            den.remove(a)
    s = "-".join(num) if num else ""
    if den:
        s = (s or "1") + "/" + "-".join(den)
    return s


@dataclass(frozen=True)
class Q:
    """A value with a unit string. ``Q(1, "kip").to("kN")``; ``+``/``-`` need equal dimensions."""

    value: float
    unit: str

    def __post_init__(self):
        _dim_factor(*_parse(self.unit))  # validates

    @property
    def dim(self) -> _Dim:
        return _dim_factor(*_parse(self.unit))[0]

    @property
    def si(self) -> float:
        """Value in SI base units (kg, m, s, K-delta)."""
        return self.value * _dim_factor(*_parse(self.unit))[1]

    def to(self, unit: str) -> "Q":
        """Convert to a unit of the same dimension; raises UnitError otherwise."""
        d, f = _dim_factor(*_parse(unit))
        if d != self.dim:
            raise UnitError(f"cannot convert {self.unit!r} to {unit!r}")
        return Q(self.si / f, unit)

    def _check(self, other, op):
        if not isinstance(other, Q):
            raise UnitError(f"cannot {op} a quantity ({self.unit}) and a bare number")
        if other.dim != self.dim:
            raise UnitError(f"cannot {op} {self.unit!r} and {other.unit!r}")

    def __add__(self, other):
        self._check(other, "add")
        return Q(self.value + other.to(self.unit).value, self.unit)

    def __sub__(self, other):
        self._check(other, "subtract")
        return Q(self.value - other.to(self.unit).value, self.unit)

    def __neg__(self):
        return Q(-self.value, self.unit)

    def __mul__(self, other):
        if isinstance(other, Q):
            n1, d1 = _parse(self.unit)
            n2, d2 = _parse(other.unit)
            return _build(self.value * other.value, n1 + n2, d1 + d2)
        return Q(self.value * other, self.unit)

    __rmul__ = __mul__

    def __truediv__(self, other):
        if isinstance(other, Q):
            n1, d1 = _parse(self.unit)
            n2, d2 = _parse(other.unit)
            return _build(self.value / other.value, n1 + d2, d1 + n2)
        return Q(self.value / other, self.unit)

    def __eq__(self, other):
        return isinstance(other, Q) and other.dim == self.dim and math.isclose(
            self.si, other.si, rel_tol=1e-9, abs_tol=1e-12)

    def __hash__(self):
        return hash((self.dim, round(self.si, 9)))

    def __repr__(self):
        return f"Q({self.value!r}, {self.unit!r})"


def _build(value: float, num: list[str], den: list[str]):
    """Build a product/quotient; returns a plain float when the dimension cancels."""
    dim, fac = _dim_factor(num, den)
    s = _fmt(num, den)
    if not s:
        return value
    if dim == (0, 0, 0, 0):
        return value * fac
    return Q(value, s)


def _conv(v: float, a: str, b: str) -> float:
    return Q(v, a).to(b).value


def kip_to_kN(kip: float) -> float:
    """kip (1000 lbf) to kN; 1 lbf = 4.4482216 N."""
    return _conv(kip, "kip", "kN")


def kN_to_kip(kN: float) -> float:
    """kN to kip."""
    return _conv(kN, "kN", "kip")


def psf_to_kPa(psf: float) -> float:
    """Pounds per square foot to kPa."""
    return _conv(psf, "psf", "kPa")


def kPa_to_psf(kPa: float) -> float:
    """kPa to pounds per square foot."""
    return _conv(kPa, "kPa", "psf")


def ft_to_m(ft: float) -> float:
    """Feet to metres (exact 0.3048)."""
    return ft * 0.3048


def m_to_ft(m: float) -> float:
    """Metres to feet."""
    return m / 0.3048


def in_to_mm(inch: float) -> float:
    """Inches to millimetres (exact 25.4)."""
    return inch * 25.4


def mm_to_in(mm: float) -> float:
    """Millimetres to inches."""
    return mm / 25.4


def ksi_to_MPa(ksi: float) -> float:
    """ksi to MPa."""
    return _conv(ksi, "ksi", "MPa")


def MPa_to_ksi(MPa: float) -> float:
    """MPa to ksi."""
    return _conv(MPa, "MPa", "ksi")


def lb_to_kg(lb: float) -> float:
    """Pound-mass to kg."""
    return lb * 0.45359237


def kg_to_lb(kg: float) -> float:
    """kg to pound-mass."""
    return kg / 0.45359237


def gpm_to_Ls(gpm: float) -> float:
    """US gallons per minute to litres per second."""
    return _conv(gpm, "gpm", "L/s")
