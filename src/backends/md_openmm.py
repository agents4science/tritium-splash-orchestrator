"""openMM MD backend with the MACE machine-learned potential.

Requires ``openmm`` and ``openmm-ml`` (MLPotential('mace', modelPath=...)).
NVT Langevin-middle dynamics; observables and the active-learning signal use
the same engine-independent post-processing as the LAMMPS backend.
"""

from __future__ import annotations

import time
from typing import Any

from ..artifacts import get_artifact_store
from .md_analysis import build_initial_structure
from .md_base import MDBackend, MDResult
from .md_lammps import _result_from_frames

_ELEMENT_MASS_AMU = {"Li": 6.94, "Be": 9.012, "F": 19.0, "Na": 22.99, "K": 39.1, "T": 3.016}


class OpenMMMDBackend(MDBackend):
    """Production MD via openmm-ml MLPotential('mace')."""

    def __init__(self, options: dict[str, Any] | None = None):
        self._options = dict(options or {})

    @property
    def name(self) -> str:
        return "openmm"

    @property
    def location(self) -> str:
        return "local"

    def is_available(self) -> bool:
        try:
            import openmm  # noqa: F401
            from openmmml import MLPotential  # noqa: F401

            return True
        except ImportError:
            return False

    def run_md(
        self,
        model_manifests: list[dict],
        material: str = "FLiBe",
        temperature_k: float = 900.0,
        n_steps: int = 10000,
        ensemble: str = "nvt",
        uncertainty_threshold: float = 0.25,
        options: dict[str, Any] | None = None,
    ) -> MDResult:
        import openmm
        from openmm import app, unit
        from openmmml import MLPotential

        start = time.time()
        opts = {**self._options, **(options or {})}
        timestep_fs = float(opts.get("timestep_fs", 1.0))
        dump_every = int(opts.get("dump_every", max(1, n_steps // 50)))

        store = get_artifact_store()
        if model_manifests:
            model_paths = [str(store.resolve(m)) for m in model_manifests]
        else:
            # Bootstrap cycle: drive dynamics with the pretrained mace-mp
            # foundation checkpoint (no committee yet — all frames flagged).
            # A pre-staged foundation_checkpoint_path wins (offline HPC).
            from .mlff_mace import foundation_checkpoint_path

            model_paths = [
                str(opts.get("foundation_checkpoint_path"))
                if opts.get("foundation_checkpoint_path")
                else foundation_checkpoint_path(str(opts.get("foundation_model", "small")))
            ]
            print("[openMM] No fine-tuned committee — using pretrained mace-mp checkpoint")

        initial = build_initial_structure(
            material=material,
            n_formula_units=int(opts.get("n_formula_units", 8)),
            temperature_k=temperature_k,
            n_tritium=int(opts.get("n_tritium", 2)),
            seed=opts.get("seed"),
        )
        box_nm = initial["cell"][0][0] * 0.1

        # Build a bare openMM topology for the salt.
        topology = app.Topology()
        chain = topology.addChain()
        residue = topology.addResidue("SLT", chain)
        for symbol in initial["symbols"]:
            element = app.Element.getBySymbol("H" if symbol == "T" else symbol)
            topology.addAtom(symbol, element, residue)
        topology.setPeriodicBoxVectors(
            [
                openmm.Vec3(box_nm, 0, 0),
                openmm.Vec3(0, box_nm, 0),
                openmm.Vec3(0, 0, box_nm),
            ]
            * unit.nanometer
        )

        potential = MLPotential("mace", modelPath=model_paths[0])
        system = potential.createSystem(topology)
        # Tritium mass for correct dynamics (electronic structure is H's).
        for i, symbol in enumerate(initial["symbols"]):
            if symbol == "T":
                system.setParticleMass(i, _ELEMENT_MASS_AMU["T"] * unit.amu)

        integrator = openmm.LangevinMiddleIntegrator(
            temperature_k * unit.kelvin,
            1.0 / unit.picosecond,
            timestep_fs * unit.femtosecond,
        )
        simulation = app.Simulation(topology, system, integrator)
        positions_nm = [[c * 0.1 for c in pos] for pos in initial["positions"]]
        simulation.context.setPositions(positions_nm * unit.nanometer)
        simulation.minimizeEnergy(maxIterations=int(opts.get("minimize_steps", 50)))
        simulation.context.setVelocitiesToTemperature(temperature_k * unit.kelvin)

        frames: list[dict] = []
        for _ in range(max(1, n_steps // dump_every)):
            simulation.step(dump_every)
            state = simulation.context.getState(getPositions=True, enforcePeriodicBox=False)
            positions_a = [
                [float(v) * 10.0 for v in row]
                for row in state.getPositions().value_in_unit(unit.nanometer)
            ]
            frames.append(
                {
                    "symbols": list(initial["symbols"]),
                    "positions": positions_a,
                    "cell": initial["cell"],
                    "pbc": True,
                }
            )

        return _result_from_frames(
            frames=frames,
            frame_interval_fs=dump_every * timestep_fs,
            model_paths=model_paths,
            material=material,
            temperature_k=temperature_k,
            n_steps=n_steps,
            ensemble=ensemble,
            uncertainty_threshold=uncertainty_threshold,
            engine=self.name,
            started=start,
        )
