"""Hand-checked tests for toolkit.engcalc.structural.

Every expected number is derived in a comment next to the assertion so a reviewer can
re-check it with a calculator. Units are US customary throughout (kip, ft, in, ksi, psf).
"""

import pytest

from toolkit.engcalc import structural as st


# ----------------------------------------------------------------------------- seismic
def test_seismic_cs_basic_eq_12_8_2():
    # Cs = SDS/(R/Ie) = 1.0/(6.5/1.0) = 0.153846  (Eq. 12.8-2)
    # Cs_max = SD1/(T(R/Ie)) = 0.6/(0.3*6.5) = 0.30769 > Cs, so 12.8-2 governs
    # Cs_min = max(0.044*1.0*1.0, 0.01) = 0.044
    r = st.asce7_seismic_cs(SDS=1.0, SD1=0.6, T_s=0.3, R=6.5, Ie=1.0)
    assert r["Cs"] == pytest.approx(0.153846, rel=1e-5)
    assert r["Cs_max"] == pytest.approx(0.307692, rel=1e-5)
    assert r["Cs_min"] == pytest.approx(0.044)
    assert r["governing"] == "12.8-2"


def test_seismic_cs_upper_bound_eq_12_8_3():
    # Cs = 0.8/(8/1.0) = 0.10; Cs_max = 0.4/(1.2*8) = 0.041667 governs (T <= TL)
    # Cs_min = max(0.044*0.8, 0.01) = 0.0352 < 0.041667 so the cap stands
    r = st.asce7_seismic_cs(SDS=0.8, SD1=0.4, T_s=1.2, R=8.0, Ie=1.0, TL_s=8.0)
    assert r["Cs"] == pytest.approx(0.041667, rel=1e-4)
    assert r["governing"] == "12.8-3"


def test_seismic_cs_long_period_eq_12_8_4():
    # T = 10 s > TL = 8 s: Cs_max = SD1*TL/(T^2 (R/Ie)) = 0.4*8/(100*8) = 0.004
    # but Cs_min = max(0.044*1.0, 0.01) = 0.044 governs -> Cs = 0.044 (12.8-5)
    r = st.asce7_seismic_cs(SDS=1.0, SD1=0.4, T_s=10.0, R=8.0, Ie=1.0, TL_s=8.0)
    assert r["Cs_max"] == pytest.approx(0.004, rel=1e-6)
    assert r["Cs"] == pytest.approx(0.044)
    assert r["governing"] == "12.8-5"


def test_seismic_cs_min_eq_12_8_6_high_S1():
    # S1 = 0.75 >= 0.6: Cs_min = 0.5*S1/(R/Ie) = 0.5*0.75/8 = 0.046875
    # (12.8-5 floor = 0.044*1.0 = 0.044 < 0.046875, so 12.8-6 is the larger floor)
    # Cs(12.8-2) = 1.0/8 = 0.125; Cs_max = 0.8/(3.0*8) = 0.03333 -> below min -> min governs
    r = st.asce7_seismic_cs(SDS=1.0, SD1=0.8, T_s=3.0, R=8.0, Ie=1.0, S1=0.75)
    assert r["Cs_min"] == pytest.approx(0.046875)
    assert r["Cs"] == pytest.approx(0.046875)
    assert r["governing"] == "12.8-6"


def test_seismic_cs_with_importance_factor():
    # Ie = 1.25: Cs = 1.0/(6.5/1.25) = 0.192308 ; Cs_min = 0.044*1.0*1.25 = 0.055
    r = st.asce7_seismic_cs(SDS=1.0, SD1=0.6, T_s=0.3, R=6.5, Ie=1.25)
    assert r["Cs"] == pytest.approx(0.192308, rel=1e-5)
    assert r["Cs_min"] == pytest.approx(0.055)


def test_base_shear():
    # V = Cs*W = 0.1538*1000 = 153.8 kip
    assert st.asce7_base_shear(0.1538, 1000.0) == pytest.approx(153.8)


