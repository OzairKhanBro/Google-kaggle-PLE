"""HVAC / hydronic / energy helpers: load-to-flow, pipe and duct sizing, pumps, fans, cooling towers,
psychrometrics, annual energy from load profiles, flushing and passivation helpers.

All public functions take plain floats; units are in parameter names or docstrings (US customary
unless a ``_si`` suffix says otherwise). ``fluids`` (Colebrook) and ``psychrolib`` are used when importable;
each has a pure-Python fallback so the module works in a bare task container.

Primary sources: ASHRAE Handbook-Fundamentals (2021) Ch. 1 (psychrometrics), Ch. 21 (duct design),
Ch. 22 (pipe design); ASHRAE Handbook-HVAC Systems & Equipment Ch. 40 (cooling towers), Ch. 44 (pumps),
Ch. 21 (fans); Crane TP-410 (fittings); Moody (1944) roughness.
"""
from __future__ import annotations

import math
from typing import Callable, Iterable, Sequence

try:  # optional: Colebrook solver
    from fluids.friction import Colebrook as _colebrook
except Exception:  # pragma: no cover - fallback exercised only when fluids is absent
    _colebrook = None
try:  # optional: psychrometrics
    import psychrolib as _ps
except Exception:  # pragma: no cover
    _ps = None

G_FT_S2 = 32.174
HP_TO_KW = 0.7457
FT_PER_PSI = 2.31  # ft of water (sg 1.0) per psi at ~60 F
GAL_PER_FT3 = 7.48052
LB_PER_GAL = 8.34

# Inside diameters, inches. Steel: ASME B36.10 schedule 40. Copper: ASTM B88 Type L (OD = nominal + 1/8 in).
PIPE_ID_IN: dict[str, dict[float, float]] = {
    "steel": {0.5: 0.622, 0.75: 0.824, 1: 1.049, 1.25: 1.380, 1.5: 1.610, 2: 2.067, 2.5: 2.469, 3: 3.068,
              3.5: 3.548, 4: 4.026, 5: 5.047, 6: 6.065, 8: 7.981, 10: 10.020, 12: 11.938, 14: 13.124,
              16: 15.000, 18: 16.876, 20: 18.812, 24: 22.624},
    "copper": {0.5: 0.545, 0.75: 0.785, 1: 1.025, 1.25: 1.265, 1.5: 1.505, 2: 1.985, 2.5: 2.465, 3: 2.945,
               3.5: 3.425, 4: 3.905, 5: 4.875, 6: 5.845, 8: 7.725},
}
# Absolute roughness, ft (Moody 1944; ASHRAE Fundamentals Ch. 22 Table 1).
ROUGHNESS_FT = {"steel": 0.00015, "copper": 0.000005, "pvc": 0.000005, "galvanized": 0.0005}
# Water kinematic viscosity (ft2/s) and density (lb/ft3) vs temperature (F): CRC / ASHRAE Fundamentals Ch. 33.
_WATER_PROPS = [(40, 1.664e-5, 62.42), (50, 1.410e-5, 62.41), (60, 1.217e-5, 62.37), (70, 1.059e-5, 62.30),
                (80, 0.930e-5, 62.22), (100, 0.739e-5, 61.99), (120, 0.609e-5, 61.71), (140, 0.514e-5, 61.38),
                (160, 0.442e-5, 61.00), (180, 0.385e-5, 60.58), (200, 0.341e-5, 60.12)]
# Crane TP-410 (2009) Appendix A fully-turbulent equivalent L/D for fittings: K = fT * (L/D).
CRANE_LD = {"elbow_90": 30, "elbow_90_lr": 20, "elbow_45": 16, "return_bend": 50, "tee_run": 20,
            "tee_branch": 60, "gate_valve": 8, "globe_valve": 340, "angle_valve": 55, "ball_valve": 3,
            "butterfly_valve": 45, "swing_check": 100, "lift_check": 600}
CRANE_K_FIXED = {"entrance_sharp": 0.5, "exit": 1.0, "strainer": 2.0}


