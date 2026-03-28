"""Autonomous agents with LLM-powered decision making and learning.

These agents extend the base agents with:
- LLM consultation for tactical decisions
- Persistent state across restarts
- Learning from job outcomes

Usage:
    from src.agents.autonomous import ChemistryAgent, NeutronicsAgent, QuantumAgent

    # These agents make their own decisions about job execution
    # and learn from experience over time.
"""

from .base import AutonomousAgent, AgentMemory, JobRecord
from .chemistry import ChemistryAgent
from .neutronics import NeutronicsAgent
from .quantum import QuantumAgent

__all__ = [
    "AutonomousAgent",
    "AgentMemory",
    "JobRecord",
    "ChemistryAgent",
    "NeutronicsAgent",
    "QuantumAgent",
]
