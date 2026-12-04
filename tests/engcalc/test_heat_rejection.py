"""Hand-checked tests for toolkit.engcalc.heat_rejection (towers, dry/adiabatic coolers, CW reset, bins)."""
import math

import pytest

from toolkit.engcalc import heat_rejection as hr

CATALOG = [
    {"model": "CT-100", "cells": 1, "fan_hp": 10,
     "rating": [{"wb_F": 78, "range_F": 10, "approach_F": 7, "gpm": 300}, {"wb_F": 78, "range_F": 10, "approach_F": 10, "gpm": 400},
                {"wb_F": 70, "range_F": 10, "approach_F": 7, "gpm": 360}, {"wb_F": 70, "range_F": 10, "approach_F": 10, "gpm": 480}]},
    {"model": "CT-200", "cells": 1, "fan_hp": 20,
     "rating": [{"wb_F": 78, "range_F": 10, "approach_F": 7, "gpm": 600}, {"wb_F": 78, "range_F": 10, "approach_F": 10, "gpm": 800},
                {"wb_F": 70, "range_F": 10, "approach_F": 7, "gpm": 720}, {"wb_F": 70, "range_F": 10, "approach_F": 10, "gpm": 960}]},
]


def test_merkel_chebyshev_vs_fine_integration():
    k4 = hr.merkel_kav_l(T_hot_F=95, T_cold_F=85, T_wb_F=78, L_G=1.0)
    k_fine = hr.merkel_kav_l(95, 85, 78, 1.0, n_steps=2000)
    assert k4 == pytest.approx(k_fine, rel=0.02)
    assert 1.0 < k4 < 2.5
    assert hr.merkel_kav_l(95, 85, 78, 1.5) > k4           # more water per air -> harder duty
    assert hr.merkel_kav_l(95, 85, 70, 1.0) < k4           # lower wet bulb -> easier


def test_tower_capacity_interpolation_and_selection():
    cap = hr.tower_capacity_gpm(CATALOG[0], T_wb_F=78, range_F=10, approach_F=8.5)
    assert cap == pytest.approx(350.0)
    assert hr.tower_capacity_gpm(CATALOG[0], 74, 10, 7) == pytest.approx(330.0)   # linear between 70 and 78 wb
    # 76.5 F wb, approach 8.5: cap at 78 wb = 350, at 70 wb = 420 -> 350 + 70 * 1.5 / 8 = 363.125 gpm
    sel = hr.select_tower(CATALOG, gpm=340, T_in_F=95, T_out_F=85, T_wb_F=76.5)
    assert sel["approach_F"] == pytest.approx(8.5)
    assert sel["selected"]["model"] == "CT-100"
    assert sel["selected"]["utilization"] == pytest.approx(340 / 363.125)
    sel2 = hr.select_tower(CATALOG, gpm=400, T_in_F=95, T_out_F=85, T_wb_F=76.5)
    assert sel2["selected"]["model"] == "CT-200"
    assert sel2["selected"]["utilization"] == pytest.approx(400 / 726.25)
    assert sel2["candidates"][0]["cells_needed"] == 2


def test_tower_fan_energy_control_modes():
    # 10 hp fan, motor 0.9 -> 8.286 kW full; VFD at 50 % airflow for 1000 h = 1/8 power = 1036 kWh
    vfd = hr.tower_fan_energy(fan_bhp=10, bins=[(0.5, 1000)], control="vfd", motor_eff=0.9)
    assert vfd["kWh"] == pytest.approx(10 * 0.7457 / 0.9 * 0.125 * 1000, rel=1e-3)
    two = hr.tower_fan_energy(10, [(0.5, 1000), (0.8, 100)], control="two_speed", motor_eff=0.9)
    assert two["kWh"] == pytest.approx(8.2856 * (0.125 * 1000 + 1.0 * 100), rel=1e-3)
    single = hr.tower_fan_energy(10, [(0.5, 1000)], control="single_speed", motor_eff=0.9)
    assert single["kWh"] == pytest.approx(8.2856 * 0.5 * 1000, rel=1e-3)
    assert hr.tower_fan_energy(10, [(0.1, 10)], control="vfd", motor_eff=0.9, min_speed=0.3)["kWh"] == pytest.approx(8.2856 * 0.027 * 10, rel=1e-3)


