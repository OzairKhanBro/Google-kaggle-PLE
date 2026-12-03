"""Tests for toolkit.engcalc.geotech. Hand calcs in comments; tolerance 2% unless noted.

Reference: Das, Principles of Foundation Engineering (7th ed.) unless stated otherwise.
"""
import math

import pytest

from toolkit.engcalc import geotech as g

REL = 0.02


# ---------------------------------------------------------------- bearing capacity factors
def test_terzaghi_factors_match_das_table_3_1():
    # Das Table 3.1 (Kumbhojkar 1993): phi=30 -> Nc=37.16, Nq=22.46, Ngamma=19.13
    # Nq = a^2 / (2 cos^2(45+phi/2)), a = exp((0.75*pi - phi/2) tan phi)
    #    a = exp((2.3562-0.2618)*0.57735) = exp(1.2092) = 3.3509; Nq = 2*3.3509^2 = 22.46
    # Nc = (Nq-1) cot phi = 21.46*1.7321 = 37.17
    assert g.terzaghi_Nq(30) == pytest.approx(22.46, rel=REL)
    assert g.terzaghi_Nc(30) == pytest.approx(37.16, rel=REL)
    assert g.terzaghi_Ngamma(30) == pytest.approx(19.13, rel=REL)
    # phi=20 -> 17.69, 7.44, 3.64 ; phi=0 -> 5.70, 1.00, 0.00
    assert g.terzaghi_Nc(20) == pytest.approx(17.69, rel=REL)
    assert g.terzaghi_Nq(20) == pytest.approx(7.44, rel=REL)
    assert g.terzaghi_Ngamma(20) == pytest.approx(3.64, rel=REL)
    assert g.terzaghi_Nc(0) == pytest.approx(5.70, rel=REL)
    assert g.terzaghi_Nq(0) == pytest.approx(1.0)
    assert g.terzaghi_Ngamma(0) == 0.0
    # interpolation between table points stays monotone
    assert g.terzaghi_Ngamma(20) < g.terzaghi_Ngamma(20.5) < g.terzaghi_Ngamma(21)


def test_general_factors_match_das_table_3_3():
    # Das Table 3.3 (Vesic Ngamma): phi=30 -> Nc=30.14, Nq=18.40, Ngamma=22.40
    # Nq = tan^2(60) e^(pi tan30) = 3 * e^1.8138 = 3*6.1337 = 18.40
    # Nc = 17.40 * 1.7321 = 30.14 ; Ngamma = 2*(19.40)*0.57735 = 22.40
    assert g.Nq(30) == pytest.approx(18.40, rel=REL)
    assert g.Nc(30) == pytest.approx(30.14, rel=REL)
    assert g.Ngamma(30) == pytest.approx(22.40, rel=REL)
    # Meyerhof Ngamma = (Nq-1) tan(1.4 phi) = 17.40 * tan(42) = 17.40*0.9004 = 15.67
    assert g.Ngamma(30, method="meyerhof") == pytest.approx(15.67, rel=REL)
    assert g.Nc(0) == pytest.approx(5.14, rel=REL)
    assert g.Nq(0) == pytest.approx(1.0)
    assert g.Ngamma(0) == 0.0


# ---------------------------------------------------------------- Terzaghi qult
def test_terzaghi_qult_das_example_3_1():
    # Das Example 3.1: square footing B=5 ft, Df=3 ft, gamma=110 pcf, c'=320 psf, phi'=20, FS=4.
    # qu = 1.3 c Nc + q Nq + 0.4 gamma B Ngamma
    #    = 1.3*320*17.69 + (110*3)*7.44 + 0.4*110*5*3.64
    #    = 7359 + 2455 + 801 = 10615 psf ; qall = 10615/4 = 2654 psf (Das: ~2650)
    qu = g.terzaghi_qult(c=320, phi_deg=20, gamma=110, B=5, Df=3, shape="square")
    assert qu == pytest.approx(10615, rel=REL)
    assert g.allowable_bearing(qu, FS=4) == pytest.approx(2654, rel=REL)
    # net allowable: (qu - q)/FS = (10615 - 330)/4 = 2571
    assert g.allowable_bearing(qu, FS=4, q=330, net=True) == pytest.approx(2571, rel=REL)


