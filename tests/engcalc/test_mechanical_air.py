"""Hand-checked tests for toolkit.engcalc.mechanical_air (duct SP build-up, fans, 62.1, 55, economizers)."""
import pytest

from toolkit.engcalc import mechanical_air as a

FAN_A = [(0, 3.0, 2.0), (4000, 2.5, 3.0), (8000, 1.5, 4.0), (12000, 0.3, 4.5)]
FAN_B = [(0, 4.5, 3.0), (6000, 4.0, 5.0), (12000, 2.5, 7.0), (18000, 0.5, 8.0)]


def test_velocity_pressure():
    assert a.velocity_pressure_inwg(4005) == pytest.approx(1.0, rel=1e-3)
    assert a.velocity_pressure_inwg(2000) == pytest.approx(0.2494, rel=1e-3)
    assert a.velocity_pressure_inwg(2000, rho_lb_ft3=0.0375) == pytest.approx(0.1247, rel=1e-3)


def test_fitting_table_values():
    assert a.DUCT_FITTING_K["elbow_90_rect_mitered"] == 1.2
    assert a.DUCT_FITTING_K["elbow_90_round_smooth"] == 0.11
    assert a.DUCT_FITTING_K["exit"] == 1.0
    assert a.fitting_loss_inwg("elbow_90_rect_mitered", 2000) == pytest.approx(1.2 * 0.2494, rel=1e-3)


def test_duct_static_pressure_buildup():
    segs = [{"cfm": 2000, "D_in": 16, "L_ft": 50, "fittings": {"elbow_90_round_smooth": 2}},
            {"cfm": 1000, "w_in": 12, "h_in": 10, "L_ft": 30, "fittings": {"tee_branch": 1, "exit": 1}}]
    out = a.duct_static_pressure(segs, components={"coil": 0.5, "filter": 0.4})
    s0 = out["segments"][0]
    assert s0["velocity_fpm"] == pytest.approx(2000 / (3.14159 * (16 / 12) ** 2 / 4), rel=1e-3)
    assert s0["fittings_inwg"] == pytest.approx(2 * 0.11 * (s0["velocity_fpm"] / 4005) ** 2, rel=1e-3)
    assert 0.05 < s0["friction_inwg"] < 0.12          # ~0.17 in/100 ft for 16 in at 2000 cfm, 50 ft
    assert out["components_inwg"] == pytest.approx(0.9)
    assert out["total_inwg"] == pytest.approx(sum(s["total_inwg"] for s in out["segments"]) + 0.9, rel=1e-9)
    assert out["segments"][1]["De_in"] == pytest.approx(1.30 * (120) ** 0.625 / 22 ** 0.25, rel=1e-3)


def test_fan_curve_and_selection():
    assert a.fan_curve_point(FAN_B, 8000)["sp_inwg"] == pytest.approx(3.5)
    assert a.fan_curve_point(FAN_B, 8000)["bhp"] == pytest.approx(5 + 2 * 2 / 6)
    sel = a.select_fan([{"name": "A", "curve": FAN_A}, {"name": "B", "curve": FAN_B}], cfm=8000, sp_inwg=2.0)
    assert sel["name"] == "B"
    assert sel["sp_at_cfm_inwg"] == pytest.approx(3.5)
    assert sel["bhp_at_cfm"] == pytest.approx(5.667, rel=1e-3)
    with pytest.raises(ValueError):
        a.select_fan([{"name": "A", "curve": FAN_A}], cfm=8000, sp_inwg=2.0)


def test_fan_operating_point():
    # system 2.0 (Q/8000)^2 meets fan B segment 5.5 - 0.00025 Q at Q = 9856 cfm, 3.04 in. w.g.
    op = a.fan_operating_point(FAN_B, cfm_design=8000, sp_design_inwg=2.0)
    assert op["cfm"] == pytest.approx(9856, abs=5)
    assert op["sp_inwg"] == pytest.approx(3.036, abs=0.01)
    assert op["bhp"] == pytest.approx(5 + 2 * (9856 - 6000) / 6000, rel=1e-3)


# --- ASHRAE 62.1 ventilation rate procedure ------------------------------------------------------
def test_vbz_office_hand_check():
    # Vbz = Rp Pz + Ra Az = 5 * 5 + 0.06 * 1000 = 85 cfm (62.1-2022 eq. 6-1, Table 6-1 office space)
    z = a.zone_outdoor_air("office_space", area_ft2=1000, people=5)
    assert z["Vbz_cfm"] == pytest.approx(85.0)
    assert z["Voz_cfm"] == pytest.approx(85.0)                   # Ez = 1.0 ceiling supply of cool air
    z2 = a.zone_outdoor_air("conference_meeting", area_ft2=500)  # default density 50 / 1000 ft2 -> 25 people
    assert z2["people"] == pytest.approx(25)
    assert z2["Vbz_cfm"] == pytest.approx(155.0)
    z3 = a.zone_outdoor_air("conference_meeting", area_ft2=500, Ez=0.8)
    assert z3["Voz_cfm"] == pytest.approx(155.0 / 0.8)
    assert a.zone_air_distribution_effectiveness("ceiling_supply_warm_air_ceiling_return") == 0.8