# --- load to flow -------------------------------------------------------------------------------
def water_flow_gpm(tons: float, dT_F: float) -> float:
    """Chilled/condenser water flow (gpm) from cooling load (tons) and loop temperature difference (F).

    Q[Btu/h] = 500 * gpm * dT (500 = 8.34 lb/gal * 60 min/h * 1 Btu/lb-F); 1 ton = 12,000 Btu/h,
    so gpm = 24 * tons / dT (ASHRAE Fundamentals Ch. 22 / HVAC Systems Ch. 13). 100 tons @ 10 F -> 240 gpm.
    """
    if dT_F <= 0:
        raise ValueError("dT_F must be > 0")
    return 24.0 * tons / dT_F


def water_flow_Ls(kW: float, dT_C: float, cp_kJ_kgK: float = 4.186, rho_kg_L: float = 1.0) -> float:
    """Water flow (L/s) from heat (kW) and temperature difference (K): Q = m cp dT -> L/s = kW / (rho cp dT)."""
    if dT_C <= 0:
        raise ValueError("dT_C must be > 0")
    return kW / (rho_kg_L * cp_kJ_kgK * dT_C)


# --- pipe tables, velocity, sizing --------------------------------------------------------------
def pipe_inside_diameter_in(nominal_in: float, material: str = "steel") -> float:
    """Inside diameter (in) for a nominal pipe size: steel = ASME B36.10 sch 40, copper = ASTM B88 Type L."""
    return PIPE_ID_IN[material][float(nominal_in)]


def pipe_velocity_fps(gpm: float, D_in: float) -> float:
    """Mean velocity (ft/s): v = 0.4085 * gpm / D_in^2 (0.4085 = 231 in3/gal / 60 s / (pi/4))."""
    return 0.4085 * gpm / D_in**2


def pipe_size_for_flow(gpm: float, max_fps: float = 8.0, max_ft_per_100ft: float = 4.0,
                       material: str = "steel", T_F: float = 60.0) -> dict:
    """Smallest nominal pipe meeting both a velocity limit (ft/s) and a friction limit (ft w.c. per 100 ft).

    Typical limits (ASHRAE Fundamentals Ch. 22): 4 ft/100 ft and 8 ft/s (pipes > 2 in), 4 ft/s for <= 2 in
    to limit noise/erosion. Returns nominal_in, ID_in, velocity_fps, ft_per_100ft, friction_factor.
    """
    for nominal, ID in sorted(PIPE_ID_IN[material].items()):
        v = pipe_velocity_fps(gpm, ID)
        if v > max_fps:
            continue
        dp = pressure_drop(gpm, ID, 100.0, material=material, T_F=T_F)
        if dp["head_ft"] <= max_ft_per_100ft:
            return {"nominal_in": nominal, "ID_in": ID, "velocity_fps": v, "ft_per_100ft": dp["head_ft"],
                    "friction_factor": dp["friction_factor"], "material": material}
    raise ValueError(f"no {material} size in table satisfies {gpm} gpm at <= {max_fps} ft/s and "
                     f"<= {max_ft_per_100ft} ft/100 ft")


# --- friction and pressure drop -----------------------------------------------------------------
def water_properties(T_F: float = 60.0) -> dict:
    """Kinematic viscosity (ft2/s) and density (lb/ft3) of water by linear interpolation, 40-200 F."""
    pts = _WATER_PROPS
    T = min(max(T_F, pts[0][0]), pts[-1][0])
    for (T0, nu0, r0), (T1, nu1, r1) in zip(pts, pts[1:]):
        if T0 <= T <= T1:
            x = (T - T0) / (T1 - T0)
            return {"nu_ft2_s": nu0 + x * (nu1 - nu0), "rho_lb_ft3": r0 + x * (r1 - r0)}
    return {"nu_ft2_s": pts[-1][1], "rho_lb_ft3": pts[-1][2]}  # pragma: no cover


def friction_factor(Re: float, eD: float) -> float:
    """Darcy friction factor: 64/Re laminar (Re < 2300), Colebrook (1939) turbulent (fluids lib or iteration)."""
    if Re < 2300:
        return 64.0 / Re
    if _colebrook is not None:
        return float(_colebrook(Re, eD))
    f = 0.25 / math.log10(eD / 3.7 + 5.74 / Re**0.9) ** 2  # Swamee-Jain seed
    for _ in range(50):
        f_new = 1.0 / (-2.0 * math.log10(eD / 3.7 + 2.51 / (Re * math.sqrt(f)))) ** 2
        if abs(f_new - f) < 1e-10:
            break
        f = f_new
    return f


