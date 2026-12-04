"""Hand-checked tests for toolkit.engcalc.mechanical (HVAC / hydronics / energy helpers)."""
import math

import pytest

from toolkit.engcalc import mechanical as m


# --- load -> flow -------------------------------------------------------------------------------
def test_water_flow_gpm_100_tons_10F():
    # Q = 500 * gpm * dT  ->  gpm = 12,000 * tons / (500 * dT) = 24 * tons / dT
    assert m.water_flow_gpm(100, 10) == pytest.approx(240.0)
    assert m.water_flow_gpm(100, 12) == pytest.approx(200.0)


def test_water_flow_Ls():
    # 350 kW at 6 K: 350 / (4.186 * 6) = 13.94 L/s
    assert m.water_flow_Ls(350, 6) == pytest.approx(13.94, rel=1e-3)


def test_water_flow_rejects_zero_dT():
    with pytest.raises(ValueError):
        m.water_flow_gpm(100, 0)


# --- pipe tables / sizing -----------------------------------------------------------------------
def test_pipe_id_tables():
    assert m.pipe_inside_diameter_in(4, "steel") == pytest.approx(4.026)
    assert m.pipe_inside_diameter_in(2, "copper") == pytest.approx(1.985)
    assert m.pipe_inside_diameter_in(8, "copper") == pytest.approx(7.725)
    with pytest.raises(KeyError):
        m.pipe_inside_diameter_in(7, "steel")


def test_velocity_240gpm_4in():
    # v = 0.4085 * gpm / ID^2 = 0.4085 * 240 / 4.026^2 = 6.05 ft/s
    assert m.pipe_velocity_fps(240, 4.026) == pytest.approx(6.05, rel=2e-3)


def test_pipe_size_for_flow_240gpm():
    r = m.pipe_size_for_flow(240, max_fps=8, max_ft_per_100ft=4)
    assert r["nominal_in"] == 4
    assert r["velocity_fps"] == pytest.approx(6.05, rel=2e-3)
    assert r["ft_per_100ft"] < 4
    # tighter velocity limit forces the next size up
    r5 = m.pipe_size_for_flow(240, max_fps=5, max_ft_per_100ft=4)
    assert r5["nominal_in"] == 5


def test_pipe_size_too_large_raises():
    with pytest.raises(ValueError):
        m.pipe_size_for_flow(1e6, max_fps=8, max_ft_per_100ft=4)


# --- pressure drop ------------------------------------------------------------------------------
def test_pressure_drop_240gpm_4in_hand_calc():
    # 60 F water: nu = 1.217e-5 ft2/s, e = 0.00015 ft (commercial steel)
    # v = 6.05 fps, Re = 6.05 * 0.3355 / 1.217e-5 = 1.67e5, e/D = 4.47e-4 -> f (Colebrook) = 0.0185
    # hf/100ft = f * (100 / D) * v^2 / 2g = 0.0185 * 298.1 * 36.6 / 64.35 = 3.14 ft
    r = m.pressure_drop(240, 4.026, 100.0)
    assert r["reynolds"] == pytest.approx(1.67e5, rel=0.02)
    assert r["friction_factor"] == pytest.approx(0.0185, rel=0.03)
    assert r["head_ft"] == pytest.approx(3.14, rel=0.04)
    assert r["dp_psi"] == pytest.approx(r["head_ft"] / 2.31, rel=1e-3)


def test_pressure_drop_with_fittings_adds_K():
    base = m.pressure_drop(240, 4.026, 100.0)
    withK = m.pressure_drop(240, 4.026, 100.0, K_total=5.0)
    v = base["velocity_fps"]
    assert withK["head_ft"] - base["head_ft"] == pytest.approx(5.0 * v**2 / (2 * 32.174), rel=1e-6)


def test_fitting_K_values_reasonable():
    # fully-turbulent K for a standard 90 elbow is roughly 0.2-0.4 (Crane TP-410 / Idelchik)
    assert 0.1 < m.fitting_K("elbow_90", 4.026) < 0.6
    assert m.fitting_K("gate_valve", 4.026) < 0.3
    assert m.fitting_K("globe_valve", 4.026) > 3.0