def test_terzaghi_strip_and_circle_coefficients():
    # strip: qu = c Nc + q Nq + 0.5 gamma B Ngamma, c=0, phi=30, gamma=18, B=2, Df=1
    #     = 18*22.46 + 0.5*18*2*19.13 = 404.3 + 344.3 = 748.6 kPa
    assert g.terzaghi_qult(0, 30, 18, 2, 1, "strip") == pytest.approx(748.6, rel=REL)
    # circle: 0.3 gamma B Ngamma -> 404.3 + 0.3*18*2*19.13 = 404.3 + 206.6 = 610.9
    assert g.terzaghi_qult(0, 30, 18, 2, 1, "circle") == pytest.approx(610.9, rel=REL)
    # rectangle B=2, L=4: c-term 1+0.3*0.5 = 1.15 ; gamma-term 0.5*(1-0.2*0.5)=0.45
    #   c=10: 1.15*10*37.16 + 404.3 + 0.45*18*2*19.13 = 427.3 + 404.3 + 309.9 = 1141.5
    assert g.terzaghi_qult(10, 30, 18, 2, 1, "rectangle", L=4) == pytest.approx(1141.5, rel=REL)


# ---------------------------------------------------------------- general (Meyerhof/Vesic) qult
def test_general_qult_strip_depth_factor():
    # strip B=1 m, Df=1 m, gamma=17, c'=0, phi'=30 (Das Eq. 3.19 with Hansen depth factors)
    # Fqd = 1 + 2 tan30 (1-sin30)^2 (Df/B) = 1 + 2*0.57735*0.25*1 = 1.2887 ; Fgd = 1
    # qu = q Nq Fqd + 0.5 gamma B Ngamma = 17*18.40*1.2887 + 0.5*17*1*22.40
    #    = 403.1 + 190.4 = 593.5 kPa
    qu = g.meyerhof_qult(c=0, phi_deg=30, gamma=17, B=1, Df=1, L=None)
    assert qu == pytest.approx(593.5, rel=REL)


def test_general_qult_square_with_cohesion_and_inclination():
    # square B=L=1.5, Df=1, gamma=18, c'=20, phi'=25, load inclined beta=10 deg.
    # Nq = tan^2(57.5) e^(pi tan25) = 2.4639 * e^(1.46497) = 2.4639*4.3274 = 10.66
    # Nc = 9.66/0.46631 = 20.72 ; Ngamma = 2*11.66*0.46631 = 10.88
    # shape: Fcs = 1 + (1)(10.66/20.72) = 1.5145 ; Fqs = 1 + tan25 = 1.4663 ; Fgs = 0.6
    # depth (Df/B=0.667): Fqd = 1 + 2*0.46631*(1-0.42262)^2*0.6667 = 1 + 0.2073 = 1.2073
    #   Fcd = Fqd - (1-Fqd)/(Nc tan phi) = 1.2073 + 0.2073/(20.72*0.46631) = 1.2288 ; Fgd=1
    # incl: Fci=Fqi=(1-10/90)^2 = 0.7901 ; Fgi = (1-10/25)^2 = 0.36
    # qu = 20*20.72*1.5145*1.2288*0.7901 + 18*10.66*1.4663*1.2073*0.7901
    #      + 0.5*18*1.5*10.88*0.6*1*0.36
    #    = 609.3 + 268.5 + 31.7 = 909.5 kPa
    qu = g.meyerhof_qult(c=20, phi_deg=25, gamma=18, B=1.5, Df=1, L=1.5, beta_deg=10)
    assert qu == pytest.approx(909.5, rel=REL)