def pressure_drop(gpm: float, D_in: float, L_ft: float, fluid: str = "water", T_F: float = 60.0,
                  material: str = "steel", roughness_ft: float | None = None, K_total: float = 0.0,
                  sg: float | None = None) -> dict:
    """Darcy-Weisbach pressure drop for straight pipe plus fittings (sum of K).

    h_f = f (L/D) v^2/2g + K v^2/2g (ASHRAE Fundamentals Ch. 22 eq. 1; Crane TP-410 eq. 2-3). ``fluid`` is
    "water" (properties interpolated at T_F); for glycol pass ``sg`` and ``roughness_ft`` as needed and note
    that viscosity is still water's unless the caller scales Re. Returns velocity_fps, reynolds,
    friction_factor, head_ft (of the flowing fluid), dp_psi, ft_per_100ft (straight pipe only).
    """
    if fluid != "water":
        raise ValueError("only fluid='water' is supported; adjust sg/roughness for brines")
    props = water_properties(T_F)
    D_ft = D_in / 12.0
    v = pipe_velocity_fps(gpm, D_in)
    Re = v * D_ft / props["nu_ft2_s"]
    e = ROUGHNESS_FT[material] if roughness_ft is None else roughness_ft
    f = friction_factor(Re, e / D_ft)
    vh = v**2 / (2 * G_FT_S2)
    h_pipe = f * (L_ft / D_ft) * vh
    h_total = h_pipe + K_total * vh
    sg = (props["rho_lb_ft3"] / 62.37) if sg is None else sg
    return {"velocity_fps": v, "reynolds": Re, "friction_factor": f, "velocity_head_ft": vh,
            "head_ft": h_total, "head_pipe_ft": h_pipe, "head_fittings_ft": K_total * vh,
            "dp_psi": h_total * sg / FT_PER_PSI, "ft_per_100ft": h_pipe * 100.0 / L_ft if L_ft else 0.0}


def crane_fT(D_in: float, roughness_ft: float = 0.00015) -> float:
    """Crane TP-410 fully-turbulent friction factor fT = 0.25 / log10(e / 3.7D)^2 (clean commercial steel)."""
    return 0.25 / math.log10(roughness_ft / (3.7 * D_in / 12.0)) ** 2


def fitting_K(kind: str, D_in: float) -> float:
    """Resistance coefficient K for a fitting via Crane TP-410 K = fT * (L/D) (keys in CRANE_LD / CRANE_K_FIXED)."""
    if kind in CRANE_K_FIXED:
        return CRANE_K_FIXED[kind]
    return crane_fT(D_in) * CRANE_LD[kind]


def fittings_K_total(counts: dict[str, int], D_in: float) -> float:
    """Sum of K for a dict of fitting counts, e.g. {"elbow_90": 4, "gate_valve": 2}."""
    return sum(n * fitting_K(k, D_in) for k, n in counts.items())


def fittings_equivalent_length_ft(counts: dict[str, int], D_in: float,
                                  table: dict[str, float] | None = None) -> float:
    """Total equivalent length (ft) of fittings. ``table`` = {kind: ft each}; default converts Crane K via
    L_eq = K D / f_T (ASHRAE Fundamentals Ch. 22 Table 8 lists tabulated values by size as an alternative)."""
    if table is not None:
        return sum(n * table[k] for k, n in counts.items())
    fT = crane_fT(D_in)
    return sum(n * fitting_K(k, D_in) * (D_in / 12.0) / fT for k, n in counts.items())


# --- pumps --------------------------------------------------------------------------------------
def pump_power(gpm: float, head_ft: float, eff: float, sg: float = 1.0, motor_eff: float = 0.90) -> dict:
    """Pump power: water hp = gpm * head_ft * sg / 3960; brake hp = whp / eff; input kW = bhp * 0.7457 / motor_eff
    (ASHRAE HVAC Systems Ch. 44 eq. 4-5). ``eff`` is pump hydraulic efficiency (0-1)."""
    if not 0 < eff <= 1:
        raise ValueError("eff must be in (0, 1]")
    whp = gpm * head_ft * sg / 3960.0
    bhp = whp / eff
    return {"water_hp": whp, "brake_hp": bhp, "brake_kW": bhp * HP_TO_KW, "input_kW": bhp * HP_TO_KW / motor_eff}


