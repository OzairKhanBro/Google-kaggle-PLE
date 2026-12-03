"""Hand-checked tests for toolkit.engcalc.electrical (NEC 2023)."""
import math

import pytest

from toolkit.engcalc import electrical as el


# ----------------------------------------------------------------- tables
def test_ampacity_table_values():
    assert el.ampacity_table("500", "cu", 75) == 380
    assert el.ampacity_table("4/0", "al", 75) == 180
    assert el.ampacity_table("#12", "cu", 90) == 30
    assert el.ampacity_table("1/0 AWG", "cu", 60) == 125
    assert el.ampacity_table("250 kcmil", "al", 90) == 230


def test_missing_table_cell_raises():
    with pytest.raises(el.TableLookupError):
        el.ampacity_table("14", "al", 75)          # 14 AWG Al not in 310.16
    with pytest.raises(el.TableLookupError):
        el.ampacity_table("1500", "cu", 75, table="nope")  # bad table name -> clear error


def test_normalize_size():
    assert el.normalize_size("#2") == "2"
    assert el.normalize_size("2 AWG") == "2"
    assert el.normalize_size("0") == "1/0"
    assert el.normalize_size("00") == "2/0"
    assert el.normalize_size("250 kcmil") == "250"
    assert el.normalize_size("250MCM") == "250"
    with pytest.raises(el.TableLookupError):
        el.normalize_size("5")


# ----------------------------------------------------------------- ampacity
def test_ampacity_with_ambient_and_bundling():
    # 500 kcmil Cu THHN (90 C column), 40 C ambient, 6 CCC, 75 C terminations.
    # 430 * 0.91 * 0.80 = 313.04 A; termination limit 380 A -> 313.04 governs.
    r = el.ampacity("500", "cu", insulation_temp_C=90, ambient_C=40, n_ccc=6, termination_temp_C=75)
    assert r.base_A == 430
    assert r.ambient_factor == pytest.approx(0.91)
    assert r.adjustment_factor == pytest.approx(0.80)
    assert r.derated_A == pytest.approx(313.04)
    assert r.termination_limit_A == 380
    assert r.allowable_A == pytest.approx(313.04)


def test_ampacity_termination_limit_governs():
    # 4/0 Al 90 C column at 30 C, 3 CCC = 205; 75 C termination limit 180 governs.
    r = el.ampacity("4/0", "al", 90, ambient_C=30, n_ccc=3, termination_temp_C=75)
    assert r.derated_A == 205
    assert r.allowable_A == 180


def test_ambient_factor_not_permitted():
    with pytest.raises(el.TableLookupError):
        el.ambient_correction_factor(60, 60)   # 60 C insulation above 55 C ambient: blank


def test_adjustment_factor_bands():
    assert el.bundling_adjustment_factor(3) == 1.0
    assert el.bundling_adjustment_factor(7) == 0.70
    assert el.bundling_adjustment_factor(45) == 0.35


# ----------------------------------------------------------------- voltage drop
def test_voltage_drop_three_phase_unity_pf():
    # #2 Cu in PVC: R = 0.19 ohm/kft (Table 9). 100 A, 200 ft, 480 V 3ph, pf = 1:
    # VD = sqrt(3) * 100 * 0.200 * 0.19 = 6.582 V -> 1.371 %
    r = el.voltage_drop(100, 200, "2", "cu", V=480, phases=3, pf=1.0)
    assert r.vd_V == pytest.approx(6.582, abs=0.01)
    assert r.vd_pct == pytest.approx(1.371, abs=0.01)


def test_voltage_drop_three_phase_pf():
    # pf 0.85: Zeff = 0.19*0.85 + 0.045*sin(acos 0.85) = 0.1615 + 0.02371 = 0.18521
    # VD = 1.7321 * 100 * 0.2 * 0.18521 = 6.416 V -> 1.337 %
    r = el.voltage_drop(100, 200, "2", "cu", V=480, phases=3, pf=0.85)
    assert r.vd_V == pytest.approx(6.416, abs=0.01)
    assert r.vd_pct == pytest.approx(1.337, abs=0.01)


