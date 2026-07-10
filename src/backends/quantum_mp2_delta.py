"""Delta-learning backends: synthetic stub and interim PySCF MP2.

The ORNL delta-learning code (explicitly lower priority per the collaborator
email) will slot in behind the same DeltaLearningBackend signature.
"""

from __future__ import annotations

import random
import time

from .delta_base import DeltaCorrectionResult, DeltaLearningBackend


class SurrogateDeltaBackend(DeltaLearningBackend):
    """Gaussian synthetic corrections (FALLBACK STUB — no physics)."""

    def __init__(self, seed: int | None = None):
        self._seed = seed
        print(f"[Backend] Delta: {self.name} @ local (FALLBACK STUB — synthetic corrections)")

    @property
    def name(self) -> str:
        return "surrogate"

    @property
    def location(self) -> str:
        return "local"

    def is_available(self) -> bool:
        return True

    def compute_delta_labels(
        self,
        configurations: list[dict],
        base_model_manifest: dict | None = None,
        method: str = "mp2",
    ) -> DeltaCorrectionResult:
        start = time.time()
        rng = random.Random(self._seed)
        # MP2 systematically stabilizes correlation that DFT misses in T-F
        # bonds; mimic a small negative mean shift with scatter.
        corrections = [
            {
                "config_index": i,
                "delta_energy_ev": round(rng.gauss(-0.04, 0.015), 5),
                "method": method,
            }
            for i in range(len(configurations))
        ]
        avg = (
            sum(c["delta_energy_ev"] for c in corrections) / len(corrections)
            if corrections
            else 0.0
        )
        return DeltaCorrectionResult(
            corrections=corrections,
            average_correction_ev=round(avg, 5),
            method=method,
            n_clusters=len(configurations),
            stub=True,
            compute_time_s=time.time() - start,
        )


class PySCFMP2DeltaBackend(DeltaLearningBackend):
    """Interim real MP2 corrections on extracted clusters via PySCF.

    Runs RHF/UHF + MP2 on each (small) cluster and reports the correlation
    energy delta. Tritium is treated as hydrogen electronically (correct —
    isotopes share electronic structure).
    """

    def __init__(self, basis: str = "sto-3g", max_atoms: int = 12):
        self._basis = basis
        self._max_atoms = max_atoms

    @property
    def name(self) -> str:
        return "pyscf-mp2"

    @property
    def location(self) -> str:
        return "local"

    def is_available(self) -> bool:
        try:
            import pyscf  # noqa: F401

            return True
        except ImportError:
            return False

    def compute_delta_labels(
        self,
        configurations: list[dict],
        base_model_manifest: dict | None = None,
        method: str = "mp2",
    ) -> DeltaCorrectionResult:
        from pyscf import gto, mp, scf

        start = time.time()
        hartree_to_ev = 27.211386
        corrections = []
        failures = 0
        for i, config in enumerate(configurations):
            symbols = config["symbols"][: self._max_atoms]
            positions = config["positions"][: self._max_atoms]
            atom_spec = [
                # Tritium → hydrogen electronic structure
                ("H" if s in ("T", "D") else s, tuple(pos))
                for s, pos in zip(symbols, positions)
            ]
            try:
                mol = gto.M(atom=atom_spec, basis=self._basis, unit="Angstrom")
                if mol.nelectron % 2 == 0:
                    mean_field = scf.RHF(mol)
                else:
                    mol.spin = 1
                    mol.build()
                    mean_field = scf.UHF(mol)
                mean_field.verbose = 0
                mean_field.kernel()
                mp2 = mp.MP2(mean_field)
                mp2.verbose = 0
                e_corr, _ = mp2.kernel()
                corrections.append(
                    {
                        "config_index": i,
                        "delta_energy_ev": round(float(e_corr) * hartree_to_ev, 5),
                        "method": "mp2",
                        "basis": self._basis,
                    }
                )
            except Exception as exc:
                failures += 1
                print(f"[Delta] MP2 failed for cluster {i}: {exc}")

        avg = (
            sum(c["delta_energy_ev"] for c in corrections) / len(corrections)
            if corrections
            else 0.0
        )
        return DeltaCorrectionResult(
            corrections=corrections,
            average_correction_ev=round(avg, 5),
            method="mp2",
            n_clusters=len(corrections),
            stub=False,
            metrics={"basis": self._basis, "n_failed": failures},
            compute_time_s=time.time() - start,
        )