def test_vertical_distribution_k_equals_1():
    # T = 0.4 s <= 0.5 -> k = 1. w = [100, 100, 100] kip at h = [10, 20, 30] ft
    # sum(w h) = 1000+2000+3000 = 6000 ; Cvx = 1/6, 2/6, 3/6 ; V = 60 -> 10, 20, 30
    r = st.asce7_vertical_distribution(V_kip=60.0, w_kip=[100, 100, 100], h_ft=[10, 20, 30], T_s=0.4)
    assert r["k"] == 1.0
    assert r["Fx_kip"] == pytest.approx([10.0, 20.0, 30.0])
    # story shears from the top: 30, 50, 60
    assert r["Vx_kip"] == pytest.approx([60.0, 50.0, 30.0])


def test_vertical_distribution_k_interpolated():
    # T = 1.5 s: k = 1 + (1.5-0.5)/2 = 1.5. w=[100,100], h=[10,20]
    # w h^k: 100*10^1.5 = 3162.28 ; 100*20^1.5 = 8944.27 ; sum = 12106.55
    # Cvx = 0.26120, 0.73880 ; V = 100
    r = st.asce7_vertical_distribution(100.0, [100, 100], [10, 20], T_s=1.5)
    assert r["k"] == pytest.approx(1.5)
    assert r["Fx_kip"] == pytest.approx([26.120, 73.880], rel=1e-4)


def test_vertical_distribution_k_capped_at_2():
    r = st.asce7_vertical_distribution(100.0, [100, 100], [10, 20], T_s=3.0)
    assert r["k"] == 2.0
    # 100*100 = 10000 ; 100*400 = 40000 -> 20, 80
    assert r["Fx_kip"] == pytest.approx([20.0, 80.0])


def test_approximate_period():
    # Table 12.8-2 steel moment frame: Ta = 0.028 * 60^0.8 = 0.028 * 26.46 = 0.7409 s
    assert st.asce7_approximate_period(60.0, "steel_mrf") == pytest.approx(0.7409, rel=1e-3)
    # "other": 0.02 * 30^0.75 = 0.02 * 12.818 = 0.2564
    assert st.asce7_approximate_period(30.0, "other") == pytest.approx(0.2564, rel=1e-3)


def test_seismic_design_category():
    # Table 11.6-1 / 11.6-2 (ASCE 7-22), worse of SDS and SD1 governs
    assert st.seismic_design_category(SDS=0.10, SD1=0.05, risk_category="II") == "A"
    assert st.seismic_design_category(SDS=0.25, SD1=0.10, risk_category="II") == "B"
    assert st.seismic_design_category(SDS=0.25, SD1=0.10, risk_category="IV") == "C"
    assert st.seismic_design_category(SDS=0.40, SD1=0.10, risk_category="II") == "C"   # SDS governs
    assert st.seismic_design_category(SDS=0.25, SD1=0.15, risk_category="II") == "C"   # SD1 governs
    assert st.seismic_design_category(SDS=0.40, SD1=0.15, risk_category="IV") == "D"
    assert st.seismic_design_category(SDS=1.00, SD1=0.60, risk_category="II") == "D"
    assert st.seismic_design_category(SDS=1.00, SD1=0.60, risk_category="II", S1=0.80) == "E"
    assert st.seismic_design_category(SDS=1.00, SD1=0.60, risk_category="IV", S1=0.80) == "F"


def test_importance_factors():
    # ASCE 7-22 Table 1.5-2
    assert st.importance_factors("I") == {"Ie": 1.00, "Is": 0.80, "Ii_thickness": 0.80, "Ii_wind": 1.00}
    assert st.importance_factors("II") == {"Ie": 1.00, "Is": 1.00, "Ii_thickness": 1.00, "Ii_wind": 1.00}
    assert st.importance_factors("III") == {"Ie": 1.25, "Is": 1.10, "Ii_thickness": 1.15, "Ii_wind": 1.00}
    assert st.importance_factors("IV") == {"Ie": 1.50, "Is": 1.20, "Ii_thickness": 1.25, "Ii_wind": 1.00}
    with pytest.raises(ValueError):
        st.importance_factors("V")