def test_voltage_drop_single_phase_and_parallel():
    # #12 Cu PVC R = 2.0; 16 A, 75 ft, 120 V 1ph, pf 1: VD = 2*16*0.075*2.0 = 4.8 V -> 4.0 %
    r = el.voltage_drop(16, 75, "12", "cu", V=120, phases=1, pf=1.0)
    assert r.vd_V == pytest.approx(4.8)
    assert r.vd_pct == pytest.approx(4.0)
    # two sets in parallel halves the impedance
    r2 = el.voltage_drop(16, 75, "12", "cu", V=120, phases=1, pf=1.0, n_parallel=2)
    assert r2.vd_V == pytest.approx(2.4)


def test_size_for_voltage_drop():
    # 100 A, 400 ft, 480 V 3ph, pf 0.85, max 3 %: #2 gives 2.67 % (OK) and ampacity 115 A @75 C >= 100.
    r = el.size_for_voltage_drop(100, 400, V=480, phases=3, max_pct=3.0, material="cu", pf=0.85)
    assert r.size == "2"
    # tighter 2 % -> #1 (0.15, 0.046): Zeff = 0.1275+0.02423 = 0.15173 -> 1.732*100*0.4*0.15173 = 10.51 V = 2.19 %, no
    # 1/0 (0.12, 0.044): 0.102+0.02318 = 0.12518 -> 8.67 V = 1.81 % OK
    r = el.size_for_voltage_drop(100, 400, V=480, phases=3, max_pct=2.0, material="cu", pf=0.85)
    assert r.size == "1/0"


def test_parallel_conductors_rule():
    r = el.parallel_conductors(2, "500", "cu", 75)
    assert r.ampacity_A == 760
    with pytest.raises(ValueError):
        el.parallel_conductors(2, "2", "cu", 75)   # 310.10(G): 1/0 and larger only


# ----------------------------------------------------------------- duct bank
def test_duct_bank_derating_table_and_interpolation():
    assert el.duct_bank_derating(1, rho_soil=90) == pytest.approx(1.00)
    assert el.duct_bank_derating(4, rho_soil=90) == pytest.approx(0.84)
    # rho 75 interpolates between 60 (0.90) and 90 (0.84) -> 0.87
    assert el.duct_bank_derating(4, rho_soil=75) == pytest.approx(0.87)
    # 5 ducts rounds up to the 6-duct row (conservative)
    assert el.duct_bank_derating(5, rho_soil=90) == pytest.approx(0.77)


# ----------------------------------------------------------------- short circuit
def test_cable_impedance_and_short_circuit():
    # 500 kcmil Cu in steel, 100 ft: R = 0.029*0.1 = 0.0029, X = 0.048*0.1 = 0.0048 ohm
    z = el.cable_impedance_ohm("500", "cu", 100, conduit="steel")
    assert z.real == pytest.approx(0.0029)
    assert z.imag == pytest.approx(0.0048)
    # source 0.01 + j0.03 ohm at 480 V: |Z| = sqrt(0.0129^2 + 0.0348^2) = 0.037113
    # Isc = 480/(sqrt3 * 0.037113) = 7467 A
    isc = el.short_circuit_at_bus(480, complex(0.01, 0.03), z)
    assert isc == pytest.approx(7467, rel=1e-3)


def test_transformer_fla_and_fault():
    assert el.transformer_fla(1000, 480, 3) == pytest.approx(1202.8, abs=0.1)
    assert el.transformer_fla(50, 240, 1) == pytest.approx(208.33, abs=0.01)
    # infinite bus: 1202.8 / 0.0575 = 20918 A
    assert el.transformer_fault_current(1000, 480, Z_pct=5.75, phases=3) == pytest.approx(20918, rel=1e-3)
    # with 100 MVA source: Z_src_pu on 1 MVA = 0.01, total 0.0675 -> 17819 A
    assert el.transformer_fault_current(1000, 480, Z_pct=5.75, phases=3, source_MVA=100) == pytest.approx(17819, rel=1e-3)