def test_drift_and_water_use():
    assert hr.drift_gpm(1000, drift_pct=0.002) == pytest.approx(0.02)
    w = hr.annual_water_use(gpm=1200, cycles=3, bins=[(10, 100), (5, 200)])
    # evap = 0.00085 gpm range: 10.2 and 5.1 gpm; drift 0.024; blowdown E/2 - D
    e1, e2 = 0.00085 * 1200 * 10, 0.00085 * 1200 * 5
    m1 = e1 + 0.024 + (e1 / 2 - 0.024)
    m2 = e2 + 0.024 + (e2 / 2 - 0.024)
    assert w["makeup_gal"] == pytest.approx((m1 * 100 + m2 * 200) * 60, rel=1e-6)
    assert w["evaporation_gal"] == pytest.approx((e1 * 100 + e2 * 200) * 60, rel=1e-6)


def test_plume_potential():
    assert hr.plume_potential(T_exhaust_F=85, T_amb_F=35, RH_amb=0.8)["visible_plume"]
    assert not hr.plume_potential(T_exhaust_F=85, T_amb_F=95, RH_amb=0.2)["visible_plume"]


def test_dry_adiabatic_tower_comparison():
    c = hr.compare_heat_rejection(T_db_F=95, T_wb_F=78, dry_approach_F=15, adiabatic_approach_F=10,
                                  pad_eff=0.85, tower_approach_F=7)
    assert c["dry_cooler"]["leaving_fluid_F"] == pytest.approx(110)
    assert c["adiabatic_cooler"]["entering_air_F"] == pytest.approx(95 - 0.85 * 17)
    assert c["adiabatic_cooler"]["leaving_fluid_F"] == pytest.approx(80.55 + 10)
    assert c["cooling_tower"]["leaving_fluid_F"] == pytest.approx(85)
    assert c["dry_cooler"]["water_use"] == "none"


def test_condenser_water_reset():
    assert hr.condenser_water_setpoint_F(T_wb_F=60, approach_F=7, min_F=65, max_F=85) == pytest.approx(67)
    assert hr.condenser_water_setpoint_F(50, 7, 65, 85) == pytest.approx(65)
    assert hr.condenser_water_setpoint_F(85, 7, 65, 85) == pytest.approx(85)


def test_chiller_kw_per_ton_curve():
    assert hr.chiller_kw_per_ton(ecwt_F=85) == pytest.approx(0.60)
    assert hr.chiller_kw_per_ton(ecwt_F=75) == pytest.approx(0.51)
    assert hr.chiller_kw_per_ton(85, plr=0.5) == pytest.approx(0.60 * 1.1)
    assert hr.chiller_kw_per_ton(85, plr=0.5, plr_multiplier=lambda p: 1.0) == pytest.approx(0.60)
    assert hr.chiller_cop(0.60) == pytest.approx(3.517 / 0.60, rel=1e-3)


def test_annual_simulation_two_bins():
    bins = [{"T_db_F": 95, "T_wb_F": 78, "hours": 100, "tons": 400}, {"T_db_F": 70, "T_wb_F": 60, "hours": 200, "tons": 200}]
    plant = {"design_tons": 400, "cw_gpm_per_ton": 3.0, "cw_pump_head_ft": 60, "pump_eff": 0.75, "motor_eff": 0.92,
             "tower_fan_bhp": 30, "approach_F": 7, "cw_min_F": 65, "cw_max_F": 85, "cycles": 3, "fan_control": "vfd"}
    out = hr.annual_simulation(bins, plant)
    # bin 1: ECWT 85 -> 0.6 kW/ton x 400 x 100 h = 24,000; bin 2: ECWT 67 -> 0.6 (1 - 0.015 18) 1.1 x 200 x 200 = 19,272
    assert out["chiller_kWh"] == pytest.approx(24000 + 19272, rel=1e-3)
    fan_full_kW = 30 * 0.7457 / 0.92
    assert out["tower_fan_kWh"] == pytest.approx(fan_full_kW * (100 + 0.125 * 200), rel=1e-3)
    pump_kW = 1200 * 60 / 3960 / 0.75 * 0.7457 / 0.92
    assert out["cw_pump_kWh"] == pytest.approx(pump_kW * 300, rel=1e-3)
    assert out["makeup_gal"] == pytest.approx(15.3 * 60 * 100 + out["bins"][1]["makeup_gpm"] * 60 * 200, rel=1e-3)
    assert out["bins"][0]["ecwt_F"] == pytest.approx(85)
    assert out["bins"][1]["ecwt_F"] == pytest.approx(67)
    assert out["total_kWh"] == pytest.approx(out["chiller_kWh"] + out["tower_fan_kWh"] + out["cw_pump_kWh"])
