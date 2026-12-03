import pytest

from toolkit.engcalc.units import Q, UnitError, kip_to_kN, psf_to_kPa


def test_kip_to_kN():
    assert Q(1, "kip").to("kN").value == pytest.approx(4.448222)
    assert kip_to_kN(1) == pytest.approx(4.448222)


def test_psf_to_kPa():
    assert psf_to_kPa(100) == pytest.approx(4.788026)
    assert Q(100, "psf").to("kPa").value == pytest.approx(4.788026)


def test_length_and_area():
    assert Q(10, "ft").to("m").value == pytest.approx(3.048)
    assert Q(1, "ft2").to("m2").value == pytest.approx(0.09290304)


def test_compound_force_per_length():
    # 1 kip/ft = 14.5939 kN/m
    assert Q(1, "kip/ft").to("kN/m").value == pytest.approx(14.5939, rel=1e-5)


def test_moment_pressure_mass_flow_power():
    assert Q(1, "kip-ft").to("kN-m").value == pytest.approx(1.355818, rel=1e-5)
    assert Q(1, "ksi").to("MPa").value == pytest.approx(6.894757, rel=1e-5)
    assert Q(1, "lb").to("kg").value == pytest.approx(0.45359237)
    assert Q(240, "gpm").to("L/s").value == pytest.approx(15.1416, rel=1e-4)
    assert Q(1, "hp").to("kW").value == pytest.approx(0.745700, rel=1e-5)


def test_delta_temperature():
    assert Q(10, "dF").to("dC").value == pytest.approx(10 / 1.8)


def test_add_same_dimension_converts():
    s = Q(1, "m") + Q(1, "ft")
    assert s.unit == "m"
    assert s.value == pytest.approx(1.3048)


def test_add_mismatched_raises():
    with pytest.raises(UnitError):
        Q(1, "kN") + Q(1, "m")
    with pytest.raises(UnitError):
        Q(1, "kN") - Q(1, "m")


def test_to_incompatible_raises():
    with pytest.raises(UnitError):
        Q(1, "kN").to("m")


def test_unknown_unit_raises():
    with pytest.raises(UnitError):
        Q(1, "furlongs")


def test_mul_div_by_scalar_and_quantity():
    assert (Q(2, "kN") * 3).value == 6
    assert (3 * Q(2, "kN")).value == 6
    assert (Q(6, "kN") / 2).unit == "kN"
    w = Q(10, "kN") / Q(2, "m")
    assert w.unit == "kN/m"
    assert w.to("kip/ft").value == pytest.approx(10 / 2 / 14.5939, rel=1e-4)
    f = Q(5, "kN/m") * Q(4, "m")
    assert f.to("kN").value == pytest.approx(20)


def test_same_unit_divide_is_scalar():
    assert Q(6, "kN") / Q(3, "kN") == pytest.approx(2)


def test_equality_across_units():
    assert Q(1000, "mm") == Q(1, "m")
