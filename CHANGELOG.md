# Changelog

## v1.1.2 - 2026-12-23

- Changed the WorkBuddy skill ID (`name` in packaged `SKILL.md`) to `modular-building-revit-dynamo` so the marketplace creates a new asset instead of colliding with the existing `eimc-revit-dynamo` asset.
- WorkBuddy package directory and zip filenames now follow the new ID; portable/GitHub skill name stays `eimc-revit-dynamo`.

## v1.1.1 - 2026-12-23

- Renamed the WorkBuddy marketplace display name to `模块化建筑箱体 Revit Dynamo 生成器` / `Modular Building Box Revit Dynamo Generator` (replaced the EI-MC brand prefix with 模块化建筑).
- Trimmed WorkBuddy `examples_zh` / `examples_en` to 3 items each to satisfy the platform limit.

## v1.1.0 - 2026-12-23

- Added `lifting_points`: top-roof (P02) six-point lifting scheme calculation and DirectShape modelling.
- Per-panel weights from net concrete volume × density + `panel_extra_mass_kg`; total weight, approximate center of gravity (mass-weighted panel bbox centroids) and panel weight table.
- Auto layout (3 pairs along the long side, 2 rows across, configurable inset) with `center_mode=com` shifting the layout center to the current center of gravity, clamped by edge margin; manual 6-point layout with custom IDs/notes.
- Equal-stiffness least-norm vertical reaction solver; negative reaction raises `LIFTING_UNSTABLE`, uneven load warning; sling tension from dynamic/uneven factors and sling angle; WLL auto-selection from `wll_options_kg` or explicit `wll_kg`, with insufficiency error and >95% utilization warning.
- Weight changes (wall dimensions/layers, openings, `panel_extra_mass_kg`, density) automatically recompute total weight, COM, lifting point positions, reactions and WLL on every kernel run.
- Lifting points emitted as `structural_framing` DirectShape boxes (embedded plate/anchor seat placeholder, `kind=role="lifting_point"`, `LP-01`…), BOM/report sections, writer summary line, MC-R05 sample enabled with 6 points (38930.1 kg total, COM (4.8, 78.2) mm, required WLL 12165.7 kg, selected 15000 kg, utilization 81.1%).
- 7 new offline tests (31 total) covering default 6 points, rebalancing after extra mass, manual points, unstable layout, WLL insufficiency, spacing/edge errors and config validation.
- Boundary: scheme-level estimate only; does not replace lifting anchor, lug, weld, local concrete bearing/punching or lifting plan design.

## v1.0.0 - 2026-12-23

- Initial public release of the `eimc-revit-dynamo` Agent Skill.
- Six-panel EI-MC box generation: P01 floor, P02 roof, P03/P04 long walls, P05/P06 short walls; assembled or exploded offsets.
- Offline planning CLI (`scripts/eimc_kernel.py`) producing `plan.json`, `bom.csv` and `report.md` with clash and opening checks.
- Revit writer (`assets/eimc_revit_writer.py`) with `preview / build / replace / hide / isolate / reset` actions and project-id-isolated rebuilds.
- Dynamo graph generator (`scripts/make_dyn.py`) and templates for Revit 2022 (Dynamo 2.10) and Revit 2019 (Dynamo 1.3.3).
- MC-R05 extension: `wall_layers_mm` layered shell/core walls, `reserved_ducts` (D01–D30), `reservations` (J1–J5, circular markers), `extra_parts` (B1/B2 beams), `rebar_groups`, `shell_meshes` (M1–M4), `rod_array` multi-solid DirectShape output.
- MC-R05 reference notes and sample configuration; 24 offline self-tests.