def test_shape_depth_inclination_factor_helpers():
    f = g.shape_factors(phi_deg=30, B=1, L=2)
    # Fcs = 1 + 0.5*(18.40/30.14) = 1.3053 ; Fqs = 1 + 0.5*tan30 = 1.2887 ; Fgs = 0.8
    assert f["Fcs"] == pytest.approx(1.3053, rel=REL)
    assert f["Fqs"] == pytest.approx(1.2887, rel=REL)
    assert f["Fgs"] == pytest.approx(0.8, rel=REL)
    d = g.depth_factors(phi_deg=0, B=1, Df=0.5)
    assert d["Fcd"] == pytest.approx(1.2)   # 1 + 0.4*Df/B
    assert d["Fqd"] == pytest.approx(1.0)
    # Df/B > 1 uses atan(Df/B) in radians: Df/B=2 -> atan(2)=1.1071
    d2 = g.depth_factors(phi_deg=0, B=1, Df=2)
    assert d2["Fcd"] == pytest.approx(1 + 0.4 * 1.1071, rel=1e-3)
    i = g.inclination_factors(phi_deg=30, beta_deg=15)
    assert i["Fci"] == pytest.approx((1 - 15 / 90) ** 2)
    assert i["Fgi"] == pytest.approx((1 - 15 / 30) ** 2)


# ---------------------------------------------------------------- groundwater
def test_groundwater_correction_cases():
    # Das Sec. 3.5. gamma=17, gamma_sat=19.5, gamma_w=9.81, Df=1, B=1
    # Case I (water 0.5 m deep, above base): q = 0.5*17 + 0.5*(19.5-9.81) = 8.5 + 4.845 = 13.345
    #   gamma for the Ngamma term = 9.69
    q, ge = g.groundwater_correction(Df=1, B=1, water_depth=0.5, gamma=17, gamma_sat=19.5)
    assert q == pytest.approx(13.345, rel=1e-3)
    assert ge == pytest.approx(9.69, rel=1e-3)
    # Case II (water 1.5 m deep, d=0.5 below base): q = 17 ; gamma_bar = 9.69 + 0.5*(17-9.69) = 13.345
    q, ge = g.groundwater_correction(1, 1, 1.5, 17, 19.5)
    assert q == pytest.approx(17.0)
    assert ge == pytest.approx(13.345, rel=1e-3)
    # Case III (water deeper than B below base): no correction
    q, ge = g.groundwater_correction(1, 1, 3.0, 17, 19.5)
    assert (q, ge) == (17.0, 17.0)


# ---------------------------------------------------------------- consolidation
def test_consolidation_nc_oc():
    # Das Eqs. 11.37-11.39. H=3 m, e0=0.8, Cc=0.25, Cr=0.05, sigma0'=100 kPa, dsigma=50 kPa
    # NC (sigma_p = sigma0): Sc = 0.25*3/1.8 * log10(150/100) = 0.41667*0.17609 = 0.07337 m
    nc = [dict(H=3, e0=0.8, Cc=0.25, Cr=0.05, sigma0=100, sigma_p=100)]
    assert g.consolidation_settlement(nc, 50) == pytest.approx(0.07337, rel=REL)
    # OC, stays below sigma_p=200: Sc = 0.05*3/1.8 * log10(1.5) = 0.08333*0.17609 = 0.014674
    oc = [dict(H=3, e0=0.8, Cc=0.25, Cr=0.05, sigma0=100, sigma_p=200)]
    assert g.consolidation_settlement(oc, 50) == pytest.approx(0.014674, rel=REL)
    # OC crossing sigma_p=120: 0.08333*log10(1.2) + 0.41667*log10(150/120)
    #   = 0.08333*0.07918 + 0.41667*0.09691 = 0.006598 + 0.040380 = 0.046978
    oc2 = [dict(H=3, e0=0.8, Cc=0.25, Cr=0.05, sigma0=100, sigma_p=120)]
    assert g.consolidation_settlement(oc2, 50) == pytest.approx(0.046978, rel=REL)
    # omitted sigma_p -> treated as NC
    assert g.consolidation_settlement([dict(H=3, e0=0.8, Cc=0.25, sigma0=100)], 50) == \
        pytest.approx(0.07337, rel=REL)