def test_multizone_system_outdoor_air():
    zones = [{"occupancy": "office_space", "area_ft2": 1000, "people": 5, "Vpz_cfm": 1000},
             {"occupancy": "conference_meeting", "area_ft2": 500, "Vpz_cfm": 500}]
    out = a.system_outdoor_air(zones)
    assert out["Zp_max"] == pytest.approx(0.31)
    assert out["Ev"] == pytest.approx(0.8)          # Table 6-3: 0.25 < Zp <= 0.35
    assert out["Vou_cfm"] == pytest.approx(240.0)    # D = 1: 150 + 90
    assert out["Vot_cfm"] == pytest.approx(300.0)
    div = a.system_outdoor_air(zones, Ps=20)         # D = 20/30 -> Vou = 100 + 90 = 190
    assert div["Vou_cfm"] == pytest.approx(190.0)
    assert div["Vot_cfm"] == pytest.approx(237.5)
    single = a.system_outdoor_air(zones[:1])
    assert single["Vot_cfm"] == pytest.approx(85.0)  # single zone: Vot = Voz


def test_ev_table():
    assert a.system_ventilation_efficiency(0.15) == 1.0
    assert a.system_ventilation_efficiency(0.2) == 0.9
    assert a.system_ventilation_efficiency(0.5) == 0.6
    with pytest.raises(ValueError):
        a.system_ventilation_efficiency(0.6)


# --- ASHRAE 55 ----------------------------------------------------------------------------------
def test_operative_temperature():
    assert a.operative_temperature_C(24, 26, v_m_s=0.1) == pytest.approx(25.0)
    assert a.operative_temperature_C(24, 26, v_m_s=0.4) == pytest.approx(0.6 * 24 + 0.4 * 26)


def test_pmv_iso7730_validation_rows():
    # ISO 7730 Annex D / ASHRAE 55 App. B validation: ta = tr = 22 C, v 0.1, RH 60 %, 1.2 met, 0.5 clo -> PMV -0.75
    r = a.pmv_ppd(ta_C=22, tr_C=22, v_m_s=0.1, RH=0.6, met=1.2, clo=0.5)
    assert r["PMV"] == pytest.approx(-0.75, abs=0.1)
    assert r["PPD"] == pytest.approx(17, abs=3)
    r2 = a.pmv_ppd(27, 27, 0.1, 0.6, 1.2, 0.5)
    assert r2["PMV"] == pytest.approx(0.77, abs=0.1)
    assert a.pmv_ppd(23.5, 23.5, 0.1, 0.6, 1.2, 1.0)["PMV"] == pytest.approx(0.5, abs=0.15)


def test_comfort_zone_check():
    assert a.comfort_check(top_C=22, RH=0.5, clo=1.0)["ok"]
    assert not a.comfort_check(top_C=22, RH=0.5, clo=0.5)["ok"]
    assert a.comfort_check(top_C=26, RH=0.5, clo=0.5)["ok"]
    assert not a.comfort_check(top_C=26, RH=0.9, clo=0.5)["ok"]   # W > 0.012 kg/kg


# --- 90.1 economizer high limit ------------------------------------------------------------------
def test_economizer_high_limit_table():
    assert a.economizer_high_limit("4A", "fixed_dry_bulb")["T_F"] == 65
    assert a.economizer_high_limit("5A", "fixed_dry_bulb")["T_F"] == 70
    assert a.economizer_high_limit("5B", "fixed_dry_bulb")["T_F"] == 75
    assert a.economizer_high_limit("3C", "fixed_enthalpy_fixed_dry_bulb") == {"h_btu_lb": 28, "T_F": 75}
    with pytest.raises(ValueError):
        a.economizer_high_limit("2A", "differential_dry_bulb")


def test_economizer_allowed():
    assert a.economizer_allowed("4A", "fixed_dry_bulb", T_oa_F=60)
    assert not a.economizer_allowed("4A", "fixed_dry_bulb", T_oa_F=68)
    assert a.economizer_allowed("5B", "differential_dry_bulb", T_oa_F=70, T_ra_F=75)
    assert not a.economizer_allowed("5B", "differential_enthalpy_fixed_dry_bulb", T_oa_F=70, h_oa_btu_lb=30, h_ra_btu_lb=28)
