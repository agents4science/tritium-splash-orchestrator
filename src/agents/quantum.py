"""Quantum Computing Working Group agent for high-accuracy energy corrections.

This agent provides quantum computing services using the BeckPhysicsModel
for consistent, physically-motivated results that enable meaningful
optimization in the Beck cyclic workflow.

The dummy physics includes:
- Systematic DFT errors in T-F bond energies
- Quantum corrections that reduce these errors
- Proper conditioning on DFT accuracy thresholds
- Energy corrections that affect downstream chemistry
"""

import asyncio
import uuid
import math

from academy.agent import Agent, action

from ..physics_model import get_physics_model


class QuantumAgent(Agent):
    """Quantum computing service agent for high-accuracy energy calculations.

    Uses BeckPhysicsModel for consistent dummy physics that allows
    the optimization workflow to demonstrate real convergence behavior.

    The quantum corrections:
    - Are conditional on DFT accuracy being below threshold
    - Systematically correct T-F bond energies (DFT underestimates correlation)
    - Make TF less stable, shifting equilibrium toward T2 production
    - Flow into downstream additive calculations
    """

    def __init__(self):
        super().__init__()
        self._version = "1.0.0"
        self._active_jobs: dict[str, dict] = {}
        self._backend = "simulator"  # or "ibm_quantum", "ionq"
        self._physics = get_physics_model()

    @action
    async def health(self) -> dict:
        """Health check endpoint."""
        return {
            "status": "healthy",
            "version": self._version,
            "service": "quantum",
            "backend": self._backend,
            "active_jobs": len(self._active_jobs),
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

        await asyncio.sleep(0.3)

        # Use physics model for consistent cluster generation
        clusters = []
        for i in range(min(max_clusters, 5)):
            cluster_id = str(uuid.uuid4())[:8]

            # Consistent cluster properties based on physics model
            base_atoms = 12
            atoms = base_atoms + int(self._physics._random() * 8)
            electrons = atoms * 6  # ~6 electrons per atom on average

            # DFT energy with systematic error
            dft_energy = -150.0 + (self._physics._random() - 0.5) * 10

            # Selection score based on energy variance
            if selection_criteria == "energy_variance":
                # Higher variance = higher score
                selection_score = 0.7 + self._physics._random() * 0.3
            else:
                selection_score = 0.5 + self._physics._random() * 0.5

            clusters.append({
                "cluster_id": cluster_id,
                "atoms": atoms,
                "electrons": electrons,
                "dft_energy_hartree": round(dft_energy, 4),
                "selection_score": round(selection_score, 4),
                "contains_tf_bond": True,  # Relevant for quantum corrections
            })

        return {
            "status": "completed",
            "material": material,
            "outputs": {
                "clusters": clusters,
                "cluster_count": len(clusters),
                "skipped": False,
                "total_qubits_estimate": sum(c["electrons"] * 2 for c in clusters),
            },
            "metrics": {
                "selection_time_ms": 300,
                "criteria": selection_criteria,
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
        print(f"[Quantum] Ansatz: {ansatz}, Optimizer: {optimizer}")

        # Simulate VQE execution time (scaled by cluster size)
        electrons = cluster.get("electrons", 50)
        sim_time = 0.5 + (electrons / 100) * 1.5
        await asyncio.sleep(sim_time)

        dft_energy = cluster.get("dft_energy_hartree", -150.0)

        # Use physics model for consistent corrections
        # Quantum gives lower (better) energy due to correlation
        c = self._physics.constants
        correction_hartree = -c.quantum_correlation_factor * (1 + 0.2 * self._physics._random())

        vqe_energy = dft_energy + correction_hartree

        # Convergence quality - mostly converges
        converged = self._physics._random() > 0.15
        final_iteration = int(50 + self._physics._random() * (max_iterations - 50))

        return {
            "status": "completed",
            "cluster_id": cluster_id,
            "outputs": {
                "vqe_energy_hartree": round(vqe_energy, 6),
                "energy_correction_hartree": round(correction_hartree, 6),
                "energy_correction_kcal_mol": round(correction_hartree * 627.5, 4),
                "converged": converged,
                "final_iteration": final_iteration if converged else max_iterations,
            },
            "metrics": {
                "ansatz": ansatz,
                "optimizer": optimizer,
                "shots": shots,
                "circuit_depth": int(100 + self._physics._random() * 400),
                "compute_time_s": sim_time,
            },
            "uncertainty": {
                "energy_std_hartree": round(0.001 + self._physics._random() * 0.004, 6),
                "sampling_error": 1.0 / (shots ** 0.5),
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

        electrons = cluster.get("electrons", 50)
        sim_time = 1.0 + (electrons / 50) * 2.0
        await asyncio.sleep(sim_time)

        dft_energy = cluster.get("dft_energy_hartree", -150.0)

        # ADAPT-VQE typically gets better results than standard VQE
        # Larger correction due to better correlation treatment
        c = self._physics.constants
        correction_hartree = -c.quantum_correlation_factor * (1.2 + 0.3 * self._physics._random())

        adapt_energy = dft_energy + correction_hartree
        operators_used = int(20 + self._physics._random() * (max_operators - 20))

        return {
            "status": "completed",
            "cluster_id": cluster_id,
            "outputs": {
                "adapt_energy_hartree": round(adapt_energy, 6),
                "energy_correction_hartree": round(correction_hartree, 6),
                "energy_correction_kcal_mol": round(correction_hartree * 627.5, 4),
                "energy_correction_ev": round(correction_hartree * 27.2, 4),
                "operators_in_ansatz": operators_used,
                "converged": True,  # ADAPT-VQE almost always converges
            },
            "metrics": {
                "operator_pool": operator_pool,
                "gradient_threshold": gradient_threshold,
                "iterations": operators_used,
                "compute_time_s": sim_time,
            },
            "uncertainty": {
                "energy_std_hartree": round(0.0005 + self._physics._random() * 0.0015, 6),
                "systematic_error_estimate": round(0.001 + self._physics._random() * 0.009, 6),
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