# ----------------------------------------------------------------------------- wind
def test_wind_qz():
    # qz = 0.00256 Kz Kzt Kd Ke V^2 = 0.00256*0.85*1.0*0.85*1.0*115^2
    #    = 0.00256*0.85*0.85*13225 = 24.46 psf
    assert st.wind_qz(V_mph=115, Kz=0.85, Kzt=1.0, Kd=0.85, Ke=1.0) == pytest.approx(24.46, rel=1e-3)


def test_wind_design_pressure():
    # p = q G Cp - qi (GCpi) = 24.46*0.85*0.8 - 24.46*(-0.18) = 16.633 + 4.403 = 21.04 psf
    assert st.wind_design_pressure(q_psf=24.46, G=0.85, Cp=0.8, GCpi=-0.18) == pytest.approx(21.04, rel=1e-3)
    # ASCE 7-22 form with Kd applied in the pressure equation (Kd left out of qz):
    # p = Kd (q G Cp - qi GCpi) = 0.85*(28.78*0.85*0.8 - 28.78*0.18) = 0.85*(19.57 - 5.18) = 12.23
    assert st.wind_design_pressure(28.78, 0.85, 0.8, 0.18, Kd=0.85) == pytest.approx(12.23, rel=1e-3)


# ----------------------------------------------------------------------------- diaphragm
def test_diaphragm_shear_simple_span():
    # w = 300 plf, L = 100 ft, depth = 50 ft: R = wL/2 = 15000 lb ; v = R/depth = 300 plf
    # chord: M = wL^2/8 = 300*10000/8 = 375000 lb-ft ; T = M/depth = 7500 lb
    r = st.diaphragm_shear_simple_span(w_plf=300, L_ft=100, depth_ft=50)
    assert r["R_lb"] == pytest.approx(15000)
    assert r["v_plf"] == pytest.approx(300)
    assert r["M_lbft"] == pytest.approx(375000)
    assert r["chord_lb"] == pytest.approx(7500)


def test_flexible_diaphragm_reactions():
    # lines at x = 0, 40, 100 ft; w = 200 plf. Simple spans 40 and 60 ft:
    # R0 = 200*40/2 = 4000 ; R1 = 4000 + 6000 = 10000 ; R2 = 200*60/2 = 6000
    r = st.flexible_diaphragm_reactions(w_plf=200, line_positions_ft=[0, 40, 100])
    assert r == pytest.approx([4000, 10000, 6000])


def test_flexible_diaphragm_unit_shears():
    # same geometry, depth 30 ft: unit shears each side of a line = span reaction/depth
    # line 1: left 4000/30 = 133.33 plf, right 6000/30 = 200 plf
    r = st.flexible_diaphragm_unit_shears(w_plf=200, line_positions_ft=[0, 40, 100], depth_ft=30)
    assert r[1] == pytest.approx((133.333, 200.0), rel=1e-4)
    assert r[0] == pytest.approx((0.0, 133.333), rel=1e-4)


# ----------------------------------------------------------------------------- shear walls
def test_shear_wall_loads_by_length():
    # V = 12 kip on a line with walls 10 ft and 20 ft: 12*10/30 = 4 ; 12*20/30 = 8
    # unit shears: 4/10 = 0.4 klf ; 8/20 = 0.4 klf (equal, by construction)
    r = st.shear_wall_loads_by_length(V_line=12.0, wall_lengths_ft=[10, 20])
    assert r["wall_forces"] == pytest.approx([4.0, 8.0])
    assert r["unit_shears"] == pytest.approx([0.4, 0.4])


def test_shear_wall_loads_by_stiffness():
    # rigid diaphragm, direct shear only: k = [100, 300] -> 25%, 75% of V = 40
    r = st.shear_wall_loads_by_stiffness(V=40.0, stiffnesses=[100, 300])
    assert r == pytest.approx([10.0, 30.0])