def pump_affinity(gpm: float, head_ft: float, bhp: float, rpm_from: float, rpm_to: float) -> dict:
    """Scale one pump at constant impeller diameter and corresponding operating points."""
    if rpm_from <= 0 or min(gpm, head_ft, bhp, rpm_to) < 0:
        raise ValueError("initial speed must be positive and flow, head, power and target speed nonnegative")
    ratio = rpm_to / rpm_from
    return {"gpm": gpm * ratio, "head_ft": head_ft * ratio**2, "bhp": bhp * ratio**3}


def npsh_available_ft(P_atm_psia: float, P_vapor_psia: float, z_static_ft: float, h_friction_ft: float,
                      sg: float = 1.0) -> float:
    """NPSHa (ft) = (P_atm - P_vapor) * 2.31 / sg + z_static (positive = liquid above impeller) - suction friction
    (Hydraulic Institute ANSI/HI 9.6.1; ASHRAE HVAC Systems Ch. 44)."""
    return (P_atm_psia - P_vapor_psia) * FT_PER_PSI / sg + z_static_ft - h_friction_ft


# --- fans ---------------------------------------------------------------------------------------
def fan_power(cfm: float, sp_inwg: float, eff: float, motor_eff: float = 0.90) -> dict:
    """Fan power: air hp = cfm * SP(in. w.g.) / 6356; brake hp = ahp / eff (ASHRAE HVAC Systems Ch. 21).
    ``eff`` = fan static (or total, if SP is total pressure) efficiency, 0-1."""
    if not 0 < eff <= 1:
        raise ValueError("eff must be in (0, 1]")
    ahp = cfm * sp_inwg / 6356.0
    bhp = ahp / eff
    return {"air_hp": ahp, "brake_hp": bhp, "brake_kW": bhp * HP_TO_KW, "input_kW": bhp * HP_TO_KW / motor_eff}


def fan_laws(cfm1: float, rpm1: float, sp1: float, bhp1: float, rpm2: float | None = None,
             cfm2: float | None = None, density_ratio: float = 1.0) -> dict:
    """Fan affinity laws (ASHRAE HVAC Systems Ch. 21 Table 2): Q ~ N, P ~ N^2 rho, W ~ N^3 rho.
    Give either rpm2 or cfm2; ``density_ratio`` = rho2/rho1 for altitude or temperature changes."""
    if (rpm2 is None) == (cfm2 is None):
        raise ValueError("give exactly one of rpm2 or cfm2")
    ratio = (rpm2 / rpm1) if rpm2 is not None else (cfm2 / cfm1)
    return {"ratio": ratio, "rpm2": rpm1 * ratio, "cfm2": cfm1 * ratio,
            "sp2": sp1 * ratio**2 * density_ratio, "bhp2": bhp1 * ratio**3 * density_ratio}


# --- cooling towers -----------------------------------------------------------------------------
def cooling_tower_range_approach(T_in_F: float, T_out_F: float, T_wb_F: float) -> dict:
    """Range = hot water in - cold water out; approach = cold water out - entering wet bulb
    (ASHRAE HVAC Systems Ch. 40; CTI ATC-105). Nominal tower: 95/85 F at 78 F wb (range 10, approach 7)."""
    return {"range_F": T_in_F - T_out_F, "approach_F": T_out_F - T_wb_F}


def cooling_tower_heat_rejection(gpm: float, range_F: float) -> dict:
    """Heat rejected (Btu/h) = 500 * gpm * range. Tower tons use 15,000 Btu/h (3 gpm/ton at 10 F range,
    i.e. 1.25 * 12,000 to include compressor heat); chiller tons use 12,000 Btu/h."""
    q = 500.0 * gpm * range_F
    return {"btuh": q, "MBH": q / 1000.0, "tower_tons": q / 15000.0, "chiller_tons": q / 12000.0, "kW": q / 3412.14}


