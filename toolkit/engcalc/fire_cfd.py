"""Fire / CFD review helpers (FDS-style): characteristic fire diameter and grid resolution, mesh sensitivity
(Richardson extrapolation / grid convergence index), LES resolution and steady-state convergence checks,
furnace test vs simulation comparison metrics, standard time-temperature curves (ASTM E119, ISO 834 / EN 1363-1,
hydrocarbon), NFPA 92 plume and smoke-layer equations and SFPE tenability thresholds.

Sources: McGrattan et al., *FDS User Guide* (NIST SP 1019, 6th ed.) §6.3.1; NUREG-1824 Vol. 7 (grid, metrics);
Roache (1998) / ASME V&V 20-2009 (GCI); Pope (2000) *Turbulent Flows* §13 (LES resolution); ASTM E119-22
App. X1; ISO 834-1 / EN 1363-1 §5.1; NFPA 92-2021 Ch. 5; SFPE Handbook 5th ed. Ch. 63 (Purser). SI units.
"""
from __future__ import annotations

import math
from typing import Sequence

__all__ = ["d_star_m", "grid_resolution", "recommended_cell_size_m", "mesh_sensitivity", "pope_resolution",
           "residual_convergence", "monitor_stability", "astm_e119_C", "astm_e119_F", "iso_834_C", "en_1363_C",
           "hydrocarbon_curve_C", "rmse", "peak_and_time", "compare_curves", "plume_mass_flow",
           "smoke_layer_height_m", "TENABILITY_LIMITS", "tenability_check", "fed_co"]


# --- grid ---------------------------------------------------------------------------------------
def d_star_m(Q_kW: float, rho_kg_m3: float = 1.204, cp_kJ_kgK: float = 1.005, T_inf_K: float = 293.0,
             g: float = 9.81) -> float:
    """Characteristic fire diameter D* = (Q / (rho_inf cp T_inf sqrt(g)))^(2/5) (FDS User Guide §6.3.1,
    eq. 6.1; Q in kW). 1 MW at 20 C -> 0.96 m; 5 MW -> 1.83 m."""
    return (Q_kW / (rho_kg_m3 * cp_kJ_kgK * T_inf_K * math.sqrt(g))) ** 0.4


def grid_resolution(Q_kW: float, dx_m: float, **kw) -> dict:
    """D*/dx with the NUREG-1824 Vol. 7 / FDS User Guide guidance: 4-16 cells per D* is the validated range;
    < 4 coarse, 4-10 moderate, 10-16 fine, > 16 very fine (diminishing returns, LES cost ~ dx^-4)."""
    ds = d_star_m(Q_kW, **kw)
    n = ds / dx_m
    rating = "coarse" if n < 4 else "moderate" if n < 10 else "fine" if n <= 16 else "very_fine"
    return {"D_star_m": ds, "dx_m": dx_m, "cells_per_D_star": n, "rating": rating, "ok": 4 <= n <= 16}


def recommended_cell_size_m(Q_kW: float, **kw) -> dict:
    """Cell sizes (m) giving 4, 10 and 16 cells per D* (coarse / recommended / fine) for a heat release rate."""
    ds = d_star_m(Q_kW, **kw)
    return {"D_star_m": ds, "dx_4": ds / 4, "dx_10": ds / 10, "dx_16": ds / 16}


