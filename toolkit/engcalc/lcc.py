"""Life-cycle cost helpers: NPV, annuity / capital recovery, escalated series present worth, simple payback,
and a multi-alternative LCC table written to xlsx with live formulas (openpyxl) and returned as a dict.

Formulas follow NIST Handbook 135 "Life-Cycle Costing Manual for the Federal Energy Management Program"
(Ch. 2 and App. A) and Blank & Tarquin, *Engineering Economy*, Ch. 2. Money is in whatever currency the
caller uses; rates are decimal fractions (0.03 = 3 %); costs occur at end of year t (year 0 = capital).
"""
from __future__ import annotations

import math
from typing import Sequence

__all__ = ["npv", "single_present_value", "uniform_present_value", "capital_recovery_factor", "annuity",
           "present_value_of_annuity", "escalated_upv", "escalated_series_pw", "simple_payback_years", "table",
           "sensitivity"]


def npv(rate: float, cashflows: Sequence[float]) -> float:
    """Net present value: sum cashflows[t] / (1 + rate)^t, with cashflows[0] at t = 0 (NIST HB 135 eq. 2-1)."""
    return sum(cf / (1.0 + rate) ** t for t, cf in enumerate(cashflows))


def single_present_value(rate: float, year: float) -> float:
    """SPV factor 1 / (1 + d)^t (NIST HB 135 eq. 2-6)."""
    return 1.0 / (1.0 + rate) ** year


def uniform_present_value(rate: float, years: int) -> float:
    """UPV factor ((1+d)^n - 1) / (d (1+d)^n) for a level annual amount, years 1..n (NIST HB 135 eq. 2-8).
    Equals n when d = 0."""
    if rate == 0:
        return float(years)
    g = (1.0 + rate) ** years
    return (g - 1.0) / (rate * g)


def capital_recovery_factor(rate: float, years: int) -> float:
    """CRF = d (1+d)^n / ((1+d)^n - 1) = 1 / UPV (Blank & Tarquin eq. 2.11): level payment per unit of principal."""
    return 1.0 / uniform_present_value(rate, years)


def annuity(principal: float, rate: float, years: int) -> float:
    """Equivalent uniform annual cost of a present amount: A = P * CRF(d, n)."""
    return principal * capital_recovery_factor(rate, years)


def present_value_of_annuity(payment: float, rate: float, years: int) -> float:
    """Present value of a level annual payment for n years: P = A * UPV(d, n)."""
    return payment * uniform_present_value(rate, years)


def escalated_upv(rate: float, years: int, escalation: float) -> float:
    """UPV* with constant escalation e: sum_{t=1..n} ((1+e)/(1+d))^t (NIST HB 135 eq. 2-11 / App. A).
    Reduces to UPV when e = 0 and to n when e = d."""
    k = (1.0 + escalation) / (1.0 + rate)
    if abs(k - 1.0) < 1e-12:
        return float(years)
    return k * (1.0 - k**years) / (1.0 - k)


def escalated_series_pw(annual_cost: float, rate: float, years: int, escalation: float) -> float:
    """Present worth of an annual cost (year-1 price basis) escalating at e per year over n years, discounted at d."""
    return annual_cost * escalated_upv(rate, years, escalation)


def simple_payback_years(extra_capital: float, annual_savings: float) -> float:
    """Simple payback = incremental capital / annual savings (undiscounted, no escalation)."""
    if annual_savings <= 0:
        raise ValueError("annual_savings must be > 0 for a finite payback")
    return extra_capital / annual_savings


# --- LCC comparison table -----------------------------------------------------------------------
_ESC_KEYS = ("energy", "water", "general")


def _escalation_dict(escalation) -> dict[str, float]:
    if isinstance(escalation, dict):
        return {k: float(escalation.get(k, 0.0)) for k in _ESC_KEYS}
    return {k: float(escalation) for k in _ESC_KEYS}


def _alt_rows(alt: dict, years: int, rate: float, esc: dict[str, float]) -> list[dict]:
    """Per-year rows (year 0..n) with escalated nominal costs, discount factor and PV."""
    repl = {int(y): float(c) for y, c in alt.get("replacements", [])}
    rows = []
    for t in range(years + 1):
        if t == 0:
            e = w = m = 0.0
            r = 0.0
            cap = float(alt.get("capital", 0.0))
        else:
            e = float(alt.get("annual_energy", 0.0)) * (1 + esc["energy"]) ** t
            w = float(alt.get("annual_water", 0.0)) * (1 + esc["water"]) ** t
            m = float(alt.get("annual_maintenance", 0.0)) * (1 + esc["general"]) ** t
            r = repl.get(t, 0.0) * (1 + esc["general"]) ** t
            cap = 0.0
        df = single_present_value(rate, t)
        total = cap + e + w + m + r
        rows.append({"year": t, "capital": cap, "energy": e, "water": w, "maintenance": m, "replacement": r,
                     "total": total, "discount_factor": df, "pv": total * df})
    return rows


