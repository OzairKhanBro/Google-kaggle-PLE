"""Heat-rejection helpers: cooling tower duty (Merkel / CTI ATC-105 Chebyshev integration), selection from a
manufacturer performance table (approach vs wet bulb vs range), fan and pump energy, water use and drift, plume
check, dry / adiabatic cooler comparison, condenser-water reset, chiller kW/ton vs entering condenser water
temperature, and an annual bin simulation driven by caller-supplied TMY-style bins.

Sources: ASHRAE Handbook-HVAC Systems & Equipment (2020) Ch. 40 (cooling towers) and Ch. 44 (pumps); CTI
ATC-105; ASHRAE 90.1-2022 §6.5.5; ASHRAE Handbook-HVAC Applications Ch. 48 (water treatment).
US customary units (gpm, F, hp, kW).
"""
from __future__ import annotations

import math
from typing import Callable, Sequence

from . import mechanical as _m

__all__ = ["merkel_kav_l", "tower_capacity_gpm", "select_tower", "tower_fan_energy", "drift_gpm",
           "annual_water_use", "plume_potential", "compare_heat_rejection", "condenser_water_setpoint_F",
           "chiller_kw_per_ton", "chiller_cop", "annual_simulation"]

HP_TO_KW = _m.HP_TO_KW


# --- Merkel ---------------------------------------------------------------------------------------
def _h_sat(T_F: float) -> float:
    return _m.psychro_state(T_F, RH=1.0)["h_btu_lb"]


def merkel_kav_l(T_hot_F: float, T_cold_F: float, T_wb_F: float, L_G: float, n_steps: int | None = None) -> float:
    """Required tower characteristic KaV/L = integral cp dT / (hs - ha) from cold to hot water temperature
    (Merkel equation, ASHRAE HVAC Systems Ch. 40 eq. 2; CTI ATC-105). Air enthalpy rises along the operating
    line ha = ha_in + (L/G) cp (T - T_cold); hs is saturated air enthalpy at the water temperature. The default is
    the CTI four-point Chebyshev evaluation at 0.1, 0.4, 0.6, 0.9 of the range; ``n_steps`` switches to a
    trapezoidal integration for checking. Larger L/G or wet bulb -> larger KaV/L (harder duty)."""
    rng = T_hot_F - T_cold_F
    if rng <= 0 or T_cold_F <= T_wb_F:
        raise ValueError("need T_hot > T_cold > T_wb")
    h_in = _h_sat(T_wb_F)
    cp = 1.0

    def dh(T):
        return _h_sat(T) - (h_in + L_G * cp * (T - T_cold_F))

    if n_steps is None:
        return rng / 4.0 * sum(1.0 / dh(T_cold_F + f * rng) for f in (0.1, 0.4, 0.6, 0.9))
    xs = [T_cold_F + rng * i / n_steps for i in range(n_steps + 1)]
    ys = [1.0 / dh(x) for x in xs]
    return sum((ys[i] + ys[i + 1]) / 2 * (xs[i + 1] - xs[i]) for i in range(n_steps))


# --- selection from a performance table -----------------------------------------------------------
def tower_capacity_gpm(model: dict, T_wb_F: float, range_F: float, approach_F: float) -> float:
    """Capacity per cell (gpm) interpolated from a manufacturer rating table ``model["rating"]`` =
    [{wb_F, range_F, approach_F, gpm}, ...]: nearest tabulated range, then linear in approach at each tabulated
    wet bulb, then linear in wet bulb (clamped at the table edges). Mirrors a CTI STD-201 certified selection
    chart; the nominal point is 95/85 F at 78 F wb (range 10, approach 7)."""
    rows = model["rating"]
    ranges = sorted({r["range_F"] for r in rows})
    rng = min(ranges, key=lambda r: abs(r - range_F))
    rows = [r for r in rows if r["range_F"] == rng]
    wbs = sorted({r["wb_F"] for r in rows})

    def cap_at_wb(wb):
        pts = sorted((r["approach_F"], r["gpm"]) for r in rows if r["wb_F"] == wb)
        a = min(max(approach_F, pts[0][0]), pts[-1][0])
        for (a0, g0), (a1, g1) in zip(pts, pts[1:]):
            if a0 <= a <= a1:
                return g0 + (g1 - g0) * (a - a0) / (a1 - a0)
        return pts[-1][1]

    wb = min(max(T_wb_F, wbs[0]), wbs[-1])
    for w0, w1 in zip(wbs, wbs[1:]):
        if w0 <= wb <= w1:
            return cap_at_wb(w0) + (cap_at_wb(w1) - cap_at_wb(w0)) * (wb - w0) / (w1 - w0)
    return cap_at_wb(wbs[0])


