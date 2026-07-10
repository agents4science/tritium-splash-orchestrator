"""End-to-end inner flows on all-stub backends.

Exercises the full Academy stack (orchestrator + topical agents) per flow and
the cross-cycle active-learning contract: flag -> pend -> label -> retrain.
"""

from src.inner_loop import execute_inner_flow

MLP_OUTPUT_KEYS = {
    "tbr",
    "heat_transport_efficiency",
    "neutron_leakage",
    "t2_yield",
    "tritium_diffusivity_cm2_s",
    "retention_fraction",
    "high_uncertainty_fraction",
    "model_force_mae",
    "dataset_version",
    "n_al_selected",
    "delta_correction_ev",
}

BASE_PARAMETERS = {
    "molten_salt": "FLiBe",
    "temperature_k": 900,
    "li6_enrichment": 0.5,
    "blanket_thickness_cm": 50,
    "n_md_steps": 10000,
}


async def _run_mlp(stub_env, **overrides):
    parameters = {**BASE_PARAMETERS, **overrides}
    return await execute_inner_flow(
        parameters=parameters,
        objectives={},
        constraints={"composition": "mlp"},
    )


async def test_mlp_flow_completes_with_expected_outputs(stub_env):
    result = await _run_mlp(stub_env, al_uncertainty_threshold=1.1)

    assert result["status"] == "completed", result.get("errors")
    assert result["provenance"]["composition"] == "mlp"
    assert MLP_OUTPUT_KEYS <= set(result["outputs"])

    outputs = result["outputs"]
    assert outputs["tbr"] > 0
    assert outputs["tritium_diffusivity_cm2_s"] > 0
    assert 0 <= outputs["retention_fraction"] <= 1

    stages = result["stage_results"]
    # Bootstrap cycle: no committee yet, so training fires...
    assert stages["mace-training"]["status"] == "completed"
    assert stages["mace-training"]["outputs"]["trained"] is True
    assert stages["mace-training"]["outputs"]["committee_size"] == 3
    # ...while the impossible threshold keeps AL and delta gated off.
    assert stages["al-selection"]["status"] == "skipped"
    assert stages["al-selection"]["outputs"]["n_selected"] == 0
    assert stages["mp2-delta"]["status"] == "skipped"
    assert stages["shift-neutronics"]["status"] == "completed"


async def test_training_skipped_when_committee_exists_and_no_new_labels(stub_env):
    first = await _run_mlp(stub_env, al_uncertainty_threshold=1.1)
    assert first["status"] == "completed"

    second = await _run_mlp(stub_env, al_uncertainty_threshold=1.1)
    assert second["status"] == "completed"

    dataset_status = second["stage_results"]["dataset-status"]["outputs"]
    assert dataset_status["new_labels"] == 0
    assert dataset_status["model_exists"] is True

    # Condition gate: nothing new to learn -> no retrain.
    assert second["stage_results"]["mace-training"]["status"] == "skipped"
    # MD still runs, on the committee from dataset-status (fallback wiring).
    assert second["stage_results"]["md-production"]["status"] == "completed"

    # Skipped-step None defaults must not leak raw template strings into the
    # flow outputs (regression: orchestrator _resolve_templates + None).
    for key, value in second["outputs"].items():
        assert "{{" not in str(value), f"unresolved template leaked into outputs[{key}]"
    assert second["outputs"]["model_force_mae"] == 0


async def test_active_learning_contract_across_flows(stub_env):
    store = stub_env

    # Cycle 1: fresh committee (trained_on_version=0) is maximally uncertain,
    # so frames get flagged and queued for next-cycle DFT labeling.
    first = await _run_mlp(stub_env)
    assert first["status"] == "completed"
    al_outputs = first["stage_results"]["al-selection"]["outputs"]
    assert al_outputs["selected"] is True
    assert al_outputs["n_selected"] > 0
    pending = store.history("pending_configs", "tritium-flibe")
    assert pending and pending[-1].metadata["consumed"] is False
    assert store.latest("dataset", "tritium-flibe") is None
    cycle1_pending_id = pending[-1].artifact_id

    # Cycle 2: pending batch is claimed and DFT-labeled, dataset v1 appears,
    # and the committee retrains on it.
    second = await _run_mlp(stub_env)
    assert second["status"] == "completed"
    dataset_status = second["stage_results"]["dataset-status"]["outputs"]
    assert dataset_status["new_labels"] > 0
    assert dataset_status["dataset_version"] == 1
    assert second["stage_results"]["mace-training"]["status"] == "completed"
    assert second["outputs"]["dataset_version"] == 1

    # Cycle 1's batch was drained atomically (cycle 2 may legitimately queue
    # a fresh batch of its own while uncertainty is still above threshold).
    assert store.get(cycle1_pending_id).metadata["consumed"] is True
    member0 = store.latest("mlff_model", "tritium-flibe-m0")
    assert member0.version == 2
    assert member0.metadata["trained_on_version"] == 1

    # Stub physics contract: more data -> tighter committee -> less
    # disagreement in the next MD run.
    assert (
        second["outputs"]["high_uncertainty_fraction"]
        <= first["outputs"]["high_uncertainty_fraction"]
    )


async def test_delta_learning_gate_executes_when_enabled(stub_env):
    result = await _run_mlp(stub_env, al_uncertainty_threshold=1.1, enable_delta_learning=True)
    assert result["status"] == "completed"
    delta = result["stage_results"]["mp2-delta"]
    assert delta["status"] == "completed"
    assert delta["outputs"]["delta_applied"] is True
    assert delta["outputs"]["n_clusters"] > 0
    assert result["outputs"]["delta_correction_ev"] != 0


async def test_beck_composition_regression(stub_env):
    """The default path must be byte-for-byte the pre-patch Beck flow."""
    result = await execute_inner_flow(
        parameters={"li6_enrichment": 0.4, "temperature_k": 850},
        objectives={},
        constraints={},
    )
    assert result["status"] == "completed", result.get("errors")
    assert result["provenance"]["composition"] == "beck"
    assert {"tbr", "t2_yield", "dft_accuracy", "heat_transport_efficiency"} <= set(result["outputs"])
    assert "screening-neutronics" in result["stage_results"]
    assert "shift-neutronics" not in result["stage_results"]
