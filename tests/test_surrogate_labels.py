"""Results a surrogate supplied must say so, from the backend to the report."""

import json
from unittest.mock import Mock

import pytest

from src.agents.chemistry import ChemistryAgent
from src.agents.neutronics import NeutronicsAgent
from src.backends.globus_chemistry import GlobusChemistryBackend
from src.backends.globus_neutronics import GlobusNeutronicsBackend

pytestmark = pytest.mark.usefixtures("stub_env")

SECRET_ERROR = "worker failed in /private/worker/path"
REMOTE_ERROR = {"status": "error", "error": SECRET_ERROR, "tbr": 0.0}
OPENMC_OK = {"status": "completed", "tbr": 1.12, "tbr_uncertainty": 0.01}
MACE_OK = {
    "status": "completed",
    "t2_yield": 0.16,
    "species_distribution": {"T2": 0.16, "TF": 0.62, "T+": 0.1, "T0": 0.12},
    "retention_fraction": 0.6,
    "dft_accuracy": 0.95,
    "dft_uncertainty": 0.02,
    "binding_energies_ev": {"T-F": -4.5},
    "nn_trained": True,
}


def _remote(backend, result):
    """Give a Globus backend an executor that returns ``result``."""
    backend._executor = Mock()
    backend._executor.submit.return_value.result.return_value = result
    return backend


def _neutronics_agent(result):
    agent = NeutronicsAgent()
    agent._backend = _remote(GlobusNeutronicsBackend(endpoint_id="test-endpoint"), result)
    return agent


def _chemistry_agent(result):
    agent = ChemistryAgent()
    agent._backend = _remote(GlobusChemistryBackend(endpoint_id="test-endpoint"), result)
    return agent


async def _transport(agent):
    geometry = await agent.create_geometry("spherical", 100, 50, "FLiBe")
    return await agent.run_transport(geometry["outputs"]["geometry_id"], particles=10)


async def test_openmc_error_is_labelled_surrogate():
    response = await _transport(_neutronics_agent(REMOTE_ERROR))
    metrics = response["metrics"]
    assert metrics["backend"] == "surrogate"
    assert metrics["requested_backend"] == "splash_neutronics"
    assert metrics["surrogate_reason"] == "remote_error"
    assert SECRET_ERROR not in json.dumps(response)


async def test_openmc_success_keeps_its_label():
    metrics = (await _transport(_neutronics_agent(OPENMC_OK)))["metrics"]
    assert metrics["backend"] == "splash_neutronics"
    assert "requested_backend" not in metrics
    assert "surrogate_reason" not in metrics


async def test_label_does_not_stick_to_the_next_result():
    agent = _neutronics_agent(REMOTE_ERROR)
    assert (await _transport(agent))["metrics"]["backend"] == "surrogate"
    _remote(agent._backend, OPENMC_OK)
    assert (await _transport(agent))["metrics"]["backend"] == "splash_neutronics"


@pytest.mark.parametrize(
    ("result", "reason"),
    [
        (REMOTE_ERROR, "remote_error"),
        ({**MACE_OK, "nn_trained": False, "dft_accuracy": 0.89}, "mace_unavailable"),
        (MACE_OK, "mace_not_evaluated"),
    ],
)
async def test_remote_chemistry_says_why_it_is_surrogate(result, reason):
    response = await _chemistry_agent(result).analyze_retention("FLiBe", 900.0)
    metrics = response["metrics"]
    assert metrics["backend"] == "surrogate"
    assert metrics["requested_backend"] == "splash_chemistry"
    assert metrics["surrogate_reason"] == reason
    assert SECRET_ERROR not in json.dumps(response)


async def test_other_chemistry_actions_are_labelled():
    agent = _chemistry_agent(REMOTE_ERROR)
    reaction = await agent.predict_reaction(
        [{"formula": "Be", "concentration": 0.005}, {"formula": "TF", "concentration": 0.5}],
        {"temperature_k": 900.0},
    )
    binding = await agent.compute_binding_energies(["T-F"], "FLiBe", 900.0)
    for response in (reaction, binding):
        assert response["metrics"]["backend"] == "surrogate"
        assert response["metrics"]["requested_backend"] == "splash_chemistry"
        assert response["metrics"]["surrogate_reason"]


async def test_chosen_surrogate_is_not_called_a_substitution():
    for response in (
        await _transport(NeutronicsAgent()),
        await ChemistryAgent().analyze_retention("FLiBe", 900.0),
    ):
        assert response["metrics"]["backend"] == "surrogate"
        assert "requested_backend" not in response["metrics"]
        assert "surrogate_reason" not in response["metrics"]