def cooling_tower_makeup(gpm: float, range_F: float, cycles: float, drift_pct: float = 0.002,
                         evap_factor: float = 0.00085, hours_per_year: float = 8760.0) -> dict:
    """Makeup water (gpm) = evaporation + drift + blowdown.

    Evaporation ~= 0.00085 * gpm * range_F (rule from Marley/SPX and ASHRAE HVAC Systems Ch. 40: about 1 %
    of circulation per 12.5 F range; ~85 % of heat leaves as latent). Drift = drift_pct/100 * gpm
    (modern eliminators 0.001-0.005 %). Blowdown B = E / (COC - 1) - D from the dissolved-solids balance
    (makeup * 1 = (B + D) * COC). Set hours_per_year for the operating hours used in the annual total.
    """
    if cycles <= 1:
        raise ValueError("cycles of concentration must be > 1")
    E = evap_factor * gpm * range_F
    D = drift_pct / 100.0 * gpm
    B = max(E / (cycles - 1.0) - D, 0.0)
    M = E + D + B
    return {"evaporation_gpm": E, "drift_gpm": D, "blowdown_gpm": B, "makeup_gpm": M,
            "makeup_gal_per_year": M * 60.0 * hours_per_year, "cycles": cycles}


# --- plant energy -------------------------------------------------------------------------------
def plant_kw_per_ton(tons: float, chiller_kw_per_ton: float, chw_pump_bhp: float = 0.0, cw_pump_bhp: float = 0.0,
                     tower_fan_bhp: float = 0.0, motor_eff: float = 0.92, other_kW: float = 0.0) -> dict:
    """Whole-plant kW/ton at a load: chiller kW + (pump and tower fan bhp * 0.7457 / motor_eff) + other, / tons.
    Benchmarks (ASHRAE 90.1 / Taylor Engineering): 0.55-0.75 water-cooled plants, ~1.0-1.2 air-cooled."""
    chiller = tons * chiller_kw_per_ton
    aux = (chw_pump_bhp + cw_pump_bhp + tower_fan_bhp) * HP_TO_KW / motor_eff + other_kW
    total = chiller + aux
    return {"chiller_kW": chiller, "auxiliary_kW": aux, "total_kW": total,
            "kw_per_ton": total / tons if tons else float("nan")}


# --- psychrometrics -----------------------------------------------------------------------------
def _psat_psia(T_F: float) -> float:
    """Saturation pressure over water (psia), ASHRAE Fundamentals Ch. 1 eq. (6) (Hyland-Wexler, IP form)."""
    T = T_F + 459.67
    c = (-1.0440397e4, -1.129465e1, -2.7022355e-2, 1.289036e-5, -2.4780681e-9, 6.5459673)
    return math.exp(c[0] / T + c[1] + c[2] * T + c[3] * T**2 + c[4] * T**3 + c[5] * math.log(T))


def _psychro_ip_fallback(Tdb_F: float, P_psia: float, RH: float | None, Twb_F: float | None,
                         W: float | None) -> dict:
    """ASHRAE Fundamentals Ch. 1 eqs. (20)-(37) in IP units, used when psychrolib is not importable."""
    def W_from_Twb(Twb: float) -> float:
        Ws = 0.621945 * _psat_psia(Twb) / (P_psia - _psat_psia(Twb))
        return ((1093 - 0.556 * Twb) * Ws - 0.24 * (Tdb_F - Twb)) / (1093 + 0.444 * Tdb_F - Twb)
    if RH is not None:
        pw = RH * _psat_psia(Tdb_F)
        W = 0.621945 * pw / (P_psia - pw)
    elif Twb_F is not None:
        W = W_from_Twb(Twb_F)
    pw = P_psia * W / (0.621945 + W)
    RH = pw / _psat_psia(Tdb_F)
    lo, hi = -100.0, Tdb_F  # wet bulb by bisection
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if W_from_Twb(mid) < W else (lo, mid)
    a = math.log(pw)  # dew point eq. (37)/(38)
    Tdp = 100.45 + 33.193 * a + 2.319 * a**2 + 0.17074 * a**3 + 1.2063 * pw**0.1956
    if Tdp < 32:
        Tdp = 90.12 + 26.142 * a + 0.8927 * a**2
    v = 0.370486 * (Tdb_F + 459.67) * (1 + 1.607858 * W) / P_psia
    return {"W": W, "RH": RH, "Twb_F": 0.5 * (lo + hi), "Tdp_F": Tdp, "h_btu_lb": 0.24 * Tdb_F + W * (1061 + 0.444 * Tdb_F),
            "v_ft3_lb": v, "pw_psia": pw}