def table(alternatives: dict[str, dict], years: int = 25, rate: float = 0.03, escalation=0.0,
          path: str | None = None, base: str | None = None) -> dict:
    """25-year (default) LCC comparison of alternatives; optionally writes an xlsx with live formulas.

    ``alternatives`` = {name: {capital, annual_energy, annual_water, annual_maintenance,
    replacements: [(year, cost), ...]}} with annual costs in year-1 price basis. ``escalation`` is a single
    rate or {"energy", "water", "general"} (general applies to maintenance and replacements). Discounting
    is end-of-year at ``rate`` (NIST HB 135 Ch. 2). ``base`` (default: first alternative) is the reference
    for incremental capital, annual savings and simple payback.

    Returns {"rate", "years", "escalation", "base", "lowest", "alternatives": {name: {capital, pv_energy,
    pv_water, pv_maintenance, pv_replacement, lcc, annual_cost_year1, simple_payback_years, years: rows}}}.
    The xlsx has a Summary sheet (inputs in B2:B5, LCC summary with SUM formulas) and one sheet per
    alternative whose yearly escalation, discount-factor and PV cells are formulas referencing Summary.
    """
    esc = _escalation_dict(escalation)
    names = list(alternatives)
    if not names:
        raise ValueError("no alternatives")
    base = base or names[0]
    out: dict = {"rate": rate, "years": years, "escalation": esc, "base": base, "alternatives": {}}
    for name in names:
        alt = alternatives[name]
        rows = _alt_rows(alt, years, rate, esc)
        pv = {k: sum(r[k] * r["discount_factor"] for r in rows[1:]) for k in ("energy", "water", "maintenance", "replacement")}
        cap = float(alt.get("capital", 0.0))
        out["alternatives"][name] = {
            "capital": cap, "pv_energy": pv["energy"], "pv_water": pv["water"], "pv_maintenance": pv["maintenance"],
            "pv_replacement": pv["replacement"], "lcc": cap + sum(pv.values()),
            "annual_cost_year1": sum(float(alt.get(k, 0.0)) for k in ("annual_energy", "annual_water", "annual_maintenance")),
            "years": rows}
    b = out["alternatives"][base]
    for name, a in out["alternatives"].items():
        a["incremental_capital"] = a["capital"] - b["capital"]
        a["annual_savings_year1"] = b["annual_cost_year1"] - a["annual_cost_year1"]
        a["simple_payback_years"] = (a["incremental_capital"] / a["annual_savings_year1"]
                                     if name != base and a["annual_savings_year1"] > 0 else math.nan)
    out["lowest"] = min(out["alternatives"], key=lambda n: out["alternatives"][n]["lcc"])
    if path:
        _write_xlsx(path, alternatives, out)
    return out


def sensitivity(alternatives: dict[str, dict], param: str, values: Sequence[float], *,
                years: int = 25, rate: float = 0.03, escalation=0.0, base: str | None = None) -> dict:
    """Compare present costs at each discount rate or annual-energy cost multiplier."""
    if param not in ("rate", "energy_multiplier"):
        raise ValueError("param must be rate or energy_multiplier")
    rows = []
    for value in values:
        candidates = alternatives
        if param == "energy_multiplier":
            candidates = {name: {**alt, "annual_energy": alt.get("annual_energy", 0.0) * value}
                          for name, alt in alternatives.items()}
        result = table(candidates, years=years, rate=value if param == "rate" else rate,
                       escalation=escalation, base=base)
        rows.append({"value": value, "lcc": {name: row["lcc"] for name, row in result["alternatives"].items()},
                     "lowest": result["lowest"]})
    return {"param": param, "rows": rows}