def test_equivalent_length_fittings_total():
    # 4 elbows at 10 ft each + 2 gate valves at 2.3 ft each = 44.6 ft
    assert m.fittings_equivalent_length_ft({"elbow_90": 4, "gate_valve": 2}, 4.026, table={"elbow_90": 10, "gate_valve": 2.3}) == pytest.approx(44.6)


# --- pumps and fans -----------------------------------------------------------------------------
def test_pump_power_hand_calc():
    # whp = gpm * head * sg / 3960 = 240 * 60 / 3960 = 3.636; bhp = whp / 0.70 = 5.195
    r = m.pump_power(240, 60, 0.70)
    assert r["water_hp"] == pytest.approx(3.636, rel=1e-3)
    assert r["brake_hp"] == pytest.approx(5.195, rel=1e-3)
    assert r["brake_kW"] == pytest.approx(5.195 * 0.7457, rel=1e-3)
    assert r["input_kW"] == pytest.approx(5.195 * 0.7457 / 0.90, rel=1e-3)


def test_npsh_available():
    # (14.7 - 0.256) psi * 2.31 ft/psi + 10 ft - 3 ft = 40.37 ft
    assert m.npsh_available_ft(14.7, 0.256, 10.0, 3.0) == pytest.approx(40.37, rel=1e-3)


def test_fan_power_hand_calc():
    # bhp = cfm * sp / (6356 * eff) = 10000 * 2 / (6356 * 0.65) = 4.84 hp
    r = m.fan_power(10000, 2.0, 0.65)
    assert r["brake_hp"] == pytest.approx(4.84, rel=2e-3)
    assert r["air_hp"] == pytest.approx(10000 * 2 / 6356, rel=1e-4)


def test_fan_laws_cubic():
    r = m.fan_laws(cfm1=10000, rpm1=1000, sp1=2.0, bhp1=5.0, rpm2=2000)
    assert r["cfm2"] == pytest.approx(20000)
    assert r["sp2"] == pytest.approx(8.0)
    assert r["bhp2"] == pytest.approx(40.0)
    # specify the new flow instead of speed; same result
    r2 = m.fan_laws(cfm1=10000, rpm1=1000, sp1=2.0, bhp1=5.0, cfm2=20000)
    assert r2["rpm2"] == pytest.approx(2000)
    assert r2["bhp2"] == pytest.approx(40.0)


# --- cooling tower ------------------------------------------------------------------------------
def test_cooling_tower_range_approach():
    r = m.cooling_tower_range_approach(95, 85, 78)
    assert r["range_F"] == pytest.approx(10)
    assert r["approach_F"] == pytest.approx(7)


def test_cooling_tower_heat_rejection():
    # 300 gpm * 500 * 10 F = 1,500,000 Btu/h = 100 tower tons (15,000 Btu/h per tower ton)
    r = m.cooling_tower_heat_rejection(300, 10)
    assert r["btuh"] == pytest.approx(1.5e6)
    assert r["tower_tons"] == pytest.approx(100)
    assert r["chiller_tons"] == pytest.approx(125)


def test_cooling_tower_makeup():
    # E = 0.00085 * 300 * 10 = 2.55 gpm; D = 0.002% * 300 = 0.006 gpm
    # B = E/(COC-1) - D = 0.85 - 0.006 = 0.844; makeup = E + D + B = 3.40 gpm
    r = m.cooling_tower_makeup(300, 10, cycles=4)
    assert r["evaporation_gpm"] == pytest.approx(2.55)
    assert r["drift_gpm"] == pytest.approx(0.006)
    assert r["blowdown_gpm"] == pytest.approx(0.844)
    assert r["makeup_gpm"] == pytest.approx(3.40)
    assert r["makeup_gal_per_year"] == pytest.approx(3.40 * 60 * 8760)  # 8760 h default
    with pytest.raises(ValueError):
        m.cooling_tower_makeup(300, 10, cycles=1)


