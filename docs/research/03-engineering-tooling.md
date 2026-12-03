# 03 - Engineering tooling for the Physical-Engineering's Last Exam harness

Date of research: 2026-12-03. Sources: PyPI JSON API (`https://pypi.org/pypi/<pkg>/json`, queried live for every version, wheel filename and size below), `uv pip install --python-platform x86_64-manylinux_2_36 --target` dry installs to measure real installed and compressed size, a local macOS smoke test of every code snippet in section 3, and `https://packages.debian.org/bookworm/libreoffice-calc`.

Target: `debian:bookworm` (glibc 2.36, system Python 3.11), 2 CPUs, 4 GB RAM, no runtime network, `/opt/harness` <= 2 GiB compressed. "MB" below is the wheel size on PyPI unless marked "installed".

**Not verified:** I could not run Docker (daemon down), so nothing was executed on linux. Sizes come from cross-platform `uv` resolution; the snippets ran on macOS arm64. Re-verify with one real `docker build` before freezing. I did not check the ASCE 7, NEC or ACI tables for packaged equivalents beyond the PyPI names listed. Licenses for pandapower, OpenSeesPy, numpy-financial and several others came back empty or as "LICENSE.md" from PyPI metadata and need a manual check.

## 0. Platform facts that drive everything

- **Use Python 3.12 via uv, not the system 3.11.** `pint 0.26` needs >=3.12, `numpy 2.5` needs >=3.12, `scipy 1.18` needs >=3.12, `openseespylinux 3.8` needs >=3.12, `PyNiteFEA 3.2.1` wants numpy>=2.4. `rapidocr-onnxruntime` needs <3.13, so 3.12 is the one version that satisfies all of them. `uv python install 3.12` needs network at install time, which is allowed.
- **Wheel glibc tags.** Bookworm is glibc 2.36, so wheels tagged up to `manylinux_2_36` install. `ifcopenshell` is `manylinux_2_31` (OK). `cytriangle` >=2.0 is `manylinux_2_39` and will NOT install on bookworm. See pitfall P1.
- Resolving with `uv pip install --python-platform x86_64-manylinux_2_36 --python-version 3.12 --only-binary :all:` from any machine is a good CI check that the pinned set is wheel-only.

## 1. Libraries by discipline

### 1.1 Structural

| Package | Version (PyPI) | Wheel | License | Notes |
|---|---|---|---|---|
| PyNiteFEA | 3.2.1 | 0.2 MB, pure | MIT | 3D frame / plate FEA, load combos, P-Delta. Deps: numpy>=2.4, scipy, matplotlib, prettytable. `[all]` pulls vtk (140 MB) and pyvista: avoid. |
| anastruct | 1.7.1 | 0.8 MB, cp311/cp312 manylinux | GPL-3.0-or-later | 2D frames, trusses, beams. GPL: see section 4. |
| indeterminatebeam | 2.4.0 | 0.03 MB | MIT | Simple 1D beam solver (Pure Python). |
| sectionproperties | 3.10.2 | 0.11 MB (needs cytriangle, shapely, scipy, matplotlib, rich) | MIT | Area, I, J, Cw, shear properties for arbitrary sections via FEM. cytriangle needs the 1.0.x pin (P1). |
| concreteproperties | 0.8.0 | 0.08 MB, py>=3.12 | MIT | RC/PT section M-N interaction, moment-curvature (builds on sectionproperties). |
| structuralcodes | 0.7.3 | 0.21 MB | (blank in metadata) | fib Model Code 2010/2020 and Eurocode 2 helpers. Not US codes. |
| OpenSeesPy | 3.8.0.0 | `openseespy` stub (tiny) pulls `openseespylinux` 86 MB, py>=3.12 | UC Berkeley OpenSees license (metadata says "LICENSE.md": read it) | Nonlinear dynamic / pushover. Installed size with numpy/scipy ~255 MB. Overkill unless a task needs nonlinear analysis; PyNite covers linear shear-wall/frame work. |
| steelpy | 1.1.1 | 0.11 MB; deps pandas<3, openpyxl | Apache-2.0 | AISC shape database plus some design checks. Pins pandas<3, which is consistent with pandapower's pandas~=2.3. Treat its numbers as needing a spot-check against AISC. |
| AISC shapes CSV | n/a | ~0.5 MB | AISC publishes the database as a free Excel/CSV download (aisc.org shapes database v16) | Ship as data in the repo; it is the authoritative source and cleaner than any package. Must be downloaded at build time or committed. |
| handcalcs | 2.2.0 | 0.24 MB | blank | Renders Python calc as LaTeX; useful for calc-memo output only if LaTeX is available. Low priority. |
| ASCE 7 / IBC seismic, wind | no package | - | - | I found no maintained, pip-installable ASCE 7-16/22 implementation. Write ~150 lines: SDS/SD1 from Ss/S1 with Fa/Fv tables, Cs, ELF vertical distribution, K_z, qz. Embed the tables as JSON in the harness. The ASCE hazard tool needs network, so site spectral values must come from the task folder. |