def test_rigid_diaphragm_with_torsion():
    # two walls in the loaded direction at x = 0 and x = 30 ft, k = 1 and 3
    # centre of rigidity: xr = (1*0 + 3*30)/4 = 22.5 ft. Load V = 100 kip applied at x = 15
    # eccentricity e = 15 - 22.5 = -7.5 ft -> T = -750 kip-ft
    # J = sum k (x - xr)^2 = 1*22.5^2 + 3*7.5^2 = 506.25 + 168.75 = 675
    # direct: 25, 75 ; torsional: F = T*k*(x-xr)/J, sign convention F_i = V k_i/K + T k_i d_i / J
    #   wall0: -750*1*(-22.5)/675 = +25.0  -> 50.0
    #   wall1: -750*3*(7.5)/675 = -25.0    -> 50.0
    r = st.rigid_diaphragm_wall_forces(V=100.0, x_load=15.0, walls=[(0.0, 1.0), (30.0, 3.0)])
    assert r["x_cr"] == pytest.approx(22.5)
    assert r["forces"] == pytest.approx([50.0, 50.0])
    assert r["direct"] == pytest.approx([25.0, 75.0])


# ----------------------------------------------------------------------------- load combos
def test_load_combinations_lrfd():
    # D=10, L=20, Lr=5, S=8, W=6, Eh=4, Ev=0.2*SDS*D = 2 (SDS=1.0)
    r = st.load_combinations(D=10, L=20, Lr=5, S=8, W=6, Eh=4, Ev=2, method="LRFD")
    c = {row["name"]: row["value"] for row in r["combinations"]}
    assert c["1.4D"] == pytest.approx(14.0)
    # 1.2D + 1.6L + 0.5 max(Lr,S,R) = 12 + 32 + 4 = 48
    assert c["1.2D + 1.6L + 0.5(Lr or S or R)"] == pytest.approx(48.0)
    # 1.2D + 1.6 max(Lr,S,R) + max(L, 0.5W) = 12 + 12.8 + 20 = 44.8
    assert c["1.2D + 1.6(Lr or S or R) + (L or 0.5W)"] == pytest.approx(44.8)
    # 1.2D + 1.0W + L + 0.5 max(Lr,S,R) = 12 + 6 + 20 + 4 = 42
    assert c["1.2D + 1.0W + L + 0.5(Lr or S or R)"] == pytest.approx(42.0)
    assert c["0.9D + 1.0W"] == pytest.approx(15.0)
    # 1.2D + Ev + Eh + L + 0.2S = 12 + 2 + 4 + 20 + 1.6 = 39.6
    assert c["1.2D + Ev + Eh + L + 0.2S"] == pytest.approx(39.6)
    # 0.9D - Ev + Eh = 9 - 2 + 4 = 11
    assert c["0.9D - Ev + Eh"] == pytest.approx(11.0)
    assert r["max"] == pytest.approx(48.0)
    assert r["governing"] == "1.2D + 1.6L + 0.5(Lr or S or R)"


def test_load_combinations_asd():
    r = st.load_combinations(D=10, L=20, Lr=5, S=8, W=6, Eh=4, Ev=2, method="ASD")
    c = {row["name"]: row["value"] for row in r["combinations"]}
    assert c["D"] == pytest.approx(10.0)
    assert c["D + L"] == pytest.approx(30.0)
    assert c["D + (Lr or S or R)"] == pytest.approx(18.0)
    # D + 0.75L + 0.75 max = 10 + 15 + 6 = 31
    assert c["D + 0.75L + 0.75(Lr or S or R)"] == pytest.approx(31.0)
    assert c["D + 0.6W"] == pytest.approx(13.6)
    # D + 0.75L + 0.75(0.6W) + 0.75 max = 10 + 15 + 2.7 + 6 = 33.7
    assert c["D + 0.75L + 0.75(0.6W) + 0.75(Lr or S or R)"] == pytest.approx(33.7)
    assert c["0.6D + 0.6W"] == pytest.approx(9.6)
    # D + 0.7Ev + 0.7Eh = 10 + 1.4 + 2.8 = 14.2
    assert c["D + 0.7Ev + 0.7Eh"] == pytest.approx(14.2)
    # D + 0.525Ev + 0.525Eh + 0.75L + 0.75S = 10 + 1.05 + 2.1 + 15 + 6 = 34.15
    assert c["D + 0.525Ev + 0.525Eh + 0.75L + 0.75S"] == pytest.approx(34.15)
    # 0.6D - 0.7Ev + 0.7Eh = 6 - 1.4 + 2.8 = 7.4
    assert c["0.6D - 0.7Ev + 0.7Eh"] == pytest.approx(7.4)
    assert r["max"] == pytest.approx(34.15)


