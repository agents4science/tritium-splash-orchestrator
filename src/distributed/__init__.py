"""Distributed Academy agent execution via Redis exchange.

This module enables running physics agents (Neutronics, Chemistry, Quantum)
on HPC systems while keeping Director and Orchestrator local.

Architecture:
    Local Machine                      HPC (Sophia/Polaris)
    ┌─────────────────┐               ┌─────────────────────────┐
    │  DirectorAgent  │◄─────────────►│     Redis Server        │
    │ OrchestratorAgent│   Redis      │  (port 6379)            │
    │    DataAgent    │  Exchange     └──────────┬──────────────┘
    └─────────────────┘                          │
                                                 ▼
                                   ┌─────────────────────────────┐
                                   │  HPC Worker Process         │
                                   │  ├── NeutronicsAgent       │
                                   │  ├── ChemistryAgent        │
                                   │  └── QuantumAgent          │
                                   │  (autonomous decisions)    │
                                   └─────────────────────────────┘

Usage:
    # On HPC - start agent workers
    python -m src.distributed.worker --agents neutronics,chemistry,quantum

    # Locally - run workflow connecting to remote agents
    python -m src.distributed_main --config configs/distributed.yaml --beck
"""

from .runner import DistributedAgentSystem, run_distributed_beck_workflow
from .worker import AgentWorker, start_agent_worker

__all__ = [
    "DistributedAgentSystem",
    "run_distributed_beck_workflow",
    "AgentWorker",
    "start_agent_worker",
]
