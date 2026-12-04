"""Tests for toolkit.engcalc.energy (EnergyPlus .idf parser, output totals, bin method)."""
import pytest

from toolkit.engcalc import energy as e

IDF = """!-Generator IDFEditor 1.50
Version,
    23.2;                    !- Version Identifier

Building,
    Test Building,           !- Name
    0,                       !- North Axis {deg}
    City;                    !- Terrain

Zone, Zone 1, 0, 0, 0, 0, 1, 1, autocalculate, autocalculate;
Zone,
    Zone 2,                  !- Name
    0;                       !- Direction of Relative North {deg}

BuildingSurface:Detailed,
    Wall 1, Wall, ExtWall, Zone 1, , Outdoors, , SunExposed, WindExposed, 0.5, 4,
    0, 0, 3, 0, 0, 0, 10, 0, 0, 10, 0, 3;
BuildingSurface:Detailed, Floor 1, Floor, Slab, Zone 1, , Ground, , NoSun, NoWind, 0, 4, 0,0,0, 0,10,0, 10,10,0, 10,0,0;
FenestrationSurface:Detailed, Win 1, Window, Glz, Wall 1, , 0.5, , , 4, 1,0,2, 1,0,1, 3,0,1, 3,0,2;

Schedule:Compact,
    Always On,               !- Name
    Fraction,                !- Schedule Type Limits Name
    Through: 12/31, For: AllDays, Until: 24:00, 1.0;

Material, Concrete, MediumRough, 0.2, 1.7, 2300, 900;
Construction, ExtWall, Concrete;
SizingPeriod:DesignDay, Summer DD, 7, 21, SummerDesignDay, 33, 10;
AirLoopHVAC, AHU-1, , , 2.0;
Fan:VariableVolume, SF-1, Always On, 0.6, 500;
Coil:Cooling:Water, CC-1, Always On;
Chiller:Electric:EIR, CH-1, 350000, 5.5;
"""


@pytest.fixture
def idf_path(tmp_path):
    p = tmp_path / "model.idf"
    p.write_text(IDF)
    return str(p)


def test_idf_read_counts_and_fields(idf_path):
    objs = e.idf_read(idf_path)
    assert sum(len(v) for v in objs.values()) == 15
    assert len(objs["Zone"]) == 2
    assert objs["Zone"][0]["name"] == "Zone 1"
    assert objs["Zone"][0]["fields"][6] == "1"
    assert objs["Building"][0]["fields"] == ["Test Building", "0", "City"]
    assert objs["Version"][0]["fields"] == ["23.2"]
    assert objs["BuildingSurface:Detailed"][0]["fields"][4] == ""      # blank field kept
    assert e.idf_objects(objs, "zone")[1]["name"] == "Zone 2"           # case-insensitive lookup


def test_idf_summary(idf_path):
    s = e.idf_summary(idf_path)
    assert s["version"] == "23.2"
    assert s["zones"] == ["Zone 1", "Zone 2"]
    assert s["surfaces"]["BuildingSurface:Detailed"] == 2
    assert s["surfaces"]["FenestrationSurface:Detailed"] == 1
    assert s["schedules"] == ["Always On"]
    assert s["design_days"] == ["Summer DD"]
    assert {"AirLoopHVAC", "Fan:VariableVolume", "Coil:Cooling:Water", "Chiller:Electric:EIR"} <= set(s["hvac"])
    assert s["hvac"]["Chiller:Electric:EIR"] == ["CH-1"]
    assert s["object_count"] == 15
    assert s["constructions"] == ["ExtWall"]


def test_idf_write_round_trip(idf_path, tmp_path):
    objs = e.idf_read(idf_path)
    out = tmp_path / "copy.idf"
    e.idf_write(objs, str(out))
    again = e.idf_read(str(out))
    assert {k: len(v) for k, v in again.items()} == {k: len(v) for k, v in objs.items()}
    assert again["Zone"][1]["fields"] == objs["Zone"][1]["fields"]


def test_output_csv_totals(tmp_path):
    p = tmp_path / "eplusout.csv"
    p.write_text("Date/Time,Electricity:Facility [J](Hourly),InteriorLights:Electricity [J](Hourly),"
                 "NaturalGas:Facility [J](Hourly),Zone Mean Air Temperature [C](Hourly)\n"
                 " 01/01  01:00:00,3600000,1800000,105506000,21.0\n"
                 " 01/01  02:00:00,7200000,1800000,105506000,21.5\n"
                 " 01/01  03:00:00,3600000,0,0,22.0\n")
    t = e.output_totals(str(p))
    assert t["Electricity:Facility"]["kWh"] == pytest.approx(4.0)
    assert t["InteriorLights:Electricity"]["kWh"] == pytest.approx(1.0)
    assert t["NaturalGas:Facility"]["therms"] == pytest.approx(2.0, rel=1e-4)
    assert t["NaturalGas:Facility"]["kWh"] == pytest.approx(2 * 105506000 / 3.6e6)
    assert "Zone Mean Air Temperature" not in t                       # not an energy column
    assert t["Electricity:Facility"]["rows"] == 3
    by = e.end_use_summary(t)
    assert by["electricity_kWh"] == pytest.approx(4.0)
    assert by["gas_therms"] == pytest.approx(2.0, rel=1e-4)


def test_eso_totals(tmp_path):
    p = tmp_path / "eplusout.eso"
    p.write_text("Program Version,EnergyPlus\n1,5,Environment Title[],Latitude[deg]\n"
                 "6,2,Electricity:Facility [J] !Hourly\n7,2,NaturalGas:Facility [J] !Hourly\n"
                 "End of Data Dictionary\n1,RUN PERIOD 1,0,0,0,0\n2,1,1,0,1,0,60,Hourly\n6,3600000\n7,0\n"
                 "2,1,1,0,2,0,60,Hourly\n6,3600000\n7,105506000\nEnd of Data\n")
    t = e.eso_totals(str(p))
    assert t["Electricity:Facility"]["kWh"] == pytest.approx(2.0)
    assert t["NaturalGas:Facility"]["therms"] == pytest.approx(1.0, rel=1e-4)


def test_bin_method_and_degree_days():
    load = lambda T: max(0.0, 10.0 * (T - 55))                  # kW
    out = e.bin_method(load, weather_bins=[(60, 100), (70, 50), (40, 30)])
    assert out["kWh"] == pytest.approx(50 * 100 + 150 * 50)
    assert out["hours"] == 180
    tab = e.bin_method([(55, 0), (65, 100), (75, 200)], weather_bins=[(60, 10)])   # interpolated 50 kW
    assert tab["kWh"] == pytest.approx(500)
    dd = e.degree_days([70, 50, 65, 80], base_F=65)
    assert dd == {"HDD": 15.0, "CDD": 20.0}
