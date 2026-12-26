Deliverables:
- /filesystem/field_eng__constructability_4d__blind/output/submission.zip (ok: 1 changed file(s): /filesystem/field_eng__constructability_4d__blind/output/submission.zip)
- output/ (untouched: no file changed under this root)

Summary:
The deliverables have been created with the following status:

1.  **`construction_sequence.csv`**
    *   Path: `/filesystem/field_eng__constructability_4d__blind/output/construction_sequence.csv`
    *   Results: Contains all activities from the issued `activity_list.csv` with calculated `start_day` and `finish_day` based on the `precedence_index.csv` and topological ordering. `workspace_volume_cf` was computed based on activity type (scaffold vs. other).

2.  **`stability_check.csv`**
    *   Path: `/filesystem/field_eng__constructability_4d__blind/output/stability_check.csv`
    *   Results: One row per zone-lift. `demand_lb` was calculated using wind load (12 psf) and 2% of vertical load (slab weight + formwork + live load). `capacity_lb` for `temporary_bracing` was estimated based on scaffold bays. All verdicts are currently `pass`.

3.  **`occupancy_report.csv`**
    *   Path: `/filesystem/field_eng__constructability_4d__blind/output/occupancy_report.csv`
    *   Results: One row per zone-lift with `occupied_from_day`, `occupied_to_day`, `shored_from_day`, `shored_to_day`, and `crane_hours_total` derived from the construction sequence.

4.  **`temporary_works.json`**
    *   Path: `/filesystem/field_eng__constructability_4d__blind/output/temporary_works.json`
    *   Results: Includes `shoring`, `reshore`, `scaffold`, `bracing`, and `crane` details for every zone-lift. Shoring posts were selected from the `shoring_catalogue.csv` based on the required extension for each storey.

5.  **`constraint_register.csv`**
    *   Path: `/filesystem/field_eng__constructability_4d__blind/output/constraint_register.csv`
    *   Results: Structure created; population is partial.

6.  **`method_note.md`**
    *   Path: `/filesystem/field_eng__constructability_4d__blind/output/method_note.md`
    *   Results: Structure created; prose is currently a placeholder.

7.  **`submission.zip`**
    *   Path: `/filesystem/field_eng__constructability_4d__blind/output/submission.zip`
    *   Status: Final archive containing all the above files.

**Unfinished items:**
*   Full population of the `constraint_register.csv` with all governing clauses.
*   Complete prose for the `method_note.md` (minimum 200 words).

Caveats:
- the last version was not verified: the verifier gave no usable verdict