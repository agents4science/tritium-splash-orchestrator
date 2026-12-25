"""Chemistry Working Group agent for tritium retention and reaction modeling.

This agent provides chemistry calculations using a configurable backend:
- Surrogate: BeckPhysicsModel for fast development/testing (default)
- MACE: Neural network potential with Arrhenius kinetics (for HPC/production)

Backend selection via environment variable:
    SPLASH_CHEMISTRY_BACKEND=surrogate|mace

For MACE with a custom model:
    MACE_MODEL_PATH=/path/to/mace_model.pt

The chemistry backend handles:
- Temperature-dependent tritium species distribution (T0, T+, TF, T2)
- DFT/ML accuracy estimates with systematic errors
- Be additive reactions for T2 production: 2TF + Be → T2 + BeF2
- Binding energy calculations for tritium species
"""

import asyncio

from academy.agent import Agent, action

from ..backends import backend_metrics, get_chemistry_backend


def _resolved(value):
    """Treat unresolved ``{{ ... }}`` template strings as missing values.

    The orchestrator leaves a template unchanged when its source path
    resolves to None (e.g. no dataset manifest on the bootstrap cycle).
    """
    if isinstance(value, str) and "{{" in value:
        return None
    return value


class ChemistryAgent(Agent):
    """Chemistry service agent providing tritium chemistry analysis.

    Uses a configurable backend (surrogate or MACE) for calculations.
    The backend is selected via SPLASH_CHEMISTRY_BACKEND environment variable.

    The MLP-pipeline actions (generate_training_data, train_potential,
    run_md, select_active_learning_configs) create their DFT/MLFF/MD
    backends lazily, so Beck-composition startup is unchanged. Because the
    agent persists across flows in the pooled runner, those backends (and
    any loaded models) stay warm across campaign cycles.
    """

    def __init__(self):
        super().__init__()
        self._version = "2.0.0"
        self._backend = get_chemistry_backend()
        self._computation_count = 0
        self._last_t2_yield: float | None = None
        # MLP-pipeline backends, created on first use.
        self._dft_backend = None
        self._mlff_backend = None
        self._md_backend = None

    def _dft(self):
        if self._dft_backend is None:
            from ..backends import get_dft_backend

            self._dft_backend = get_dft_backend()
        return self._dft_backend

    def _mlff(self):
        if self._mlff_backend is None:
            from ..backends import get_mlff_backend

            self._mlff_backend = get_mlff_backend()
        return self._mlff_backend

    def _md(self):
        if self._md_backend is None:
            from ..backends import get_md_backend

            self._md_backend = get_md_backend()
        return self._md_backend

    @action
    async def health(self) -> dict:
        """Health check endpoint with computation stats."""
        return {
            "status": "healthy",
            "version": self._version,
            "service": "chemistry",
            "backend": self._backend.name,
            "computations": self._computation_count,
            "last_t2_yield": self._last_t2_yield,
        }

    @action
    async def analyze_retention(
        self,
        material: str,
        temperature_k: float,
        tritium_concentration: float | None = None,
        screening_results: dict | None = None,
    ) -> dict:
        """Analyze tritium retention and species distribution in breeding materials.

        Uses the configured backend to compute:
        - Tritium species distribution (T0, T+, TF, T2)
        - Retention fraction and release rate
        - DFT/ML accuracy estimates
        - Binding energies for tritium species

        Args:
            material: Material formula (e.g., "FLiBe", "Li4SiO4")
            temperature_k: Operating temperature in Kelvin
            tritium_concentration: Tritium concentration from neutronics (atoms/cm³)
            screening_results: Optional results from neutronics screening stage

        Returns:
            Retention analysis results including species distribution and accuracy
        """
        print(f"[Chemistry] Analyzing tritium retention in {material} at {temperature_k}K")
        print(f"[Chemistry] Backend: {self._backend.name}")

        # Simulate computation time for surrogate
        if self._backend.name == "surrogate":
            await asyncio.sleep(0.5)

        # Use backend for calculations
        chemistry_result = self._backend.analyze_retention(
            material=material,
            temperature_k=temperature_k,
            screening_results=screening_results,
        )

        result = {
            "status": "completed",
            "material": material,
            "temperature_k": temperature_k,
            "outputs": {
                "retention_fraction": round(chemistry_result.retention_fraction, 4),
                "release_rate": round(chemistry_result.release_rate, 6),
                "t2_yield": round(chemistry_result.t2_yield, 4),
                "species_distribution": {
                    k: round(v, 4) for k, v in chemistry_result.species_distribution.items()
                },
                "accuracy": round(chemistry_result.dft_accuracy, 4),
                "uncertainty": round(chemistry_result.dft_uncertainty, 4),
                "binding_energies_ev": {
                    k: round(v, 3) for k, v in chemistry_result.binding_energies_ev.items()
                },
                "nn_trained": chemistry_result.nn_trained,
            },
            "metrics": {
                "compute_time_ms": int(chemistry_result.compute_time_s * 1000),
                **backend_metrics(self._backend.name, chemistry_result),
            },
        }

        # Track for monitoring
        self._computation_count += 1
        self._last_t2_yield = result['outputs']['t2_yield']

        print(f"[Chemistry] T2 yield: {result['outputs']['t2_yield']:.2%}")
        print(f"[Chemistry] Species: {result['outputs']['species_distribution']}")
        print(f"[Chemistry] DFT accuracy: {result['outputs']['accuracy']:.2f}")
        return result

    @action
    async def predict_reaction(
        self,
        reactants: list[dict],
        conditions: dict,
        quantum_corrections: dict | None = None,
    ) -> dict:
        """Predict reaction rates and products, especially for Be + TF → T2.

        Uses the configured backend to compute the key reaction:
        2TF + Be → T2 + BeF2

        Args:
            reactants: List of reactant specifications with formula and concentration
            conditions: Reaction conditions (temperature_k, pressure_pa)
            quantum_corrections: Optional quantum energy corrections

        Returns:
            Predicted products and reaction extent
        """
        print(f"[Chemistry] Predicting reaction for {len(reactants)} reactants")
        print(f"[Chemistry] Backend: {self._backend.name}")

        if self._backend.name == "surrogate":
            await asyncio.sleep(0.3)

        temperature_k = conditions.get("temperature_k", 800)

        # Find Be and TF concentrations
        be_concentration = 0.0
        tf_concentration = 0.0
        for reactant in reactants:
            formula = reactant.get("formula", "")
            conc = reactant.get("concentration", 0.0)
            if formula == "Be":
                be_concentration = conc
            elif formula == "TF":
                tf_concentration = conc

        # Check if this is the Be + TF reaction
        if be_concentration > 0 and tf_concentration > 0:
            # First get baseline chemistry
            baseline = self._backend.analyze_retention(
                material="FLiBe",
                temperature_k=temperature_k,
                screening_results=None,
            )

            # Then compute additive reaction
            additives_result = self._backend.compute_additive_reaction(
                temperature_k=temperature_k,
                be_concentration=be_concentration,
                chemistry_results=baseline,
                quantum_corrections=quantum_corrections,
            )

            return {
                "status": "completed",
                "outputs": {
                    "products": [
                        {"formula": "T2", "yield_fraction": round(additives_result.t2_yield, 4)},
                        {"formula": "BeF2", "yield_fraction": round(additives_result.reaction_extent, 4)},
                    ],
                    "reaction_extent": round(additives_result.reaction_extent, 4),
                    "t2_yield": round(additives_result.t2_yield, 4),
                    "species_distribution": {
                        k: round(v, 4) for k, v in additives_result.species_distribution.items()
                    },
                    "solubility_limited": additives_result.solubility_limited,
                    "additive": additives_result.additive,
                    "additive_applied": additives_result.applied,
                },
                "metrics": {
                    "compute_time_ms": int(additives_result.compute_time_s * 1000),
                    **backend_metrics(self._backend.name, baseline),
                },
            }

        # Generic reaction prediction for other cases
        return {
            "status": "completed",
            "outputs": {
                "products": [
                    {"formula": "unknown", "yield_fraction": 0.0},
                ],
                "rate_constant": 1.2e-3 * (temperature_k / 300),
                "additive_applied": False,
            },
            "metrics": {
                "backend": self._backend.name,
            },
        }

    @action
    async def compute_binding_energies(
        self,
        species: list[str],
        material: str,
        temperature_k: float,
    ) -> dict:
        """Compute binding energies for tritium species.

        Args:
            species: List of species to compute (e.g., ["T-F", "T-Li", "T-Be"])
            material: Host material
            temperature_k: Temperature in Kelvin

        Returns:
            Binding energies in eV for each species
        """
        print(f"[Chemistry] Computing binding energies for {species} in {material}")
        print(f"[Chemistry] Backend: {self._backend.name}")

        if self._backend.name == "surrogate":
            await asyncio.sleep(0.3)

        # Get binding energies from backend
        binding_energies = self._backend.compute_binding_energies(
            species=species,
            material=material,
            temperature_k=temperature_k,
        )

        # Also get accuracy estimate
        chemistry_result = self._backend.analyze_retention(
            material=material,
            temperature_k=temperature_k,
            screening_results=None,
        )

        return {
            "status": "completed",
            "outputs": {
                "binding_energies_ev": {
                    k: round(v, 4) for k, v in binding_energies.items()
                },
                "dft_accuracy": round(chemistry_result.dft_accuracy, 4),
                "uncertainty": round(chemistry_result.dft_uncertainty, 4),
            },
            "metrics": backend_metrics(self._backend.name, chemistry_result),
        }

    # ------------------------------------------------------------------
    # MLP pipeline actions (active-learning loop across campaign cycles)
    # ------------------------------------------------------------------

    @action
    async def generate_training_data(
        self,
        dataset_tag: str = "tritium-flibe",
        material: str = "FLiBe",
        temperature_k: float = 900.0,
    ) -> dict:
        """Label pending active-learning configs and merge them into the dataset.

        Cycle N flags uncertain MD frames into the pending queue
        (select_active_learning_configs); this action labels them with the
        DFT backend at the start of cycle N+1 and bumps the dataset version.
        With nothing pending it is a fast no-op that just reports dataset and
        committee status, so the conditional training step can skip.

        Returns:
            outputs: new_labels, n_failed, model_exists, dataset_version,
                     dataset_manifest, model_manifests (latest committee)
        """
        from ..artifacts import get_artifact_store

        store = get_artifact_store()
        # Atomic claim: with parallel flows, exactly one drains the cycle's
        # pooled pending configs; the rest see a fast no-op.
        pending = store.claim_pending("pending_configs", dataset_tag)
        dataset_manifest = store.latest("dataset", dataset_tag)
        committee = _latest_committee(store, dataset_tag)

        new_labels = 0
        n_failed = 0
        if pending:
            configs: list[dict] = []
            for manifest in pending:
                configs.extend(store.load_json(manifest).get("configs", []))
            print(f"[Chemistry] Labeling {len(configs)} pending AL configs (DFT: {self._dft().name})")
            labeling = await asyncio.to_thread(
                self._dft().label_configurations, configs, material
            )
            new_labels = labeling.n_labeled
            n_failed = labeling.n_failed

            existing = (
                store.load_json(dataset_manifest).get("configs", []) if dataset_manifest else []
            )
            merged = existing + labeling.labels
            dataset_manifest = store.register_json(
                kind="dataset",
                tag=dataset_tag,
                obj={"configs": merged, "n_configs": len(merged)},
                lineage={
                    "previous": dataset_manifest.artifact_id if dataset_manifest else None,
                    "pending": [m.artifact_id for m in pending],
                    "dft_backend": self._dft().name,
                },
                metadata={"n_configs": len(merged), "n_new": new_labels},
            )
            print(
                f"[Chemistry] Dataset {dataset_tag} → v{dataset_manifest.version} "
                f"({len(merged)} configs, +{new_labels})"
            )

        return {
            "status": "completed",
            "outputs": {
                "new_labels": new_labels,
                "n_failed": n_failed,
                "model_exists": bool(committee),
                "dataset_version": dataset_manifest.version if dataset_manifest else 0,
                "dataset_manifest": dataset_manifest.to_dict() if dataset_manifest else None,
                "model_manifests": committee,
            },
            "metrics": {
                "dft_backend": self._dft().name if pending else None,
                "n_pending_batches": len(pending),
            },
        }

    @action
    async def train_potential(
        self,
        dataset_manifest: dict | None = None,
        dataset_tag: str = "tritium-flibe",
        n_committee: int = 3,
        base_model_path: str | None = None,
        hyperparameters: dict | None = None,
    ) -> dict:
        """Fine-tune the MLFF committee on the current dataset.

        Fine-tuning starts from a pretrained MACE foundation checkpoint by
        default; the seed-varied committee powers query-by-committee
        uncertainty in active learning.
        """
        from ..artifacts import get_artifact_store

        store = get_artifact_store()
        dataset_manifest = _resolved(dataset_manifest)
        if dataset_manifest is None:
            latest = store.latest("dataset", dataset_tag)
            dataset_manifest = latest.to_dict() if latest else None

        print(f"[Chemistry] Training MLFF committee (backend: {self._mlff().name})")
        try:
            result = await asyncio.to_thread(
                self._mlff().train,
                dataset_manifest,
                dataset_tag,
                _resolved(base_model_path),
                n_committee,
                _resolved(hyperparameters),
            )
        except ValueError as exc:
            # Bootstrap cycle: no labeled data yet. Real trainers cannot
            # fine-tune from nothing — MD runs directly on the pretrained
            # foundation checkpoint and active learning takes over next cycle.
            print(f"[Chemistry] Training skipped (bootstrap): {exc}")
            return {
                "status": "completed",
                "outputs": {
                    "model_manifests": [],
                    "committee_size": 0,
                    "model_force_mae": None,
                    "dataset_version": 0,
                    "base_model": _resolved(base_model_path),
                    "trained": False,
                    "bootstrap": True,
                },
                "metrics": {"backend": self._mlff().name, "bootstrap_skip": True},
            }

        return {
            "status": "completed",
            "outputs": {
                "model_manifests": result.model_manifests,
                "committee_size": result.committee_size,
                "model_force_mae": result.val_mae_ev_per_a,
                "dataset_version": result.dataset_version,
                "base_model": result.base_model,
                "trained": True,
            },
            "metrics": {
                "backend": self._mlff().name,
                "stub": result.stub,
                "compute_time_ms": int(result.compute_time_s * 1000),
            },
        }

    @action
    async def run_md(
        self,
        model_manifests: list | None = None,
        fallback_model_manifests: list | None = None,
        material: str = "FLiBe",
        temperature_k: float = 900.0,
        n_steps: int = 10000,
        ensemble: str = "nvt",
        uncertainty_threshold: float = 0.25,
    ) -> dict:
        """Run production MD with the MLFF committee.

        ``fallback_model_manifests`` covers the skipped-training path: when
        the conditional training step is skipped, the committee from
        dataset-status drives dynamics instead. An empty committee means the
        pretrained-bootstrap cycle (backend-dependent handling).
        """
        models = _resolved(model_manifests) or _resolved(fallback_model_manifests) or []
        print(
            f"[Chemistry] MD: {material} @ {temperature_k}K, {n_steps} steps, "
            f"committee={len(models)} (backend: {self._md().name})"
        )
        result = await asyncio.to_thread(
            self._md().run_md,
            models,
            material,
            temperature_k,
            n_steps,
            ensemble,
            uncertainty_threshold,
        )

        print(
            f"[Chemistry] D_T = {result.tritium_diffusivity_cm2_s:.3e} cm²/s, "
            f"high-uncertainty fraction = {result.high_uncertainty_fraction:.2f}"
        )
        return {
            "status": "completed",
            "outputs": {
                "tritium_diffusivity_cm2_s": result.tritium_diffusivity_cm2_s,
                "diffusivities_cm2_s": result.diffusivities_cm2_s,
                "retention_fraction": result.retention_fraction,
                "t2_yield": result.t2_yield,
                "high_uncertainty_fraction": result.high_uncertainty_fraction,
                "uncertain_configs": result.uncertain_configs,
                "n_uncertain": len(result.uncertain_configs),
                "trajectory_manifest": result.trajectory_manifest,
            },
            "metrics": {
                "backend": self._md().name,
                "stub": result.stub,
                "n_steps": result.n_steps,
                "compute_time_ms": int(result.compute_time_s * 1000),
                **result.metrics,
            },
        }

    @action
    async def select_active_learning_configs(
        self,
        uncertain_configs: list | None = None,
        dataset_tag: str = "tritium-flibe",
        max_configs: int = 8,
        cycle_number: int | None = None,
    ) -> dict:
        """Queue flagged MD frames as the pending dataset for the next cycle.

        Configs are small and travel by value; the pending queue lives in the
        artifact store and is drained by generate_training_data next cycle.
        With ``--parallel N``, all flows of a cycle pool into the same queue
        (batch-mode active learning).
        """
        from ..artifacts import get_artifact_store

        configs = (_resolved(uncertain_configs) or [])[:max_configs]
        if not configs:
            return {
                "status": "completed",
                "outputs": {"n_selected": 0, "selected": False, "pending_manifest": None},
                "metrics": {},
            }

        store = get_artifact_store()
        manifest = store.register_json(
            kind="pending_configs",
            tag=dataset_tag,
            obj={"configs": configs},
            lineage={"cycle_number": cycle_number},
            metadata={"consumed": False, "n_configs": len(configs)},
        )
        print(f"[Chemistry] Queued {len(configs)} configs for next-cycle DFT labeling")
        return {
            "status": "completed",
            "outputs": {
                "n_selected": len(configs),
                "selected": True,
                "pending_manifest": manifest.to_dict(),
            },
            "metrics": {"n_queued": len(configs)},
        }


def _latest_committee(store, dataset_tag: str) -> list[dict]:
    """Latest checkpoint manifest per committee member tag (``<tag>-m<k>``)."""
    latest_by_tag: dict[str, dict] = {}
    for manifest in store.history("mlff_model"):
        if manifest.tag.startswith(f"{dataset_tag}-m"):
            current = latest_by_tag.get(manifest.tag)
            if current is None or manifest.version > current["version"]:
                latest_by_tag[manifest.tag] = manifest.to_dict()
    return [latest_by_tag[tag] for tag in sorted(latest_by_tag)]
