"""CP2K DFT labeling backend (open source; CPU, NVIDIA, and AMD GPUs).

Uses the ASE CP2K calculator (cp2k_shell protocol — ideal for batch labeling)
driven by the ``CP2K_COMMAND`` environment variable, e.g.::

    export CP2K_COMMAND="cp2k_shell.psmp"            # workstation
    export CP2K_COMMAND="srun cp2k_shell.psmp"       # Slurm allocation

Physics defaults for FLiBe + tritium (overridable via ``backends.dft.options``
in splash.yaml):

- Quickstep, PBE + Grimme D3 dispersion
- GTH pseudopotentials, DZVP-MOLOPT-SR-GTH basis
- 600 Ry plane-wave cutoff, OT minimizer
- spin-polarized (UKS) automatically for odd electron counts (tritium radicals)

Site notes: Frontier uses the ROCm build, Perlmutter the CUDA build; Aurora
SYCL support is partial — run CPU there. For remote labeling place
``backends.dft.site`` on a Globus Compute site; labels return by value
(energies/forces arrays), well under result-size limits for AL batch sizes.
"""

from __future__ import annotations

import os
import shlex
import shutil
import time
from typing import Any

from .dft_base import DFTBackend, DFTLabelingResult
from .dft_surrogate import synthesize_salt_configurations

# Electrons per element for spin-state detection (valence handled by CP2K).
_ATOMIC_NUMBER = {"H": 1, "T": 1, "D": 1, "Li": 3, "Be": 4, "F": 9, "Na": 11, "K": 19}

_D3_INPUT_SECTION = """
&FORCE_EVAL
  &DFT
    &XC
      &VDW_POTENTIAL
        POTENTIAL_TYPE PAIR_POTENTIAL
        &PAIR_POTENTIAL
          TYPE DFTD3
          REFERENCE_FUNCTIONAL PBE
          PARAMETER_FILE_NAME dftd3.dat
        &END PAIR_POTENTIAL
      &END VDW_POTENTIAL
    &END XC
    &SCF
      &OT
        MINIMIZER DIIS
        PRECONDITIONER FULL_ALL
      &END OT
    &END SCF
  &END DFT
&END FORCE_EVAL
"""


class CP2KDFTBackend(DFTBackend):
    """CP2K labeling via the ASE calculator (cp2k_shell)."""

    # CP2K has production CUDA and ROCm (HIP) builds and runs on CPU.
    compatible_gpu_vendors = None

    def __init__(self, command: str | None = None, options: dict[str, Any] | None = None):
        self._command = command or os.environ.get("CP2K_COMMAND", "cp2k_shell")
        self._options = dict(options or {})

    @property
    def name(self) -> str:
        return "cp2k"

    @property
    def location(self) -> str:
        return "local"

    def is_available(self) -> bool:
        try:
            from ase.calculators.cp2k import CP2K  # noqa: F401
        except ImportError:
            return False
        executable = shlex.split(self._command)[0]
        return shutil.which(executable) is not None

    def label_configurations(
        self,
        configurations: list[dict],
        material: str = "FLiBe",
        options: dict[str, Any] | None = None,
    ) -> DFTLabelingResult:
        from ase.calculators.cp2k import CP2K
        from ase.units import Rydberg

        from .md_analysis import atoms_from_config

        start = time.time()
        opts = {**self._options, **(options or {})}

        labels: list[dict] = []
        failures: list[dict] = []
        for i, config in enumerate(configurations):
            n_electrons = sum(_ATOMIC_NUMBER.get(s, 0) for s in config["symbols"])
            uks = bool(opts.get("uks", n_electrons % 2 == 1))
            calc = None
            try:
                calc = CP2K(
                    command=self._command,
                    label=f"cp2k-label-{i}",
                    basis_set=opts.get("basis_set", "DZVP-MOLOPT-SR-GTH"),
                    pseudo_potential=opts.get("pseudo_potential", "GTH-PBE"),
                    xc=opts.get("xc", "PBE"),
                    cutoff=float(opts.get("cutoff_ry", 600)) * Rydberg,
                    uks=uks,
                    inp=opts.get("inp", _D3_INPUT_SECTION),
                )
                atoms = atoms_from_config(config)
                atoms.calc = calc
                energy = float(atoms.get_potential_energy())
                forces = atoms.get_forces()
                labeled = dict(config)
                labeled["energy_ev"] = round(energy, 6)
                labeled["forces_ev_a"] = [
                    [round(float(f), 6) for f in row] for row in forces
                ]
                labeled["provenance"] = "cp2k"
                labels.append(labeled)
            except Exception as exc:
                # Per-config failure tolerance: record and continue.
                failures.append({"index": i, "error": str(exc)})
                print(f"[CP2K] Labeling failed for configuration {i}: {exc}")
            finally:
                if calc is not None:
                    try:
                        calc.__del__()
                    except Exception:
                        pass

        return DFTLabelingResult(
            labels=labels,
            n_labeled=len(labels),
            n_failed=len(failures),
            provenance="cp2k",
            stub=False,
            failures=failures,
            compute_time_s=time.time() - start,
        )

    def generate_configurations(
        self,
        material: str,
        temperature_k: float,
        n_configs: int = 8,
        seed: int | None = None,
    ) -> list[dict]:
        # Bootstrap geometries; real sampling comes from MD frames.
        return synthesize_salt_configurations(
            material=material,
            temperature_k=temperature_k,
            n_configs=n_configs,
            seed=seed,
        )