def test_load_combinations_uplift_minimum():
    # D = 10, W = -30 (uplift): 0.6D + 0.6W = 6 - 18 = -12 ; min reports the most negative
    r = st.load_combinations(D=10, W=-30, method="ASD")
    assert r["min"] == pytest.approx(-12.0)
    assert r["governing_min"] == "0.6D + 0.6W"


def test_load_combinations_rejects_unknown_method():
    with pytest.raises(ValueError):
        st.load_combinations(D=1, method="LSD")


# ----------------------------------------------------------------------------- AISC shapes
def test_aisc_shape_lookup_w12x26():
    s = st.aisc_shape("W12x26")
    assert s["Zx"] == 37.2
    assert s["A"] == 7.65
    assert s["d"] == 12.2
    assert s["Ix"] == 204
    assert s["ry"] == 1.51
    assert s["type"] == "W"


def test_aisc_shape_name_normalisation_and_missing():
    assert st.aisc_shape("w 12 X 26")["Zx"] == 37.2
    assert st.aisc_shape("HSS6X6X1/4")["A"] == 5.24
    assert st.aisc_shape("C10x20")["Ix"] == 78.9
    with pytest.raises(KeyError):
        st.aisc_shape("W12x27")


def test_aisc_shapes_table_consistency():
    """Every row must satisfy Sx ~ 2Ix/d and rx ~ sqrt(Ix/A) (catches transcription slips)."""
    for name, s in st.aisc_shapes().items():
        if s["type"] == "W":
            assert s["Sx"] == pytest.approx(2 * s["Ix"] / s["d"], rel=0.03), name
            assert s["rx"] == pytest.approx((s["Ix"] / s["A"]) ** 0.5, rel=0.02), name
            assert s["ry"] == pytest.approx((s["Iy"] / s["A"]) ** 0.5, rel=0.02), name
            assert s["A"] == pytest.approx(s["W"] / 3.4, rel=0.03), name
            assert 1.05 < s["Zx"] / s["Sx"] < 1.25, name
            if s.get("Cw") is not None:
                ho = s["d"] - s["tf"]
                assert s["Cw"] == pytest.approx(s["Iy"] * ho**2 / 4, rel=0.05), name


# ----------------------------------------------------------------------------- steel beam
def test_steel_beam_flexure_w12x26_plastic_zone():
    # W12x26, Fy = 50: Mp = Fy Zx = 50*37.2 = 1860 kip-in = 155.0 kip-ft
    # Lp = 1.76 ry sqrt(E/Fy) = 1.76*1.51*sqrt(29000/50) = 1.76*1.51*24.083 = 64.0 in = 5.33 ft
    # rts = sqrt(sqrt(Iy Cw)/Sx) = sqrt(sqrt(17.3*607)/33.4) = sqrt(102.47/33.4) = 1.751 in
    # ho = d - tf = 12.2 - 0.38 = 11.82 in ; Sx ho/(J c) = 33.4*11.82/0.300 = 1316
    # Lr = 1.95 rts E/(0.7Fy) sqrt(Jc/(Sx ho)) sqrt(1 + sqrt(1 + 6.76 (0.7Fy/E * Sx ho/(Jc))^2))
    #    = 1.95*1.751*828.57*0.027566*sqrt(1+sqrt(1+6.76*(0.0012069*1316)^2))
    #    = 77.99 * sqrt(1 + sqrt(1 + 17.05)) = 77.99*2.291 = 178.7 in = 14.9 ft  (Table 3-2: 14.9)
    r = st.steel_beam_flexure("W12x26", Fy_ksi=50, Lb_ft=4.0)
    assert r["Mp_kipft"] == pytest.approx(155.0)
    assert r["Lp_ft"] == pytest.approx(5.33, rel=5e-3)
    assert r["Lr_ft"] == pytest.approx(14.9, rel=5e-3)
    assert r["Mn_kipft"] == pytest.approx(155.0)
    assert r["phiMn_kipft"] == pytest.approx(139.5)
    assert r["Mn_over_Omega_kipft"] == pytest.approx(155.0 / 1.67, rel=1e-4)
    assert r["limit_state"] == "yielding"
    assert r["compact"] is True