def psychro_state(Tdb_F: float, RH: float | None = None, P_psia: float = 14.696, Twb_F: float | None = None,
                  W: float | None = None) -> dict:
    """Moist-air state (IP) from dry bulb (F), pressure (psia) and one of RH (0-1), Twb_F or W (lb/lb).

    Uses psychrolib (ASHRAE Fundamentals Ch. 1 formulation) when available, else the embedded eqs.
    Returns W (lb/lb), RH (0-1), Twb_F, Tdp_F, h_btu_lb (0 at 0 F dry air), v_ft3_lb, rho_lb_ft3, pw_psia.
    75 F / 50 % RH / sea level -> W 0.00924, h 28.1, Twb 62.5, Tdp 55.1, v 13.68.
    """
    if sum(x is not None for x in (RH, Twb_F, W)) != 1:
        raise ValueError("give exactly one of RH, Twb_F or W")
    if _ps is None:
        s = _psychro_ip_fallback(Tdb_F, P_psia, RH, Twb_F, W)
    else:
        _ps.SetUnitSystem(_ps.IP)
        if RH is not None:
            W = _ps.GetHumRatioFromRelHum(Tdb_F, RH, P_psia)
        elif Twb_F is not None:
            W = _ps.GetHumRatioFromTWetBulb(Tdb_F, Twb_F, P_psia)
        s = {"W": W, "RH": _ps.GetRelHumFromHumRatio(Tdb_F, W, P_psia),
             "Twb_F": _ps.GetTWetBulbFromHumRatio(Tdb_F, W, P_psia), "Tdp_F": _ps.GetTDewPointFromHumRatio(Tdb_F, W, P_psia),
             "h_btu_lb": _ps.GetMoistAirEnthalpy(Tdb_F, W), "v_ft3_lb": _ps.GetMoistAirVolume(Tdb_F, W, P_psia),
             "pw_psia": _ps.GetVapPresFromHumRatio(W, P_psia)}
    s["rho_lb_ft3"] = (1 + s["W"]) / s["v_ft3_lb"]
    s["Tdb_F"], s["P_psia"] = Tdb_F, P_psia
    return s


def psychro_state_si(Tdb_C: float, RH: float | None = None, P_kPa: float = 101.325, Twb_C: float | None = None,
                     W: float | None = None) -> dict:
    """SI wrapper of :func:`psychro_state`: Tdb (C), P (kPa), RH (0-1) / Twb (C) / W (kg/kg).
    Returns W, RH, Twb_C, Tdp_C, h_kJ_kg (0 at 0 C dry air), v_m3_kg, rho_kg_m3."""
    s = psychro_state(Tdb_C * 1.8 + 32, RH=RH, P_psia=P_kPa / 6.894757,
                      Twb_F=None if Twb_C is None else Twb_C * 1.8 + 32, W=W)
    return {"W": s["W"], "RH": s["RH"], "Twb_C": (s["Twb_F"] - 32) / 1.8, "Tdp_C": (s["Tdp_F"] - 32) / 1.8,
            "h_kJ_kg": 1.006 * Tdb_C + s["W"] * (2501 + 1.86 * Tdb_C),
            "v_m3_kg": s["v_ft3_lb"] * 0.0624280, "rho_kg_m3": s["rho_lb_ft3"] * 16.01846, "Tdb_C": Tdb_C, "P_kPa": P_kPa}


