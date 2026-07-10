# Data request: precomputed quantum-features table for SPLASH

**To:** Quantum Computing Working Group / Tom
**From:** SPLASH orchestrator team
**Purpose:** Populate the schema-only quantum-features interface in
`src/backends/quantum_features.py`. Today no production data exists: the
store factory returns `None` and every consumer (the QuantumAgent
`query_features` / `get_t2_ratio` actions and the optional precomputed
delta-correction path) reports "awaiting collaborator data". This request
defines the grid, quantities, sign conventions, and file formats we consume
directly, with zero code changes on delivery. **Partial deliveries are
usable** — any subset of the datasets below can ship on its own; missing
datasets are simply reported as `None`.

## Requested grid

Axes chosen to cover the campaign search space with margin — we interpolate,
never extrapolate, so the grid must bound the queries:

| Axis | Points | Count |
|---|---|---|
| `temperature_k` | 750, 800, 850, 900, 950 | 5 |
| `be_at_fraction` (Be atom fraction; nominal Li₂BeF₄ = 1/7 ≈ 0.1429) | 0.10, 0.1429, 0.15, 0.20, 0.25, 0.30 | 6 |
| `li6_enrichment` (optional third axis) | 0.075, 0.5, 1.0 | 3 |

Total: **5 × 6 = 30 cases** (× 3 = 90 with the optional Li-6 axis).

Composition is keyed on the **beryllium atom fraction** (`be_at_fraction`),
not a concentration or density multiplier — our bridge helper
`be_at_fraction_from_parameters()` maps campaign parameters onto this key.

## Requested quantities (per grid point)

- `species_fractions` — molecular tritium speciation {`T2`, `TF`, `T+`,
  `T0`}, dimensionless, sum ≈ 1. **The T2 fraction is the requested "t2
  ratio"** (tritium leaving the salt as molecular T₂).
- `binding_energies_ev` — {`T-F`, `T-Li`, `T-Be`, `T-T`} bond/binding
  energies in eV, convention **negative-bound** (a bound state is negative;
  Beck baseline T-F ≈ −4.5 eV).
- `delta_correction_ev` — high-level correction in eV. See the sign
  conventions below; the convention tag is **mandatory** with this dataset.
- `dft_accuracy` — estimated DFT accuracy at that state point, 0–1.

## Sign conventions (both exist in our repo — the tag disambiguates)

Any delivery containing `delta_correction_ev` MUST tag, in metadata:

- `delta_correction_convention` ∈
  - `beck-tf-weakening` — +~1.09 eV **added to T-F** (the Beck-model
    convention: a positive correction weakening the T-F bond, shifting
    equilibrium toward T₂), or
  - `mlp-delta` — −~0.04 eV **MP2-vs-DFT label** (the MLP delta-learning
    convention: the signed difference between the high-level and DFT
    energies, applied as a training label).
- `delta_correction_method` ∈ {`mp2`, `ccsd`, `ccsd(t)`, `experiment`}.

Consumers check the tags and never assume a sign. Per-quantity method
provenance is welcome for the other datasets too (e.g. which level of theory
produced `species_fractions`); put it in metadata.

## Provenance is mandatory

`metadata.provenance` is **required** — our reader raises without it. It
should identify the code/version, generation date, and model/system
identifier. Our tooling prints provenance at load and warns loudly whenever
it contains `synthetic`; a table without provenance cannot be trusted or
traced.

## Delivery formats (either or both; verbatim from our reader)

### JSON (`QuantumFeaturesTable` schema, `src/backends/quantum_features.py`)

```json
{
    "schema_version": 1,
    "axes": {
        "temperature_k": [750, 800, 850, 900, 950],
        "be_at_fraction": [0.10, 0.1429, 0.15, 0.20, 0.25, 0.30],
        "li6_enrichment": [0.075, 0.5, 1.0]
    },
    "datasets": {
        "species_fractions": {
            "T2": "[[...]] nested [temperature][be_at_fraction]([li6])",
            "TF": "[[...]]", "T+": "[[...]]", "T0": "[[...]]"
        },
        "binding_energies_ev": {
            "T-F": "[[...]]", "T-Li": "[[...]]",
            "T-Be": "[[...]]", "T-T": "[[...]]"
        },
        "delta_correction_ev": "[[...]]",
        "dft_accuracy": "[[...]]"
    },
    "metadata": {
        "provenance": "<code>/<version> <date> <system id>",
        "delta_correction_convention": "mlp-delta | beck-tf-weakening",
        "delta_correction_method": "mp2 | ccsd | ccsd(t) | experiment"
    }
}
```

Axes must be sorted ascending; value arrays are nested in axis declaration
order (`[temperature][be_at_fraction]`, plus `[li6]` innermost when the
optional third axis is present). The `li6_enrichment` axis and any dataset
may be omitted.

### HDF5 (layout documented on `QuantumFeaturesTable`)

```
root attrs:
    schema_version                 int  (currently 1)
    provenance                     str  (REQUIRED)
    delta_correction_convention    str  (with delta_correction_ev)
    delta_correction_method        str  (with delta_correction_ev)
/axes/temperature_k                float64 [n_tmp]   (sorted ascending)
/axes/be_at_fraction               float64 [n_be]
/axes/li6_enrichment               float64 [n_li6]   (optional)
/datasets/species_fractions/<sp>   float64 [n_tmp, n_be(, n_li6)]
/datasets/binding_energies_ev/<bd> float64 [n_tmp, n_be(, n_li6)]
/datasets/delta_correction_ev      float64 [n_tmp, n_be(, n_li6)]
/datasets/dft_accuracy             float64 [n_tmp, n_be(, n_li6)]
```

## How it is consumed

`SPLASH_QUANTUM_FEATURES_PATH=<file>` (or `quantum_features.path` in
`splash.yaml`) is read by `create_quantum_features_store()`; the file's
provenance is printed at load. Queries interpolate (never extrapolate —
out-of-domain queries are clamped and flagged). Values are informational:
they never affect campaign scoring or decisions.

## Appendix: optional `quantum-features-lookup` composition step

Once real data lands, an optional inner-loop composition step
`quantum-features-lookup` (a pure table lookup via the QuantumAgent
`query_features` action, recording species fractions and DFT accuracy at each
candidate's state point) is a documented future extension. No composition
requires it today, and a missing store never fails a flow — the step would
complete with `{"available": false, "skipped": true}`.
