"""Hand-checked tests for toolkit.engcalc.mechanical_hydronics (loops, pumps, expansion tanks, NPSH,
insulation, flush/treatment)."""
import math

import pytest

from toolkit.engcalc import mechanical_hydronics as h

PUMP = [(0, 100.0), (200, 90.0), (400, 70.0), (600, 40.0)]
SMALL = [(0, 60.0), (200, 55.0), (400, 45.0), (600, 30.0)]


# --- loop sizing --------------------------------------------------------------------------------
def test_loop_sizing_100_tons_10F():
    out = h.loop_sizing(tons=100, dT_F=10, L_ft=500, fittings={"elbow_90": 10, "gate_valve": 2})
    assert out["gpm"] == pytest.approx(240.0)
    assert out["nominal_in"] == 4            # 3 in runs 10.4 ft/s (> 8); 4 in = 6.05 ft/s
    assert out["velocity_fps"] == pytest.approx(0.4085 * 240 / 4.026**2, rel=1e-3)
    assert out["head_ft"] == pytest.approx(out["head_pipe_ft"] + out["head_fittings_ft"], rel=1e-9)
    assert 10 < out["head_ft"] < 30


def test_condenser_loop_uses_tower_tons():
    # Condenser water: 3 gpm/ton at 10 F range (15,000 Btu/h per ton rejected)
    out = h.loop_sizing(tons=100, dT_F=10, L_ft=100, condenser=True)
    assert out["gpm"] == pytest.approx(300.0)


# --- pump curves --------------------------------------------------------------------------------
def test_pump_curve_interpolation_and_system_curve():
    assert h.pump_head_ft(PUMP, 300) == pytest.approx(80.0)
    assert h.pump_head_ft(PUMP, 700) == pytest.approx(25.0)    # extrapolates last segment
    assert h.system_head_ft(200, gpm_design=400, head_design_ft=60, static_ft=20) == pytest.approx(30.0)


def test_pump_operating_point():
    # Pump 70 - 0.15 (Q - 400) meets system 0.000375 Q^2 at Q = 421.8 gpm, H = 66.7 ft (quadratic by hand)
    op = h.pump_operating_point(PUMP, gpm_design=400, head_design_ft=60)
    assert op["gpm"] == pytest.approx(421.8, abs=0.5)
    assert op["head_ft"] == pytest.approx(66.7, abs=0.2)


def test_parallel_pumps():
    # Two pumps: combined head at Q = pump head at Q/2 -> 110 - 0.05 Q = 0.000375 Q^2 -> Q = 479 gpm
    op = h.parallel_pump_operating_point(PUMP, n_pumps=2, gpm_design=400, head_design_ft=60)
    assert op["gpm_total"] == pytest.approx(479.0, abs=0.5)
    assert op["gpm_each"] == pytest.approx(239.5, abs=0.3)
    assert op["head_ft"] == pytest.approx(86.0, abs=0.2)
    assert op["one_pump_gpm"] == pytest.approx(421.8, abs=0.5)
    assert op["one_pump_fraction"] == pytest.approx(421.8 / 479.0, abs=0.01)
    assert h.parallel_pump_head_ft(PUMP, 2, 600) == pytest.approx(80.0)   # 2 x 300 gpm -> 80 ft


def test_select_pump():
    cat = [{"name": "A", "curve": SMALL, "eff": 0.70}, {"name": "B", "curve": PUMP, "eff": 0.75}]
    sel = h.select_pump(cat, gpm=300, head_ft=70)
    assert sel["name"] == "B"
    assert sel["head_at_gpm_ft"] == pytest.approx(80.0)
    assert sel["margin_pct"] == pytest.approx(100 * 10 / 70)
    assert sel["brake_hp"] == pytest.approx(300 * 80 / 3960 / 0.75)
    with pytest.raises(ValueError):
        h.select_pump(cat, gpm=300, head_ft=95)