def mesh_sensitivity(results: Sequence[tuple[float, float]], Fs: float = 1.25, p_assumed: float = 2.0) -> dict:
    """Grid convergence index (Roache 1998; ASME V&V 20-2009 §2-4) from (dx, value) pairs, finest first after
    sorting. Three grids with constant refinement ratio r: observed order p = ln((f3 - f2)/(f2 - f1)) / ln r,
    Richardson extrapolate f_exact = f1 + (f1 - f2)/(r^p - 1), GCI_fine = Fs |e21| / (r^p - 1) with
    e21 = (f2 - f1)/f1, asymptotic_ratio = GCI_23 / (r^p GCI_12) (~1 when in the asymptotic range). Two grids:
    p is assumed (2 for second-order FDS)."""
    pts = sorted((float(dx), float(v)) for dx, v in results)
    if len(pts) < 2:
        raise ValueError("need at least two grids")
    (h1, f1), (h2, f2) = pts[0], pts[1]
    r = h2 / h1
    if len(pts) >= 3:
        h3, f3 = pts[2]
        if abs(f2 - f1) < 1e-15:
            p = p_assumed
        else:
            p = math.log(abs((f3 - f2) / (f2 - f1))) / math.log(r)
    else:
        p = p_assumed
    rp = r**p - 1.0
    e21 = (f2 - f1) / f1 if f1 else math.nan
    out = {"order_p": p, "refinement_ratio": r, "extrapolated": f1 + (f1 - f2) / rp, "GCI_fine_pct": Fs * abs(e21) / rp * 100.0}
    if len(pts) >= 3:
        e32 = (f3 - f2) / f2 if f2 else math.nan
        out["GCI_medium_pct"] = Fs * abs(e32) / rp * 100.0
        out["asymptotic_ratio"] = out["GCI_medium_pct"] / (r**p * out["GCI_fine_pct"]) if out["GCI_fine_pct"] else math.nan
    return out


def pope_resolution(resolved_tke: float, total_tke: float, min_fraction: float = 0.8) -> dict:
    """LES resolution per Pope (2000) §13.2 / Celik et al. (2005): resolved turbulent kinetic energy fraction
    M = k_resolved / k_total >= 0.8 for a well-resolved LES (FDS reports this as the "measure of turbulence
    resolution", MTR, via ``&DUMP ... TURB_RES``)."""
    frac = resolved_tke / total_tke if total_tke else math.nan
    return {"resolved_fraction": frac, "ok": frac >= min_fraction, "limit": min_fraction}


# --- convergence --------------------------------------------------------------------------------
def residual_convergence(residuals: dict[str, Sequence[float]], thresholds: dict[str, float] | float = 1e-4,
                         min_decades: float = 3.0) -> dict:
    """Steady-state RANS convergence: final scaled residual below its threshold (typ. 1e-4 continuity/momentum,
    1e-6 energy; ANSYS Fluent / Star-CCM+ user guides) and drop of >= ``min_decades`` orders from the start.
    Returns per-variable {final, decades, ok} and all_ok."""
    out = {}
    for name, series in residuals.items():
        thr = thresholds.get(name, 1e-4) if isinstance(thresholds, dict) else thresholds
        s = [float(x) for x in series]
        dec = math.log10(s[0] / s[-1]) if s[0] > 0 and s[-1] > 0 else math.inf
        out[name] = {"final": s[-1], "threshold": thr, "decades": dec, "ok": s[-1] <= thr and dec >= min_decades}
    out["all_ok"] = all(v["ok"] for k, v in out.items() if k != "all_ok")
    return out


def monitor_stability(series: Sequence[float], window: int = 100, tol_pct: float = 1.0) -> dict:
    """Monitor-point stability: over the last ``window`` iterations the range (max - min) relative to the mean
    is <= tol_pct and the linear trend over the window is <= tol_pct (no drift). Standard practice for judging a
    converged steady solution from point monitors (ASME V&V 20; Fluent/CCM+ best practice)."""
    s = [float(x) for x in series][-window:]
    if len(s) < 2:
        raise ValueError("series shorter than 2")
    mean = sum(s) / len(s)
    n = len(s)
    xbar = (n - 1) / 2
    slope = sum((i - xbar) * (y - mean) for i, y in enumerate(s)) / sum((i - xbar) ** 2 for i in range(n))
    rng_pct = (max(s) - min(s)) / abs(mean) * 100 if mean else math.inf
    drift_pct = abs(slope * (n - 1)) / abs(mean) * 100 if mean else math.inf
    return {"mean": mean, "range_pct": rng_pct, "drift_pct": drift_pct, "ok": rng_pct <= tol_pct and drift_pct <= tol_pct}


# --- furnace curves ---------------------------------------------------------------------------------
def astm_e119_C(t_min: float, T0_C: float = 20.0) -> float:
    """ASTM E119 standard time-temperature curve, App. X1 eq. X1.1: T = T0 + 750 (1 - exp(-3.79553 sqrt(th)))
    + 170.41 sqrt(th), th in hours, T in C. 60 min -> 924 C (table value 927 C / 1700 F)."""
    th = t_min / 60.0
    return T0_C + 750.0 * (1.0 - math.exp(-3.79553 * math.sqrt(th))) + 170.41 * math.sqrt(th)


