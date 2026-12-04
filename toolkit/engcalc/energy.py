"""EnergyPlus file helpers without running EnergyPlus: a pure-text ``.idf`` parser (objects grouped by class),
model summary (zones, surfaces, HVAC objects, schedules, design days), ``.idf`` writer, annual energy totals from
an EnergyPlus output ``.csv`` (ReadVarsESO style) or ``.eso`` file, a bin-method energy estimate and degree days.

Sources: EnergyPlus *Input Output Reference* (IDF syntax: fields separated by commas, objects end with ``;``,
``!`` starts a comment), *Output Details and Examples* (.eso / .csv layout); ASHRAE Handbook-Fundamentals Ch. 19
(bin and degree-day methods). Energy: 1 kWh = 3.6e6 J; 1 therm = 105.506e6 J = 29.3001 kWh.
"""
from __future__ import annotations

import csv
import re
from collections import OrderedDict
from typing import Callable, Sequence

__all__ = ["idf_read", "idf_parse", "idf_objects", "idf_summary", "idf_write", "output_totals", "eso_totals",
           "end_use_summary", "bin_method", "degree_days", "J_PER_KWH", "J_PER_THERM"]

J_PER_KWH = 3.6e6
J_PER_THERM = 105.506e6
HVAC_PREFIXES = ("AirLoopHVAC", "ZoneHVAC", "Fan:", "Coil:", "Chiller:", "Boiler:", "CoolingTower:", "Pump:",
                 "PlantLoop", "CondenserLoop", "HeatExchanger:", "WaterHeater:", "AirTerminal:", "Humidifier:",
                 "EvaporativeCooler:", "HeatPump:", "Controller:", "SetpointManager:", "AvailabilityManager:",
                 "Sizing:", "DesignSpecification:OutdoorAir", "HVACTemplate:", "ThermalStorage:", "Refrigeration:")


# --- IDF ----------------------------------------------------------------------------------------
def idf_parse(text: str) -> "OrderedDict[str, list[dict]]":
    """Parse IDF text into {class_name: [{"name": first field, "fields": [str, ...]}, ...]}, preserving file order
    and the class spelling of the first occurrence. Comments (``!`` to end of line) are dropped; blank fields
    are kept as empty strings; surrounding whitespace is stripped (EnergyPlus IO Reference, "IDF syntax")."""
    body = "\n".join(line.split("!", 1)[0] for line in text.splitlines())
    objs: "OrderedDict[str, list[dict]]" = OrderedDict()
    keys_lower: dict[str, str] = {}
    for chunk in body.split(";"):
        if not chunk.strip():
            continue
        parts = [p.strip() for p in chunk.split(",")]
        cls, fields = parts[0], parts[1:]
        if not cls:
            continue
        key = keys_lower.setdefault(cls.lower(), cls)
        objs.setdefault(key, []).append({"name": fields[0] if fields else "", "fields": fields})
    return objs


def idf_read(path: str) -> "OrderedDict[str, list[dict]]":
    """Read an ``.idf`` file with :func:`idf_parse` (latin-1 fallback for odd encodings)."""
    try:
        text = open(path, encoding="utf-8").read()
    except UnicodeDecodeError:
        text = open(path, encoding="latin-1").read()
    return idf_parse(text)


def idf_objects(objs: dict, class_name: str) -> list[dict]:
    """Objects of one class, case-insensitive on the class name (``[]`` when absent)."""
    for k, v in objs.items():
        if k.lower() == class_name.lower():
            return v
    return []