# --- expansion tanks ------------------------------------------------------------------------------
def test_expansion_tank_diaphragm_hand_check():
    # ASHRAE Systems Ch. 13 eq. (3): Vt = Vs [(v2/v1 - 1) - 3 a dt] / (1 - P1/P2); water 62.42 -> 60.12 lb/ft3
    # 1000 gal, 40 -> 200 F, 12 psig fill, 30 psig max, no pipe expansion: 38.257 / 0.402685 = 95.0 gal
    out = h.expansion_tank(1000, T_cold_F=40, T_hot_F=200, P_fill_psig=12, P_max_psig=30, alpha_per_F=0.0)
    assert out["tank_gal"] == pytest.approx(95.0, abs=0.3)
    assert out["acceptance_gal"] == pytest.approx(38.26, abs=0.1)
    # steel alpha 6.5e-6/F: numerator 0.035137 -> 87.3 gal
    out2 = h.expansion_tank(1000, 40, 200, 12, 30)
    assert out2["tank_gal"] == pytest.approx(87.3, abs=0.3)
    # closed tank without diaphragm: / (Pa/P1 - Pa/P2) = 0.221703 -> 172.6 gal; open tank: 2 x 38.26 = 76.5
    assert h.expansion_tank(1000, 40, 200, 12, 30, alpha_per_F=0.0, kind="closed")["tank_gal"] == pytest.approx(172.6, abs=0.5)
    assert h.expansion_tank(1000, 40, 200, 12, 30, alpha_per_F=0.0, kind="open")["tank_gal"] == pytest.approx(76.5, abs=0.3)


def test_expansion_tank_rejects_bad_pressures():
    with pytest.raises(ValueError):
        h.expansion_tank(1000, 40, 200, P_fill_psig=30, P_max_psig=30)


# --- NPSH -----------------------------------------------------------------------------------------
def test_npsh_available_from_temperature_and_check():
    # 85 F water (pv ~0.596 psia), 5 ft suction lift, 3 ft friction: (14.7 - 0.596) 2.31 - 5 - 3 = 24.6 ft
    a = h.npsh_available_from_temperature(T_F=85, z_static_ft=-5, h_friction_ft=3)
    assert a == pytest.approx(24.6, abs=0.3)
    ok = h.npsh_check(npsha_ft=a, npshr_ft=15)
    assert ok["ok"] and ok["margin_ratio"] == pytest.approx(a / 15)
    bad = h.npsh_check(npsha_ft=a, npshr_ft=23)
    assert not bad["ok"]


# --- insulation table ASHRAE 90.1 Table 6.8.3-1 ---------------------------------------------------
@pytest.mark.parametrize("T_F,nominal_in,expected", [
    (44, 2.5, 1.0), (44, 0.75, 0.5), (36, 1.0, 1.0), (36, 10, 1.5),
    (180, 1.0, 1.5), (180, 0.75, 1.5), (180, 2.5, 2.0), (180, 4, 2.0),
    (120, 2, 1.5), (120, 0.5, 1.0), (350, 6, 4.5), (400, 0.5, 4.5), (250, 8, 3.0),
])
def test_pipe_insulation_thickness(T_F, nominal_in, expected):
    assert h.pipe_insulation_thickness_in(T_F, nominal_in) == pytest.approx(expected)


def test_pipe_insulation_rejects_unregulated_range():
    with pytest.raises(ValueError):
        h.pipe_insulation_thickness_in(80, 2)


# --- flushing / treatment --------------------------------------------------------------------------
def test_flush_plan_and_treatment_volumes():
    p = h.flush_plan(system_volume_gal=2000, flush_gpm=150, turnovers=3)
    assert p["flush_gal"] == pytest.approx(6000)
    assert p["duration_min"] == pytest.approx(40.0)
    t = h.treatment_volumes(2000, cleaner_pct_by_volume=1.0, passivator_ppm=500, inhibitor_ppm=1000)
    assert t["cleaner_gal"] == pytest.approx(20.0)
    assert t["passivator_gal"] == pytest.approx(1.0)
    assert t["inhibitor_gal"] == pytest.approx(2.0)
    assert t["drain_and_refill_gal"] == pytest.approx(2000)


def test_glycol_charge_and_corrections():
    g = h.glycol_charge(2000, pct_by_volume=30, glycol="propylene")
    assert g["glycol_gal"] == pytest.approx(600)
    assert g["freeze_point_F"] == pytest.approx(8.0)
    assert g["flow_factor"] == pytest.approx(1 / (0.92 * 1.03), rel=1e-3)
    assert g["head_factor"] > 1.0
    assert h.glycol_charge(1000, 30, "ethylene")["freeze_point_F"] == pytest.approx(4.0)
    assert h.glycol_charge(1000, 35, "ethylene")["freeze_point_F"] == pytest.approx(-4.0)  # linear between 30, 40
