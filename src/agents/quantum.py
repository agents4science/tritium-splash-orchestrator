"""Quantum Computing Working Group agent for high-accuracy energy corrections.

This agent provides quantum computing services using a configurable backend:
- Surrogate: BeckPhysicsModel for fast development/testing (default)
- PySCF: CCSD(T) for accurate quantum chemistry (for HPC/production)

Backend selection via environment variable:
    SPLASH_QUANTUM_BACKEND=surrogate|pyscf

The quantum corrections:
- Are conditional on DFT accuracy being below threshold
- Systematically correct T-F bond energies (DFT underestimates correlation)
- Make TF less stable, shifting equilibrium toward T2 production
- Flow into downstream additive calculations
"""

import asyncio
import uuid
import math

from academy.agent import Agent, action

from ..backends import get_quantum_backend

#: Sentinel distinguishing "features store not yet resolved" from a
#: resolved-``None`` (unavailable) store.
_FEATURES_UNSET = object()


class QuantumAgent(Agent):
    """Quantum computing service agent for high-accuracy energy calculations.

    Uses a configurable backend (surrogate or PySCF) for calculations.
    The backend is selected via SPLASH_QUANTUM_BACKEND environment variable.

    The quantum corrections:
    - Are conditional on DFT accuracy being below threshold
    - Systematically correct T-F bond energies (DFT underestimates correlation)
    - Make TF less stable, shifting equilibrium toward T2 production
    - Flow into downstream additive calculations
    """

    def __init__(self):
        super().__init__()
        self._version = "2.0.0"
        self._active_jobs: dict[str, dict] = {}
        self._backend = get_quantum_backend()
        self._computation_count = 0
        self._last_correction_ev: float | None = None
        # Delta-learning backend (MLP pipeline), created on first use.
        self._delta_backend = None
        # Precomputed quantum-features store: an instance, ``None``
        # (unavailable), or the UNSET sentinel (resolve lazily on first use).
        self._features_store = _FEATURES_UNSET

    def _delta(self):
        if self._delta_backend is None:
            from ..backends import get_delta_backend

            self._delta_backend = get_delta_backend()
        return self._delta_backend

    def _features(self):
        """Return the quantum-features store (resolved lazily, cached).

        ``None`` means no table is configured/available; the result
        (including a ``None`` outcome) is cached so resolution runs once.
        Mirrors ``EvaluatorAgent._get_neutronics_eval``.
        """
        if self._features_store is _FEATURES_UNSET:
            try:
                from ..backends.quantum_features import create_quantum_features_store

                self._features_store = create_quantum_features_store()
            except Exception as exc:
                print(f"[Quantum] features store unavailable: {exc}")
                self._features_store = None
        return self._features_store

    @staticmethod
    def _features_unavailable_result() -> dict:
        """Uniform action result when no quantum-features store is configured.

        A missing store must NEVER fail a flow: the action completes with an
        explicit skipped/unavailable payload.
        """
        return {
            "status": "completed",
            "outputs": {
                "available": False,
                "skipped": True,
                "reason": (
                    "quantum-features store not configured — awaiting "
                    "collaborator data (see "
                    "Docs/data-requests/quantum-features-request.md)"
                ),
            },
            "metrics": {"backend": "quantum-features-table"},
        }

    @action
    async def query_features(
        self,
        temperature_k: float,
        be_at_fraction: float | None = None,
        li6_enrichment: float | None = None,
        species: list | None = None,
    ) -> dict:
        """Query the precomputed quantum-features table (informational only).

        Interpolates species fractions (T2/TF/T+/T0), binding energies,
        delta corrections, and DFT accuracy at the query point. Out-of-domain
        queries are clamped and flagged; a missing store never fails the flow.
        """
        store = self._features()
        if store is None:
            return self._features_unavailable_result()

        out = store.query(
            temperature_k,
            be_at_fraction=be_at_fraction,
            li6_enrichment=li6_enrichment,
            species=species,
        )
        return {
            "status": "completed",
            "outputs": out,
            "metrics": {
                "backend": "quantum-features-table",
                "stub": "synthetic" in str(out.get("provenance") or ""),
            },
        }

    @action
    async def get_t2_ratio(
        self,
        temperature_k: float,
        be_at_fraction: float | None = None,
        li6_enrichment: float | None = None,
    ) -> dict:
        """Convenience lookup of the molecular T2 species fraction.

        Returns ``t2_fraction`` plus the full species block from the
        precomputed quantum-features table. Informational only; a missing
        store never fails the flow.
        """
        store = self._features()
        if store is None:
            return self._features_unavailable_result()

        out = store.query(
            temperature_k,
            be_at_fraction=be_at_fraction,
            li6_enrichment=li6_enrichment,
        )
        return {
            "status": "completed",
            "outputs": {
                "available": out.get("available", False),
                "t2_fraction": out.get("t2_fraction"),
                "species_fractions": out.get("species_fractions"),
                "temperature_k_used": out.get("temperature_k_used"),
                "be_at_fraction_used": out.get("be_at_fraction_used"),
                "li6_enrichment_used": out.get("li6_enrichment_used"),
                "clamped": out.get("clamped"),
                "clamp_warnings": out.get("clamp_warnings"),
                "defaults_used": out.get("defaults_used"),
                "provenance": out.get("provenance"),
            },
            "metrics": {
                "backend": "quantum-features-table",
                "stub": "synthetic" in str(out.get("provenance") or ""),
            },
        }

    @action
    async def compute_delta_corrections(
        self,
        configurations: list | None = None,
        base_model_manifest: dict | None = None,
        method: str = "mp2",
        material: str = "FLiBe",
        max_clusters: int = 4,
        temperature_k: float | None = None,
        be_at_fraction: float | None = None,
        prefer_precomputed: bool | None = None,
    ) -> dict:
        """Compute MP2 delta-learning corrections on extracted clusters.

        Refines the trained MLFF with high-level corrections (MP2 vs the DFT
        baseline). When no clusters are supplied, small representative salt
        clusters are synthesized for the correction estimate.

        Optionally (``prefer_precomputed``; ``None`` resolves from
        ``workflow.prefer_precomputed_delta``, default off) the correction is
        served from the precomputed quantum-features table instead — only
        when a store is available and the table's delta carries convention
        ``mlp-delta`` with a ``delta_correction_method`` matching ``method``.
        Any miss falls through to the live computation below unchanged.
        """
        if prefer_precomputed is None:
            try:
                from ..config import get_workflow_config

                prefer_precomputed = bool(
                    get_workflow_config().prefer_precomputed_delta
                )
            except Exception:
                prefer_precomputed = False
        if prefer_precomputed:
            store = self._features()
            if store is None:
                print(
                    "[Quantum] prefer_precomputed_delta set but no "
                    "quantum-features store available — computing delta live"
                )
            else:
                lookup = store.query(
                    temperature_k if temperature_k is not None else 900.0,
                    be_at_fraction=be_at_fraction,
                )
                if (
                    lookup.get("available")
                    and lookup.get("delta_correction_ev") is not None
                    and lookup.get("delta_correction_convention") == "mlp-delta"
                    and lookup.get("delta_correction_method") == method
                ):
                    provenance = str(lookup.get("provenance") or "")
                    print(
                        "[Quantum] Delta correction served from "
                        f"quantum-features table (provenance: {provenance})"
                    )
                    self._computation_count += 1
                    self._last_correction_ev = lookup["delta_correction_ev"]
                    return {
                        "status": "completed",
                        "outputs": {
                            "average_correction_ev": lookup["delta_correction_ev"],
                            "corrections": [],
                            "n_clusters": 0,
                            "method": lookup["delta_correction_method"],
                            "delta_applied": True,
                            "precomputed": True,
                            "delta_correction_convention": lookup[
                                "delta_correction_convention"
                            ],
                            "temperature_k_used": lookup.get("temperature_k_used"),
                            "be_at_fraction_used": lookup.get("be_at_fraction_used"),
                            "clamped": lookup.get("clamped"),
                            "clamp_warnings": lookup.get("clamp_warnings"),
                            "defaults_used": lookup.get("defaults_used"),
                        },
                        "metrics": {
                            "backend": "quantum-features-table",
                            "stub": "synthetic" in provenance,
                            "compute_time_ms": 0,
                            "provenance": provenance,
                        },
                    }
                print(
                    "[Quantum] precomputed delta unavailable or "
                    "convention/method mismatch — computing delta live"
                )

        if not configurations:
            from ..backends.dft_surrogate import synthesize_salt_configurations

            configurations = synthesize_salt_configurations(
                material=material, temperature_k=900.0, n_configs=max_clusters, seed=7
            )
        configurations = configurations[:max_clusters]

        print(
            f"[Quantum] Delta corrections on {len(configurations)} clusters "
            f"(backend: {self._delta().name}, method: {method})"
        )
        result = await asyncio.to_thread(
            self._delta().compute_delta_labels,
            configurations,
            base_model_manifest,
            method,
        )

        self._computation_count += 1
        self._last_correction_ev = result.average_correction_ev
        return {
            "status": "completed",
            "outputs": {
                "average_correction_ev": result.average_correction_ev,
                "corrections": result.corrections,
                "n_clusters": result.n_clusters,
                "method": result.method,
                "delta_applied": result.n_clusters > 0,
            },
            "metrics": {
                "backend": self._delta().name,
                "stub": result.stub,
                "compute_time_ms": int(result.compute_time_s * 1000),
                **result.metrics,
            },
        }

    @action
    async def health(self) -> dict:
        """Health check endpoint with computation stats."""
        return {
            "status": "healthy",
            "version": self._version,
            "service": "quantum",
            "backend": self._backend.name,
            "active_jobs": len(self._active_jobs),
            "computations": self._computation_count,
            "last_correction_ev": self._last_correction_ev,
        }

    @action
    async def select_clusters(
        self,
        material: str,
        dft_results: dict | None = None,
        max_clusters: int = 5,
        selection_criteria: str = "energy_variance",
    ) -> dict:
        """Select representative atomic clusters for quantum calculations.

        From MD trajectories, selects configurations that are most
        informative for quantum corrections - typically those with
        high energy variance or gradient magnitude.

        Args:
            material: Material formula (e.g., "FLiBe")
            dft_results: DFT calculation results with geometries (optional)
            max_clusters: Maximum number of clusters to select
            selection_criteria: How to select (energy_variance, gradient_magnitude, random)

        Returns:
            Selected cluster geometries and metadata
        """
        print(f"[Quantum] Selecting {max_clusters} clusters from {material}")
        print(f"[Quantum] Selection criteria: {selection_criteria}")
        print(f"[Quantum] Backend: {self._backend.name}")

        # Simulate selection time for surrogate
        if self._backend.name == "surrogate":
            await asyncio.sleep(0.3)

        # Use backend for cluster selection
        clusters = self._backend.select_clusters(
            material=material,
            max_clusters=max_clusters,
            selection_criteria=selection_criteria,
        )

        return {
            "status": "completed",
            "material": material,
            "outputs": {
                "clusters": clusters,
                "cluster_count": len(clusters),
                "skipped": False,
                "total_qubits_estimate": sum(c.get("electrons", 50) * 2 for c in clusters),
            },
            "metrics": {
                "selection_time_ms": 300,
                "criteria": selection_criteria,
                "backend": self._backend.name,
            },
        }

    @action
    async def run_vqe(
        self,
        cluster: dict,
        ansatz: str = "UCCSD",
        optimizer: str = "COBYLA",
        max_iterations: int = 100,
        shots: int = 1024,
    ) -> dict:
        """Run Variational Quantum Eigensolver for a cluster.

        VQE is a hybrid quantum-classical algorithm that finds
        ground state energies by optimizing a parameterized
        quantum circuit (ansatz).

        For PySCF backend, this runs CCSD(T) which provides
        equivalent correlation energy at higher accuracy than
        current NISQ quantum computers.

        Args:
            cluster: Cluster specification from select_clusters
            ansatz: VQE ansatz type (UCCSD, ADAPT-VQE, hardware-efficient)
            optimizer: Classical optimizer (COBYLA, SPSA, L-BFGS-B)
            max_iterations: Maximum optimization iterations
            shots: Number of measurement shots per circuit

        Returns:
            VQE energy and convergence metrics
        """
        cluster_id = cluster.get("cluster_id", "unknown")
        print(f"[Quantum] Running VQE for cluster {cluster_id}")
        print(f"[Quantum] Backend: {self._backend.name}")

        # Map VQE ansatz to classical method for PySCF
        method = "CCSD(T)" if ansatz in ["UCCSD", "ADAPT-VQE"] else "CCSD"

        # Simulate execution time for surrogate
        if self._backend.name == "surrogate":
            electrons = cluster.get("electrons", 50)
            sim_time = 0.5 + (electrons / 100) * 1.5
            await asyncio.sleep(sim_time)

        # Run calculation using backend
        result = self._backend.run_single_cluster(cluster, method=method)

        # Track computation
        self._computation_count += 1

        return {
            "status": "completed",
            "cluster_id": result.cluster_id,
            "outputs": {
                "vqe_energy_hartree": result.energy_hartree,
                "energy_correction_hartree": result.energy_correction_hartree,
                "energy_correction_kcal_mol": round(result.energy_correction_hartree * 627.5, 4),
                "converged": result.converged,
                "final_iteration": result.iterations,
            },
            "metrics": {
                "ansatz": ansatz,
                "method": result.method,
                "optimizer": optimizer,
                "shots": shots,
                "compute_time_s": result.compute_time_s,
                "backend": self._backend.name,
            },
            "uncertainty": {
                "energy_std_hartree": 0.001 if result.converged else 0.005,
                "sampling_error": 1.0 / (shots ** 0.5) if self._backend.name == "surrogate" else 0.0,
            },
        }

    @action
    async def run_adapt_vqe(
        self,
        cluster: dict,
        operator_pool: str = "fermionic",
        gradient_threshold: float = 1e-5,
        max_operators: int = 50,
    ) -> dict:
        """Run ADAPT-VQE for improved accuracy.

        ADAPT-VQE iteratively grows the ansatz by selecting operators
        that maximize the energy gradient. This provides better accuracy
        for strongly correlated systems common in molten salts.

        For PySCF backend, this runs CCSD(T) which provides
        equivalent or better accuracy than ADAPT-VQE for these systems.

        Args:
            cluster: Cluster specification
            operator_pool: Pool type (fermionic, qubit, spin-complement)
            gradient_threshold: Convergence threshold for operator gradients
            max_operators: Maximum operators in final ansatz

        Returns:
            ADAPT-VQE energy with uncertainty
        """
        cluster_id = cluster.get("cluster_id", "unknown")
        print(f"[Quantum] Running ADAPT-VQE for cluster {cluster_id}")
        print(f"[Quantum] Backend: {self._backend.name}")

        # Simulate execution time for surrogate
        if self._backend.name == "surrogate":
            electrons = cluster.get("electrons", 50)
            sim_time = 1.0 + (electrons / 50) * 2.0
            await asyncio.sleep(sim_time)

        # Run calculation using backend (CCSD(T) for PySCF)
        result = self._backend.run_single_cluster(cluster, method="CCSD(T)")

        # Track computation
        self._computation_count += 1
        self._last_correction_ev = result.energy_correction_ev

        return {
            "status": "completed",
            "cluster_id": result.cluster_id,
            "outputs": {
                "adapt_energy_hartree": result.energy_hartree,
                "energy_correction_hartree": result.energy_correction_hartree,
                "energy_correction_kcal_mol": round(result.energy_correction_hartree * 627.5, 4),
                "energy_correction_ev": result.energy_correction_ev,
                "operators_in_ansatz": result.iterations,
                "converged": result.converged,
            },
            "metrics": {
                "operator_pool": operator_pool,
                "method": result.method,
                "gradient_threshold": gradient_threshold,
                "iterations": result.iterations,
                "compute_time_s": result.compute_time_s,
                "backend": self._backend.name,
            },
            "uncertainty": {
                "energy_std_hartree": 0.0005 if result.converged else 0.002,
                "systematic_error_estimate": 0.001 if self._backend.name == "pyscf" else 0.005,
            },
        }

    @action
    async def compute_energy_corrections(
        self,
        vqe_results: list[dict],
        aggregation: str = "weighted_average",
    ) -> dict:
        """Aggregate quantum corrections from multiple clusters.

        Combines energy corrections from individual cluster VQE runs
        into a single correction suitable for NN potential training.

        The correction primarily affects T-F bond energies, making TF
        less stable and shifting equilibrium toward T2 production.

        Args:
            vqe_results: List of VQE/ADAPT-VQE results
            aggregation: How to combine (weighted_average, boltzmann, max)

        Returns:
            Aggregated energy correction for NN potential training
        """
        print(f"[Quantum] Aggregating corrections from {len(vqe_results)} clusters")

        await asyncio.sleep(0.2)

        corrections = []
        uncertainties = []

        for result in vqe_results:
            outputs = result.get("outputs", {})
            # Handle both VQE and ADAPT-VQE output formats
            correction = outputs.get("energy_correction_kcal_mol", 0)
            if correction == 0:
                # Try hartree version and convert
                hartree_correction = outputs.get("energy_correction_hartree", 0)
                correction = hartree_correction * 627.5

            uncertainty = result.get("uncertainty", {}).get("energy_std_hartree", 0.001)

            corrections.append(correction)
            uncertainties.append(uncertainty)

        if not corrections:
            return {
                "status": "completed",
                "outputs": {
                    "average_correction_kcal_mol": 0,
                    "correction_std_kcal_mol": 0,
                    "cluster_count": 0,
                    "converged_clusters": 0,
                    "skipped": True,
                },
                "metrics": {"aggregation_method": aggregation},
            }

        if aggregation == "weighted_average":
            # Weight by inverse uncertainty
            weights = [1 / u if u > 0 else 1 for u in uncertainties]
            total_weight = sum(weights)
            avg_correction = sum(c * w for c, w in zip(corrections, weights)) / total_weight
        elif aggregation == "boltzmann":
            # Boltzmann-weighted average (favors lower energies)
            kT = 0.6  # kcal/mol at room temperature
            boltz_weights = [math.exp(-c / kT) for c in corrections]
            total_weight = sum(boltz_weights)
            avg_correction = sum(c * w for c, w in zip(corrections, boltz_weights)) / total_weight
        else:  # simple average
            avg_correction = sum(corrections) / len(corrections)

        # Compute standard deviation
        variance = sum((c - avg_correction) ** 2 for c in corrections) / len(corrections)
        std_correction = variance ** 0.5

        converged_count = sum(
            1 for r in vqe_results
            if r.get("outputs", {}).get("converged", False)
        )

        return {
            "status": "completed",
            "outputs": {
                "average_correction_kcal_mol": round(avg_correction, 4),
                "average_correction_ev": round(avg_correction / 23.06, 4),  # Convert to eV
                "correction_std_kcal_mol": round(std_correction, 4),
                "cluster_count": len(vqe_results),
                "converged_clusters": converged_count,
                "skipped": False,
            },
            "metrics": {
                "aggregation_method": aggregation,
            },
        }

    @action
    async def estimate_resources(
        self,
        cluster: dict,
        ansatz: str = "UCCSD",
    ) -> dict:
        """Estimate quantum resources required for a calculation.

        Provides estimates of qubits, circuit depth, and shots needed
        for a given cluster and ansatz choice.

        Args:
            cluster: Cluster specification
            ansatz: Ansatz type

        Returns:
            Resource estimates
        """
        electrons = cluster.get("electrons", 50)
        atoms = cluster.get("atoms", 10)

        # Simplified resource estimation
        qubits = electrons * 2  # Spin orbitals
        if ansatz == "UCCSD":
            # UCCSD scales as O(N^4) in circuit depth
            circuit_depth = int(electrons ** 2 * 10)
            shots_recommended = 10000
        elif ansatz == "hardware-efficient":
            circuit_depth = electrons * 10
            shots_recommended = 5000
        else:  # ADAPT-VQE or other
            circuit_depth = int(electrons ** 1.5 * 20)
            shots_recommended = 8000

        return {
            "status": "completed",
            "outputs": {
                "qubits_required": qubits,
                "estimated_circuit_depth": circuit_depth,
                "recommended_shots": shots_recommended,
                "estimated_time_minutes": circuit_depth * shots_recommended / 1e6,
            },
            "cluster": {
                "atoms": atoms,
                "electrons": electrons,
            },
            "ansatz": ansatz,
        }