def idf_summary(path_or_objs) -> dict:
    """Model inventory: version, building name, zones, surface counts by class, constructions, materials,
    schedules (all ``Schedule:*`` names), design days, run periods, HVAC objects {class: [names]} (classes
    matching HVAC_PREFIXES), object_count and class_counts."""
    objs = idf_read(path_or_objs) if isinstance(path_or_objs, str) else path_or_objs
    names = lambda cls: [o["name"] for o in idf_objects(objs, cls)]
    surf = {k: len(v) for k, v in objs.items() if k.lower() in {"buildingsurface:detailed", "fenestrationsurface:detailed",
                                                                 "wall:detailed", "roofceiling:detailed", "floor:detailed",
                                                                 "window", "door", "shading:building:detailed", "shading:zone:detailed"}}
    hvac = {k: [o["name"] for o in v] for k, v in objs.items() if any(k.lower().startswith(p.lower()) for p in HVAC_PREFIXES)}
    sched = [o["name"] for k, v in objs.items() if k.lower().startswith("schedule:") and k.lower() != "scheduletypelimits" for o in v]
    ver = idf_objects(objs, "Version")
    return {"version": ver[0]["fields"][0] if ver else None, "building": names("Building")[:1] or [None],
            "zones": names("Zone"), "surfaces": surf, "constructions": names("Construction"),
            "materials": [o["name"] for k, v in objs.items() if k.lower().startswith("material") or k.lower().startswith("windowmaterial") for o in v],
            "schedules": sched, "design_days": names("SizingPeriod:DesignDay"), "run_periods": names("RunPeriod"),
            "hvac": hvac, "object_count": sum(len(v) for v in objs.values()),
            "class_counts": {k: len(v) for k, v in objs.items()}}


def idf_write(objs: dict, path: str) -> None:
    """Write objects back as IDF text (one field per line, class order preserved); round-trips :func:`idf_read`."""
    lines = []
    for cls, items in objs.items():
        for o in items:
            f = o["fields"]
            if not f:
                lines.append(f"{cls};\n")
                continue
            lines.append(f"{cls},\n" + "".join(f"    {v}{',' if i < len(f) - 1 else ';'}\n" for i, v in enumerate(f)) + "\n")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("".join(lines))


# --- outputs ------------------------------------------------------------------------------------
_COL = re.compile(r"^(?P<name>.+?)\s*\[(?P<unit>[^\]]*)\]\s*(\((?P<freq>[^)]*)\))?\s*$")


def _energy_entry(name: str, unit: str, total: float, rows: int) -> dict | None:
    u = unit.strip()
    if u == "J":
        J = total
    elif u == "kWh":
        J = total * J_PER_KWH
    elif u == "GJ":
        J = total * 1e9
    else:
        return None
    return {"J": J, "kWh": J / J_PER_KWH, "therms": J / J_PER_THERM, "MBtu": J / 1.0550559e9, "unit": u, "rows": rows}


def output_totals(path: str) -> dict:
    """Sum every energy column (unit J, kWh or GJ) of an EnergyPlus output CSV (eplusout.csv / eplusmtr.csv as
    produced by ReadVarsESO: header "Name [unit](Frequency)"). Returns {variable_name: {J, kWh, therms, MBtu,
    unit, rows}}; non-energy columns (temperatures, etc.) are skipped. Blank cells count as 0."""
    with open(path, newline="", encoding="utf-8", errors="replace") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        sums = [0.0] * len(header)
        n = 0
        for row in reader:
            if not row or not row[0].strip():
                continue
            n += 1
            for i, cell in enumerate(row[1:], start=1):
                if i < len(sums) and cell.strip():
                    try:
                        sums[i] += float(cell)
                    except ValueError:
                        pass
    out = {}
    for i, col in enumerate(header[1:], start=1):
        m = _COL.match(col.strip())
        if not m:
            continue
        e = _energy_entry(m["name"], m["unit"], sums[i], n)
        if e:
            e["frequency"] = m["freq"]
            out[m["name"].strip()] = e
    return out


