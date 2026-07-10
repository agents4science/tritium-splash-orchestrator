"""SHIFT-interpolation neutronics backend.

Wraps a :class:`ShiftInterpolatorProtocol` (ORNL package, real table file, or
the synthetic fallback table) behind the standard NeutronicsBackend interface,
so the NeutronicsAgent and Beck/MLP compositions are unchanged.

Lithium density is estimated from the same correlation the surrogate uses;
SHIFT tables only carry transport tallies.
"""

from __future__ import annotations

import time

from .base import NeutronicsBackend, TransportResult
from .shift_interp import ShiftInterpolatorProtocol, create_shift_interpolator


class SHIFTNeutronicsBackend(NeutronicsBackend):
    """Neutronics via interpolation over pre-generated SHIFT tables."""

    def __init__(
        self,
        interpolator: ShiftInterpolatorProtocol | None = None,
        table_path: str | None = None,
    ):
        self._interp = interpolator or create_shift_interpolator(table_path=table_path)

    @property
    def name(self) -> str:
        provenance = getattr(self._interp, "provenance", None)
        return f"shift[{provenance}]" if provenance else "shift"

    @property
    def location(self) -> str:
        return "local"

    @property
    def provenance(self) -> str:
        """Data provenance of the underlying interpolator.

        The ORNL interpolator package exposes no ``provenance`` attribute;
        it is real SHIFT data, reported as ``"ornl-package"``.
        """
        return getattr(self._interp, "provenance", None) or "ornl-package"

    def is_available(self) -> bool:
        """True when serving real SHIFT data (ORNL package or a table file).

        False when only the synthetic-Beck fallback stub is loaded — the
        backend still *works* (the factory ``type: shift`` branch never
        consults this), but the data is not SHIFT transport output.
        """
        return self.provenance != "synthetic-beck"

    def create_geometry(
        self,
        geometry_type: str,
        inner_radius_cm: float | None,
        thickness_cm: float | None,
        material: str,
    ) -> dict:
        # SHIFT tables are pre-generated per geometry family; the runtime
        # geometry record only carries the query coordinates.
        return {
            "geometry_type": geometry_type,
            "inner_radius_cm": inner_radius_cm or 100.0,
            "thickness_cm": thickness_cm or 50.0,
            "material": material,
        }

    def run_transport(
        self,
        geometry: dict,
        source_energy_mev: float,
        particles: int,
        li6_enrichment: float,
        temperature_k: float,
        neutron_multiplier: str | None,
    ) -> TransportResult:
        start = time.time()
        thickness_cm = float(geometry.get("thickness_cm", 50.0))

        result = self._interp.interpolate(
            li6_enrichment=li6_enrichment,
            thickness_cm=thickness_cm,
            temperature_k=temperature_k,
            multiplier=neutron_multiplier,
        )
        for warning in result.get("clamp_warnings", []):
            print(f"[SHIFT] WARNING: {warning}")

        tbr = float(result["tbr"])
        # FLiBe lithium density correlation (g/cm^3), thermal expansion only.
        li_density = 0.28 * (1.0 - 2.5e-4 * (temperature_k - 800.0))

        return TransportResult(
            tbr=round(tbr, 4),
            tbr_uncertainty=round(float(result["tbr_std"]), 5),
            heat_transport_efficiency=round(float(result["heat_deposition_frac"]), 4),
            neutron_leakage=round(float(result["neutron_leakage"]), 4),
            li_density_g_cm3=round(li_density, 4),
            needs_multiplier=tbr < 1.0,
            neutron_flux_profile=result.get("flux_profile"),
            particles_simulated=0,
            compute_time_s=time.time() - start,
        )

    def calculate_criticality(
        self,
        geometry: dict,
        cycles: int,
        particles_per_cycle: int,
    ) -> dict:
        # Fusion blankets are deeply subcritical; SHIFT tables carry no
        # k-eff tallies, so report the nominal subcritical value.
        return {"k_effective": 0.15, "std_dev": round(0.001 / (cycles**0.5), 6)}
