# Data request: extended `neutronics_isotopics.h5` for the SHIFT cross-check

**To:** Steven Hamilton / Tom Evans (ORNL)
**From:** SPLASH orchestrator team
**Purpose:** Extend the delivered evaluation table so the SHIFT tritium-ratio
cross-check covers all four campaign search dimensions instead of two.

## Context

The current deliverable (`neutronics-eval/neutronics_isotopics.h5`, read by
the unmodified `ShiftFlibeProcessor` in `neutronics-eval/shift_processor.py`)
is gridded on

- `lithium6_enrichments` ∈ {0.07, 0.2, 0.5, 0.8, 1.0}
- `beryllium_multipliers` ∈ {0.9, 1.0, 1.1, 1.2, 1.4}

Our campaigns also search **blanket thickness** and **temperature**. Because
the table has no axis for either, two candidate designs differing only in
thickness or temperature receive the *same* SHIFT tritium ratio — the
cross-check silently collapses 2 of 4 search dimensions. Our wrapper
(`src/neutronics_eval.py`) now flags this on every result
(`axes_covered` / `ignored_parameters` / `saturated`), but only new data can
actually remove the collapse.

## Request 1 — add thickness and temperature axes

Extend the table with two new axes (coarse is fine — we interpolate):

- `blanket_thickness_cm` ∈ {30, 50, 70}
- `temperature_k` ∈ {750, 850, 950}

**Please keep the existing dataset names** (`num_cells`, `num_nuclides`,
`num_enrichments`, `num_multipliers`, `source_strength`, `irradiation_time`,
`cell_edges`, `beryllium_multipliers`, `lithium6_enrichments`,
`nuclide_list`, `cell_volumes`, `flux`, `number_density`) and simply add the
new axis datasets plus the corresponding array dimensions, so the delivered
`ShiftFlibeProcessor` stays loadable on the old file and extendable on the
new one.

## Request 2 — widen the beryllium-multiplier axis

Our AL preset searches `be_at_fraction` ∈ [0.10, 0.30], which maps (ratio to
nominal Li₂BeF₄ Be at-fraction 1/7) to `be_multiplier` ∈ [0.70, 2.10]. The
current grid [0.9, 1.4] clamps most of that range to its edges — the
cross-check returns boundary values with no gradient information. Please
widen to:

- `beryllium_multipliers` ∈ {0.7, 0.9, 1.0, 1.1, 1.2, 1.4, 1.7, 2.1}

## Known issue to avoid inheriting — `flux_interp` off-by-one

`ShiftFlibeProcessor.flux_interp` locates the spatial cell with
`np.searchsorted(self.cell_edges, x_coord)`, which returns `num_cells` (one
past the last valid flux index) for positions at/behind the last cell edge —
with the current 90 cm outer edge, any query at `x ≥ 90 cm` (including the
last cell's own center via edge-inclusive queries) indexes off the end of
`flux`. We work around it by interpolating per-cell slices ourselves, but
please make sure any regenerated processor/table pair does not inherit the
boundary behavior.

## Provenance is mandatory

Please include a provenance attribute (SHIFT version, generation date,
input-deck/geometry id) in the new file. Our tooling surfaces provenance on
every result and treats anything containing `synthetic` as a loud warning.

## How it is consumed

We wrap the deliverable **read-only**: `neutronics-eval/` is never modified.
`src/neutronics_eval.py` loads `shift_processor.py` by path and adapts it
(clamping, robust flux profile, axis-coverage flags) for the EvaluatorAgent's
informational cross-check. A file with the same dataset names drops in with
no changes to ORNL code.