def _write_xlsx(path: str, alternatives: dict[str, dict], out: dict) -> None:
    """Workbook with Summary inputs and one formula-driven sheet per alternative."""
    import openpyxl
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Summary"
    bold = Font(bold=True)
    ws["A1"], ws["A1"].font = "Inputs", bold
    for i, (label, val) in enumerate([("Discount rate", out["rate"]), ("Study period (years)", out["years"]),
                                      ("Energy escalation", out["escalation"]["energy"]),
                                      ("Water escalation", out["escalation"]["water"]),
                                      ("General escalation (maint./replacement)", out["escalation"]["general"])], start=2):
        ws.cell(row=i, column=1, value=label)
        ws.cell(row=i, column=2, value=val)
    hdr = ["Alternative", "Capital", "PV energy", "PV water", "PV maintenance", "PV replacement", "LCC (PV)",
           "Incremental capital vs base", "Year-1 savings vs base", "Simple payback (yr)", "Lowest LCC"]
    ws.append([])
    ws.append(hdr)
    hdr_row = ws.max_row
    for c in ws[hdr_row]:
        c.font = bold
    n = out["years"]
    first_data = hdr_row + 1
    base_row = first_data + list(alternatives).index(out["base"])
    for name, alt in alternatives.items():
        sh = wb.create_sheet(title=_safe_sheet(name))
        q = f"'{sh.title}'"
        sh.append(["Year", "Capital", "Energy", "Water", "Maintenance", "Replacement", "Total", "Discount factor", "PV"])
        for c in sh[1]:
            c.font = bold
        repl = {int(y): float(c) for y, c in alt.get("replacements", [])}
        for t in range(n + 1):
            r = t + 2
            if t == 0:
                sh.append([0, "=$L$4", 0, 0, 0, 0, f"=SUM(B{r}:F{r})", "=1/(1+Summary!$B$2)^A2", f"=G{r}*H{r}"])
            else:
                sh.append([t, 0,
                           f"=$L$1*(1+Summary!$B$4)^A{r}",
                           f"=$L$2*(1+Summary!$B$5)^A{r}",
                           f"=$L$3*(1+Summary!$B$6)^A{r}",
                           f"={repl.get(t, 0.0)}*(1+Summary!$B$6)^A{r}",
                           f"=SUM(B{r}:F{r})", f"=1/(1+Summary!$B$2)^A{r}", f"=G{r}*H{r}"])
        # year-1 basis inputs (written after the rows so ws.append keeps year 0 on row 2)
        sh["K1"], sh["L1"] = "Annual energy (yr-1 basis)", float(alt.get("annual_energy", 0.0))
        sh["K2"], sh["L2"] = "Annual water (yr-1 basis)", float(alt.get("annual_water", 0.0))
        sh["K3"], sh["L3"] = "Annual maintenance (yr-1 basis)", float(alt.get("annual_maintenance", 0.0))
        sh["K4"], sh["L4"] = "Capital", float(alt.get("capital", 0.0))
        last = n + 2
        tot = last + 1
        sh.cell(row=tot, column=1, value="PV totals").font = bold
        for col in range(2, 8):
            L = get_column_letter(col)
            sh.cell(row=tot, column=col, value=f"=SUMPRODUCT({L}2:{L}{last},$H$2:$H${last})")
        sh.cell(row=tot, column=9, value=f"=SUM(I2:I{last})")
        rr = ws.max_row + 1
        ws.append([name, f"={q}!B{tot}", f"={q}!C{tot}", f"={q}!D{tot}", f"={q}!E{tot}", f"={q}!F{tot}",
                   f"=SUM(B{rr}:F{rr})", f"=B{rr}-$B${base_row}",
                   f"=({q}!L1+{q}!L2+{q}!L3)", None, None])
        # year-1 savings and payback relative to the base alternative
        bq = _q(out["base"])
        ws.cell(row=rr, column=9, value=f"=({bq}!L1+{bq}!L2+{bq}!L3)-({q}!L1+{q}!L2+{q}!L3)")
        ws.cell(row=rr, column=10, value=f'=IF(I{rr}>0,H{rr}/I{rr},"n/a")')
    last_alt = ws.max_row
    for rr in range(first_data, last_alt + 1):
        ws.cell(row=rr, column=11, value=f'=IF(G{rr}=MIN($G${first_data}:$G${last_alt}),"lowest","")')
    for col in range(1, 12):
        ws.column_dimensions[get_column_letter(col)].width = 22
    wb.save(path)


def _safe_sheet(name: str) -> str:
    bad = '[]:*?/\\'
    return "".join("_" if ch in bad else ch for ch in name)[:31]


def _q(name: str) -> str:
    return f"'{_safe_sheet(name)}'"
