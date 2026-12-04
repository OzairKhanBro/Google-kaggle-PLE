"""Hand-checked tests for toolkit.engcalc.lcc (life-cycle cost helpers)."""
import openpyxl
import pytest

from toolkit.engcalc import lcc


def test_npv_known_series():
    # -1000 at t0, +500 for 3 years at 10%: -1000 + 454.55 + 413.22 + 375.66 = 243.43
    assert lcc.npv(0.10, [-1000, 500, 500, 500]) == pytest.approx(243.43, abs=0.01)
    assert lcc.npv(0.0, [-1000, 500, 500, 500]) == pytest.approx(500)


def test_capital_recovery_and_upv():
    # CRF(5%, 10 yr) = 0.05 * 1.05^10 / (1.05^10 - 1) = 0.129505; UPV = 7.7217
    assert lcc.capital_recovery_factor(0.05, 10) == pytest.approx(0.129505, rel=1e-5)
    assert lcc.uniform_present_value(0.05, 10) == pytest.approx(7.7217, rel=1e-4)
    assert lcc.annuity(1000, 0.05, 10) == pytest.approx(129.505, rel=1e-5)
    assert lcc.present_value_of_annuity(129.505, 0.05, 10) == pytest.approx(1000, rel=1e-5)
    assert lcc.uniform_present_value(0.0, 10) == pytest.approx(10)


def test_escalated_series_present_worth():
    # UPV* (NIST Handbook 135 eq. 2-11): sum_{t=1..n} ((1+e)/(1+d))^t
    assert lcc.escalated_upv(0.05, 10, 0.0) == pytest.approx(lcc.uniform_present_value(0.05, 10))
    assert lcc.escalated_upv(0.05, 10, 0.05) == pytest.approx(10)  # e == d -> n
    # d = 3%, e = 2%, n = 25: k = 1.02/1.03 = 0.990291, k^25 = 0.7836 -> k (1 - k^25) / (1 - k) = 22.08
    assert lcc.escalated_upv(0.03, 25, 0.02) == pytest.approx(22.08, rel=1e-3)
    # a 1000/yr energy cost escalating 2% at 3% discount over 25 yr
    assert lcc.escalated_series_pw(1000, 0.03, 25, 0.02) == pytest.approx(22077, rel=1e-3)


def test_single_present_value_and_payback():
    assert lcc.single_present_value(0.05, 10) == pytest.approx(0.613913, rel=1e-5)
    assert lcc.simple_payback_years(10_000, 2_500) == pytest.approx(4.0)
    with pytest.raises(ValueError):
        lcc.simple_payback_years(10_000, 0)


def _alts():
    return {
        "Base": {"capital": 100_000, "annual_energy": 20_000, "annual_water": 2_000, "annual_maintenance": 3_000,
                 "replacements": [(15, 40_000)]},
        "Alt A": {"capital": 150_000, "annual_energy": 12_000, "annual_water": 1_000, "annual_maintenance": 2_500,
                 "replacements": []},
    }


def test_lcc_table_python_values():
    res = lcc.table(_alts(), years=25, rate=0.03, escalation={"energy": 0.02, "water": 0.03, "general": 0.0})
    base = res["alternatives"]["Base"]
    # PV energy = 20,000 * UPV*(3%, 25, 2%) = 20,000 * 22.077 = 441,532
    assert base["pv_energy"] == pytest.approx(20_000 * lcc.escalated_upv(0.03, 25, 0.02), rel=1e-9)
    # PV water with e == d: 2000 * 25 = 50,000
    assert base["pv_water"] == pytest.approx(50_000, rel=1e-9)
    assert base["pv_maintenance"] == pytest.approx(3_000 * lcc.uniform_present_value(0.03, 25), rel=1e-9)
    # replacement 40,000 at year 15: 40,000 / 1.03^15 = 25,675
    assert base["pv_replacement"] == pytest.approx(40_000 / 1.03**15, rel=1e-9)
    assert base["lcc"] == pytest.approx(100_000 + base["pv_energy"] + 50_000 + base["pv_maintenance"] + base["pv_replacement"])
    assert len(base["years"]) == 26  # year 0..25
    assert res["lowest"] in ("Base", "Alt A")
    alt = res["alternatives"]["Alt A"]
    assert res["lowest"] == ("Base" if base["lcc"] < alt["lcc"] else "Alt A")
    assert res["alternatives"]["Alt A"]["simple_payback_years"] == pytest.approx(50_000 / 9_500)


def test_lcc_table_xlsx_formulas(tmp_path):
    out = tmp_path / "lcc.xlsx"
    res = lcc.table(_alts(), years=25, rate=0.03, escalation=0.02, path=str(out))
    assert out.exists()
    wb = openpyxl.load_workbook(out)  # formulas preserved as strings
    assert "Summary" in wb.sheetnames and "Base" in wb.sheetnames and "Alt A" in wb.sheetnames
    ws = wb["Base"]
    formulas = [c.value for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("=")]
    assert len(formulas) > 25 * 5  # per-year escalation, discount factor and PV formulas are live
    assert any("Summary!" in f for f in formulas)  # inputs referenced from the Summary sheet
    summ = wb["Summary"]
    lcc_cells = [c.value for row in summ.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("=SUM")]
    assert lcc_cells
    # cached python values are also stored next to the formulas for readers without a calc engine
    assert res["alternatives"]["Base"]["lcc"] > 0


def test_lcc_xlsx_replacement_and_capital_formulas(tmp_path):
    out = tmp_path / "lcc2.xlsx"
    lcc.table(_alts(), years=25, rate=0.03, escalation=0.0, path=str(out))
    ws = openpyxl.load_workbook(out)["Base"]
    assert ws["A1"].value == "Year" and ws["A2"].value == 0 and ws["B2"].value == "=$L$4" and ws["L4"].value == 100_000
    # year 15 is row 17: replacement escalates with the general rate
    assert ws["A17"].value == 15 and ws["F17"].value == "=40000.0*(1+Summary!$B$6)^A17"
    assert ws["H17"].value == "=1/(1+Summary!$B$2)^A17"


def test_sensitivity_on_discount_rate():
    alts = {"base": {"capital": 100, "annual_energy": 20}, "eff": {"capital": 180, "annual_energy": 12}}
    s = lcc.sensitivity(alts, "rate", [0.0, 0.03, 0.10], years=20)
    assert [r["value"] for r in s["rows"]] == [0.0, 0.03, 0.10]
    assert s["rows"][0]["lcc"]["base"] == pytest.approx(100 + 20 * 20)
    assert s["rows"][0]["lowest"] == "eff" and s["rows"][2]["lowest"] == "base"
    assert s["rows"][1]["lcc"]["eff"] == pytest.approx(lcc.table(alts, years=20, rate=0.03)["alternatives"]["eff"]["lcc"])
    e = lcc.sensitivity(alts, "energy_multiplier", [0.5, 1.5], years=20, rate=0.03)
    assert e["rows"][0]["lcc"]["base"] == pytest.approx(100 + 0.5 * 20 * lcc.uniform_present_value(0.03, 20))
