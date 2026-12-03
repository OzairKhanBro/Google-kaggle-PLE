"""Hand-checked tests for toolkit.engcalc.electrical_design (NEC 220/215/240/392/705, IEEE 1584/1547, C57.91)."""
import math

import pytest

from toolkit.engcalc import electrical as el
from toolkit.engcalc import electrical_design as ed


# ----------------------------------------------------------------- re-export
def test_reexported_from_electrical():
    assert el.panel_schedule is ed.panel_schedule
    assert el.feeder_ocpd is ed.feeder_ocpd
    assert el.arc_flash_incident_energy is ed.arc_flash_incident_energy


# ----------------------------------------------------------------- NEC 220 demand factors
def test_lighting_demand_table_220_42():
    # Dwelling 100,000 VA: 3000 @ 100 % + 97,000 @ 35 % = 36,950 VA
    assert ed.lighting_demand_VA(100_000, "dwelling") == pytest.approx(36_950)
    # Dwelling 150,000 VA: 3000 + 117,000 * 0.35 + 30,000 * 0.25 = 3000 + 40,950 + 7,500 = 51,450
    assert ed.lighting_demand_VA(150_000, "dwelling") == pytest.approx(51_450)
    # Hospital 80,000 VA: 50,000 * 0.40 + 30,000 * 0.20 = 26,000
    assert ed.lighting_demand_VA(80_000, "hospital") == pytest.approx(26_000)
    # Hotel 120,000: 20,000*0.6 + 80,000*0.5 + 20,000*0.35 = 12,000 + 40,000 + 7,000 = 59,000
    assert ed.lighting_demand_VA(120_000, "hotel") == pytest.approx(59_000)
    # Warehouse 20,000: 12,500 + 7,500 * 0.5 = 16,250
    assert ed.lighting_demand_VA(20_000, "warehouse") == pytest.approx(16_250)
    assert ed.lighting_demand_VA(50_000, "office") == pytest.approx(50_000)   # all others 100 %


def test_receptacle_demand_220_44():
    assert ed.receptacle_demand_VA(8_000) == pytest.approx(8_000)
    assert ed.receptacle_demand_VA(30_000) == pytest.approx(20_000)   # 10 kVA @ 100 % + 20 kVA @ 50 %


def test_kitchen_demand_220_56():
    assert ed.kitchen_demand_VA([5000, 5000, 5000, 5000]) == pytest.approx(16_000)   # 4 units -> 80 %
    assert ed.kitchen_demand_VA([5000, 5000]) == pytest.approx(10_000)               # 1-2 units -> 100 %
    # 3 units at 90 % = 2700, but not less than the two largest (2000): 2700 governs
    assert ed.kitchen_demand_VA([1000, 1000, 1000]) == pytest.approx(2_700)
    # 6 units: 65 % of 12,000 = 7,800 < two largest (5000 + 5000 = 10,000) -> 10,000 governs
    assert ed.kitchen_demand_VA([5000, 5000, 500, 500, 500, 500]) == pytest.approx(10_000)


def test_panel_schedule_demand_totals():
    loads = [
        {"name": "LTG", "VA": 100_000, "category": "lighting", "occupancy": "dwelling"},
        {"name": "RECEPT", "VA": 30_000, "category": "receptacle"},
        {"name": "K1", "VA": 5000, "category": "kitchen"}, {"name": "K2", "VA": 5000, "category": "kitchen"},
        {"name": "K3", "VA": 5000, "category": "kitchen"}, {"name": "K4", "VA": 5000, "category": "kitchen"},
        {"name": "M1", "VA": 10_000, "category": "motor", "poles": 3},
        {"name": "M2", "VA": 5000, "category": "motor", "poles": 3},
        {"name": "AHU-CTRL", "VA": 10_000, "category": "other", "continuous": True, "poles": 3},
    ]
    r = ed.panel_schedule(loads, V_LL=480, phases=3)
    assert r["connected_kVA"] == pytest.approx(175.0)
    # 36,950 + 20,000 + 16,000 + (1.25*10,000 + 5,000) + 10,000 = 100,450 VA
    assert r["demand_kVA"] == pytest.approx(100.45)
    assert r["by_category"]["lighting"]["demand_VA"] == pytest.approx(36_950)
    assert r["by_category"]["motor"]["demand_VA"] == pytest.approx(17_500)
    # design: continuous 10,000 VA at 125 % -> +2,500
    assert r["design_kVA"] == pytest.approx(102.95)
    assert r["I_design_A"] == pytest.approx(102_950 / (math.sqrt(3) * 480))