def astm_e119_F(t_min: float, T0_F: float = 68.0) -> float:
    """ASTM E119 curve in F (App. X1 eq. X1.2: T0 + 1350 (1 - exp(-3.79553 sqrt(th))) + 306.74 sqrt(th))."""
    th = t_min / 60.0
    return T0_F + 1350.0 * (1.0 - math.exp(-3.79553 * math.sqrt(th))) + 306.74 * math.sqrt(th)


def iso_834_C(t_min: float, T0_C: float = 20.0) -> float:
    """ISO 834-1 / EN 1363-1 §5.1.1 standard (cellulosic) curve: T = T0 + 345 log10(8 t + 1), t in minutes.
    30 min -> 842 C, 60 min -> 945 C."""
    return T0_C + 345.0 * math.log10(8.0 * t_min + 1.0)


def en_1363_C(t_min: float, T0_C: float = 20.0) -> float:
    """EN 1363-1:2020 standard temperature/time curve (identical to ISO 834)."""
    return iso_834_C(t_min, T0_C)


def hydrocarbon_curve_C(t_min: float, T0_C: float = 20.0) -> float:
    """EN 1363-2 / Eurocode 1 EN 1991-1-2 §3.2.3 hydrocarbon curve:
    T = T0 + 1080 (1 - 0.325 e^(-0.167 t) - 0.675 e^(-2.5 t)), t in minutes."""
    return T0_C + 1080.0 * (1.0 - 0.325 * math.exp(-0.167 * t_min) - 0.675 * math.exp(-2.5 * t_min))


# --- comparison metrics ---------------------------------------------------------------------------
def rmse(a: Sequence[float], b: Sequence[float]) -> float:
    """Root-mean-square error between two equal-length series."""
    if len(a) != len(b) or not a:
        raise ValueError("series must be equal length and non-empty")
    return math.sqrt(sum((float(x) - float(y)) ** 2 for x, y in zip(a, b)) / len(a))


def peak_and_time(t: Sequence[float], y: Sequence[float]) -> dict:
    """Peak value and the time at which it first occurs."""
    i = max(range(len(y)), key=lambda k: y[k])
    return {"peak": y[i], "t_peak": t[i]}


def _interp(t: Sequence[float], y: Sequence[float], x: float) -> float:
    if x <= t[0]:
        return float(y[0])
    for t0, t1, y0, y1 in zip(t, t[1:], y, y[1:]):
        if t0 <= x <= t1:
            return y0 + (y1 - y0) * (x - t0) / (t1 - t0) if t1 > t0 else float(y1)
    return float(y[-1])


def compare_curves(t_ref: Sequence[float], y_ref: Sequence[float], t_sim: Sequence[float], y_sim: Sequence[float]) -> dict:
    """Furnace-test vs simulation metrics (NUREG-1824 Vol. 7 §2.3; ASTM E1355): the simulation is interpolated
    onto the reference times. Returns rmse, nrmse (rmse / reference peak), bias (mean sim - ref),
    peak_relative_error (sim peak - ref peak)/ref peak, time_to_peak_error_s, and the two peaks."""
    sim_on_ref = [_interp(list(t_sim), list(y_sim), x) for x in t_ref]
    e = rmse(list(y_ref), sim_on_ref)
    pr, ps = peak_and_time(t_ref, y_ref), peak_and_time(t_sim, y_sim)
    return {"rmse": e, "nrmse": e / pr["peak"] if pr["peak"] else math.nan,
            "bias": sum(s - r for s, r in zip(sim_on_ref, y_ref)) / len(y_ref),
            "peak_relative_error": (ps["peak"] - pr["peak"]) / pr["peak"] if pr["peak"] else math.nan,
            "time_to_peak_error_s": ps["t_peak"] - pr["t_peak"], "peak_ref": pr, "peak_sim": ps}