def test_consolidation_sublayers_with_depth_varying_stress():
    # Two sublayers of a 4 m NC clay, z_top=2, gamma_eff=8, sigma0 at mid (z=4) = 60 kPa.
    # sublayer mids z=3 and z=5: sigma0 = 52 and 68. dsigma(z) = 100*4/(2+z)^2 (2:1 for B=L=2, q=100)
    #   z=3: 400/25 = 16 ; z=5: 400/49 = 8.163
    # each: Cc H/(1+e0) = 0.3*2/1.9 = 0.31579
    #   S1 = 0.31579*log10(68/52) = 0.31579*0.11648 = 0.036783
    #   S2 = 0.31579*log10(76.163/68) = 0.31579*0.049214 = 0.015541  -> total 0.052324
    layers = [dict(H=4, e0=0.9, Cc=0.3, sigma0=60, z_top=2, gamma_eff=8)]
    s = g.consolidation_settlement(layers, lambda z: 400 / (2 + z) ** 2, n_sub=2)
    assert s == pytest.approx(0.052324, rel=REL)


def test_time_rate():
    # Das Eqs. 11.57/11.58 : Tv = (pi/4) U^2 for U<=60%, Tv = 1.781 - 0.933 log10(100-U%) above
    assert g.time_factor(cv=2e-3, t=100, Hdr=1.0) == pytest.approx(0.2)
    assert g.avg_degree_of_consolidation(0.197) == pytest.approx(50.0, rel=REL)
    assert g.avg_degree_of_consolidation(0.848) == pytest.approx(90.0, rel=REL)
    assert g.time_factor_for_U(90) == pytest.approx(0.848, rel=REL)
    assert g.time_factor_for_U(50) == pytest.approx(0.1963, rel=REL)
    # t = Tv Hdr^2 / cv : Hdr = 2 m (single drainage of 2 m layer), cv = 0.5 m2/yr
    #   t90 = 0.848*4/0.5 = 6.784 yr
    assert g.time_for_consolidation(90, cv=0.5, Hdr=2) == pytest.approx(6.784, rel=REL)


# ---------------------------------------------------------------- elastic settlement
def test_elastic_settlement_and_influence_factor():
    # Das Eq. 5.33: Se = q B (1-nu^2)/Es * If
    # q=150 kPa, B=2 m, Es=20000 kPa, nu=0.3, If=1.12 -> 150*2*0.91/20000*1.12 = 0.015288 m
    assert g.elastic_settlement(150, 2, 20000, 0.3, 1.12) == pytest.approx(0.015288, rel=REL)
    # alpha for m=L/B=1 (flexible, centre) = 1.12 ; corner = 0.56 ; rigid ~ 0.93*centre
    assert g.influence_factor(1.0) == pytest.approx(1.122, rel=REL)
    assert g.influence_factor(1.0, position="corner") == pytest.approx(0.561, rel=REL)
    assert g.influence_factor(1.0, rigid=True) == pytest.approx(0.93 * 1.122, rel=REL)
    # m=2 (Das Table: alpha = 1.53)
    assert g.influence_factor(2.0) == pytest.approx(1.53, rel=REL)


# ---------------------------------------------------------------- stress increase
def test_stress_increase_2to1_and_boussinesq():
    # 2:1: dsigma = q B L / ((B+z)(L+z)) ; q=100, B=2, L=3, z=2 -> 600/(4*5) = 30
    assert g.stress_increase_2to1(100, 2, 3, 2) == pytest.approx(30.0)
    # Boussinesq corner, m=n=1 -> I = 0.1752 (Das Table 10.?) ; m=n=0.5 -> 0.0840
    assert g.boussinesq_I(1, 1) == pytest.approx(0.1752, rel=REL)
    assert g.boussinesq_I(0.5, 0.5) == pytest.approx(0.0840, rel=REL)
    # centre of 2x2 footing at z=1: 4 corners of 1x1 with z=1 -> 4*0.1752*q = 0.7008 q
    assert g.stress_increase_rect_center(100, 2, 2, 1) == pytest.approx(70.08, rel=REL)
    # at z >> B the footing acts as a point load Q = q B L: Boussinesq dsigma = 3 Q / (2 pi z^2)
    #   = 3*400/(2*pi*1600) = 0.11937 (2:1 gives Q/z^2 = 0.227, i.e. ~2x higher, as expected)
    assert g.stress_increase_rect_center(100, 2, 2, 40) == pytest.approx(0.11937, rel=REL)
    # large m,n: I -> 0.25 (corner of an infinite loaded area)
    assert g.boussinesq_I(50, 50) == pytest.approx(0.25, rel=REL)