def coil_load(cfm: float, state_in: dict, state_out: dict) -> dict:
    """Air-side coil load from two IP psychro_state results and entering volumetric flow.

    Positive loads indicate cooling. The sensible component is the enthalpy
    change from cooling at entering humidity ratio to the leaving dry bulb.
    """
    if cfm < 0 or state_in["v_ft3_lb"] <= 0:
        raise ValueError("entering flow must be nonnegative and specific volume positive")
    dry_air_lb_h = 60 * cfm / state_in["v_ft3_lb"]
    total = dry_air_lb_h * (state_in["h_btu_lb"] - state_out["h_btu_lb"])
    sensible = dry_air_lb_h * (0.24 + 0.444 * state_in["W"]) * (state_in["Tdb_F"] - state_out["Tdb_F"])
    return {"total_btu_h": total, "sensible_btu_h": sensible, "latent_btu_h": total - sensible,
            "condensate_lb_h": max(0.0, dry_air_lb_h * (state_in["W"] - state_out["W"]))}


# --- ducts --------------------------------------------------------------------------------------
AIR_RHO_LB_FT3 = 0.075      # standard air, ASHRAE Fundamentals Ch. 21
AIR_NU_FT2_S = 1.63e-4      # kinematic viscosity at 68 F
DUCT_ROUGHNESS_FT = {"galvanized": 0.0003, "smooth": 0.0001, "flex": 0.003, "fibrous": 0.0015}


def equivalent_round_duct_in(a_in: float, b_in: float) -> float:
    """Circular equivalent of a rectangular duct for equal friction and flow:
    De = 1.30 (ab)^0.625 / (a+b)^0.25 (ASHRAE Fundamentals Ch. 21 eq. 25; Huebscher 1948). 12x12 -> 13.08 in."""
    return 1.30 * (a_in * b_in) ** 0.625 / (a_in + b_in) ** 0.25


def duct_pressure_drop(cfm: float, D_in: float, L_ft: float, material: str = "galvanized") -> dict:
    """Friction loss of a round duct (in. w.g.) by Darcy-Weisbach with Colebrook f, standard air (0.075 lb/ft3):
    dp = f (L/D) rho v^2 / 2 (ASHRAE Fundamentals Ch. 21 eq. 19); 1 in. w.g. = 5.2 lb/ft2."""
    D_ft = D_in / 12.0
    v_fps = cfm / 60.0 / (math.pi * D_ft**2 / 4)
    Re = v_fps * D_ft / AIR_NU_FT2_S
    f = friction_factor(Re, DUCT_ROUGHNESS_FT[material] / D_ft)
    dp_psf = f * (L_ft / D_ft) * AIR_RHO_LB_FT3 * v_fps**2 / (2 * G_FT_S2)
    return {"inwg": dp_psf / 5.2, "inwg_per_100ft": dp_psf / 5.2 * 100.0 / L_ft, "velocity_fpm": v_fps * 60.0,
            "reynolds": Re, "friction_factor": f}


def duct_size(cfm: float, friction_inwg_per_100ft: float = 0.08, height_in: float | None = None,
              material: str = "galvanized", round_to_in: float | None = None) -> dict:
    """Equal-friction duct sizing (ASHRAE Fundamentals Ch. 21): round diameter giving the target friction rate,
    optionally converted to a rectangle of fixed ``height_in`` via the equivalent-round relation.
    Typical targets 0.08-0.10 in. w.g./100 ft low-pressure supply, 0.05 return. Returns D_round_in, velocity_fpm,
    and width_in/height_in when a height is given (widths rounded up to ``round_to_in`` if set)."""
    lo, hi = 1.0, 200.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if duct_pressure_drop(cfm, mid, 100.0, material)["inwg"] > friction_inwg_per_100ft:
            lo = mid
        else:
            hi = mid
    D = hi
    out = {"D_round_in": D, "velocity_fpm": cfm / (math.pi * (D / 12) ** 2 / 4), "friction_inwg_per_100ft": friction_inwg_per_100ft}
    if height_in is not None:
        wlo, whi = 1.0, 500.0
        for _ in range(60):
            wm = 0.5 * (wlo + whi)
            wlo, whi = (wm, whi) if equivalent_round_duct_in(wm, height_in) < D else (wlo, wm)
        w = whi if round_to_in is None else math.ceil(whi / round_to_in) * round_to_in
        out.update({"width_in": w, "height_in": height_in,
                    "velocity_rect_fpm": cfm / (w * height_in / 144.0)})
    return out