# --- NFPA 92 plume and smoke layer -----------------------------------------------------------------
def plume_mass_flow(Qc_kW: float, z_m: float, T_amb_C: float = 20.0, cp_kJ_kgK: float = 1.0) -> dict:
    """Axisymmetric plume mass flow (NFPA 92-2021 eqs. 5.5.1.1a/b, Heskestad): limiting elevation
    z_l = 0.166 Qc^(2/5); above the flame m = 0.071 Qc^(1/3) z^(5/3) + 0.0018 Qc; below it m = 0.0056 Qc z / z_l
    (kg/s, Qc convective HRR in kW, z above fuel surface in m). Layer temperature T = T_amb + Qc/(m cp)
    (eq. 5.5.5, adiabatic) and exhaust volume V = m / rho with rho = 353 / T(K)."""
    zl = 0.166 * Qc_kW**0.4
    m = 0.071 * Qc_kW ** (1 / 3) * z_m ** (5 / 3) + 0.0018 * Qc_kW if z_m > zl else 0.0056 * Qc_kW * z_m / zl
    T = T_amb_C + Qc_kW / (m * cp_kJ_kgK)
    rho = 353.0 / (T + 273.15)
    return {"m_kg_s": m, "z_l_m": zl, "T_layer_C": T, "rho_kg_m3": rho, "V_exhaust_m3_s": m / rho, "above_flame": z_m > zl}


def smoke_layer_height_m(Q_kW: float, t_s: float, H_m: float, A_m2: float) -> float:
    """Smoke layer interface height for a steady fire with no exhaust, NFPA 92-2021 eq. 5.4.2.1a (SI):
    z/H = 0.67 - 0.28 ln[(t Q^(1/3) / H^(4/3)) / (A/H^2)], valid for 0.9 <= A/H^2 <= 14 and z/H >= 0.2
    (result clamped to [0, H])."""
    x = (t_s * Q_kW ** (1 / 3) / H_m ** (4 / 3)) / (A_m2 / H_m**2)
    return min(max((0.67 - 0.28 * math.log(x)) * H_m, 0.0), H_m)


# --- tenability -------------------------------------------------------------------------------------
# SFPE Handbook 5th ed. Ch. 63 (Purser); NFPA 92-2021 §4.5.2 (layer >= 6 ft / 1.83 m above walking surface);
# NFPA 130-2023 A.7.2 (visibility 10 m unfamiliar / 4 m familiar; 60 C air; CO limits by exposure time).
TENABILITY_LIMITS = {"temperature_C": 60.0, "visibility_m": 10.0, "CO_ppm": 1200.0, "layer_height_m": 1.83,
                     "radiant_kW_m2": 2.5}


def tenability_check(temp_C: float | None = None, visibility_m: float | None = None, CO_ppm: float | None = None,
                     layer_height_m: float | None = None, radiant_kW_m2: float | None = None,
                     limits: dict | None = None) -> dict:
    """Compare conditions at head height (1.8 m) against tenability limits (TENABILITY_LIMITS, override via
    ``limits``): temperature <= 60 C, visibility >= 10 m, CO <= 1200 ppm (short exposure), smoke layer >= 1.83 m
    above the walking surface (NFPA 92 §4.5.2), radiant flux <= 2.5 kW/m2 (SFPE). None = not assessed."""
    lim = {**TENABILITY_LIMITS, **(limits or {})}
    failed = []
    if temp_C is not None and temp_C > lim["temperature_C"]:
        failed.append("temperature")
    if visibility_m is not None and visibility_m < lim["visibility_m"]:
        failed.append("visibility")
    if CO_ppm is not None and CO_ppm > lim["CO_ppm"]:
        failed.append("CO")
    if layer_height_m is not None and layer_height_m < lim["layer_height_m"]:
        failed.append("layer_height")
    if radiant_kW_m2 is not None and radiant_kW_m2 > lim["radiant_kW_m2"]:
        failed.append("radiant")
    return {"ok": not failed, "failed": failed, "limits": lim}


def fed_co(CO_ppm: float, minutes: float, RMV_L_min: float = 25.0, COHb_incapacitation_pct: float = 30.0) -> float:
    """Fractional effective dose for CO (Purser, SFPE Handbook 5th ed. Ch. 63 eq. 63.14, Stewart equation):
    FED = 3.317e-5 x CO^1.036 x RMV x t / D, with RMV 25 L/min (light activity) and D = 30 % COHb for
    incapacitation. 1000 ppm for 30 min -> FED ~ 1.06 (incapacitation)."""
    return 3.317e-5 * CO_ppm**1.036 * RMV_L_min * minutes / COHb_incapacitation_pct
