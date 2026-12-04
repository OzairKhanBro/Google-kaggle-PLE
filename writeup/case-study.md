# LV cable-sizing case study

Dataset revision `9ca4de831267dd81750f958c6c6c58df6407104b`. The first run uses local Gemma 4 26B for both the harness and the rubric judge. The workflow below describes what to verify against the trajectory when grading finishes. [Public PLE dev task](https://huggingface.co/datasets/google/physical-engineerings-last-exam/tree/9ca4de831267dd81750f958c6c6c58df6407104b/tasks/lv-cable-sizing)

| Design step | Evidence to look for in the run |
| --- | --- |
| Establish the design basis | Identify the governing and superseded documents. Record adoption, precedence, edition and clause for the code limits and project-specific adjustments. |
| Model the electrical network | Reconcile the 32 scheduled circuits against the one-lines. Derive route lengths from plans and riser elevations. Distinguish the design current, voltage-drop load and protective device rating. |
| Check sizing and voltage drop | Calculate per-set ampacity under the actual ambient, installation class and termination limits. Compute each circuit's drop and track it through the feeder chain using the project's rules at transformers and loads. |
| Check shared constraints | Solve duct assignments and mutual heating together. Check tray crowding and procurement limits across the package before declaring individual feeder selections feasible. |
| Select the lowest-cost feasible package | Compare allowed sizes, materials and parallel sets while preserving upstream and shared margins. Use the project unit costs for conductor, terminations and raceway. |
| Reconcile the package | Cross-check the CSV circuit IDs and sizes against the DXF, tie workbook assumptions and cost totals to the design basis, and verify the ZIP contains the five requested files. |

The shared constraints are the main issue to test. A feeder can pass a standalone ampacity calculation and still drive an adjacent duct bank circuit over its limit. Compare the agent's first complete package with its final package and trace one change to a source citation, a rerun check and a matching edit in each affected deliverable.