# ---------------------------------------------------------------- aggregate piers
def test_aggregate_pier_stiffness_ratio_method():
    # Em=10 MPa, Ep=150 MPa (Rs=15), Ra=0.33
    # Ecomp = 0.33*150 + 0.67*10 = 49.5 + 6.7 = 56.2 MPa
    assert g.aggregate_pier_composite_modulus(10, 150, 0.33) == pytest.approx(56.2, rel=REL)
    # stress split (Lawton & Fox 1994): qp = q Rs/(Ra Rs - Ra + 1) = 200*15/5.62 = 533.8 ; qm = 35.6
    qp, qm = g.aggregate_pier_stress_split(200, 10, 150, 0.33)
    assert qp == pytest.approx(533.8, rel=REL)
    assert qm == pytest.approx(35.59, rel=REL)
    # equilibrium: Ra qp + (1-Ra) qm = q
    assert 0.33 * qp + 0.67 * qm == pytest.approx(200, rel=1e-6)
    # settlement, no stress spreading: upper zone = q * depth / Ecomp = 200*3/56200 = 0.010676 m
    r = g.aggregate_pier_settlement(q=200, B=2, Es_matrix=10000, Es_pier=150000,
                                    area_ratio=0.33, depth=3, spread=False)
    assert r["upper"] == pytest.approx(0.010676, rel=REL)
    assert r["lower"] == 0.0
    # with 2:1 spreading the upper-zone settlement is smaller; with a lower zone it grows
    r2 = g.aggregate_pier_settlement(200, 2, 10000, 150000, 0.33, 3, spread=True)
    assert 0 < r2["upper"] < r["upper"]
    r3 = g.aggregate_pier_settlement(200, 2, 10000, 150000, 0.33, 3, spread=True,
                                     Es_lower=10000, lower_thickness=4)
    assert r3["lower"] > 0 and r3["total"] == pytest.approx(r3["upper"] + r3["lower"])


# ---------------------------------------------------------------- compaction
def test_proctor_acceptance_and_field_helpers():
    # field dry density 118 pcf vs max 124 pcf -> 95.16 % ; spec 95 % -> pass
    r = g.proctor_acceptance(118, 124, spec_pct=95, w_field=13.0, w_opt=12.0, w_window=(-2, 2))
    assert r["pct"] == pytest.approx(95.16, rel=1e-3)
    assert r["density_ok"] and r["moisture_ok"] and r["ok"]
    # wet -> dry: 130 pcf at w=10% -> 118.18
    assert g.dry_density_from_wet(130, 10) == pytest.approx(118.18, rel=1e-3)
    # fails density
    assert not g.proctor_acceptance(115, 124, 95)["ok"]
    # fails moisture (w = +3 outside +-2 window)
    r = g.proctor_acceptance(120, 124, 95, w_field=15, w_opt=12, w_window=(-2, 2))
    assert r["density_ok"] and not r["moisture_ok"] and not r["ok"]
    # lift thickness: 8 in loose against 8 in max -> ok ; 12 -> not ok
    assert g.lift_thickness_ok(8, 8) and not g.lift_thickness_ok(12, 8)
    # frequency: 1 test per 500 cy, 2300 cy -> ceil(4.6)=5 ; minimum 1
    assert g.tests_required(2300, 500) == 5
    assert g.tests_required(10, 500) == 1
    # per lift per area: 1 per 5000 sf, 3 lifts of 12000 sf -> 3*ceil(2.4) = 9
    assert g.tests_required(12000, 5000, lifts=3) == 9