def test_steel_beam_flexure_w12x26_inelastic_ltb():
    # Lb = 10 ft, Cb = 1: Mn = Mp - (Mp - 0.7 Fy Sx)(Lb - Lp)/(Lr - Lp)
    # 0.7 Fy Sx = 0.7*50*33.4/12 = 97.42 kip-ft ; Mp - that = 57.58
    # (10 - 5.333)/(14.89 - 5.333) = 0.4883 ; Mn = 155.0 - 28.11 = 126.9 kip-ft ; phiMn = 114.2
    # (AISC Table 3-10 reads ~114 kip-ft for W12x26 at Lb = 10 ft.)
    r = st.steel_beam_flexure("W12x26", Fy_ksi=50, Lb_ft=10.0, Cb=1.0)
    assert r["Mn_kipft"] == pytest.approx(126.9, rel=5e-3)
    assert r["phiMn_kipft"] == pytest.approx(114.2, rel=5e-3)
    assert r["limit_state"] == "inelastic_LTB"
    # Cb = 1.3 scales the LTB moment but may not exceed Mp: 1.3*126.9 = 165 > 155 -> 155
    r2 = st.steel_beam_flexure("W12x26", Fy_ksi=50, Lb_ft=10.0, Cb=1.3)
    assert r2["Mn_kipft"] == pytest.approx(155.0)


def test_steel_beam_flexure_w12x26_elastic_ltb():
    # Lb = 20 ft = 240 in > Lr. Lb/rts = 240/1.751 = 137.1 ; (Lb/rts)^2 = 18790
    # Fcr = Cb pi^2 E/(Lb/rts)^2 sqrt(1 + 0.078 Jc/(Sx ho) (Lb/rts)^2)
    #     = 286218/18790 * sqrt(1 + 0.078/1316*18790) = 15.23 * sqrt(1 + 1.1137) = 15.23*1.4538 = 22.15 ksi
    # Mn = Fcr Sx = 22.15*33.4 = 739.7 kip-in = 61.6 kip-ft ; phiMn = 55.5
    r = st.steel_beam_flexure("W12x26", Fy_ksi=50, Lb_ft=20.0)
    assert r["Mn_kipft"] == pytest.approx(61.6, rel=1e-2)
    assert r["limit_state"] == "elastic_LTB"


def test_steel_beam_flexure_rejects_non_w_shape():
    with pytest.raises(ValueError):
        st.steel_beam_flexure("HSS6x6x1/4", Fy_ksi=46, Lb_ft=10)


# ----------------------------------------------------------------------------- deck diaphragm
def test_deck_diaphragm_capacity_table_lookup():
    # table value: 22 ga, 36/4, side-lap @ 12 in, reference span 5 ft -> 385 plf allowable
    r = st.deck_diaphragm_capacity(gage=22, support_pattern="36/4", sidelap_spacing_in=12, span_ft=5.0)
    assert r["q_allow_plf"] == pytest.approx(385)
    # LRFD design value in this simplified table: phi*Omega = 0.7*2.0 = 1.4 x allowable = 539
    assert r["q_design_lrfd_plf"] == pytest.approx(539)
    assert "approximation" in r["source"].lower()