def eso_totals(path: str) -> dict:
    """Sum energy variables in an ``.eso`` file: data-dictionary lines "id,n,Name [unit] !Freq" up to
    "End of Data Dictionary", then "id,value" records (EnergyPlus Output Details §"eplusout.eso")."""
    names: dict[str, tuple[str, str]] = {}
    sums: dict[str, float] = {}
    rows: dict[str, int] = {}
    in_dict = True
    for line in open(path, encoding="utf-8", errors="replace"):
        line = line.strip()
        if in_dict:
            if line.startswith("End of Data Dictionary"):
                in_dict = False
                continue
            parts = line.split(",", 2)
            if len(parts) == 3 and parts[0].isdigit():
                m = _COL.match(parts[2].split("!")[0].strip())
                if m:
                    names[parts[0]] = (m["name"].strip(), m["unit"])
            continue
        if line.startswith("End of Data"):
            break
        parts = line.split(",")
        if parts[0] in names and len(parts) == 2:
            try:
                sums[parts[0]] = sums.get(parts[0], 0.0) + float(parts[1])
                rows[parts[0]] = rows.get(parts[0], 0) + 1
            except ValueError:
                pass
    out = {}
    for k, (name, unit) in names.items():
        e = _energy_entry(name, unit, sums.get(k, 0.0), rows.get(k, 0))
        if e:
            out[name] = e
    return out


def end_use_summary(totals: dict) -> dict:
    """Roll output_totals / eso_totals up to electricity_kWh, gas_therms, district kWh and other, using the
    "Electricity:Facility" / "NaturalGas:Facility" (or "Gas:Facility") meters when present, else the sum of
    variables whose name ends with ":Electricity" / ":NaturalGas"."""
    def pick(meter_names, suffix, key):
        for mname in meter_names:
            if mname in totals:
                return totals[mname][key]
        return sum(v[key] for n, v in totals.items() if n.endswith(suffix))
    return {"electricity_kWh": pick(["Electricity:Facility"], ":Electricity", "kWh"),
            "gas_therms": pick(["NaturalGas:Facility", "Gas:Facility"], ":NaturalGas", "therms"),
            "gas_kWh": pick(["NaturalGas:Facility", "Gas:Facility"], ":NaturalGas", "kWh"),
            "district_cooling_kWh": pick(["DistrictCooling:Facility"], ":DistrictCooling", "kWh"),
            "district_heating_kWh": pick(["DistrictHeating:Facility", "DistrictHeatingWater:Facility"], ":DistrictHeating", "kWh")}


# --- bin method / degree days ---------------------------------------------------------------------
def bin_method(load_curve: Callable[[float], float] | Sequence[tuple[float, float]],
               weather_bins: Sequence[tuple[float, float]]) -> dict:
    """Bin-method energy (ASHRAE Fundamentals Ch. 19 "bin method"): kWh = sum load(T_bin) x hours. ``load_curve``
    is a callable T -> kW or (T, kW) points interpolated linearly (clamped). Returns kWh, hours, per-bin rows."""
    if callable(load_curve):
        f = load_curve
    else:
        pts = sorted((float(t), float(k)) for t, k in load_curve)

        def f(T):
            if T <= pts[0][0]:
                return pts[0][1]
            for (t0, k0), (t1, k1) in zip(pts, pts[1:]):
                if t0 <= T <= t1:
                    return k0 + (k1 - k0) * (T - t0) / (t1 - t0)
            return pts[-1][1]
    rows = [{"T": T, "hours": h, "kW": f(T), "kWh": f(T) * h} for T, h in weather_bins]
    return {"kWh": sum(r["kWh"] for r in rows), "hours": sum(h for _, h in weather_bins), "bins": rows}


def degree_days(daily_mean_temps: Sequence[float], base_F: float = 65.0) -> dict:
    """Heating and cooling degree-days from daily mean temperatures (ASHRAE Fundamentals Ch. 19 / Ch. 14):
    HDD = sum max(base - T, 0), CDD = sum max(T - base, 0)."""
    return {"HDD": sum(max(base_F - t, 0.0) for t in daily_mean_temps),
            "CDD": sum(max(t - base_F, 0.0) for t in daily_mean_temps)}