# --- plant energy -------------------------------------------------------------------------------
def test_plant_kw_per_ton():
    # chiller 0.60 kW/ton at 500 tons = 300 kW; pumps 40 + 30 bhp, tower 25 bhp -> (95 * 0.7457 / 0.93) = 76.2 kW
    r = m.plant_kw_per_ton(500, chiller_kw_per_ton=0.60, chw_pump_bhp=40, cw_pump_bhp=30, tower_fan_bhp=25, motor_eff=0.93)
    assert r["chiller_kW"] == pytest.approx(300)
    assert r["auxiliary_kW"] == pytest.approx(95 * 0.7457 / 0.93, rel=1e-4)
    assert r["kw_per_ton"] == pytest.approx((300 + 95 * 0.7457 / 0.93) / 500, rel=1e-4)


# --- psychrometrics -----------------------------------------------------------------------------
def test_coil_load_and_pump_affinity():
    inlet = {"v_ft3_lb": 15, "h_btu_lb": 30, "Tdb_F": 75, "W": 0.01}
    outlet = {"h_btu_lb": 22, "Tdb_F": 55, "W": 0.008}
    loads = m.coil_load(1000, inlet, outlet)
    assert loads["total_btu_h"] == pytest.approx(32000)
    assert loads["sensible_btu_h"] == pytest.approx(19555.2)
    assert loads["condensate_lb_h"] == pytest.approx(8)
    assert m.pump_affinity(120, 80, 16, 1800, 900) == {"gpm": 60, "head_ft": 20, "bhp": 2}


def test_psychro_state_75F_50RH():
    # ASHRAE chart, sea level: W = 0.0092-0.0093 lb/lb, h = 28.1 Btu/lb, Twb = 62.5 F, Tdp = 55.1 F
    s = m.psychro_state(75, RH=0.5)
    assert s["W"] == pytest.approx(0.00924, rel=0.01)
    assert s["h_btu_lb"] == pytest.approx(28.1, rel=0.01)
    assert s["Twb_F"] == pytest.approx(62.5, abs=0.3)
    assert s["Tdp_F"] == pytest.approx(55.1, abs=0.3)
    assert s["v_ft3_lb"] == pytest.approx(13.68, rel=0.01)


def test_psychro_state_from_wet_bulb():
    s = m.psychro_state(95, Twb_F=78)
    assert s["RH"] == pytest.approx(0.47, abs=0.03)
    assert s["W"] == pytest.approx(0.0168, rel=0.03)


def test_psychro_state_si():
    # 24 C, 50% RH, 101.325 kPa -> W = 0.00934 kg/kg, h = 47.9 kJ/kg
    s = m.psychro_state_si(24, RH=0.5)
    assert s["W"] == pytest.approx(0.00934, rel=0.01)
    assert s["h_kJ_kg"] == pytest.approx(47.9, rel=0.01)


# --- ducts --------------------------------------------------------------------------------------
def test_equivalent_round_duct():
    # ASHRAE Fundamentals Ch. 21 eq. (25): De = 1.30 (ab)^0.625 / (a+b)^0.25; 12x12 -> 1.30 * 22.33 / 2.213 = 13.12 in (ASHRAE table: 13.1)
    assert m.equivalent_round_duct_in(12, 12) == pytest.approx(13.12, rel=2e-3)
    assert m.equivalent_round_duct_in(24, 12) == pytest.approx(18.3, rel=0.01)


def test_duct_size_equal_friction():
    # ASHRAE friction chart / ductulator: 1000 cfm at 0.08 in wg/100 ft -> ~14 in round, ~940 fpm
    # check: VP = (940/4005)^2 = 0.055 in; f ~ 0.02; L/D = 100 / 1.17 = 86 -> 0.02 * 86 * 0.055 = 0.095 (chart ~0.08-0.1)
    r = m.duct_size(1000, friction_inwg_per_100ft=0.08)
    assert 13.5 < r["D_round_in"] < 15.0
    assert 800 < r["velocity_fpm"] < 1000
    # rectangular with fixed height 8 in
    r2 = m.duct_size(1000, friction_inwg_per_100ft=0.08, height_in=8)
    assert r2["width_in"] > 10
    assert m.equivalent_round_duct_in(r2["width_in"], 8) == pytest.approx(r["D_round_in"], abs=0.6)