def test_deck_diaphragm_capacity_span_adjustment():
    # span 8 ft: factor = sqrt(5/8) = 0.7906 ; 18 ga 36/7 @ 12 in = 815 -> 644.3 plf
    r = st.deck_diaphragm_capacity(18, "36/7", 12, span_ft=8.0, deck_type="1.5F")
    assert r["q_allow_plf"] == pytest.approx(815 * (5 / 8) ** 0.5, rel=1e-4)
    with pytest.raises(ValueError):
        st.deck_diaphragm_capacity(16, "36/4", 12, 5.0)
    with pytest.raises(ValueError):
        st.deck_diaphragm_capacity(22, "36/4", 12, 12.0)  # outside 4-8 ft span range


def test_deck_diaphragm_capacity_monotonic():
    # heavier gage, more fasteners, tighter sidelap all increase capacity
    base = st.deck_diaphragm_capacity(22, "36/4", 36, 5.0)["q_allow_plf"]
    assert st.deck_diaphragm_capacity(20, "36/4", 36, 5.0)["q_allow_plf"] > base
    assert st.deck_diaphragm_capacity(22, "36/5", 36, 5.0)["q_allow_plf"] > base
    assert st.deck_diaphragm_capacity(22, "36/4", 24, 5.0)["q_allow_plf"] > base


# ----------------------------------------------------------------------------- footing
def test_footing_bearing_inside_kern():
    # P = 100 kip, M = 50 kip-ft, B = 5, L = 6: e = 0.5 ft <= L/6 = 1.0
    # q = P/(BL) (1 +/- 6e/L) = 3.3333 (1 +/- 0.5) -> 5.0 / 1.667 ksf
    r = st.footing_bearing_check(P_kip=100, M_kipft=50, B_ft=5, L_ft=6, q_allow_ksf=6.0)
    assert r["e_ft"] == pytest.approx(0.5)
    assert r["in_kern"] is True
    assert r["q_max_ksf"] == pytest.approx(5.0)
    assert r["q_min_ksf"] == pytest.approx(1.6667, rel=1e-4)
    assert r["contact_length_ft"] == pytest.approx(6.0)
    assert r["ratio"] == pytest.approx(5.0 / 6.0)
    assert r["ok"] is True


def test_footing_bearing_outside_kern_triangular():
    # M = 150: e = 1.5 ft > 1.0. Contact length = 3(L/2 - e) = 3*(3-1.5) = 4.5 ft
    # q_max = 2P/(3B(L/2 - e)) = 200/(3*5*1.5) = 8.889 ksf ; check: 0.5*8.889*4.5*5 = 100 kip
    r = st.footing_bearing_check(100, 150, 5, 6, q_allow_ksf=6.0)
    assert r["in_kern"] is False
    assert r["q_max_ksf"] == pytest.approx(8.8889, rel=1e-4)
    assert r["q_min_ksf"] == 0.0
    assert r["contact_length_ft"] == pytest.approx(4.5)
    assert r["ok"] is False


def test_footing_bearing_overturning():
    # e = 300/100 = 3.0 ft >= L/2 -> resultant outside the footing
    r = st.footing_bearing_check(100, 300, 5, 6, q_allow_ksf=6.0)
    assert r["stable"] is False
    assert r["ok"] is False


# ----------------------------------------------------------------------------- concrete
def test_concrete_one_way_shear_no_stirrups_with_size_effect():
    # ACI 318-19 Table 22.5.5.1(c): Vc = 8 lambda_s lambda rho_w^(1/3) sqrt(f'c) bw d
    # d = 20 in: lambda_s = sqrt(2/(1 + 20/10)) = sqrt(2/3) = 0.81650
    # rho_w^(1/3) = 0.005^(1/3) = 0.17100 ; sqrt(4000) = 63.246
    # vc = 8*0.8165*0.1710*63.246 = 70.64 psi ; Vc = 70.64*12*20/1000 = 16.95 kip ; phiVc = 12.72
    r = st.concrete_one_way_shear(Vu_kip=10, bw_in=12, d_in=20, fc_psi=4000, rho_w=0.005)
    assert r["lambda_s"] == pytest.approx(0.81650, rel=1e-4)
    assert r["Vc_kip"] == pytest.approx(16.95, rel=2e-3)
    assert r["phiVc_kip"] == pytest.approx(12.72, rel=2e-3)
    assert r["equation"] == "22.5.5.1(c)"
    assert r["ok"] is True
    assert st.concrete_one_way_shear(13, 12, 20, 4000, rho_w=0.005)["ok"] is False