# --- annual energy ------------------------------------------------------------------------------
def annual_energy(load_profile: Sequence, eff_curve: Callable[[float], float] | Sequence[tuple[float, float]],
                  capacity: float | None = None) -> dict:
    """Annual energy (kWh) from a load profile and a part-load efficiency curve.

    ``load_profile``: hourly loads (tons, one value per hour) or bins of (tons, hours). ``eff_curve``: callable
    PLR -> kW/ton, or a list of (PLR, kW/ton) points interpolated linearly (clamped at the ends). PLR = load /
    capacity (capacity defaults to the peak load). Method follows ASHRAE 90.1 App. G / AHRI 550/590 IPLV-style
    bin analysis. Returns kWh, ton_hours, hours, average kW/ton.
    """
    bins = [(float(b[0]), float(b[1])) if isinstance(b, (tuple, list)) else (float(b), 1.0) for b in load_profile]
    cap = capacity if capacity is not None else max((L for L, _ in bins), default=0.0)
    if cap <= 0:
        raise ValueError("capacity must be > 0")
    if callable(eff_curve):
        kwpt = eff_curve
    else:
        pts = sorted((float(p), float(k)) for p, k in eff_curve)

        def kwpt(plr: float) -> float:
            if plr <= pts[0][0]:
                return pts[0][1]
            for (p0, k0), (p1, k1) in zip(pts, pts[1:]):
                if p0 <= plr <= p1:
                    return k0 + (k1 - k0) * (plr - p0) / (p1 - p0)
            return pts[-1][1]
    kWh = sum(L * kwpt(L / cap) * h for L, h in bins if L > 0)
    ton_h = sum(L * h for L, h in bins)
    hours = sum(h for _, h in bins)
    return {"kWh": kWh, "ton_hours": ton_h, "hours": hours, "avg_kw_per_ton": kWh / ton_h if ton_h else 0.0}


# --- flushing / passivation ---------------------------------------------------------------------
def flushing_velocity_check(gpm: float, D_in: float, min_fps: float = 3.0) -> dict:
    """Check pipe-cleaning (dynamic flushing) velocity against a minimum.

    3 ft/s (~1 m/s) is the usual specified minimum to keep debris in suspension (MasterSpec 23 25 00 / ASHRAE
    Handbook-HVAC Applications, Water Treatment chapter); BSRIA BG 29 recommends flushing above the design
    velocity (1.5 m/s / 5 ft/s where achievable). Confirm against the project specification.
    """
    v = pipe_velocity_fps(gpm, D_in)
    return {"velocity_fps": v, "min_fps": min_fps, "ok": v >= min_fps, "shortfall_gpm": max(0.0, flushing_flow_gpm(D_in, min_fps) - gpm)}


def flushing_flow_gpm(D_in: float, fps: float = 3.0) -> float:
    """Flow (gpm) required to reach a velocity (ft/s) in a pipe of inside diameter D_in: gpm = v D^2 / 0.4085."""
    return fps * D_in**2 / 0.4085


def pipe_volume_gal(D_in: float, L_ft: float) -> float:
    """Water volume (gal) of a pipe: pi/4 D^2 L * 7.4805 gal/ft3."""
    return math.pi / 4 * (D_in / 12.0) ** 2 * L_ft * GAL_PER_FT3


def system_volume_gal(segments: Iterable[tuple[float, float]], extra_gal: float = 0.0) -> float:
    """System water volume (gal) from (ID_in, length_ft) segments plus equipment/coil volume ``extra_gal``.
    Used to size passivation/cleaning chemical charges and expansion tanks."""
    return sum(pipe_volume_gal(D, L) for D, L in segments) + extra_gal


def chemical_dose_gal(system_volume_gal: float, dose_ppm: float, chem_sg: float = 1.0) -> float:
    """Gallons of treatment chemical for a dose in ppm by weight of system water:
    lb chem = V * 8.34 * ppm / 1e6; gal = lb / (8.34 * sg). 1000 gal at 500 ppm, sg 1.0 -> 0.5 gal."""
    return system_volume_gal * dose_ppm / 1e6 / chem_sg