def select_tower(catalog: Sequence[dict], gpm: float, T_in_F: float, T_out_F: float, T_wb_F: float,
                 max_utilization: float = 1.0) -> dict:
    """Select the smallest tower (by fan hp x cells) whose table capacity at the design wet bulb, range and approach
    covers ``gpm`` within ``max_utilization`` (ASHRAE HVAC Systems Ch. 40 "tower selection"). Each catalog entry:
    model, cells, fan_hp (per cell), rating table. Returns range_F, approach_F, candidates with utilization and
    cells_needed, and ``selected``."""
    ra = _m.cooling_tower_range_approach(T_in_F, T_out_F, T_wb_F)
    cands = []
    for mdl in catalog:
        cap = tower_capacity_gpm(mdl, T_wb_F, ra["range_F"], ra["approach_F"]) * mdl.get("cells", 1)
        util = gpm / cap
        cands.append({**mdl, "capacity_gpm": cap, "utilization": util, "ok": util <= max_utilization,
                      "cells_needed": math.ceil(gpm / (cap / mdl.get("cells", 1)) / max_utilization),
                      "fan_hp_total": mdl["fan_hp"] * mdl.get("cells", 1)})
    ok = [c for c in cands if c["ok"]]
    sel = min(ok, key=lambda c: (c["fan_hp_total"], -c["utilization"])) if ok else None
    return {**ra, "gpm": gpm, "candidates": cands, "selected": sel}


# --- fan / pump energy, water ---------------------------------------------------------------------
def tower_fan_energy(fan_bhp: float, bins: Sequence[tuple[float, float]], control: str = "vfd",
                     motor_eff: float = 0.90, min_speed: float = 0.0) -> dict:
    """Tower fan kWh over (airflow_fraction, hours) bins. VFD: power ~ fraction^3 (fan laws, ASHRAE HVAC Systems
    Ch. 21), floored at ``min_speed``; two_speed: half-speed (1/8 power) up to 0.5 airflow, else full; single_speed:
    on/off cycling, average power = fraction x full. Full-load input kW = bhp x 0.7457 / motor_eff (ASHRAE 90.1
    §6.5.5.2 requires VFD or two-speed on tower fans >= 5 hp)."""
    full = fan_bhp * HP_TO_KW / motor_eff
    kWh = 0.0
    for frac, hours in bins:
        f = min(max(frac, 0.0), 1.0)
        if control == "vfd":
            p = max(f, min_speed) ** 3
        elif control == "two_speed":
            p = 0.125 if f <= 0.5 else 1.0
        elif control == "single_speed":
            p = f
        else:
            raise ValueError("control must be vfd, two_speed or single_speed")
        kWh += full * p * hours
    return {"kWh": kWh, "full_load_kW": full, "control": control}


def drift_gpm(gpm: float, drift_pct: float = 0.002) -> float:
    """Drift loss (gpm) = circulation x drift % / 100 (CTI / ASHRAE HVAC Systems Ch. 40: 0.001-0.005 % with
    modern eliminators; older towers 0.02-0.2 %)."""
    return gpm * drift_pct / 100.0


def annual_water_use(gpm: float, cycles: float, bins: Sequence[tuple[float, float]], drift_pct: float = 0.002) -> dict:
    """Makeup, evaporation, blowdown and drift (gal) summed over (range_F, hours) bins at constant circulation
    using :func:`mechanical.cooling_tower_makeup` (ASHRAE HVAC Applications Ch. 48 water balance)."""
    tot = {"evaporation_gal": 0.0, "drift_gal": 0.0, "blowdown_gal": 0.0, "makeup_gal": 0.0}
    for rng, hours in bins:
        m = _m.cooling_tower_makeup(gpm, rng, cycles, drift_pct=drift_pct)
        for k in tot:
            tot[k] += m[k.replace("_gal", "_gpm")] * 60.0 * hours
    tot["hours"] = sum(h for _, h in bins)
    return tot


