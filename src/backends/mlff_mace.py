"""MACE training backend: fine-tune tritium-FLiBe force fields.

**Fine-tuning from pretrained MACE foundation models is the default path**
(``--foundation_model`` in mace run_train; the model name defaults to the
mace-mp "small" checkpoint, auto-downloaded by mace-torch). Training from
scratch is the override, not the norm — this also means MD is usable from
cycle 1, before any fine-tuning data exists.

A committee of K seed-varied members is always trained: the committee powers
query-by-committee uncertainty in the active-learning loop, so it is not
optional in the real backend.

Checkpoints are registered in the site-local artifact store; training and MD
must be co-located on one site (see src/artifacts.py for the data movement
contract). GPU: torch CUDA and ROCm both work; Aurora XPU is experimental —
fall back to CPU there.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from ..artifacts import get_artifact_store
from .mlff_base import MLFFBackend, TrainingResult


def foundation_checkpoint_path(model: str = "small") -> str:
    """Resolve a pretrained mace-mp foundation checkpoint to a local path.

    Downloads to the mace cache on first use — EXCEPT when MACE_OFFLINE or
    HF_HUB_OFFLINE is set (HPC compute nodes have no outbound network):
    then a missing local checkpoint is a hard error pointing at the staging
    step, never a hung download. Used by the MD engines for the bootstrap
    cycle, when no fine-tuned committee exists yet.
    """
    import os as _os
    from pathlib import Path as _Path

    if _Path(model).exists():
        return str(model)
    if _os.environ.get("MACE_OFFLINE") or _os.environ.get("HF_HUB_OFFLINE"):
        raise RuntimeError(
            f"MACE_OFFLINE is set and no local checkpoint exists for {model!r}; "
            "pre-stage it on the login node (scripts/hpc/setup_<site>.sh "
            "stage-checkpoints) and set backends.mlff.options."
            "foundation_checkpoint_path to the staged file"
        )
    try:
        from mace.calculators.foundations_models import download_mace_mp_checkpoint

        return str(download_mace_mp_checkpoint(model=model))
    except ImportError:
        # Older mace-torch: instantiating the calculator caches the checkpoint.
        from mace.calculators import mace_mp

        calc = mace_mp(model=model, device="cpu", default_dtype="float32")
        model_paths = getattr(calc, "model_paths", None) or getattr(calc, "model_path", None)
        if isinstance(model_paths, (list, tuple)):
            return str(model_paths[0])
        if model_paths:
            return str(model_paths)
        raise RuntimeError(f"Could not resolve mace-mp checkpoint path for {model!r}")


_DEFAULT_HYPERPARAMETERS = {
    "model": "MACE",
    "r_max": 5.0,
    "max_num_epochs": 50,
    "batch_size": 4,
    "valid_fraction": 0.1,
    "energy_weight": 1.0,
    "forces_weight": 100.0,
    "default_dtype": "float64",
}


class MACETrainingBackend(MLFFBackend):
    """Fine-tune MACE committees via mace.cli.run_train."""

    #: Control options consumed by this backend (never passed to run_train).
    _CONTROL_OPTIONS = (
        "foundation_checkpoint_path",
        "device",
        "parallel_members",
        "gpus_per_node",
        "keep_workdirs",
    )

    def __init__(
        self,
        foundation_model: str = "small",
        device: str | None = None,
        options: dict[str, Any] | None = None,
    ):
        self._options = dict(options or {})
        # Pre-staged checkpoint beats the downloadable model name (offline HPC).
        self._foundation_model = (
            self._options.get("foundation_checkpoint_path") or foundation_model
        )
        self._device = device or self._options.get("device")
        self._parallel_members = bool(self._options.get("parallel_members", False))
        self._gpus_per_node = max(1, int(self._options.get("gpus_per_node", 1)))
        self._keep_workdirs = bool(self._options.get("keep_workdirs", False))

    @property
    def name(self) -> str:
        return "mace"

    @property
    def location(self) -> str:
        return "local"

    def is_available(self) -> bool:
        try:
            import mace  # noqa: F401
            from ase import Atoms  # noqa: F401

            return True
        except ImportError:
            return False

    def train(
        self,
        dataset_manifest: dict | None,
        tag: str = "tritium-flibe",
        base_model_path: str | None = None,
        n_committee: int = 3,
        hyperparameters: dict[str, Any] | None = None,
    ) -> TrainingResult:
        start = time.time()
        store = get_artifact_store()
        params = {**_DEFAULT_HYPERPARAMETERS, **self._options, **(hyperparameters or {})}
        foundation = base_model_path or self._foundation_model

        if dataset_manifest is None:
            raise ValueError(
                "MACE fine-tuning requires a labeled dataset manifest; for the "
                "pretrained-only bootstrap cycle, skip training and run MD with "
                "the foundation checkpoint directly."
            )

        dataset = store.load_json(dataset_manifest)
        configs = dataset.get("configs", [])
        if not configs:
            raise ValueError("Dataset contains no labeled configurations")
        dataset_version = int(dataset_manifest.get("version", 0))

        # run_train flags only — control options are backend-level knobs.
        cli_params = {k: v for k, v in params.items() if k not in self._CONTROL_OPTIONS}

        manifests: list[dict] = []
        member_metrics: dict[str, Any] = {}
        val_maes: list[float] = []

        # Persistent scratch (NOT a tempdir): survives preemption so
        # --restart_latest resumes from the last epoch instead of restarting
        # a multi-hour fine-tune from scratch. Purged after successful
        # registration unless keep_workdirs; always kept on failure.
        workdir = Path(store.root) / "scratch" / "mlff" / f"{tag}-v{dataset_version}"
        workdir.mkdir(parents=True, exist_ok=True)
        train_file = workdir / "train.extxyz"
        _write_extxyz(configs, train_file)

        def _member_argv(member: int, member_dir: Path, run_name: str) -> list[str]:
            argv = [
                sys.executable,
                "-m",
                "mace.cli.run_train",
                f"--name={run_name}",
                f"--train_file={train_file}",
                f"--seed={1234 + 1000 * member}",
                f"--model_dir={member_dir}",
                f"--checkpoints_dir={member_dir}",
                f"--log_dir={member_dir}",
                f"--results_dir={member_dir}",
                f"--foundation_model={foundation}",
                "--energy_key=energy_ev",
                "--forces_key=forces_ev_a",
            ]
            if self._device:
                argv.append(f"--device={self._device}")
            if any(member_dir.glob("*.pt")) or any(member_dir.glob("*checkpoint*")):
                argv.append("--restart_latest")
                print(f"[MACE] {run_name}: prior checkpoints found — resuming")
            for key, value in cli_params.items():
                argv.append(f"--{key}={value}")
            return argv

        def _member_env(member: int) -> dict[str, str]:
            # Pin one accelerator per member; the CUDA var also covers ROCm
            # torch, HIP/ZE are set unconditionally (harmless where unused).
            gpu = str(member % self._gpus_per_node)
            env = dict(os.environ)
            env.update(
                {
                    "CUDA_VISIBLE_DEVICES": gpu,
                    "HIP_VISIBLE_DEVICES": gpu,
                    "ZE_AFFINITY_MASK": gpu,
                }
            )
            return env

        member_dirs: list[Path] = []
        run_names: list[str] = []
        for member in range(n_committee):
            member_dir = workdir / f"member-{member}"
            member_dir.mkdir(exist_ok=True)
            member_dirs.append(member_dir)
            run_names.append(f"{tag}-m{member}")

        if self._parallel_members and n_committee > 1:
            # Committee-parallel across the node's GPUs: one accelerator per
            # member (per-member DDP is deferred — committee parallelism is
            # the throughput win for K seed-varied fine-tunes).
            print(
                f"[MACE] Training {n_committee} committee members in parallel "
                f"across {self._gpus_per_node} GPU(s)"
            )
            procs = []
            for member in range(n_committee):
                argv = _member_argv(member, member_dirs[member], run_names[member])
                procs.append(
                    subprocess.Popen(
                        argv,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        cwd=member_dirs[member],
                        env=_member_env(member),
                    )
                )
            for member, proc in enumerate(procs):
                _, stderr = proc.communicate()
                if proc.returncode != 0:
                    raise RuntimeError(
                        f"mace run_train failed for member {member}: {stderr[-2000:]}"
                    )
        else:
            for member in range(n_committee):
                run_name = run_names[member]
                print(f"[MACE] Training committee member {member + 1}/{n_committee} ({run_name})")
                completed = subprocess.run(
                    _member_argv(member, member_dirs[member], run_name),
                    capture_output=True,
                    text=True,
                    cwd=member_dirs[member],
                )
                if completed.returncode != 0:
                    raise RuntimeError(
                        f"mace run_train failed for member {member}: "
                        f"{completed.stderr[-2000:]}"
                    )

        for member in range(n_committee):
            member_dir, run_name = member_dirs[member], run_names[member]
            model_path = _find_model_file(member_dir, run_name)
            val_mae = _parse_val_mae(member_dir, run_name)
            if val_mae is not None:
                val_maes.append(val_mae)
            member_metrics[f"member_{member}"] = {"val_mae_ev_per_a": val_mae}

            manifest = store.register_file(
                kind="mlff_model",
                tag=f"{tag}-m{member}",
                src_path=model_path,
                lineage={
                    "dataset": dataset_manifest.get("artifact_id"),
                    "trainer": self.name,
                    "foundation_model": foundation,
                },
                metadata={
                    "member": member,
                    "trained_on_version": dataset_version,
                    "val_mae_ev_per_a": val_mae,
                    "n_train_configs": len(configs),
                },
            )
            manifests.append(manifest.to_dict())

        if not self._keep_workdirs:
            import shutil

            shutil.rmtree(workdir, ignore_errors=True)

        mean_val_mae = sum(val_maes) / len(val_maes) if val_maes else 0.0
        return TrainingResult(
            model_manifests=manifests,
            committee_size=n_committee,
            val_mae_ev_per_a=round(mean_val_mae, 5),
            dataset_version=dataset_version,
            base_model=str(foundation),
            stub=False,
            metrics={"n_train_configs": len(configs), **member_metrics},
            compute_time_s=time.time() - start,
        )

    def evaluate(
        self,
        model_manifests: list[dict],
        configurations: list[dict],
    ) -> dict[str, Any]:
        from .md_analysis import committee_uncertainty

        store = get_artifact_store()
        model_paths = [str(store.resolve(m)) for m in model_manifests]
        per_frame = committee_uncertainty(configurations, model_paths, device=self._device)
        mean = sum(per_frame) / len(per_frame) if per_frame else 0.0
        return {
            "per_frame_uncertainty": [round(u, 5) for u in per_frame],
            "mean_uncertainty": round(mean, 5),
            "stub": False,
        }


def _write_extxyz(configs: list[dict], path: Path) -> None:
    """Write labeled configuration dicts as extended XYZ for run_train."""
    lines: list[str] = []
    for config in configs:
        symbols = config["symbols"]
        cell = config.get("cell") or [[0, 0, 0]] * 3
        lattice = " ".join(str(float(x)) for row in cell for x in row)
        energy = config.get("energy_ev", 0.0)
        lines.append(str(len(symbols)))
        lines.append(
            f'Lattice="{lattice}" Properties=species:S:1:pos:R:3:forces_ev_a:R:3 '
            f"energy_ev={energy} pbc=\"T T T\""
        )
        forces = config.get("forces_ev_a") or [[0.0, 0.0, 0.0]] * len(symbols)
        for symbol, pos, force in zip(symbols, config["positions"], forces):
            element = "H" if symbol == "T" else symbol
            lines.append(
                f"{element} "
                + " ".join(f"{float(v):.8f}" for v in pos)
                + " "
                + " ".join(f"{float(v):.8f}" for v in force)
            )
    path.write_text("\n".join(lines) + "\n")


def _find_model_file(member_dir: Path, run_name: str) -> Path:
    candidates = sorted(member_dir.glob(f"{run_name}*.model")) or sorted(
        member_dir.glob("*.model")
    )
    if not candidates:
        raise FileNotFoundError(f"No .model checkpoint produced in {member_dir}")
    return candidates[-1]


def _parse_val_mae(member_dir: Path, run_name: str) -> float | None:
    """Pull the final validation force MAE from run_train result logs."""
    for results_file in member_dir.glob("*.txt"):
        try:
            last = None
            for line in results_file.read_text().splitlines():
                line = line.strip()
                if line.startswith("{"):
                    last = json.loads(line)
            if last and "mae_f" in last:
                return float(last["mae_f"])
        except (json.JSONDecodeError, ValueError):
            continue
    return None