def test_concrete_one_way_shear_with_min_stirrups():
    # Table 22.5.5.1(a): Vc = 2 lambda sqrt(f'c) bw d = 2*63.246*12*20/1000 = 30.36 kip ; phiVc = 22.77
    r = st.concrete_one_way_shear(10, 12, 20, 4000, Av_min_provided=True)
    assert r["Vc_kip"] == pytest.approx(30.36, rel=2e-3)
    assert r["equation"] == "22.5.5.1(a)"
    # (b) with rho_w = 0.02: 8*(0.02)^(1/3)*63.246 = 8*0.27144*63.246 = 137.3 psi > 126.5 -> governs
    #     Vc = 137.3*240/1000 = 32.96 kip
    r2 = st.concrete_one_way_shear(10, 12, 20, 4000, Av_min_provided=True, rho_w=0.02)
    assert r2["Vc_kip"] == pytest.approx(32.96, rel=2e-3)
    assert r2["equation"] == "22.5.5.1(b)"


def test_concrete_one_way_shear_size_effect_small_d_is_one():
    # d = 10 in: lambda_s = sqrt(2/(1+1)) = 1.0 (and never > 1)
    r = st.concrete_one_way_shear(1, 12, 10, 4000, rho_w=0.005)
    assert r["lambda_s"] == pytest.approx(1.0)
    with pytest.raises(ValueError):
        st.concrete_one_way_shear(1, 12, 10, 4000)  # rho_w required without Av,min


def test_concrete_one_way_shear_upper_limit_and_axial():
    # Nu compression 100 kip, Ag = 12*24 = 288 in2: Nu/(6Ag) = 100000/(1728) = 57.87 psi
    # (a): 2*63.246 + 57.87 = 184.4 psi ; cap 5 sqrt(f'c) = 316.2 psi -> not capped
    # Vc = 184.4*12*20/1000 = 44.25 kip
    r = st.concrete_one_way_shear(10, 12, 20, 4000, Av_min_provided=True, Nu_kip=100, Ag_in2=288)
    assert r["Vc_kip"] == pytest.approx(44.25, rel=2e-3)
    # sqrt(f'c) is capped at 100 psi (22.5.3.1): f'c = 12000 -> use 100, Vc(a) = 2*100*240/1000 = 48
    r2 = st.concrete_one_way_shear(10, 12, 20, 12000, Av_min_provided=True)
    assert r2["Vc_kip"] == pytest.approx(48.0)


def test_concrete_bearing():
    # ACI 318-19 22.8.3.2: Bn = 0.85 f'c A1 * min(sqrt(A2/A1), 2)
    # f'c = 4 ksi, A1 = 144, A2 = 576: sqrt(4) = 2 -> Bn = 0.85*4*144*2 = 979.2 kip ; phi = 0.65 -> 636.5
    r = st.concrete_bearing(Pu_kip=500, A1_in2=144, fc_psi=4000, A2_in2=576)
    assert r["Bn_kip"] == pytest.approx(979.2)
    assert r["phiBn_kip"] == pytest.approx(636.48)
    assert r["ok"] is True
    # no confinement: Bn = 0.85*4*144 = 489.6 ; phiBn = 318.2 < 500 -> not ok
    r2 = st.concrete_bearing(500, 144, 4000)
    assert r2["Bn_kip"] == pytest.approx(489.6)
    assert r2["ok"] is False
    # A2/A1 = 1.5^2 = 2.25 -> factor 1.5 (not capped): Bn = 489.6*1.5 = 734.4
    assert st.concrete_bearing(1, 144, 4000, A2_in2=324)["Bn_kip"] == pytest.approx(734.4)