def test_panel_schedule_phase_balance():
    loads = [{"name": "a", "VA": 3000, "poles": 1}, {"name": "b", "VA": 2000, "poles": 1},
             {"name": "c", "VA": 1000, "poles": 1}]
    r = ed.panel_schedule(loads)
    assert r["phase_VA"] == {"A": 3000, "B": 2000, "C": 1000}
    assert r["imbalance_pct"] == pytest.approx(50.0)     # (3000 - 2000) / 2000
    # 2-pole 4000 splits 2000/2000 on A,B; two 1000 VA loads both land on C -> perfectly balanced
    loads2 = [{"name": "x", "VA": 4000, "poles": 2}, {"name": "y", "VA": 1000, "poles": 1},
              {"name": "z", "VA": 1000, "poles": 1}]
    r2 = ed.panel_schedule(loads2)
    assert r2["phase_VA"] == {"A": 2000, "B": 2000, "C": 2000}
    assert r2["imbalance_pct"] == 0
    assert r2["assignments"][0]["phases"] == "AB"
    # single-phase 3-wire panel: only A and B
    r3 = ed.panel_schedule([{"name": "p", "VA": 1200, "poles": 1}], phases=1, V_LL=240)
    assert set(r3["phase_VA"]) == {"A", "B"}


# ----------------------------------------------------------------- 215.2 / 240.6
def test_feeder_ocpd():
    r = ed.feeder_ocpd(100, continuous_frac=1.0)
    assert r.min_ampacity_A == pytest.approx(125)
    assert r.ocpd_A == 125
    r2 = ed.feeder_ocpd(100, continuous_frac=0.5)     # 1.25*50 + 50 = 112.5 -> 125 A
    assert r2.min_ampacity_A == pytest.approx(112.5)
    assert r2.ocpd_A == 125
    assert ed.feeder_ocpd(100, 0.0).ocpd_A == 100
    with pytest.raises(ValueError):
        ed.feeder_ocpd(100, 1.5)


# ----------------------------------------------------------------- MV cable (placeholder table)
def test_mv_cable_select():
    r = ed.mv_cable_select(12.47, 300, "epr", "uq_duct")
    assert r.size == "350"                 # 250 kcmil = 270 A < 300; 350 kcmil = 325 A
    assert r.ampacity_A == 325
    assert r.placeholder is True
    assert "PLACEHOLDER" in r.note
    r2 = ed.mv_cable_select(13.8, 300, "xlpe", "air", derating=0.8)   # need 375 A -> 350 kcmil air = 480? no: 250 = 395
    assert r2.size == "250"
    with pytest.raises(el.TableLookupError):
        ed.mv_cable_select(12.47, 300, "epr", "air", temp_C=105)      # 105 C column blank
    with pytest.raises(ValueError):
        ed.mv_cable_select(34.5, 300, "epr", "uq_duct")               # table is 15 kV class


