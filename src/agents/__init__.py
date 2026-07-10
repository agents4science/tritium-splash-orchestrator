"""Splash Academy agents for tritium breeding workflow orchestration."""

# Inner-loop physics agents (unchanged)
from .chemistry import ChemistryAgent
from .data import DataAgent
from .director import DirectorAgent
from .neutronics import NeutronicsAgent
from .orchestrator import OrchestratorAgent
from .quantum import QuantumAgent

# Campaign coordination layer (new architecture)
from .coordinator import CoordinatorAgent
from .evaluator import EvaluatorAgent
from .exp_generation import ExpGenerationAgent

__all__ = [
    # Inner-loop physics agents
    "ChemistryAgent",
    "DataAgent",
    "DirectorAgent",
    "NeutronicsAgent",
    "OrchestratorAgent",
    "QuantumAgent",
    # Campaign coordination layer
    "CoordinatorAgent",
    "EvaluatorAgent",
    "ExpGenerationAgent",
]