def plume_potential(T_exhaust_F: float, T_amb_F: float, RH_amb: float, RH_exhaust: float = 1.0,
                    P_psia: float = 14.696) -> dict:
    """Visible-plume check: tower exhaust (saturated, at roughly the leaving-water temperature) mixes with
    ambient air along a straight line on the psychrometric chart; a plume forms where that line lies above the
    saturation curve (ASHRAE HVAC Systems Ch. 40 "plume abatement"; Marley "Cooling Tower Fundamentals" Ch. 2).
    Samples the mixing line at 5 % steps and reports the maximum supersaturation ratio W_mix / W_sat(T_mix)."""
    ex = _m.psychro_state(T_exhaust_F, RH=RH_exhaust, P_psia=P_psia)
    am = _m.psychro_state(T_amb_F, RH=RH_amb, P_psia=P_psia)
    worst = 0.0
    for i in range(1, 20):
        x = i / 20.0
        h = x * ex["h_btu_lb"] + (1 - x) * am["h_btu_lb"]
        W = x * ex["W"] + (1 - x) * am["W"]
        T = (h - 1061.0 * W) / (0.240 + 0.444 * W)        # from h = 0.240 T + W (1061 + 0.444 T)
        Wsat = _m.psychro_state(T, RH=1.0, P_psia=P_psia)["W"]
        worst = max(worst, W / Wsat)
    return {"visible_plume": worst > 1.0, "max_saturation_ratio": worst}


def compare_heat_rejection(T_db_F: float, T_wb_F: float, dry_approach_F: float = 15.0, adiabatic_approach_F: float = 10.0,
                           pad_eff: float = 0.85, tower_approach_F: float = 7.0, tower_fan_kW_per_ton: float = 0.03,
                           dry_fan_kW_per_ton: float = 0.12, adiabatic_fan_kW_per_ton: float = 0.08) -> dict:
    """Leaving-fluid temperatures of a dry cooler (dry-bulb + approach), an adiabatic cooler (pre-cooled air
    T_db - eff (T_db - T_wb), then approach; ASHRAE HVAC Systems Ch. 41 evaporative air coolers) and an open
    cooling tower (wet-bulb + approach), with indicative fan energy and water use (none / only while pads are
    wet / evaporation + blowdown). Fan kW/ton defaults are typical catalogue orders of magnitude; override."""
    adi_air = T_db_F - pad_eff * (T_db_F - T_wb_F)
    return {"dry_cooler": {"leaving_fluid_F": T_db_F + dry_approach_F, "fan_kW_per_ton": dry_fan_kW_per_ton, "water_use": "none"},
            "adiabatic_cooler": {"entering_air_F": adi_air, "leaving_fluid_F": adi_air + adiabatic_approach_F,
                                 "fan_kW_per_ton": adiabatic_fan_kW_per_ton, "water_use": "pads wetted above switch-over dry bulb"},
            "cooling_tower": {"leaving_fluid_F": T_wb_F + tower_approach_F, "fan_kW_per_ton": tower_fan_kW_per_ton,
                              "water_use": "evaporation + drift + blowdown"}}


# --- condenser water reset and chiller curves -----------------------------------------------------
def condenser_water_setpoint_F(T_wb_F: float, approach_F: float = 7.0, min_F: float = 65.0, max_F: float = 85.0) -> float:
    """Condenser-water supply setpoint reset = clamp(T_wb + approach, min, max) (ASHRAE 90.1-2022 §6.5.5.4 requires
    wet-bulb reset on towers; floor per chiller minimum ECWT, typ. 55-65 F)."""
    return min(max(T_wb_F + approach_F, min_F), max_F)


def chiller_kw_per_ton(ecwt_F: float, plr: float = 1.0, base_kw_per_ton: float = 0.60, ecwt_ref_F: float = 85.0,
                       pct_per_F: float = 1.5, plr_multiplier: Callable[[float], float] | None = None) -> float:
    """Water-cooled chiller kW/ton vs entering condenser water temperature and part load:
    base x (1 + pct_per_F/100 x (ECWT - ref)) x m(PLR). The 1-2 %/F ECWT sensitivity is the usual rule from
    AHRI 550/590 rating data (ASHRAE HVAC Systems Ch. 43); the default part-load multiplier
    m = 1 + 0.4 (1 - PLR)^2 approximates a constant-speed centrifugal (pass a callable for catalogue curves)."""
    m = plr_multiplier(plr) if plr_multiplier else 1.0 + 0.4 * (1.0 - plr) ** 2
    return base_kw_per_ton * (1.0 + pct_per_F / 100.0 * (ecwt_F - ecwt_ref_F)) * m


