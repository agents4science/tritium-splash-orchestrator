# Data request: pre-generated SHIFT table for the SPLASH simulation path

**To:** Steven Hamilton / Tom Evans (ORNL)
**From:** SPLASH orchestrator team
**Purpose:** Replace the synthetic fallback in `src/backends/shift_interp.py`
with real SHIFT transport data. Today, when neither the ORNL interpolator
package nor a table file is present, the `type: shift` neutronics backend
serves a Beck-surrogate-generated stub loudly marked
`provenance: synthetic-beck`. This request defines the grid, tallies, and
file formats we can consume directly, with zero code changes on delivery.

## Requested grid

Axes chosen to cover both campaign presets (Beck and AL/mlp) with margin —
we interpolate, never extrapolate, so the grid must bound the search space:

| Axis | Points | Count |
|---|---|---|
| `li6_enrichment` (atom fraction) | 0.07, 0.10, 0.20, 0.35, 0.50, 0.70, 0.90, 1.00 | 8 |
| `thickness_cm` (blanket thickness) | 20, 30, 40, 50, 60, 70, 80 | 7 |
| `temperature_k` | 700, 750, 800, 850, 900, 950, 1000 | 7 |
| neutron multiplier | none, Be, Pb | 3 |

Total: **8 × 7 × 7 × 3 = 1176 cases.**

## Requested tallies (per case)

- `tbr` — tritium breeding ratio (tritium atoms per source neutron)
- `tbr_std` — 1σ statistical uncertainty on `tbr`, **≤ 0.5 % relative**
- `heat_deposition_frac` — fraction of source energy deposited in the blanket
- `neutron_leakage` — fraction of source neutrons leaking out of the blanket
- `flux_profile` — neutron flux vs. depth through the blanket, together with
  the `cell_edges` positions (cm) the profile is tallied on

## Delivery formats (either or both; verbatim from our reader)

### JSON (`ShiftTable` schema, `src/backends/shift_interp.py`)

```json
{
    "axes": {
        "li6_enrichment": [0.07, 0.10, 0.20, 0.35, 0.50, 0.70, 0.90, 1.00],
        "thickness_cm": [20, 30, 40, 50, 60, 70, 80],
        "temperature_k": [700, 750, 800, 850, 900, 950, 1000]
    },
    "multipliers": ["none", "Be", "Pb"],
    "values": {
        "<multiplier>": {
            "tbr": "[[[...]]]  nested [li6][thickness][temperature]",
            "tbr_std": "[[[...]]]",
            "heat_deposition_frac": "[[[...]]]",
            "neutron_leakage": "[[[...]]]"
        }
    },
    "flux_profile": {"<multiplier>": ["...optional..."]},
    "provenance": "shift/<version> <date> <input-deck id>"
}
```

Axes must be sorted ascending; value arrays are nested in axis declaration
order `[li6][thickness][temperature]`.

### HDF5 (layout documented on `ShiftTable`)

```
root attrs:
    provenance       str   (REQUIRED)
    schema_version   int   (currently 1)
/axes/li6_enrichment       float64 [n_li6]   (sorted ascending)
/axes/thickness_cm         float64 [n_thk]
/axes/temperature_k        float64 [n_tmp]
/multipliers               vlen str [n_mult] (e.g. ["none", "Be", "Pb"])
/values/<mult>/tbr                   float64 [n_li6, n_thk, n_tmp]
/values/<mult>/tbr_std               float64 [n_li6, n_thk, n_tmp]
/values/<mult>/heat_deposition_frac  float64 [n_li6, n_thk, n_tmp]
/values/<mult>/neutron_leakage       float64 [n_li6, n_thk, n_tmp]
/flux_profile/<mult>       float64 [n_cells]  (optional group)
```

## Provenance is mandatory

The `provenance` field/attribute is **required** and should identify the
SHIFT version, generation date, and input-deck/geometry identifier. Our
tooling surfaces provenance on every result and warns loudly whenever it
contains `synthetic`; a table without provenance cannot be trusted or traced.

## Geometry-family assumption

Our runtime treats the table as pre-generated for **one fixed geometry
family** — a cylindrical FLiBe blanket (inner radius ≈ 100 cm) with a 14.1 MeV
point/plane source, thickness varied as an axis. The runtime geometry record
only carries the query coordinates. **Please state the geometry family,
source definition, and material specification your table is generated for**
so we can confirm the assumption (or correct ours).

## How it is consumed

`SHIFT_TABLE_PATH=<file>` (or `backends.neutronics.options.table_path`) is
read by `create_shift_interpolator()`; the file's provenance is printed at
load. No ORNL code is modified — we only read the delivered file.