def test_duct_pressure_drop_roundtrip():
    r = m.duct_size(1000, friction_inwg_per_100ft=0.08)
    assert m.duct_pressure_drop(1000, r["D_round_in"], 100)["inwg"] == pytest.approx(0.08, rel=0.02)


# --- annual energy ------------------------------------------------------------------------------
def test_annual_energy_binned_and_hourly():
    # bins (tons, hours): 100 tons for 1000 h and 50 tons for 2000 h; flat 0.6 kW/ton -> 60,000 + 60,000 kWh
    curve = [(0.0, 0.6), (1.0, 0.6)]
    r = m.annual_energy([(100, 1000), (50, 2000)], curve, capacity=100)
    assert r["kWh"] == pytest.approx(120_000)
    assert r["ton_hours"] == pytest.approx(200_000)
    # hourly list: 8760 hours at 100 tons with 0.5 kW/ton -> 438,000 kWh
    r2 = m.annual_energy([100] * 8760, lambda plr: 0.5, capacity=100)
    assert r2["kWh"] == pytest.approx(438_000)


def test_annual_energy_interpolates_curve():
    # curve 0.5 kW/ton at PLR 1.0, 0.7 at PLR 0.5; load 75 tons on 100-ton plant -> PLR 0.75 -> 0.6 kW/ton
    r = m.annual_energy([(75, 10)], [(0.5, 0.7), (1.0, 0.5)], capacity=100)
    assert r["kWh"] == pytest.approx(75 * 0.6 * 10)


# --- flushing / passivation ---------------------------------------------------------------------
def test_flushing_velocity_check():
    r = m.flushing_velocity_check(240, 4.026)
    assert r["velocity_fps"] == pytest.approx(6.05, rel=2e-3)
    assert r["ok"] is True
    assert m.flushing_velocity_check(100, 4.026)["ok"] is False
    # flow needed for 3 ft/s in 4" sch 40: 3 * 4.026^2 / 0.4085 = 119 gpm
    assert m.flushing_flow_gpm(4.026, 3.0) == pytest.approx(119.0, rel=3e-3)


def test_pipe_volume_and_dose():
    # 100 ft of 4" sch40: pi/4 * (4.026/12)^2 * 100 ft3 * 7.4805 = 66.1 gal
    assert m.pipe_volume_gal(4.026, 100) == pytest.approx(66.1, rel=2e-3)
    assert m.system_volume_gal([(4.026, 100), (2.067, 50)], extra_gal=10) == pytest.approx(66.1 + 8.71 + 10, rel=2e-3)
    # 1000 gal at 500 ppm, chemical sg 1.0 -> 0.5 gal of chemical
    assert m.chemical_dose_gal(1000, 500) == pytest.approx(0.5)
    assert m.chemical_dose_gal(1000, 500, chem_sg=1.25) == pytest.approx(0.4)


# --- pure-Python fallbacks (task containers may lack fluids / psychrolib) ------------------------
def test_psychro_fallback_matches_library(monkeypatch):
    monkeypatch.setattr(m, "_ps", None)
    s = m.psychro_state(75, RH=0.5)
    assert s["W"] == pytest.approx(0.00924, rel=0.01)
    assert s["Twb_F"] == pytest.approx(62.55, abs=0.1)
    assert s["Tdp_F"] == pytest.approx(55.12, abs=0.1)
    assert s["h_btu_lb"] == pytest.approx(28.1, rel=0.01)
    s2 = m.psychro_state(95, Twb_F=78)
    assert s2["W"] == pytest.approx(0.0168, rel=0.01)


def test_colebrook_fallback_matches_library(monkeypatch):
    f_lib = m.friction_factor(1.67e5, 0.000447)
    monkeypatch.setattr(m, "_colebrook", None)
    assert m.friction_factor(1.67e5, 0.000447) == pytest.approx(f_lib, rel=1e-6)
    assert m.friction_factor(1000, 0.001) == pytest.approx(0.064)  # laminar 64/Re