# ----------------------------------------------------------------- OCPD / grounding
def test_ocpd_sizes():
    assert el.standard_ocpd(96) == 100
    assert el.standard_ocpd(100) == 100
    assert el.standard_ocpd(101) == 110
    assert el.standard_ocpd(96, next_size_up=False) == 90
    # 240.4(B): next size up only when the conductor ampacity does not match and OCPD <= 800
    assert el.ocpd_for_conductor(313.04) == 350
    assert el.ocpd_for_conductor(850) == 800   # above 800 A -> round down


def test_egc_and_gec():
    assert el.egc_size(200) == "6"
    assert el.egc_size(200, "al") == "4"
    assert el.egc_size(225) == "4"
    assert el.gec_size("4/0", "cu") == "2"           # over 3/0 through 350 Cu -> 2 Cu
    assert el.gec_size("4/0", "cu", gec_material="al") == "1/0"
    assert el.gec_size("500", "al") == "2"           # over 250 through 500 Al -> 2 Cu
    assert el.gec_size("2000", "cu") == "3/0"


# ----------------------------------------------------------------- conduit fill
def test_conduit_fill():
    # 3 x 500 kcmil THHN (0.7073) + 1 x 1/0 THHN (0.1855) = 2.3074 in2 -> 40 % fill:
    # EMT 2-1/2 (2.343) OK, 2 (1.342) too small.
    r = el.conduit_fill([("500", "thhn", 3), ("1/0", "thhn", 1)], conduit_type="emt")
    assert r.conductor_area_in2 == pytest.approx(2.3074)
    assert r.min_trade_size == "2-1/2"
    assert r.fill_pct == pytest.approx(2.3074 / 5.858 * 100)
    r2 = el.conduit_fill([("500", "thhn", 3), ("1/0", "thhn", 1)], conduit_type="emt", trade_size="2")
    assert r2.ok is False
    # one conductor -> 53 %, two -> 31 %
    r3 = el.conduit_fill([("12", "thhn", 1)], "emt", trade_size="1/2")
    assert r3.max_fill_pct == 53


# ----------------------------------------------------------------- loads
def test_demand_helpers():
    assert el.continuous_load_A(80, 20) == pytest.approx(120)          # 1.25*80 + 20
    assert el.motor_branch_conductor_A(28) == pytest.approx(35)        # 430.22
    assert el.motor_feeder_conductor_A([28, 14, 7.5]) == pytest.approx(56.5)   # 1.25*28 + 14 + 7.5


def test_mv_placeholder_is_marked():
    r = el.mv_ampacity("500", basis="uq_duct")
    assert r.ampacity_A == 390
    assert r.placeholder is True


def test_conductor_cost():
    # 3 x 500 kcmil Cu, 100 ft, placeholder table: material 17.30*3*100 = 5190; install 6.40*100 = 640
    r = el.conductor_cost("500", "cu", 100, n_conductors=3)
    assert r.material_usd == pytest.approx(5190)
    assert r.install_usd == pytest.approx(640)
    assert r.total_usd == pytest.approx(5830)
    assert r.placeholder is True
    r2 = el.conductor_cost("500", "cu", 100, n_conductors=3,
                           unit_costs={"material_usd_per_ft": 20.0, "install_usd_per_ft": 5.0})
    assert r2.total_usd == pytest.approx(6500)
    assert r2.placeholder is False


def test_one_line_text():
    txt = el.one_line_text(
        nodes=[("UTIL", "Utility 12.47 kV"), ("T1", "T1 1000 kVA 12.47kV-480Y/277V Z=5.75%"), ("MSB", "MSB 480 V 1600 A")],
        edges=[("UTIL", "T1", "15 kV cable"), ("T1", "MSB", "4 sets 500 kcmil Cu")],
    )
    assert "UTIL" in txt and "MSB" in txt and "4 sets 500 kcmil Cu" in txt
    assert txt.count("|") >= 2