def chiller_cop(kw_per_ton: float) -> float:
    """COP = 3.517 / (kW/ton) (1 ton = 3.517 kW)."""
    return 3.517 / kw_per_ton


# --- annual bin simulation --------------------------------------------------------------------------
def annual_simulation(bins: Sequence[dict], plant: dict) -> dict:
    """Annual chiller, tower fan and condenser pump kWh and makeup water from TMY-style bins
    [{T_db_F, T_wb_F, hours, tons}, ...] (ASHRAE 90.1 App. G / ASHRAE HVAC Applications Ch. 42 bin method).

    ``plant``: design_tons, cw_gpm_per_ton (3.0), cw_pump_head_ft, pump_eff, motor_eff, tower_fan_bhp (full),
    fan_control (vfd | two_speed | single_speed), approach_F, cw_min_F, cw_max_F, cycles, drift_pct, chiller
    base_kw_per_ton / pct_per_F / plr_multiplier (see :func:`chiller_kw_per_ton`). Per bin: ECWT = wet-bulb
    reset setpoint, kW/ton at ECWT and PLR, constant-speed CW pump, tower fan airflow fraction = tons/design
    (fan speed modulated to hold the setpoint), makeup from the condenser range (15,000 Btu/h per ton)."""
    design = float(plant["design_tons"])
    gpm = design * float(plant.get("cw_gpm_per_ton", 3.0))
    pump_kW = _m.pump_power(gpm, float(plant["cw_pump_head_ft"]), float(plant.get("pump_eff", 0.75)),
                            motor_eff=float(plant.get("motor_eff", 0.92)))["input_kW"]
    out = {"chiller_kWh": 0.0, "tower_fan_kWh": 0.0, "cw_pump_kWh": 0.0, "makeup_gal": 0.0, "ton_hours": 0.0, "bins": []}
    for b in bins:
        tons, hours = float(b["tons"]), float(b["hours"])
        if tons <= 0 or hours <= 0:
            continue
        ecwt = condenser_water_setpoint_F(float(b["T_wb_F"]), float(plant.get("approach_F", 7.0)),
                                          float(plant.get("cw_min_F", 65.0)), float(plant.get("cw_max_F", 85.0)))
        plr = min(tons / design, 1.0)
        kwpt = chiller_kw_per_ton(ecwt, plr, float(plant.get("base_kw_per_ton", 0.60)), float(plant.get("ecwt_ref_F", 85.0)),
                                  float(plant.get("pct_per_F", 1.5)), plant.get("plr_multiplier"))
        fan = tower_fan_energy(float(plant.get("tower_fan_bhp", 0.0)), [(plr, hours)], plant.get("fan_control", "vfd"),
                               float(plant.get("motor_eff", 0.92)), float(plant.get("fan_min_speed", 0.0)))["kWh"]
        rng = 15000.0 * tons / (500.0 * gpm)
        mk = _m.cooling_tower_makeup(gpm, rng, float(plant.get("cycles", 3.0)), drift_pct=float(plant.get("drift_pct", 0.002)))
        row = {"T_db_F": b.get("T_db_F"), "T_wb_F": b["T_wb_F"], "hours": hours, "tons": tons, "plr": plr, "ecwt_F": ecwt,
               "kw_per_ton": kwpt, "chiller_kWh": kwpt * tons * hours, "tower_fan_kWh": fan, "cw_pump_kWh": pump_kW * hours,
               "range_F": rng, "makeup_gpm": mk["makeup_gpm"], "makeup_gal": mk["makeup_gpm"] * 60.0 * hours}
        out["bins"].append(row)
        for k in ("chiller_kWh", "tower_fan_kWh", "cw_pump_kWh", "makeup_gal"):
            out[k] += row[k]
        out["ton_hours"] += tons * hours
    out["total_kWh"] = out["chiller_kWh"] + out["tower_fan_kWh"] + out["cw_pump_kWh"]
    out["plant_kwh_per_ton_hour"] = out["total_kWh"] / out["ton_hours"] if out["ton_hours"] else math.nan
    return out
