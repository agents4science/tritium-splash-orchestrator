"""LAMMPS MD backend with the MACE machine-learned potential.

Requires a LAMMPS build with the ML-MACE package (``pair_style mace``;
Kokkos for GPU) and the ``lammps`` Python module. The first committee member
drives dynamics; all members post-evaluate dumped frames for the
engine-independent active-learning signal (see ``md_analysis.py``).

Trajectory frames stay site-local; only extracted uncertain frames travel by
value.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from ..artifacts import get_artifact_store
from .md_analysis import (
    build_initial_structure,
    committee_uncertainty,
    compute_msd_diffusivities,
    config_from_atoms,
    estimate_retention_t2,
    select_uncertain_frames,
)
from .md_base import MDBackend, MDResult

# "H" carries the tritium mass: every hydrogen in these salt systems is a
# tritium mapped to H for the MACE potential (isotopes share electronics).
_ELEMENT_MASS = {"Li": 6.94, "Be": 9.012, "F": 19.0, "Na": 22.99, "K": 39.1, "H": 3.016}


class LAMMPSMDBackend(MDBackend):
    """Production MD via LAMMPS pair_style mace."""

    def __init__(self, options: dict[str, Any] | None = None):
        self._options = dict(options or {})

    @property
    def name(self) -> str:
        return "lammps"

    @property
    def location(self) -> str:
        return "local"

    def is_available(self) -> bool:
        try:
            import lammps  # noqa: F401
            from ase import Atoms  # noqa: F401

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
        from ase.io import read as ase_read
        from lammps import lammps as lammps_session

        start = time.time()
        opts = {**self._options, **(options or {})}
        timestep_fs = float(opts.get("timestep_fs", 1.0))
        dump_every = int(opts.get("dump_every", max(1, n_steps // 50)))
        # SINGLE GPU per MACE job: ML-IAP/Kokkos multi-rank MACE is broken
        # upstream (ACEsuit/mace#1294) — parallelism happens at the flow
        # level (one GPU per Globus Compute worker), not at the rank level.
        use_kokkos = bool(opts.get("kokkos", False))
        gpu_index = opts.get("gpu_index")
        velocity_seed = int(opts.get("velocity_seed", 4928459))
        resume_md = bool(opts.get("resume_md", True))

        store = get_artifact_store()
        if model_manifests:
            model_paths = [str(store.resolve(m)) for m in model_manifests]
        else:
            # Bootstrap cycle: drive dynamics with the pretrained mace-mp
            # foundation checkpoint (no committee yet — all frames flagged).
            from .mlff_mace import foundation_checkpoint_path

            model_paths = [
                str(opts.get("foundation_checkpoint_path"))
                if opts.get("foundation_checkpoint_path")
                else foundation_checkpoint_path(str(opts.get("foundation_model", "small")))
            ]
            print("[LAMMPS] No fine-tuned committee — using pretrained mace-mp checkpoint")

        initial = build_initial_structure(
            material=material,
            n_formula_units=int(opts.get("n_formula_units", 8)),
            temperature_k=temperature_k,
            n_tritium=int(opts.get("n_tritium", 2)),
            seed=opts.get("seed"),
        )
        elements = sorted({"H" if s == "T" else s for s in initial["symbols"]})

        # Persistent scratch (NOT a tempdir): the restart file lets a
        # preempted/retried flow resume dynamics instead of rerunning from
        # step 0. One dir per (material, T, n_steps) production setting.
        workdir = (
            Path(store.root)
            / "scratch"
            / "md"
            / f"{material.lower()}-{int(temperature_k)}K-{n_steps}"
        )
        workdir.mkdir(parents=True, exist_ok=True)
        data_file = workdir / "salt.data"
        restart_files = sorted(workdir.glob("md.restart*")) if resume_md else []
        attempt = len(list(workdir.glob("traj-*.lammpstrj")))
        dump_file = workdir / f"traj-{attempt}.lammpstrj"
        _write_lammps_data(initial, elements, data_file)

        commands = [
            "units metal",
            "atom_style atomic",
            "boundary p p p",
        ]
        if restart_files:
            latest = restart_files[-1]
            print(f"[LAMMPS] Resuming from restart file {latest.name}")
            commands.append(f"read_restart {latest}")
        else:
            commands.append(f"read_data {data_file}")
        commands += [
            "pair_style mace no_domain_decomposition",
            f"pair_coeff * * {model_paths[0]} {' '.join(elements)}",
            f"timestep {timestep_fs / 1000.0}",  # metal units: ps
        ]
        if not restart_files:
            commands.append(
                f"velocity all create {temperature_k} {velocity_seed} dist gaussian"
            )
        if ensemble == "npt":
            commands.append(
                f"fix md all npt temp {temperature_k} {temperature_k} 0.1 iso 1.0 1.0 1.0"
            )
        else:
            commands.append(f"fix md all nvt temp {temperature_k} {temperature_k} 0.1")
        commands += [
            f"restart {max(1, n_steps // 5)} {workdir / 'md.restart'}",
            f"dump traj all custom {dump_every} {dump_file} id element xu yu zu",
            f"dump_modify traj element {' '.join(elements)} sort id",
            f"run {n_steps}",
        ]

        cmdargs = ["-log", str(workdir / "log.lammps"), "-screen", "none"]
        if use_kokkos:
            cmdargs += ["-k", "on", "g", "1", "-sf", "kk"]
            if gpu_index is not None:
                import os as _os

                _os.environ.setdefault("CUDA_VISIBLE_DEVICES", str(gpu_index))
                _os.environ.setdefault("HIP_VISIBLE_DEVICES", str(gpu_index))

        lmp = lammps_session(cmdargs=cmdargs)
        try:
            for command in commands:
                lmp.command(command)
        finally:
            lmp.close()

        atoms_frames = ase_read(str(dump_file), index=":", format="lammps-dump-text")
        tritium_indices = {i for i, s in enumerate(initial["symbols"]) if s == "T"}
        frames = [config_from_atoms(a, tritium_indices) for a in atoms_frames]

        # Dynamics finished cleanly: retire restart files so the NEXT
        # production run starts fresh (the trajectory itself is registered).
        for restart in workdir.glob("md.restart*"):
            restart.unlink(missing_ok=True)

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


def _write_lammps_data(config: dict, elements: list[str], path: Path) -> None:
    """Write a minimal LAMMPS data file (atomic style, metal units)."""
    box = config["cell"][0][0]
    type_of = {element: i + 1 for i, element in enumerate(elements)}
    lines = [
        "Generated by splash-orchestrator",
        "",
        f"{len(config['symbols'])} atoms",
        f"{len(elements)} atom types",
        "",
        f"0.0 {box} xlo xhi",
        f"0.0 {box} ylo yhi",
        f"0.0 {box} zlo zhi",
        "",
        "Masses",
        "",
    ]
    for element in elements:
        lines.append(f"{type_of[element]} {_ELEMENT_MASS.get(element, 10.0)}")
    lines += ["", "Atoms", ""]
    for i, (symbol, pos) in enumerate(zip(config["symbols"], config["positions"]), 1):
        element = "H" if symbol == "T" else symbol
        lines.append(f"{i} {type_of[element]} {pos[0]:.6f} {pos[1]:.6f} {pos[2]:.6f}")
    path.write_text("\n".join(lines) + "\n")


def _result_from_frames(
    frames: list[dict],
    frame_interval_fs: float,
    model_paths: list[str],
    material: str,
    temperature_k: float,
    n_steps: int,
    ensemble: str,
    uncertainty_threshold: float,
    engine: str,
    started: float,
) -> MDResult:
    """Shared real-engine post-processing: observables + AL signal."""
    diffusivities = compute_msd_diffusivities(frames, frame_interval_fs)
    retention, t2_yield = estimate_retention_t2(frames)

    if len(model_paths) >= 2:
        uncertainties = committee_uncertainty(frames, model_paths)
    else:
        # Single (e.g. pretrained-bootstrap) model: no committee signal —
        # flag everything so the first fine-tune gets diverse coverage.
        uncertainties = [uncertainty_threshold * 2.0] * len(frames)
    flagged = [u for u in uncertainties if u > uncertainty_threshold]
    high_fraction = len(flagged) / len(uncertainties) if uncertainties else 0.0
    uncertain = select_uncertain_frames(frames, uncertainties, uncertainty_threshold)

    store = get_artifact_store()
    trajectory_manifest = store.register_json(
        kind="trajectory",
        tag=f"{material.lower()}-{engine}",
        obj={"n_frames": len(frames), "frames": frames[:: max(1, len(frames) // 20)]},
        lineage={"engine": engine, "models": model_paths},
        metadata={"temperature_k": temperature_k, "n_steps": n_steps},
    ).to_dict()

    return MDResult(
        diffusivities_cm2_s={k: round(v, 10) for k, v in diffusivities.items()},
        tritium_diffusivity_cm2_s=round(diffusivities.get("T", diffusivities.get("H", 0.0)), 10),
        retention_fraction=round(retention, 4),
        t2_yield=round(t2_yield, 4),
        high_uncertainty_fraction=round(high_fraction, 4),
        uncertain_configs=uncertain,
        trajectory_manifest=trajectory_manifest,
        n_steps=n_steps,
        temperature_k=temperature_k,
        stub=False,
        metrics={
            "engine": engine,
            "ensemble": ensemble,
            "n_frames": len(frames),
            "committee_size": len(model_paths),
        },
        compute_time_s=time.time() - started,
    )
