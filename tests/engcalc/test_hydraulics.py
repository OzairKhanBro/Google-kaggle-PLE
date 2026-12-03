"""Tests for toolkit.engcalc.hydraulics. Hand calcs in comments; tolerance 2%."""
import pytest

from toolkit.engcalc import hydraulics as h

REL = 0.02


def test_weir_and_spillway_capacity():
    # Q = C L H^1.5 ; ogee, SI: C=2.18, L=10 m, H=2 m -> 2.18*10*2.8284 = 61.66 m3/s
    assert h.weir_discharge(2.18, 10, 2) == pytest.approx(61.66, rel=REL)
    assert h.spillway_capacity("ogee", L=10, H=2, units="SI") == pytest.approx(61.66, rel=REL)
    # broad-crested, US: C=3.0 (explicit), L=20 ft, H=1.5 ft -> 3*20*1.8371 = 110.2 cfs
    assert h.spillway_capacity("broad_crested", 20, 1.5, C=3.0, units="US") == \
        pytest.approx(110.2, rel=REL)
    # default broad-crested US C = 2.8 (mid-range guidance) -> 102.9 cfs
    assert h.spillway_capacity("broad_crested", 20, 1.5, units="US") == pytest.approx(102.9, rel=REL)
    # guidance table exposes both unit systems
    assert h.WEIR_C["ogee"]["US"] == pytest.approx(3.95)
    assert h.WEIR_C["ogee"]["SI"] == pytest.approx(2.18)
    # head from required Q: H = (Q/(C L))^(2/3) -> back out 2.0 m
    assert h.weir_head_for_Q(61.66, 2.18, 10) == pytest.approx(2.0, rel=REL)
    with pytest.raises(ValueError):
        h.spillway_capacity("unknown", 1, 1)


def test_trapezoid_geometry_and_manning():
    # b=2 m, z=1 (1H:1V), y=1 m: A = (b + z y) y = 3 ; P = b + 2y sqrt(1+z^2) = 2 + 2.8284 = 4.8284
    # R = 0.6213 ; T = b + 2 z y = 4
    A, P, R, T = h.trapezoid_section(b=2, y=1, z=1)
    assert A == pytest.approx(3.0) and P == pytest.approx(4.8284, rel=1e-4)
    assert R == pytest.approx(0.6213, rel=1e-3) and T == pytest.approx(4.0)
    # Manning SI: Q = (1/n) A R^(2/3) S^(1/2) ; n=0.015, S=0.001
    #   R^(2/3) = 0.72809 ; Q = 66.667*3*0.72809*0.031623 = 4.605 m3/s
    assert h.manning_Q(0.015, 3.0, 0.6213, 0.001) == pytest.approx(4.605, rel=REL)
    assert h.manning_V(0.015, 0.6213, 0.001) == pytest.approx(4.605 / 3, rel=REL)
    # US: k = 1.486 -> same geometry in ft gives 1.486x
    assert h.manning_Q(0.015, 3.0, 0.6213, 0.001, units="US") == pytest.approx(1.486 * 4.605, rel=REL)
    # rectangular channel is z=0
    A, P, R, T = h.trapezoid_section(b=2, y=1, z=0)
    assert A == 2.0 and P == 4.0 and T == 2.0


def test_normal_depth_bisection():
    # inverse of the case above: Q=4.605 -> y = 1.0 m
    y = h.normal_depth_trapezoid(Q=4.605, b=2, z=1, n=0.015, S=0.001)
    assert y == pytest.approx(1.0, rel=REL)
    # convenience: full normal-flow summary
    r = h.normal_flow_trapezoid(4.605, 2, 1, 0.015, 0.001)
    assert r["y"] == pytest.approx(1.0, rel=REL)
    assert r["V"] == pytest.approx(4.605 / 3, rel=REL)
    # Froude number: V / sqrt(g D), D = A/T = 3/4 -> 1.535/sqrt(9.81*0.75) = 0.566
    assert r["Fr"] == pytest.approx(0.566, rel=REL)
    with pytest.raises(ValueError):
        h.normal_depth_trapezoid(Q=0, b=2, z=1, n=0.015, S=0.001)


def test_rational_method():
    # US: Q = C i A ; C=0.9, i=2 in/hr, A=10 ac -> 18 cfs (k=1.0; exact factor 1.008)
    assert h.rational_Q(0.9, 2, 10, units="US") == pytest.approx(18.0, rel=REL)
    # SI: Q = C i A / 360 ; C=0.5, i=50 mm/hr, A=2 ha -> 0.1389 m3/s
    assert h.rational_Q(0.5, 50, 2, units="SI") == pytest.approx(0.1389, rel=REL)
    # weighted C for a composite catchment: (0.9*2 + 0.3*8)/10 = 0.42
    assert h.weighted_runoff_coefficient([(0.9, 2), (0.3, 8)]) == pytest.approx(0.42)