# ----------------------------------------------------------------- IEEE 1584-2018 (600 V VCB)
def test_arc_flash_hand_check():
    # Ibf 20 kA, G 32 mm, D 457.2 mm (18 in), T 200 ms, VCB, 508 mm box (CF = 1.0), 480 V.
    # Iarc_600 = 10^(-0.04287 + 1.035*lg20 - 0.083*lg32) * (k6*20^4 + k7*20^3 + k8*20^2 + k9*20 + k10)
    #          = 10^1.17877 * 1.0780 = 15.09 * 1.078 = 16.27 kA
    # E = 12.552/50 * 200 * 10^(0.753364 + 0.566*lg32 + 1.752636*16.27/21.563 - 1.598*lg457.2 + 0.957*lg16.27)
    #   = 0.25104 * 200 * 10^(-0.1639) = 34.4 J/cm2 = 8.2 cal/cm2 (full arcing current case)
    r = ed.arc_flash_incident_energy(I_bf_kA=20, V_LL=480, gap_mm=32, D_mm=457.2, t_clear_s=0.2)
    assert r.I_arc_kA == pytest.approx(16.27, rel=0.01)
    assert r.E_full_cal_cm2 == pytest.approx(8.2, rel=0.03)
    # reduced arcing current: VarCf(0.48 kV) = 0.2467 -> Iarc_min = 16.27 * (1 - 0.1234) = 14.26 kA
    assert r.I_arc_min_kA == pytest.approx(14.26, rel=0.01)
    assert r.E_cal_cm2 >= r.E_full_cal_cm2          # reported value is the max of the two cases
    assert r.estimate is True
    assert r.ppe_category == 3                       # 8 < E <= 25 cal/cm2
    assert r.min_arc_rating_cal_cm2 == pytest.approx(r.E_cal_cm2)
    assert r.arc_flash_boundary_mm > 457.2           # E > 1.2 cal/cm2 at 457 mm so boundary is farther
    # at the boundary distance the energy is 1.2 cal/cm2
    rb = ed.arc_flash_incident_energy(20, 480, 32, r.arc_flash_boundary_mm, 0.2)
    assert rb.E_cal_cm2 == pytest.approx(1.2, rel=0.01)


def test_arc_flash_ppe_tiers():
    assert ed.ppe_category_70E(1.0) == 0
    assert ed.ppe_category_70E(4.0) == 1
    assert ed.ppe_category_70E(8.0) == 2
    assert ed.ppe_category_70E(25.0) == 3
    assert ed.ppe_category_70E(40.0) == 4
    assert ed.ppe_category_70E(41.0) is None
    with pytest.raises(ValueError):
        ed.arc_flash_incident_energy(20, 2400, 32, 457.2, 0.2)       # > 600 V not covered


# ----------------------------------------------------------------- distribution feeder regulation
def test_voltage_regulation_feeder():
    # 12.47 kV, R 0.3 X 0.6 ohm/mi, 5 mi, 5000 kVA at pf 0.9 lumped at the end:
    # I = 5000e3/(sqrt3 * 12470) = 231.5 A; Z*L = 1.5 + j3.0; VD_LN = 231.5*(1.5*0.9 + 3.0*0.4359) = 615.3 V
    # V_LN = 7199.6 V -> 8.55 %
    r = ed.voltage_regulation_feeder(12.47, 0.3, 0.6, 5.0, kVA_end=5000, pf=0.9)
    assert r["I_A"] == pytest.approx(231.5, rel=0.002)
    assert r["vd_pct"] == pytest.approx(8.55, rel=0.005)
    assert r["V_end_pu"] == pytest.approx(0.9145, rel=0.001)
    assert r["ansi_c84_range_a_ok"] is False
    # same load uniformly distributed -> half the drop
    r2 = ed.voltage_regulation_feeder(12.47, 0.3, 0.6, 5.0, kVA_distributed=5000, pf=0.9)
    assert r2["vd_pct"] == pytest.approx(8.55 / 2, rel=0.005)
    # both: 2500 at end + 2500 distributed -> 0.5*8.55 + 0.25*8.55 = 6.41 %
    r3 = ed.voltage_regulation_feeder(12.47, 0.3, 0.6, 5.0, kVA_end=2500, kVA_distributed=2500, pf=0.9)
    assert r3["vd_pct"] == pytest.approx(0.75 * 8.55, rel=0.005)