### 1.2 Civil / geotech

| Package | Version | Wheel | License | Notes |
|---|---|---|---|---|
| pint | 0.26.2 | 0.35 MB, py>=3.12 | BSD-3 | Unit conversion; ft/in/psf/kip all built in. Best general unit library. |
| forallpeople | 4.0.0 | 0.08 MB | blank | SI-first engineering units; less coverage of US customary. Skip unless wanted. |
| pyslope | 1.4.0 | 5.4 MB | MIT | Bishop/Janbu limit equilibrium. Its metadata hard-requires django, psycopg2-binary, gunicorn, kaleido==0.2.1: install with `--no-deps` plus `numpy plotly colour tqdm` only, or write Bishop's simplified method yourself (~60 lines). |
| groundhog | 0.15.0 | 3.5 MB | GPL-3 | Soil parameter correlations, bearing capacity, CPT, shallow foundation settlement. Handy reference, but GPL; hand-written Terzaghi/Meyerhof/Hansen and Schmertmann/consolidation formulas are short and safer. |
| pyswmm | 2.2.0 | 0.15 MB | BSD-2 | Wrapper that needs the SWMM engine (`swmm-toolkit` wheel). Only useful when a task supplies a `.inp`. |
| swmm-api | 0.4.76 | 0.31 MB | MIT | Read/write SWMM `.inp` files without the engine. |
| fluids | 1.3.1 | 0.61 MB | MIT | Manning/open channel, culverts, friction factors, pipe flow. Covers storm sewer hydraulics. |
| hydrology (rational method, SCS, IDF), pavement (AASHTO 93 / 1993 ESAL), surveying (traverse, curve staking) | no package | - | - | Hand-write; these are closed-form. `shapely` for area / polygon work. |
| geopandas | 1.2.1 | 0.37 MB (needs pyogrio, pyproj) | BSD-3 | Only if a task uses GIS data. Nice-to-have. |

### 1.3 Electrical

| Package | Version | Wheel | License | Notes |
|---|---|---|---|---|
| pandapower | 3.5.6 | 5.7 MB, pure | BSD-3 (classifier; metadata license blank) | Power flow, IEC 60909 short circuit (`pandapower.shortcircuit`), network model. Pins `pandas~=2.3`, `numpy<2.5`, plus pandera, deepdiff, geojson, networkx: ~276 MB installed with numpy/scipy/pandas. It models utility-scale networks; for a building one-line load calc plain Python is faster and more transparent. |
| schemdraw | 0.23 | 0.15 MB | MIT | One-line diagrams, ladder logic, circuits; outputs SVG/PNG (matplotlib backend). |
| NEC / IEC ampacity, conduit fill, wire resistance, demand factors, panel schedules | no package | - | - | Embed NEC 310.16, Chapter 9 Tables 4/5/8 and Article 220 demand rules as JSON/CSV. Panel schedules: generate with `openpyxl` / `reportlab`. This is the highest-value data-authoring work for the electrical tasks. |
| lighting (lumen method, coefficient of utilization) | no package | - | - | A few lines of arithmetic. |

### 1.4 Mechanical / HVAC

| Package | Version | Wheel | License | Notes |
|---|---|---|---|---|
| CoolProp | 8.1.0 | 11.4 MB cp311 / cp312-abi3 manylinux_2_17 | MIT | Fluid and humid-air properties (`HAPropsSI`), refrigerants, glycol brines. ~40 MB installed. |
| pyfluids | 4.0.0 | 0.02 MB, but pins `coolprop==8.0.0` | MIT | Friendly wrapper; the exact CoolProp pin can conflict. Skip, use CoolProp directly. |
| psychrolib | 2.5.0 | sdist only (pure Python, no wheel on PyPI) | MIT | Psychrometrics. Build from sdist works without a compiler, but `--only-binary :all:` fails: allow-list it. CoolProp `HAPropsSI` makes it redundant. |
| fluids | 1.3.1 | 0.61 MB | MIT | Pipe friction, fittings K, pump / fan sizing, ducts (equivalent diameter), tank geometry, atmosphere. First choice for chilled-water pipe and duct pressure drop. |
| ht | 1.2.0 | 0.81 MB | MIT | Heat exchangers (LMTD / NTU), conduction, fins, cooling-tower-adjacent heat transfer. |
| thermo | 0.6.1 | 6.4 MB (needs chemicals, pandas, scipy) | MIT | Mixture thermo. Likely unnecessary. |
| numpy-financial | 1.1.0 needs py>=3.13; 1.0.0 supports 3.12 | 0.12 MB | BSD-3 | NPV/IRR/PMT. For a 25-year LCC, a 10-line NPV function is equally good and avoids the version trap. |
| pythermalcomfort | 4.8.1 | 0.39 MB | MIT | PMV/PPD, only if relevant. |
| iapws | 1.5.5 | 0.12 MB | GPL-3 | Steam tables; CoolProp already has water. |
| ASHRAE data (climate design conditions, ASHRAE 90.1 tables, pump affinity, Cv tables) | no package | - | - | Task-folder data or hand-authored. Pump/fan curves: `numpy.polyfit` plus affinity laws. |

