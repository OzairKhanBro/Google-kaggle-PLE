"""Hand-checked tests for toolkit.engcalc.fire_cfd (FDS review helpers, furnace curves, tenability)."""
import math

import pytest

from toolkit.engcalc import fire_cfd as f


def test_characteristic_fire_diameter_1MW():
    # D* = (Q / (rho cp T sqrt(g)))^(2/5) = (1000 / 1110.5)^0.4 = 0.959 m (McGrattan, FDS User Guide s.6.3.1)
    assert f.d_star_m(1000) == pytest.approx(0.959, abs=0.005)
    assert f.d_star_m(5000) == pytest.approx(1.83, abs=0.02)


def test_grid_resolution_classes():
    r = f.grid_resolution(1000, dx_m=0.10)
    assert r["D_star_m"] == pytest.approx(0.959, abs=0.005)
    assert r["cells_per_D_star"] == pytest.approx(9.59, abs=0.05)
    assert r["rating"] == "moderate"
    assert f.grid_resolution(1000, 0.30)["rating"] == "coarse"
    assert f.grid_resolution(1000, 0.08)["rating"] == "fine"
    assert f.grid_resolution(1000, 0.04)["rating"] == "very_fine"
    rec = f.recommended_cell_size_m(1000)
    assert rec["dx_4"] == pytest.approx(0.959 / 4, abs=0.002)
    assert rec["dx_16"] == pytest.approx(0.959 / 16, abs=0.001)


def test_grid_convergence_index():
    # r = 2, f = 1.0, 1.1, 1.3 (fine -> coarse): p = ln(0.2/0.1)/ln 2 = 1; extrapolated 0.9; GCI_fine = 1.25 0.1 / 1 = 12.5 %
    g = f.mesh_sensitivity([(0.05, 1.0), (0.10, 1.1), (0.20, 1.3)])
    assert g["order_p"] == pytest.approx(1.0)
    assert g["extrapolated"] == pytest.approx(0.9)
    assert g["GCI_fine_pct"] == pytest.approx(12.5)
    assert g["GCI_medium_pct"] == pytest.approx(1.25 * (0.2 / 1.1) * 100)
    # The medium and fine GCIs normalize against 1.1 and 1.0, respectively.
    assert g["asymptotic_ratio"] == pytest.approx(1.0 / 1.1)
    two = f.mesh_sensitivity([(0.05, 1.0), (0.10, 1.1)])
    assert two["GCI_fine_pct"] == pytest.approx(1.25 * 0.1 / (2**2 - 1) * 100)   # assumed p = 2


def test_les_resolution_criteria():
    assert f.pope_resolution(resolved_tke=0.85, total_tke=1.0)["ok"]
    assert not f.pope_resolution(0.6, 1.0)["ok"]


def test_convergence_checks():
    res = {"continuity": [1e-2, 1e-3, 1e-4, 1e-5], "energy": [1e-2, 1e-3, 1e-4, 2e-4]}
    out = f.residual_convergence(res, thresholds={"continuity": 1e-4, "energy": 1e-5})
    assert out["continuity"]["ok"] and not out["energy"]["ok"]
    assert not out["all_ok"]
    flat = [100 + 0.1 * math.sin(i) for i in range(200)]
    assert f.monitor_stability(flat, window=50, tol_pct=1.0)["ok"]
    assert not f.monitor_stability([i * 1.0 for i in range(200)], window=50, tol_pct=1.0)["ok"]


def test_furnace_curves():
    assert f.astm_e119_C(60) == pytest.approx(927, rel=0.01)
    assert f.astm_e119_F(60) == pytest.approx(1700, rel=0.01)
    assert f.astm_e119_C(0) == pytest.approx(20)
    assert f.iso_834_C(60) == pytest.approx(945.3, abs=0.2)
    assert f.iso_834_C(30) == pytest.approx(841.8, abs=0.2)
    assert f.en_1363_C(60) == pytest.approx(945.3, abs=0.2)
    assert f.hydrocarbon_curve_C(60) == pytest.approx(20 + 1080 * (1 - 0.325 * math.exp(-10.02) - 0.675 * math.exp(-150)), abs=0.1)


def test_comparison_metrics():
    assert f.rmse([1, 2, 3], [1, 2, 5]) == pytest.approx(math.sqrt(4 / 3))
    pk = f.peak_and_time([0, 1, 2, 3], [0, 5, 8, 3])
    assert pk == {"peak": 8, "t_peak": 2}
    c = f.compare_curves(t_ref=[0, 1, 2, 3], y_ref=[0, 5, 8, 3], t_sim=[0, 0.5, 1, 1.5, 2, 2.5, 3], y_sim=[0, 2, 4, 6, 9, 6, 3])
    assert c["rmse"] == pytest.approx(math.sqrt((0 + 1 + 1 + 0) / 4))
    assert c["peak_relative_error"] == pytest.approx((9 - 8) / 8)
    assert c["time_to_peak_error_s"] == pytest.approx(0.0)
    assert c["bias"] == pytest.approx((0 - 1 + 1 + 0) / 4)
    assert c["nrmse"] == pytest.approx(c["rmse"] / 8)


def test_heskestad_plume_nfpa92():
    # Qc = 700 kW, z = 5 m: zl = 0.166 Qc^0.4 = 2.28 m; m = 0.071 Qc^(1/3) z^(5/3) + 0.0018 Qc = 10.48 kg/s
    p = f.plume_mass_flow(Qc_kW=700, z_m=5)
    assert p["z_l_m"] == pytest.approx(0.166 * 700**0.4, rel=1e-6)
    assert p["m_kg_s"] == pytest.approx(0.071 * 700 ** (1 / 3) * 5 ** (5 / 3) + 0.0018 * 700, rel=1e-6)
    assert p["m_kg_s"] == pytest.approx(10.48, abs=0.02)
    assert p["T_layer_C"] == pytest.approx(20 + 700 / (p["m_kg_s"] * 1.0), rel=1e-3)
    assert p["V_exhaust_m3_s"] == pytest.approx(p["m_kg_s"] / (353 / (p["T_layer_C"] + 273.15)), rel=1e-6)
    low = f.plume_mass_flow(700, z_m=1.0)       # below flame height -> eq. 5.5.1.1b
    assert low["m_kg_s"] == pytest.approx(0.0056 * 700 * 1.0 / low["z_l_m"], rel=1e-6)


def test_smoke_layer_height_nfpa92():
    # z/H = 0.67 - 0.28 ln[(t Q^(1/3) / H^(4/3)) / (A/H^2)]; H 10, A 1000, Q 1000 kW, t 100 s -> 0.240 -> 2.40 m
    z = f.smoke_layer_height_m(Q_kW=1000, t_s=100, H_m=10, A_m2=1000)
    assert z == pytest.approx(2.40, abs=0.01)


def test_tenability():
    t = f.tenability_check(temp_C=50, visibility_m=12, CO_ppm=500, layer_height_m=2.0)
    assert t["ok"]
    t2 = f.tenability_check(temp_C=70, visibility_m=12, CO_ppm=500, layer_height_m=2.0)
    assert not t2["ok"] and "temperature" in t2["failed"]
    t3 = f.tenability_check(temp_C=50, visibility_m=5, CO_ppm=500, layer_height_m=1.5)
    assert set(t3["failed"]) == {"visibility", "layer_height"}
    # Purser FED for CO: 1000 ppm for 30 min at RMV 25 L/min ~ 1.06
    assert f.fed_co(CO_ppm=1000, minutes=30) == pytest.approx(1.06, abs=0.03)
    assert f.fed_co(500, 10) < 0.2