# ----------------------------------------------------------------- PV interconnection (705 / 690 / 1547)
def test_pv_120_percent_rule():
    # 200 A bus, 200 A main: 1.2*200 - 200 = 40 A max PV breaker (705.12(B)(3)(2))
    r = ed.pv_interconnection_checks(bus_rating_A=200, main_ocpd_A=200, inverter_output_A=31.7,
                                     V_LL=240, phases=1)
    assert r["max_pv_ocpd_A_120pct"] == pytest.approx(40)
    assert r["inverter_ocpd_A"] == 40                  # 1.25 * 31.7 = 39.6 -> 40 A
    assert r["ok_120pct"] is True
    assert r["ok"] is True
    # inverter needing a 50 A breaker fails the 120 % rule
    r2 = ed.pv_interconnection_checks(200, 200, 38.0, V_LL=240, phases=1)
    assert r2["inverter_ocpd_A"] == 50
    assert r2["ok_120pct"] is False
    assert r2["ok_sum_rule"] is None      # load breakers not supplied -> sum rule not evaluated
    assert r2["ok"] is False
    assert "705.11" in r2["recommendation"] or "supply-side" in r2["recommendation"].lower()
    # sum rule 705.12(B)(3)(1): 200 A bus, breakers 100+60 + PV 40 = 200 <= 200 passes; add 20 more -> fails
    r3 = ed.pv_interconnection_checks(200, 200, 31.7, V_LL=240, phases=1, other_ocpd_A=[100, 60])
    assert r3["ok_sum_rule"] is True
    r4 = ed.pv_interconnection_checks(200, 200, 31.7, V_LL=240, phases=1, other_ocpd_A=[100, 60, 20])
    assert r4["ok_sum_rule"] is False
    assert r4["ok_120pct"] is True        # either rule may be used: overall ok
    assert r4["ok"] is True
    # IEEE 1547 checklist present
    assert "anti_islanding" in r["ieee_1547_checklist"]
    assert "ride_through_voltage" in r["ieee_1547_checklist"]


# ----------------------------------------------------------------- hosting capacity screens
def test_hosting_capacity_screen():
    r = ed.hosting_capacity_screen(feeder_kVA=10_000, existing_DG_kVA=500, proposed_kVA=800, min_load_kVA=1000)
    assert r["aggregate_DG_kVA"] == 1300
    assert r["limit_15pct_kVA"] == pytest.approx(1500)
    assert r["pass_15pct_peak"] is True
    assert r["pass_100pct_min_load"] is False
    assert r["outcome"] == "fast_track"
    r2 = ed.hosting_capacity_screen(10_000, 1000, 800, 1000)
    assert r2["pass_15pct_peak"] is False and r2["pass_100pct_min_load"] is False
    assert r2["outcome"] == "detailed_study"
    r3 = ed.hosting_capacity_screen(10_000, 1000, 800, 3000)
    assert r3["outcome"] == "supplemental_review"


# ----------------------------------------------------------------- transformer loading
def test_transformer_loading():
    r = ed.transformer_loading(1000, [600, 300], ambient_C=30)
    assert r["load_kVA"] == 900
    assert r["loading_pct"] == pytest.approx(90)
    assert r["capability_kVA"] == pytest.approx(1000)
    assert r["ok"] is True
    # 40 C ambient: -1.5 %/C above 30 C -> 850 kVA capability; 900 / 850 = 105.9 % -> not ok
    r2 = ed.transformer_loading(1000, [600, 300], ambient_C=40)
    assert r2["capability_kVA"] == pytest.approx(850)
    assert r2["loading_pct_of_capability"] == pytest.approx(105.88, rel=0.001)
    assert r2["ok"] is False
    # 20 C ambient: +1 %/C below 30 -> 1100 kVA
    assert ed.transformer_loading(1000, [900], ambient_C=20)["capability_kVA"] == pytest.approx(1100)
    assert "C57.91" in r2["note"]