### 1.5 CAD / BIM

**IfcOpenShell** (`https://pypi.org/project/ifcopenshell/`):
- Version 0.9.0.post1 (also 0.9.0, 0.8.5, 0.8.4.post1, ...). LGPL-3.0-or-later. Requires Python `>=3.10,<3.16`.
- Linux x86_64 wheels `ifcopenshell-0.9.0.post1-py311-none-manylinux_2_31_x86_64.whl` (also py310, 312, 313, 314, 315), 55 MB each. Version 0.8.4.post1 is 42.6 MB. Installed size ~191 MB (measured). Also ships macOS and Windows wheels.
- Deps: numpy, shapely, isodate, python-dateutil, lark, pyparsing, typing-extensions. `networkx` is only an extra, but `ifcopenshell.util.*` / clash code may import it, so add it.
- Geometry (`ifcopenshell.geom`) is **included in the wheel** with OpenCASCADE statically linked. No pythonocc, no OCP needed. The wheel is built with the "full" kernel (OCC + CGAL, plus the newer Hybrid/Opencascade kernels), so boolean-heavy void subtraction (openings in walls) works.
- Not on PyPI: `pythonocc-core` shows no wheels (conda-forge only), so ignore it.
- Modules inside the same wheel: `ifcopenshell.api` (authoring), `ifcopenshell.util.*` (placement, element, shape, unit, selector), `ifcopenshell.validate`, `ifcopenshell.geom`, `ifcopenshell.express`.
- Satellite packages: `ifctester` 0.9.0 (IDS validator; deps flask, bcf-client, xmlschema, odfpy, pystache; pure Python, "25 MB" listed on PyPI because of bundled assets), `ifcpatch` 0.9.0, `ifcclash` 0.9.0 (clash set JSON; 0.01 MB, uses ifcopenshell's tree + geom), `ifcopenshell-ids`.
- `bonsai` 1.6.0 on PyPI is the Blender add-on; ignore.

**Other CAD libs:**
- `ezdxf` 1.4.5: DXF R12 to R2018 read/write, 1.3 MB pure wheel or ~5-6 MB cp311/cp312 manylinux with C extensions. MIT. Deps pyparsing, numpy, fonttools. `[draw]` extra uses PyMuPDF/matplotlib for rendering to PNG/PDF: not needed. Reads DXF only, not DWG.
- `cadquery` 2.8.0 (0.2 MB) + `cadquery-ocp` 8.0.1.1.0 (67 MB wheel) + vtk (140 MB): 842 MB installed with `build123d`. Apache-2.0. **Not recommended** given ifcopenshell already has OCC. `cadquery-ocp-novtk` (67 MB) is the lighter variant if STEP/BREP booleans are needed.
- `trimesh` 5.2.2: 0.76 MB, MIT. Collision needs `python-fcl` 0.7.0.11 (4.7 MB cp311/cp312 manylinux, BSD) **and scipy** (pitfall P6). Boolean volume needs `manifold3d` 3.5.5 (1.3 MB). `cascadio` 0.1.1 (28 MB) converts STEP to GLB if STEP files appear.
- `pyvista` 0.49.3 (2.7 MB) needs vtk (140 MB) and an offscreen GL stack. Skip; matplotlib 3D or trimesh suffices.
- `shapely` 2.2.0: 2.3 MB, used for plan geometry and routing across sheets.

**DWG:** no pure-Python reader exists. Realistic options in order of feasibility: (a) ask the task folder for the DXF/PDF/IFC siblings (most benchmarks ship PDFs), (b) `libredwg` (GPL-3, `dwg2dxf`) is not in Debian bookworm's main repo as a package I could verify; it can be compiled from source at install time (needs gcc, autoconf; ~5-10 minutes on 2 CPUs; not tested here), (c) LibreOffice Draw can open some DWG on import filters, but fidelity is poor. ODA File Converter is excluded by the brief.

**IFC validation, offline:**
1. `ifcopenshell.validate` (in the wheel): schema/attribute checks and, with `express_rules=True`, EXPRESS WHERE rules. **The express rules path needs `pytest` installed** (`ModuleNotFoundError: _pytest`): confirmed in my test; add `pytest` to deps.
2. `ifctester` for IDS-based checks (`ifctester.ids.open('x.ids').validate(model)`; reporters to JSON/HTML).
3. The buildingSMART online validation service (`validate.buildingsmart.org`) is web-only and not available offline. The open-source `ifc-validation` backend exists on GitHub (buildingSMART/validate) but I did not verify it is pip-installable; assume no.
4. Clash: `ifcclash` or the hand-rolled approach in section 3.4.

**Authoring via `ifcopenshell.api`:** see section 3.1 (tested). Key facts: functions are called as `ifcopenshell.api.run("module.function", file, **kwargs)`. In 0.8/0.9 the newer direct form (`ifcopenshell.api.root.create_entity(f, ...)`) also works. `unit.assign_unit` defaults to **millimetres** unless passed `length={"is_metric": True, "raw": "METERS"}`.

### 1.6 PDF / drawings

| Package | Version | Size | License | Notes |
|---|---|---|---|---|
| PyMuPDF | 2.2 (latest), 1.28.2, 1.27.2.3, 1.26.7 | **1.26-1.28: 24-26 MB**; **2.2: 69 MB** | AGPL-3.0 or Artifex commercial | Text with coordinates, `get_drawings()` for vector geometry, render to PNG at any dpi, extract images. Version 2.x declares deps `onnxruntime`, `pymupdf-layout`, `pymupdf4llm`, `networkx`, `numpy`, `pyyaml`, `psutil`, `tabulate`, adding ~200 MB (258 MB installed vs 114 MB). **Pin `pymupdf==1.26.7` or 1.28.2** (no dependencies, abi3 wheel). The module is now `import pymupdf`; `import fitz` emits a FutureWarning. |
| pypdfium2 | 5.15.2 | 4.0 MB, manylinux2014 | BSD-3 / Apache-2.0 (+ bundled PDFium BSD) | Rendering, text extraction, **permissively licensed**. Already a dependency of pdfplumber (0.11.11) and camelot. |
| pdfplumber | 0.11.11 | 0.06 MB (+ pdfminer.six 6.6 MB, pypdfium2, Pillow) | MIT | Tables, words with bboxes, lines/rects (drawn table borders). |
| camelot-py | 2.2.0 | 0.12 MB; needs opencv-python-headless (~50 MB), pypdfium2, playa-pdf | MIT | Lattice mode good on ruled tables; stream mode flaky on drawing-sheet title blocks. Ghostscript is now optional. Redundant with pdfplumber for most use; nice-to-have. |
| tabula-py | n/a | needs a JVM (~200 MB) | MIT | Do not use. |
| pypdf | 7.2.0 | 0.43 MB | BSD-3 | Split / merge / metadata. |
| pikepdf | 10.18.3 | 2.7 MB | MPL-2.0 | Repair/linearize bad PDFs. |
| pytesseract + apt `tesseract-ocr` + `tesseract-ocr-eng` | 0.3.13 | apt: roughly 40-60 MB incl. leptonica (estimate; not verified) | Apache-2.0 | OCR on scanned sheets. Needs apt at install time. |
| rapidocr-onnxruntime | 1.4.4 (py<3.13) | 14.9 MB wheel (models inside) + onnxruntime 27.8 MB + opencv ~50 MB; 475 MB installed | Apache-2.0 | No apt needed, but heavy. Newer `rapidocr` 3.10.0 is 27 MB and downloads models at first use (not OK offline). |

Rendering for vision: 150 dpi on an ARCH D (24x36 in) sheet is 3600x5400 px, ~19.4 MP, ~78 MB RGBA decoded; crop tiles or drop to 72-100 dpi for the whole sheet and zoom into regions at 200+ dpi.

### 1.7 Spreadsheets / documents

| Package | Version | Size | License | Notes |
|---|---|---|---|---|
| openpyxl | 3.1.5 | 0.25 MB | MIT | Read/write xlsx, preserves formulas as strings. Does not compute values; loading with `data_only=True` returns cached values only if a spreadsheet app saved the file. |
| xlsxwriter | 3.3.5 | 0.19 MB | BSD-2 | Write-only, richer formatting, charts, and lets you provide a cached result for each formula: `ws.write_formula('C2','=A2*B2', fmt, value=16)`. |
| python-docx | 1.2.0 | 0.25 MB | MIT | docx memos. |
| reportlab | 5.1.3 | 2.0 MB | BSD | PDF memos from Python; tables, images. Bundles its own Helvetica/Times fonts (no system fonts needed for Latin text). |
| fpdf2 | 2.9.0 | 0.36 MB | LGPL-3 | Lightweight PDF alternative. |
| weasyprint | 70.0 | 0.33 MB but needs apt pango/cairo | BSD | HTML to PDF with full CSS; needs fonts and apt libs. Nice-to-have. |
| markdown-pdf | 1.15 | tiny, depends on PyMuPDF | **AGPL-3.0** | Avoid. |
| formulas | 1.3.4 | 0.13 MB (+ schedula, regex, numpy-financial...) | EUPL-1.1+ | Evaluates Excel workbooks in Python; coverage is good for arithmetic, SUM, NPV, IF, VLOOKUP, less so for exotic functions. EUPL is a copyleft license, fine as a runtime tool, note it. |
| pycel | 1.0b30 | 0.11 MB | blank | Alternative evaluator. |
| LibreOffice headless (apt `libreoffice-calc` + `libreoffice-core`) | bookworm 7.4.7 | `libreoffice-calc` alone: 7.2 MB download, 30.6 MB installed per packages.debian.org; with `libreoffice-core`/`common` dependencies, the total is on the order of 250-400 MB installed with `--no-install-recommends` (estimate: not measured) | MPL-2.0 | Gold standard for recalculating formulas: `soffice --headless --convert-to xlsx --outdir out in.xlsx` writes cached values. Also converts docx to pdf. ~10-20 s cold start; needs `-env:UserInstallation=file:///tmp/lo` when HOME is read-only. It is outside `/opt/harness`, so it does not count toward the 2 GiB cap (assuming only /opt/harness is capped: confirm). |

## 2. Recommended dependency sets

Measured with `uv pip install --target` for cp312 / manylinux_2_36:

**Core tier (recommended).** Total **881 MB installed, 255 MB as `.tgz`**: well under the 2 GiB compressed cap.

```
python==3.12 (via uv)
numpy scipy pandas<3 shapely matplotlib pillow networkx pytest
ifcopenshell==0.9.0.post1   # 191 MB installed; 55 MB wheel
trimesh python-fcl manifold3d
pymupdf==1.26.7             # 56 MB installed (AGPL)
pypdfium2 pdfplumber        # permissive render + tables
openpyxl xlsxwriter python-docx reportlab
ezdxf
PyNiteFEA sectionproperties "cytriangle==1.0.1" anastruct
pint fluids ht CoolProp psychrolib
schemdraw
ifctester
formulas "numpy-financial==1.0.0"
```
(My measured 881 MB set included pandapower and steelpy; it did not include manifold3d, pypdfium2 beyond pdfplumber's dependency, or ifctester. Add about 10-15 MB.) Largest items: ifcopenshell 191 MB, scipy 84+30, pymupdf 56, pandas 45, numpy 28+37, CoolProp 40, pandapower 33.
Install time: wheels only, a few minutes on 2 CPUs with network; the 30-minute budget is not at risk unless something compiles (cytriangle sdist, psychrolib is pure Python so fine).

**Nice-to-have tier** (each is independent):
- `pandapower` (+33 MB installed): short-circuit studies; but plain Python usually suffices.
- `steelpy` (<1 MB): shape tables; cross-check numbers against AISC CSV.
- `camelot-py` + opencv-headless (+~80 MB), `rapidocr-onnxruntime` (+~200 MB), `pytesseract` + apt tesseract (+~50 MB): OCR/table fallback.
- apt `libreoffice-calc` `--no-install-recommends` (+~300 MB): formula recalculation, docx to pdf.
- `openseespy` (+86 MB wheel; py>=3.12): nonlinear.
- `concreteproperties`, `indeterminatebeam`, `groundhog` (GPL), `pyslope --no-deps`, `swmm-api`/`pyswmm`.
- `cadquery-ocp-novtk` (+67 MB): STEP booleans. `cascadio` (+28 MB): STEP to mesh.
- `weasyprint` + apt pango.
- apt packages: `poppler-utils` (pdftoppm CLI as a rendering fallback), `fonts-dejavu-core` (see P5), `ghostscript` (only if camelot lattice via gs is needed).

**Skip:** vtk/pyvista, cadquery full, thermo, pythonocc-core, tabula, markdown-pdf (AGPL), pyfluids.

## 3. Snippets (all executed successfully on macOS with ifcopenshell 0.9.0.post1, trimesh, python-fcl, PyMuPDF 1.2x, pdfplumber, openpyxl; Python 3.12)

### 3.1 Minimal IFC4 model with ifcopenshell.api

```python
import numpy as np, ifcopenshell, ifcopenshell.api

f = ifcopenshell.api.run("project.create_file", version="IFC4")
proj = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcProject", name="Demo")
ifcopenshell.api.run("unit.assign_unit", f, length={"is_metric": True, "raw": "METERS"})  # default is MILLIMETRES
ctx  = ifcopenshell.api.run("context.add_context", f, context_type="Model")
body = ifcopenshell.api.run("context.add_context", f, context_type="Model",
        context_identifier="Body", target_view="MODEL_VIEW", parent=ctx)

site = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcSite", name="Site")
bldg = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuilding", name="B1")
st   = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name="L1")
ifcopenshell.api.run("aggregate.assign_object", f, products=[site], relating_object=proj)
ifcopenshell.api.run("aggregate.assign_object", f, products=[bldg], relating_object=site)
ifcopenshell.api.run("aggregate.assign_object", f, products=[st],   relating_object=bldg)

def add(cls, name, rep, matrix):
    el = ifcopenshell.api.run("root.create_entity", f, ifc_class=cls, name=name)
    ifcopenshell.api.run("geometry.assign_representation", f, product=el, representation=rep)
    ifcopenshell.api.run("geometry.edit_object_placement", f, product=el, matrix=matrix)
    ifcopenshell.api.run("spatial.assign_container", f, products=[el], relating_structure=st)
    return el

T = lambda x, y, z: np.array([[1,0,0,x],[0,1,0,y],[0,0,1,z],[0,0,0,1.]])
# Extrusions run along local +Z; this matrix maps local Z -> world +X (for horizontal beams/ducts)
RX = lambda x, y, z: np.array([[0,0,1,x],[0,1,0,y],[-1,0,0,z],[0,0,0,1.]])

wall = add("IfcWall", "W1", ifcopenshell.api.run("geometry.add_wall_representation", f,
       context=body, length=5, height=3, thickness=0.2), T(0, 0, 0))
slab = add("IfcSlab", "S1", ifcopenshell.api.run("geometry.add_slab_representation", f,
       context=body, depth=0.2, polyline=[(0,0),(5,0),(5,4),(0,4)]), T(0, 0, -0.2))
ish = f.create_entity("IfcIShapeProfileDef", ProfileType="AREA", ProfileName="W",
        OverallWidth=0.2, OverallDepth=0.4, WebThickness=0.01, FlangeThickness=0.015)
beam = add("IfcBeam", "B1", ifcopenshell.api.run("geometry.add_profile_representation", f,
       context=body, profile=ish, depth=5), RX(0, 2, 3))
rect = f.create_entity("IfcRectangleProfileDef", ProfileType="AREA", ProfileName="duct", XDim=0.4, YDim=0.3)
duct = add("IfcDuctSegment", "D1", ifcopenshell.api.run("geometry.add_profile_representation", f,
       context=body, profile=rect, depth=4), RX(1, 2, 2.8))

pset = ifcopenshell.api.run("pset.add_pset", f, product=wall, name="Pset_WallCommon")
ifcopenshell.api.run("pset.edit_pset", f, pset=pset, properties={"FireRating": "2HR", "IsExternal": True})
f.write("demo.ifc")
```
Notes: `f.create_ishape_profile_def` does not exist; use `create_entity`. For columns use a vertical extrusion with `T(...)` (no rotation). For `IfcPipeSegment` follow the duct pattern with `IfcCircleProfileDef(Radius=...)`. Spaces: `IfcSpace` plus `aggregate.assign_object` to the storey and a `geometry.add_slab_representation`-style footprint. Openings: `root.create_entity IfcOpeningElement` + `void.add_opening`. Materials/types: `material.*`, `type.assign_type`. Validate result: `ifcopenshell.validate.validate(f, ifcopenshell.validate.json_logger(), express_rules=True)` returned 0 issues for this model.

### 3.2 Clash detection with ifcopenshell.geom + trimesh/fcl

```python
import numpy as np, trimesh, ifcopenshell, ifcopenshell.geom

f = ifcopenshell.open("demo.ifc")
g = ifcopenshell.geom.settings()
g.set("use-world-coords", True)       # IMPORTANT: default returns LOCAL coordinates, everything would sit at origin

def mesh(el):
    s = ifcopenshell.geom.create_shape(g, el)
    v = np.array(s.geometry.verts).reshape(-1, 3)
    t = np.array(s.geometry.faces).reshape(-1, 3)
    return trimesh.Trimesh(v, t, process=True)

a = mesh(f.by_type("IfcBeam")[0]); b = mesh(f.by_type("IfcDuctSegment")[0])
cm = trimesh.collision.CollisionManager()        # needs python-fcl AND scipy
cm.add_object("beam", a)
hit, names = cm.in_collision_single(b, return_names=True)
print(hit, names)                                 # True {'beam'}
if hit and a.is_volume and b.is_volume:
    print(a.intersection(b).volume)               # needs manifold3d; 0.006 m^3 in the test
```
For whole-model clash use `ifcopenshell.geom.tree()` / `ifcopenshell.geom.iterator(g, f, multiprocessing.cpu_count())`, bounding-box prefilter, then trimesh. Soft (clearance) clash: `cm.min_distance_single(b)`. Tolerances: IFC units are metres after `assign_unit`; mesh vertices come back in project length units scaled to SI metres in the iterator, so confirm with `ifcopenshell.util.unit.calculate_unit_scale(f)` for third-party files.

### 3.3 Render PDF page to PNG at 150 dpi (PyMuPDF)

```python
import pymupdf                      # not "fitz" (deprecated alias, emits FutureWarning)
doc = pymupdf.open("sheet.pdf")
pix = doc[0].get_pixmap(dpi=150)    # 8.5x11 -> 1275x1650 ; 24x36 -> 3600x5400
pix.save("sheet-p1.png")
# permissive-license alternative:
import pypdfium2 as pdfium
pdfium.PdfDocument("sheet.pdf")[0].render(scale=150/72).to_pil().save("sheet-p1.png")
```
Cropping a region: `get_pixmap(dpi=250, clip=pymupdf.Rect(x0,y0,x1,y1))`. PDF vectors (pipe runs, duct lines) via `page.get_drawings()`.

### 3.4 Table extraction (pdfplumber)

```python
import pdfplumber
with pdfplumber.open("t.pdf") as pdf:
    page = pdf.pages[0]
    tables = page.extract_tables()                              # ruled tables (uses drawn lines)
    if not tables:                                              # unruled text columns
        tables = page.extract_tables({"vertical_strategy": "text", "horizontal_strategy": "text"})
    words = page.extract_words()                                # with x0, top, x1, bottom
```
Tested on a borderless table: the default strategy returned none, the text strategy recovered the rows (with blank rows to drop).

### 3.5 xlsx with formulas (openpyxl; xlsxwriter variant)

```python
import openpyxl
wb = openpyxl.Workbook(); ws = wb.active
ws.append(["B", "L", "Area"]); ws.append([4, 4, "=A2*B2"])
ws["D1"], ws["D2"] = "NPV", "=NPV(0.05, A2:B2)"
wb.save("x.xlsx")        # formulas kept as strings; no cached values until Excel / LibreOffice recalculates
# recalc + cached values: soffice --headless --convert-to xlsx --outdir out x.xlsx

import xlsxwriter
w = xlsxwriter.Workbook("y.xlsx"); s = w.add_worksheet()
s.write_formula("C2", "=A2*B2", None, 16)     # last arg = cached value shown by readers that don't recalc
w.close()
```

## 4. Pitfalls

- **P1. cytriangle glibc trap.** `sectionproperties` depends on `cytriangle`. 3.x and 2.0.0 wheels are `manylinux_2_39` (glibc 2.39); bookworm is 2.36. The resolver falls back to sdists that need a C compiler and fail (I reproduced a build failure). The 1.0.x wheels are `manylinux_2_35` and install. Pin `cytriangle==1.0.1` (or install `build-essential` and accept the compile). Verify with `--python-platform x86_64-manylinux_2_36`. The same class of problem can hit any wheel built on newer manylinux images; check each new pin.
- **P2. PyMuPDF 2.x is not the PyMuPDF you expect.** 2.2 adds onnxruntime, pymupdf-layout, pymupdf4llm (258 MB vs 114 MB installed, 69 MB wheel vs 24 MB). Pin 1.26.7 or 1.28.2.
- **P3. numpy-financial 1.1.0 requires Python >=3.13**; with 3.12 use 1.0.0 (or write NPV).
- **P4. Dependency pins.** pandapower pins `pandas~=2.3` and `numpy<2.5`; steelpy pins `pandas<3`; PyNiteFEA needs `numpy>=2.4`. Keep pandas 2.3.x and numpy 2.4.x. pyfluids pins `coolprop==8.0.0`. pyslope drags in django and psycopg2.
- **P5. IfcOpenShell.** (a) Default length unit from `unit.assign_unit` is millimetres. (b) `geom.settings()` returns local coordinates unless `use-world-coords` is set. (c) `validate(..., express_rules=True)` imports `pytest`. (d) Wheel is ~55 MB, 191 MB installed; a single `ifcopenshell.geom.iterator` on a large model can hold hundreds of MB of meshes: stream per element, use `iterator(..., num_threads=2)` and discard shapes, expect several GB for models over ~500 MB IFC (not measured). OCC booleans for openings are the slow path; `g.set("disable-opening-subtractions", True)` is a speed lever when clash precision allows (setting name from memory: verify with `g.setting_names()`). (e) Wheels are tagged `py3X-none-manylinux_2_31_x86_64` (per-Python-minor, not abi3): pick Python 3.11-3.15 and it installs; there is no sdist, so you cannot build it on an unsupported platform. (f) Output entity names in the older 0.7.0.230217 line differ; use 0.8+.
- **P6. trimesh collision** silently needs `scipy` (error surfaced as a lazy-import `ModuleNotFoundError`), `python-fcl`, and watertight meshes for booleans (`is_volume`); IFC walls with openings may not be watertight after `process=True`.
- **P7. PyMuPDF is AGPL-3.0** (commercial alternative from Artifex). Using it as a runtime dependency of an Apache-2.0 repo is workable, but if the harness itself is distributed or exposed over a network, AGPL obligations may extend to the combined work. Mitigation: keep it as an optional extra, import lazily, and default to `pypdfium2` + `pdfplumber`, which are permissive. Also: `markdown-pdf` is AGPL, `anastruct` and `groundhog` and `iapws` are GPL-3, `formulas` is EUPL, `ifcopenshell` and `fpdf2` are LGPL. These do not "infect" via runtime `import` in the usual reading, but get a legal read before redistributing the container image.
- **P8. Fonts.** Debian slim has no fonts: matplotlib falls back to its bundled DejaVu (fine), reportlab uses its own base-14 fonts (fine for Latin), but PyMuPDF/pypdfium2 render PDFs with non-embedded fonts as blanks or substitutes, and LibreOffice/weasyprint output looks wrong. Install `fonts-dejavu-core fonts-liberation` (a few MB) and for CJK or symbols `fonts-noto-core` if needed. Engineering drawings often use SHX fonts that do not render outside CAD.
- **P9. Memory.** 4 GB RAM / 2 CPUs: a 3600x5400 RGB render is ~58 MB per page in PyMuPDF, but OpenCV table detection (camelot) or RapidOCR on that size spikes to several hundred MB; scipy/pandapower solves are small. The risk is large IFC models and LibreOffice (~300-500 MB resident). Run OCR and LibreOffice serially.
- **P10. No network at runtime.** CoolProp, ifcopenshell, onnxruntime models and RapidOCR 1.4.4 bundle their data; `rapidocr` 3.x, `thermo` data, `matplotlib` font cache, and anything that downloads weights do not. Run each library once at install time to warm caches (`MPLCONFIGDIR`, `fontconfig`) and set `HOME`/`MPLCONFIGDIR` to a writable path.
- **P11. Python 3.11 vs 3.12 on bookworm.** System Python is 3.11, and several pins (pint 0.26, scipy 1.18, numpy 2.5, openseespylinux 3.8) require 3.12+. Without uv-managed 3.12 you must pin older versions of each: possible, but each adds drift.

## 5. Summary (about 250 words)

Pip-install is enough for almost everything. The core set (Python 3.12 via uv, ifcopenshell 0.9.0.post1, trimesh, python-fcl, PyNite, sectionproperties, anastruct, pint, fluids, ht, CoolProp, ezdxf, pdfplumber, pypdfium2, pymupdf 1.26.7, openpyxl, xlsxwriter, python-docx, reportlab, schemdraw, formulas, ifctester) measured 881 MB installed and 255 MB compressed via cross-platform `uv` resolution, well inside 2 GiB, with installs taking minutes because everything is a wheel. I could not run Docker, so confirm with one real build; the snippets did run on macOS.

IfcOpenShell is the CAD/BIM backbone. The 55 MB manylinux_2_31 wheel includes OpenCASCADE, so no pythonocc or cadquery is needed. It authors IFC4, generates geometry, validates (needs pytest for EXPRESS rules), and pairs with trimesh/fcl for clash checks. The traps: units default to mm, geometry defaults to local coordinates, and trimesh collision needs scipy.

Other traps: `cytriangle` (sectionproperties) wheels are glibc 2.39 and fail on bookworm unless pinned to 1.0.1; PyMuPDF 2.x adds roughly 200 MB, so pin 1.26.7 and note AGPL, with pypdfium2 as the permissive default; numpy-financial 1.1 needs Python 3.13, so write NPV by hand; pandapower and steelpy pin pandas 2.x.

No usable pip packages exist for ASCE 7, NEC, ACI, AASHTO, hydrology or pavement. Embed those tables and formulas as data. DWG has no pure-Python path, so rely on DXF/PDF/IFC siblings or compile libredwg at install time. LibreOffice (apt, about 300 MB) is the right formula-recalculation tool; tesseract is the lighter OCR option.

## 6. Source URLs

- https://pypi.org/project/ifcopenshell/ , https://pypi.org/project/ifctester/ , https://pypi.org/project/ifcclash/
- https://pypi.org/project/PyNiteFEA/ , https://pypi.org/project/anastruct/ , https://pypi.org/project/sectionproperties/ , https://pypi.org/project/cytriangle/ , https://pypi.org/project/openseespylinux/ , https://pypi.org/project/steelpy/ , https://pypi.org/project/concreteproperties/ , https://pypi.org/project/pyslope/
- https://pypi.org/project/pandapower/ , https://pypi.org/project/schemdraw/ , https://pypi.org/project/CoolProp/ , https://pypi.org/project/fluids/ , https://pypi.org/project/ht/ , https://pypi.org/project/numpy-financial/ , https://pypi.org/project/pint/
- https://pypi.org/project/pymupdf/ , https://pypi.org/project/pypdfium2/ , https://pypi.org/project/pdfplumber/ , https://pypi.org/project/camelot-py/ , https://pypi.org/project/rapidocr-onnxruntime/
- https://pypi.org/project/ezdxf/ , https://pypi.org/project/trimesh/ , https://pypi.org/project/python-fcl/ , https://pypi.org/project/cadquery-ocp/ , https://pypi.org/project/vtk/
- https://pypi.org/project/openpyxl/ , https://pypi.org/project/XlsxWriter/ , https://pypi.org/project/formulas/
- https://packages.debian.org/bookworm/libreoffice-calc