# ---------------------------------------------------------------- uplift / basal stability
def test_uplift_and_heave_checks():
    # Buoyancy: base 10x20 m, head 3 m above base: U = 9.81*3*200 = 5886 kN
    # resisting weight 8000 kN -> FS = 1.359
    r = g.uplift_check(area=200, weight=8000, head_above_base=3)
    assert r["uplift"] == pytest.approx(5886, rel=1e-3)
    assert r["FS"] == pytest.approx(1.359, rel=REL)
    assert r["ok"]  # FS_req default 1.1
    assert not g.uplift_check(200, 6000, 3, FS_req=1.1)["ok"]  # FS=1.019
    # Blow-in of an excavation base through a clay plug: FS = gamma_clay t / (gamma_w h)
    #   t=4 m, gamma=19, h=6 m piezometric head above clay base -> 76/58.86 = 1.291
    r = g.blowin_check(t_plug=4, gamma_plug=19, head_above_plug_base=6)
    assert r["FS"] == pytest.approx(1.291, rel=REL)
    # Basal heave (Skempton Nc): su=40, gamma=18, H=6, B=10, L=30
    #   Nc = 5(1+0.2 B/L)(1+0.2 H/B) = 5*1.0667*1.12 = 5.973 ; FS = 5.973*40/(18*6) = 2.212
    r = g.basal_heave_check(su=40, gamma=18, H=6, B=10, L=30)
    assert r["Nc"] == pytest.approx(5.973, rel=REL)
    assert r["FS"] == pytest.approx(2.212, rel=REL)
    # Nc capped at H/B = 2.5 ; surcharge adds to driving stress
    r2 = g.basal_heave_check(40, 18, 60, 10, 30, q=20)
    assert r2["Nc"] == pytest.approx(5 * (1 + 0.2 / 3) * 1.5, rel=1e-3)
    assert r2["FS"] == pytest.approx(r2["Nc"] * 40 / (18 * 60 + 20), rel=1e-6)


# ---------------------------------------------------------------- sheet pile
def test_rankine_and_cantilever_embedment():
    # Ka = tan^2(45 - 15) = 1/3 ; Kp = 3
    assert g.rankine_Ka(30) == pytest.approx(1 / 3)
    assert g.rankine_Kp(30) == pytest.approx(3.0)
    # Cantilever in sand, simplified free-earth (moments about toe, Kp/FS):
    # 0.5 gamma Ka (H+D)^3 = 0.5 gamma (Kp/FS) D^3  ->  D = H / ((Kp/(FS Ka))^(1/3) - 1)
    # H=4, phi=30, FS=1.5 : Kp/(FS Ka) = 2/(1/3) = 6 ; 6^(1/3) = 1.8171 ; D = 4/0.8171 = 4.895
    # design D = 1.2*4.895 = 5.874
    r = g.cantilever_sheetpile_embedment(H=4, phi_deg=30, gamma=18, FS_passive=1.5)
    assert r["D"] == pytest.approx(4.895, rel=REL)
    assert r["D_design"] == pytest.approx(5.874, rel=REL)
    assert r["Ka"] == pytest.approx(1 / 3) and r["Kp"] == pytest.approx(3.0)
    # surcharge increases required D; the balance residual is ~0 at the solved D
    r2 = g.cantilever_sheetpile_embedment(4, 30, 18, 1.5, q=10)
    assert r2["D"] > r["D"]
    # independent moment check at D: Ka*[gamma (H+D)^3/6 + q (H+D)^2/2] == (Kp/FS) gamma D^3/6
    D = r2["D"]
    lhs = (1 / 3) * (18 * (4 + D) ** 3 / 6 + 10 * (4 + D) ** 2 / 2)
    rhs = (3 / 1.5) * 18 * D ** 3 / 6
    assert lhs == pytest.approx(rhs, rel=1e-4)