# ----------------------------------------------------------------- cable tray fill (392.22)
def test_tray_fill_multiconductor():
    # 12 in ladder tray, 10 multiconductor cables 1.0 in dia (< 4/0): 10 * 0.7854 = 7.854 in2 <= 14.0 (Table 392.22(A) col 1)
    r = ed.conduit_and_tray_fill([{"d_in": 1.0, "n": 10, "size": "2"}], tray_width_in=12)
    assert r["rule"] == "392.22(A)(1)(b)"
    assert r["used"] == pytest.approx(7.854, rel=0.001)
    assert r["allowed"] == pytest.approx(14.0)
    assert r["fill_pct"] == pytest.approx(56.1, rel=0.01)
    assert r["ok"] is True
    # all 4/0 and larger: single layer, sum of diameters <= tray width
    r2 = ed.conduit_and_tray_fill([{"d_in": 2.0, "n": 6, "size": "500"}], tray_width_in=12)
    assert r2["rule"] == "392.22(A)(1)(a)"
    assert r2["used"] == pytest.approx(12.0) and r2["ok"] is True
    assert ed.conduit_and_tray_fill([{"d_in": 2.0, "n": 7, "size": "500"}], tray_width_in=12)["ok"] is False
    # mixed: col 2 = 14.0 - 1.2 * Sd; Sd = 2 * 2.0 = 4.0 -> 9.2 in2 allowed for the small cables (7.854 ok)
    r3 = ed.conduit_and_tray_fill([{"d_in": 1.0, "n": 10, "size": "2"}, {"d_in": 2.0, "n": 2, "size": "500"}],
                                  tray_width_in=12)
    assert r3["rule"] == "392.22(A)(1)(c)"
    assert r3["allowed"] == pytest.approx(9.2)
    assert r3["ok"] is True


def test_tray_fill_single_conductor_and_conduit_passthrough():
    # 392.22(B)(1)(b): 250-900 kcmil single conductors, 12 in tray col 1 = 13.0 in2
    r = ed.conduit_and_tray_fill([{"d_in": 1.0, "n": 12, "size": "500"}], tray_width_in=12, cable_type="single")
    assert r["rule"] == "392.22(B)(1)(b)"
    assert r["allowed"] == pytest.approx(13.0)
    assert r["used"] == pytest.approx(12 * 0.7854, rel=0.001)
    # 392.22(B)(1)(a): 1000 kcmil and larger -> sum of diameters <= width
    r2 = ed.conduit_and_tray_fill([{"d_in": 1.5, "n": 8, "size": "1000"}], tray_width_in=12, cable_type="single")
    assert r2["rule"] == "392.22(B)(1)(a)" and r2["ok"] is True
    # no tray width -> delegates to NEC Chapter 9 conduit fill
    c = ed.conduit_and_tray_fill([("500", "thhn", 3), ("1/0", "thhn", 1)], conduit_type="emt")
    assert c.min_trade_size == "2-1/2"


# ----------------------------------------------------------------- series short circuit
def test_short_circuit_series():
    # 480 V, Z = (0.002 + j0.008) + (0.005 + j0.003) = 0.007 + j0.011, |Z| = 0.013038 ohm
    # I = 480 / (sqrt3 * 0.013038) = 21,256 A ; X/R = 1.571
    r = ed.short_circuit_series(480, [complex(0.002, 0.008), complex(0.005, 0.003)])
    assert r["Z_total_ohm"] == pytest.approx(complex(0.007, 0.011))
    assert r["I_sc_A"] == pytest.approx(21_256, rel=0.001)
    assert r["X_over_R"] == pytest.approx(11 / 7, rel=0.001)
    # single phase loop
    assert ed.short_circuit_series(240, [0.1 + 0j], phases=1)["I_sc_A"] == pytest.approx(2400)
    with pytest.raises(ValueError):
        ed.short_circuit_series(480, [])
