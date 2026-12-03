"""Low-voltage power distribution calculations per NEC 2023 with table-driven data.

Units: amperes (A), volts line-to-line (V) unless noted, feet (ft), ohms, kVA, degrees C. All public
functions state the governing clause. Tables live in ``toolkit/data`` (see
:mod:`toolkit.engcalc.electrical_tables`); a blank table cell raises :class:`TableLookupError` rather
than guessing. Tables flagged ``placeholder`` (duct-bank factors, MV ampacity, unit costs) are screening
values that must be replaced with project data for a final design.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .electrical_tables import (SIZES, TableLookupError, cell, is_placeholder, load_table, material_key,
                                normalize_size, row_by_size, size_index, sizes_from)

__all__ = ["TableLookupError", "SIZES", "normalize_size", "ampacity_table", "ambient_correction_factor",
           "bundling_adjustment_factor", "ampacity", "AmpacityResult", "conductor_impedance_per_kft",
           "voltage_drop", "VoltageDropResult", "size_for_voltage_drop", "parallel_conductors",
           "duct_bank_derating", "cable_impedance_ohm", "short_circuit_at_bus", "short_circuit_pu",
           "transformer_fla", "transformer_fault_current", "STANDARD_OCPD_A", "standard_ocpd",
           "ocpd_for_conductor", "egc_size", "gec_size", "conduit_fill", "ConduitFillResult",
           "continuous_load_A", "motor_branch_conductor_A", "motor_feeder_conductor_A", "mv_ampacity",
           "conductor_cost", "one_line_text",
           # re-exported from electrical_design (NEC 220/215/392/705, IEEE 1584/1547, C57.91)
           "lighting_demand_VA", "receptacle_demand_VA", "kitchen_demand_VA", "panel_schedule", "feeder_ocpd",
           "mv_cable_select", "arc_flash_incident_energy", "ppe_category_70E", "voltage_regulation_feeder",
           "pv_interconnection_checks", "hosting_capacity_screen", "transformer_loading",
           "conduit_and_tray_fill", "short_circuit_series"]

#: NEC 240.6(A) standard ampere ratings of fuses and inverse-time breakers.
STANDARD_OCPD_A: tuple[int, ...] = (15, 20, 25, 30, 35, 40, 45, 50, 60, 70, 80, 90, 100, 110, 125, 150,
                                    175, 200, 225, 250, 300, 350, 400, 450, 500, 600, 700, 800, 1000,
                                    1200, 1600, 2000, 2500, 3000, 4000, 5000, 6000)


# ================================================================= ampacity (Article 310)
def ampacity_table(size, material: str, insulation_temp_C: int, table: str = "nec_310_16") -> float:
    """Base ampacity from NEC Table 310.16 (A), 30 C ambient, <= 3 CCC in raceway.

    ``insulation_temp_C`` is the column (60, 75 or 90). Raises :class:`TableLookupError` for cells the
    NEC leaves blank (e.g. 14 AWG aluminum).
    """
    col = f"{material_key(material)}_{int(insulation_temp_C)}C"
    r = row_by_size(table, size)
    return cell(r, col, table, f"{normalize_size(size)} {material} at {insulation_temp_C} C")


def ambient_correction_factor(ambient_C: float, insulation_temp_C: int) -> float:
    """Temperature correction factor, NEC Table 310.15(B)(1)(1) (30 C basis).

    Raises :class:`TableLookupError` where the table has no entry (insulation rating exceeded).
    """
    for r in load_table("nec_310_15_b1_ambient"):
        if float(r["ambient_min_C"]) <= ambient_C <= float(r["ambient_max_C"]):
            return cell(r, f"f_{int(insulation_temp_C)}C", "nec_310_15_b1_ambient",
                        f"ambient {ambient_C} C with {insulation_temp_C} C insulation")
    raise TableLookupError(f"ambient {ambient_C} C is outside Table 310.15(B)(1)(1)")


def bundling_adjustment_factor(n_ccc: int) -> float:
    """Adjustment factor for more than three current-carrying conductors, NEC Table 310.15(C)(1)."""
    for r in load_table("nec_310_15_c1_adjustment"):
        lo, hi = int(r["n_min"]), int(r["n_max"])
        if n_ccc >= lo and (hi == 0 or n_ccc <= hi):
            return float(r["factor"])
    raise TableLookupError(f"no adjustment factor for {n_ccc} current-carrying conductors")


@dataclass(frozen=True)
class AmpacityResult:
    size: str
    material: str
    base_A: float                 #: Table 310.16 value in the insulation-temperature column
    ambient_factor: float         #: Table 310.15(B)(1)(1)
    adjustment_factor: float      #: Table 310.15(C)(1)
    derated_A: float              #: base * ambient * adjustment
    termination_limit_A: float    #: Table 310.16 value in the termination-temperature column (110.14(C))
    allowable_A: float            #: min(derated, termination_limit)


def ampacity(size, material: str, insulation_temp_C: int = 90, ambient_C: float = 30.0, n_ccc: int = 3,
             termination_temp_C: int | None = 75) -> AmpacityResult:
    """Allowable ampacity per NEC 310.14 / 310.15 with 110.14(C) termination limit.

    Derate the insulation-column ampacity by ambient (310.15(B)) and bundling (310.15(C)); the result may
    not exceed the ampacity in the termination-temperature column (110.14(C)(1)). Pass
    ``termination_temp_C=None`` to skip the termination check.
    """
    s, m = normalize_size(size), material_key(material)
    base = ampacity_table(s, m, insulation_temp_C)
    fa = ambient_correction_factor(ambient_C, insulation_temp_C)
    fb = bundling_adjustment_factor(n_ccc)
    derated = base * fa * fb
    term = ampacity_table(s, m, termination_temp_C) if termination_temp_C else math.inf
    return AmpacityResult(s, m, base, fa, fb, derated, term, min(derated, term))


# ================================================================= voltage drop (Ch. 9 Table 9)
def conductor_impedance_per_kft(size, material: str, conduit: str = "pvc") -> tuple[float, float]:
    """(R, X) in ohm per 1000 ft (to neutral) from NEC Chapter 9 Table 9, 75 C, 60 Hz.

    ``conduit`` is ``"pvc"`` (also nonmagnetic/aluminum reactance column), ``"al"`` or ``"steel"``.
    """
    c = conduit.lower()
    if c not in ("pvc", "al", "steel"):
        raise ValueError("conduit must be 'pvc', 'al' or 'steel'")
    r = row_by_size("nec_ch9_t9", size)
    m = material_key(material)
    x = cell(r, "x_steel" if c == "steel" else "x_pvc_al", "nec_ch9_t9")
    return cell(r, f"r_{m}_{c}", "nec_ch9_t9"), x


@dataclass(frozen=True)
class VoltageDropResult:
    vd_V: float
    vd_pct: float
    R_ohm: float          #: total effective resistance of one conductor run (per set / n_parallel)
    X_ohm: float
    size: str
    note: str = ""


def voltage_drop(I_A: float, L_ft: float, size, material: str, V: float, phases: int = 3,
                 pf: float = 0.85, conduit: str = "pvc", n_parallel: int = 1) -> VoltageDropResult:
    """Voltage drop using the IEEE Std 141 approximate formula with NEC Ch. 9 Table 9 impedances.

    VD = k * I * (R cos(phi) + X sin(phi)) * L/1000 / n_parallel, with k = 2 for single-phase (out and back)
    and sqrt(3) for three-phase line-to-line; ``L_ft`` is the one-way circuit length; ``V`` is line-to-line
    for 3-phase, line-to-neutral or line-to-line as supplied for single-phase.
    """
    rk, xk = conductor_impedance_per_kft(size, material, conduit)
    R, X = rk * L_ft / 1000 / n_parallel, xk * L_ft / 1000 / n_parallel
    k = math.sqrt(3) if phases == 3 else 2.0
    sin_phi = math.sqrt(max(0.0, 1 - pf * pf))
    vd = k * I_A * (R * pf + X * sin_phi)
    return VoltageDropResult(vd, 100 * vd / V, R, X, normalize_size(size))


@dataclass(frozen=True)
class SizeResult:
    size: str
    vd_pct: float
    ampacity_A: float
    n_parallel: int = 1


def size_for_voltage_drop(I_A: float, L_ft: float, V: float, phases: int = 3, max_pct: float = 3.0,
                          material: str = "cu", pf: float = 0.85, conduit: str = "pvc",
                          termination_temp_C: int = 75, min_size="14", n_parallel: int = 1) -> SizeResult:
    """Smallest conductor meeting both ampacity (Table 310.16 at ``termination_temp_C``) and ``max_pct`` VD.

    Ampacity check uses the termination column with no derating (apply :func:`ampacity` separately for
    ambient/bundling). Table 9 stops at 1000 kcmil, so the search ends there; raises
    :class:`TableLookupError` if nothing qualifies (use parallel sets).
    """
    for s in sizes_from(min_size):
        try:
            amp = ampacity_table(s, material, termination_temp_C) * n_parallel
            vd = voltage_drop(I_A, L_ft, s, material, V, phases, pf, conduit, n_parallel)
        except TableLookupError:
            continue
        if amp >= I_A and vd.vd_pct <= max_pct:
            return SizeResult(s, vd.vd_pct, amp, n_parallel)
    raise TableLookupError(f"no single conductor up to 1000 kcmil meets {I_A} A and {max_pct} % VD; "
                           "use n_parallel > 1")


@dataclass(frozen=True)
class ParallelResult:
    n_sets: int
    size: str
    ampacity_A: float       #: n_sets * per-conductor table ampacity (before derating)
    R_ohm_per_kft: float    #: combined per-phase, Table 9 / n_sets
    X_ohm_per_kft: float


def parallel_conductors(n_sets: int, size, material: str, insulation_temp_C: int = 75,
                        conduit: str = "pvc") -> ParallelResult:
    """Parallel sets per NEC 310.10(G): 1/0 AWG and larger only, same size/material/length/insulation.

    Returns the combined ampacity and the combined per-phase impedance (Table 9 values / n_sets).
    """
    s = normalize_size(size)
    if size_index(s) < size_index("1/0"):
        raise ValueError(f"310.10(G): conductors in parallel must be 1/0 AWG or larger, got {s}")
    if n_sets < 1:
        raise ValueError("n_sets must be >= 1")
    rk, xk = conductor_impedance_per_kft(s, material, conduit)
    return ParallelResult(n_sets, s, n_sets * ampacity_table(s, material, insulation_temp_C),
                          rk / n_sets, xk / n_sets)


# ================================================================= duct bank
def duct_bank_derating(n_loaded_ducts: int, rho_soil: float = 90.0) -> float:
    """APPROXIMATE duct-bank derating factor (simplified Neher-McGrath screening).

    Table ``toolkit/data/duct_bank_derating.csv`` gives factors by number of loaded ducts (rounded up to
    the next tabulated row) with linear interpolation in soil thermal resistivity rho (C-cm/W, clamped to
    60..120). Multiply the single-circuit underground-duct ampacity (NEC Annex B / 310.60(C)(77) basis,
    rho 90, 20 C earth, 100 % load factor) by this factor. It is NOT a replacement for a full
    Neher-McGrath / IEEE 835 calculation; mutual heating depends on geometry, depth, spacing and load factor.
    """
    rows = load_table("duct_bank_derating")
    row = next((r for r in rows if int(r["n_loaded_ducts"]) >= n_loaded_ducts), None)
    if row is None:
        raise TableLookupError(f"duct-bank table covers up to {rows[-1]['n_loaded_ducts']} ducts")
    rhos = sorted(int(c.split("_")[1]) for c in row if c.startswith("rho_"))
    rho = min(max(rho_soil, rhos[0]), rhos[-1])
    lo = max(r for r in rhos if r <= rho)
    hi = min(r for r in rhos if r >= rho)
    flo, fhi = cell(row, f"rho_{lo}", "duct_bank_derating"), cell(row, f"rho_{hi}", "duct_bank_derating")
    return flo if hi == lo else flo + (fhi - flo) * (rho - lo) / (hi - lo)


# ================================================================= short circuit
def cable_impedance_ohm(size, material: str, L_ft: float, conduit: str = "steel", n_parallel: int = 1) -> complex:
    """Per-phase cable impedance R + jX (ohm) for ``L_ft`` one-way, from Table 9 (75 C), / n_parallel."""
    rk, xk = conductor_impedance_per_kft(size, material, conduit)
    return complex(rk, xk) * L_ft / 1000 / n_parallel


def short_circuit_at_bus(V_LL: float, Z_source_ohm: complex, Z_cable_ohm: complex = 0j, phases: int = 3) -> float:
    """Three-phase bolted fault current (A rms symmetrical) at a bus: I = V_LL / (sqrt(3) * |Z_src + Z_cable|).

    Ohmic method (IEEE 141 ch. 4); all impedances referred to the bus voltage. For single-phase pass
    ``phases=1``: I = V / |Z_total| with V and Z for the loop. Transformer impedance may be included in
    ``Z_source_ohm`` via Z = Z% / 100 * V^2 / (kVA*1000).
    """
    z = abs(Z_source_ohm + Z_cable_ohm)
    if z == 0:
        raise ValueError("total impedance is zero")
    return V_LL / (math.sqrt(3) * z) if phases == 3 else V_LL / z


def short_circuit_pu(V_LL: float, Z_total_pu: complex, MVA_base: float) -> float:
    """Fault current (A) by the per-unit method: I_base = MVA*1e6 / (sqrt(3) V); I_sc = I_base / |Z_pu|."""
    return MVA_base * 1e6 / (math.sqrt(3) * V_LL) / abs(Z_total_pu)


def transformer_fla(kVA: float, V: float, phases: int = 3) -> float:
    """Full-load amperes: kVA*1000 / (sqrt(3) V) for 3-phase, kVA*1000 / V for single-phase (NEC 450.3 basis)."""
    return kVA * 1000 / (math.sqrt(3) * V) if phases == 3 else kVA * 1000 / V


def transformer_fault_current(kVA: float, V_sec: float, Z_pct: float, phases: int = 3,
                              source_MVA: float | None = None) -> float:
    """Secondary bolted fault current (A): I_sc = FLA / (Z_pu_xfmr + Z_pu_source), per-unit on the kVA base.

    ``source_MVA`` = available utility short-circuit MVA; None = infinite bus (conservative maximum).
    Impedances treated as magnitudes (no X/R combination), which is slightly conservative.
    """
    z = Z_pct / 100
    if source_MVA:
        z += kVA / 1000 / source_MVA
    return transformer_fla(kVA, V_sec, phases) / z


# ================================================================= OCPD and grounding
def standard_ocpd(I_A: float, next_size_up: bool = True) -> int:
    """Standard rating per NEC 240.6(A): next size >= I_A, or the largest size <= I_A when ``next_size_up=False``."""
    if next_size_up:
        for s in STANDARD_OCPD_A:
            if s >= I_A:
                return s
        raise ValueError(f"{I_A} A exceeds the largest standard rating {STANDARD_OCPD_A[-1]} A")
    below = [s for s in STANDARD_OCPD_A if s <= I_A]
    if not below:
        raise ValueError(f"{I_A} A is below the smallest standard rating 15 A")
    return below[-1]


def ocpd_for_conductor(conductor_ampacity_A: float) -> int:
    """Maximum OCPD protecting a conductor, NEC 240.4(B)/(C): next size up permitted only up to 800 A."""
    up = standard_ocpd(conductor_ampacity_A, True)
    return up if up <= 800 else standard_ocpd(conductor_ampacity_A, False)


def egc_size(ocpd_A: float, material: str = "cu") -> str:
    """Minimum equipment grounding conductor, NEC Table 250.122 (wire type), by OCPD rating ahead of the equipment.

    Note 250.122(B): increase proportionally when ungrounded conductors are upsized for voltage drop.
    """
    col = f"egc_{material_key(material)}"
    for r in load_table("nec_250_122"):
        if float(r["ocpd_max_A"]) >= ocpd_A:
            return r[col]
    raise TableLookupError(f"Table 250.122 has no entry for an OCPD of {ocpd_A} A")


def gec_size(service_conductor_size, service_material: str = "cu", gec_material: str = "cu") -> str:
    """Grounding electrode conductor, NEC Table 250.66, by largest ungrounded service-entrance conductor.

    For parallel sets pass the size whose area equals the total (Table 250.66 refers to equivalent area).
    """
    key = f"max_{material_key(service_material)}"
    area = _area_cmil(service_conductor_size)
    for r in load_table("nec_250_66"):
        if r[key] == "" or area <= _area_cmil(r[key]):
            return r[f"gec_{material_key(gec_material)}"]
    raise TableLookupError("Table 250.66 lookup failed")


def _area_cmil(size) -> float:
    """Circular-mil area (Ch. 9 Table 8); accepts non-standard kcmil thresholds such as 1100 (Table 250.66)."""
    s = str(size).strip().lower().replace("kcmil", "").strip()
    if s.isdigit() and int(s) >= 250:
        return int(s) * 1000.0
    return cell(row_by_size("nec_ch9_t8", size), "area_cmil", "nec_ch9_t8")


# ================================================================= conduit fill (Ch. 9 T1, T4, T5)
@dataclass(frozen=True)
class ConduitFillResult:
    conduit_type: str
    trade_size: str | None        #: evaluated size (given), or the minimum found
    min_trade_size: str | None    #: smallest size that fits (search over the table)
    conductor_area_in2: float
    allowed_area_in2: float       #: allowed fill area of ``trade_size`` (Table 4 column for n conductors)
    max_fill_pct: int             #: 53 / 31 / 40 per Chapter 9 Table 1
    fill_pct: float               #: conductor area / total internal area * 100
    ok: bool


def conduit_fill(conductors: list[tuple], conduit_type: str = "emt", trade_size: str | None = None,
                 nipple: bool = False) -> ConduitFillResult:
    """Conduit fill per NEC Chapter 9 Table 1 (53 % one conductor, 31 % two, 40 % over two; 60 % nipples).

    ``conductors`` = [(size, insulation, count)] with insulation ``"thhn"`` (THHN/THWN/THWN-2) or ``"xhhw"``
    (XHHW/XHHW-2); areas from Table 5, conduit areas from Table 4 (``"emt"`` or ``"pvc40"``). With
    ``trade_size`` given, checks that size; otherwise returns the minimum trade size that fits.
    """
    rows = load_table("nec_ch9_t4_t5")
    n = sum(int(c) for _, _, c in conductors)
    area = 0.0
    for size, ins, count in conductors:
        row = next((r for r in rows if r["kind"] == "conductor" and r["type"] == ins.lower()
                    and r["key"] == normalize_size(size)), None)
        if row is None:
            raise TableLookupError(f"Table 5 has no area for {size} {ins}")
        area += cell(row, "area_total", "nec_ch9_t4_t5") * int(count)
    pct = 60 if nipple else (53 if n == 1 else 31 if n == 2 else 40)
    col = f"area_{pct}"
    conduits = [r for r in rows if r["kind"] == "conduit" and r["type"] == conduit_type.lower()]
    if not conduits:
        raise TableLookupError(f"Table 4 has no conduit type {conduit_type!r}")
    fits = next((r for r in conduits if cell(r, col, "nec_ch9_t4_t5") >= area), None)
    min_ts = fits["key"] if fits else None
    chosen = next((r for r in conduits if r["key"] == trade_size), None) if trade_size else fits
    if trade_size and chosen is None:
        raise TableLookupError(f"Table 4 has no {conduit_type} trade size {trade_size!r}")
    if chosen is None:
        return ConduitFillResult(conduit_type, None, None, area, 0.0, pct, math.inf, False)
    allowed = cell(chosen, col, "nec_ch9_t4_t5")
    return ConduitFillResult(conduit_type, chosen["key"], min_ts, area, allowed, pct,
                             100 * area / cell(chosen, "area_total", "nec_ch9_t4_t5"), area <= allowed)


# ================================================================= loads (Articles 210, 215, 430)
def continuous_load_A(I_continuous_A: float, I_noncontinuous_A: float = 0.0) -> float:
    """Minimum conductor/OCPD ampacity: 125 % of continuous + 100 % of noncontinuous load (NEC 210.19(A), 215.2(A), 215.3)."""
    return 1.25 * I_continuous_A + I_noncontinuous_A


def motor_branch_conductor_A(motor_FLC_A: float) -> float:
    """Single motor branch-circuit conductor ampacity: 125 % of the Table 430.248/250 full-load current (NEC 430.22)."""
    return 1.25 * motor_FLC_A


def motor_feeder_conductor_A(motor_FLC_A: list[float], other_load_A: float = 0.0) -> float:
    """Feeder supplying several motors: 125 % of the largest FLC + sum of the others + other loads (NEC 430.24)."""
    if not motor_FLC_A:
        return other_load_A
    return 1.25 * max(motor_FLC_A) + sum(motor_FLC_A) - max(motor_FLC_A) + other_load_A


# ================================================================= medium voltage (placeholder)
@dataclass(frozen=True)
class MVAmpacity:
    size: str
    basis: str
    ampacity_A: float
    placeholder: bool
    note: str


def mv_ampacity(size, basis: str = "uq_duct", temp_C: int = 90) -> MVAmpacity:
    """15 kV class copper cable ampacity from the PLACEHOLDER table ``mv_ampacity_15kv.csv``.

    ``basis`` ``"uq_duct"`` (three single conductors in underground ducts, one circuit, rho 90, NEC
    310.60(C)(77) style) or ``"air"`` (NEC 310.60(C)(69) style). Values are approximate screening numbers;
    the result carries ``placeholder=True`` and must be replaced by manufacturer data for a final design.
    """
    r = row_by_size("mv_ampacity_15kv", size)
    col = f"cu_{temp_C}C_{basis}_A"
    return MVAmpacity(r["size"], basis, cell(r, col, "mv_ampacity_15kv"), is_placeholder(r),
                      "PLACEHOLDER MV ampacity: replace with manufacturer/Neher-McGrath value")


# ================================================================= cost roll-up
@dataclass(frozen=True)
class CostResult:
    size: str
    material: str
    L_ft: float
    n_conductors: int
    material_usd: float
    install_usd: float
    total_usd: float
    placeholder: bool
    unit_costs: dict = field(default_factory=dict)


def conductor_cost(size, material: str, L_ft: float, n_conductors: int = 3,
                   unit_costs: dict | None = None) -> CostResult:
    """Conductor material + raceway installation cost: n * L * material_usd_per_ft + L * install_usd_per_ft.

    ``unit_costs`` = {"material_usd_per_ft", "install_usd_per_ft"} overrides the PLACEHOLDER table
    ``conductor_unit_costs.csv`` (then ``placeholder=False``). Table values are typical order-of-magnitude
    numbers for comparing alternatives only, not an estimate.
    """
    s, m = normalize_size(size), material_key(material)
    if unit_costs:
        uc, ph = dict(unit_costs), False
    else:
        row = next((r for r in load_table("conductor_unit_costs") if r["size"] == s and r["material"] == m), None)
        if row is None:
            raise TableLookupError(f"no placeholder unit cost for {s} {m}; pass unit_costs=")
        uc = {k: cell(row, k, "conductor_unit_costs") for k in ("material_usd_per_ft", "install_usd_per_ft")}
        ph = is_placeholder(row)
    mat = n_conductors * L_ft * uc["material_usd_per_ft"]
    inst = L_ft * uc.get("install_usd_per_ft", 0.0)
    return CostResult(s, m, L_ft, n_conductors, mat, inst, mat + inst, ph, uc)


# ================================================================= one-line (text)
def one_line_text(nodes: list[tuple[str, str]], edges: list[tuple[str, str, str]]) -> str:
    """Plain-text one-line diagram for memos: nodes = [(id, label)], edges = [(from_id, to_id, label)].

    Renders a vertical chain in node order with each connecting feeder labelled; branches that do not
    follow the chain are listed below. No graphics dependency.
    """
    labels = dict(nodes)
    order = [n for n, _ in nodes]
    by_pair = {(a, b): lab for a, b, lab in edges}
    lines = []
    for i, n in enumerate(order):
        lines.append(f"[{n}] {labels[n]}")
        if i + 1 < len(order):
            lab = by_pair.pop((n, order[i + 1]), None)
            lines.append(f"   |  {lab}" if lab else "   |")
    for (a, b), lab in by_pair.items():
        lines.append(f"[{a}] --({lab})--> [{b}]")
    return "\n".join(lines)


# ================================================================= design helpers (electrical_design.py)
# Imported last so electrical_design can import the table helpers above without a circular-import failure.
from .electrical_design import (arc_flash_incident_energy, conduit_and_tray_fill, feeder_ocpd,  # noqa: E402
                                hosting_capacity_screen, kitchen_demand_VA, lighting_demand_VA,
                                mv_cable_select, panel_schedule, ppe_category_70E,
                                pv_interconnection_checks, receptacle_demand_VA, short_circuit_series,
                                transformer_loading, voltage_regulation_feeder)
