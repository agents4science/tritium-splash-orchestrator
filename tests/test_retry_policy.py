"""Flow retry/resubmission policy and coordinator tolerance of retryable cycles.

Covers Phase 1.3 of the production bridge plan: transient HPC failures must
not be terminal. Flow-level retries live in ExpGenerationAgent (runner-
agnostic); cycle-level tolerance lives in CoordinatorAgent, gated on the
evaluator-declared ``retryable`` flag.
"""

from src.agents.evaluator import EvaluatorAgent
from src.agents.exp_generation import ExpGenerationAgent, _is_timeout_error

OBJECTIVES = {
    "objectives": [
        {"name": "tbr", "metric": "outputs.tbr", "direction": "maximize", "weight": 1.0}
    ],
    "aggregation": "weighted_sum",
}


class _FakeVista:
    async def get_parameter_suggestion(self, search_space, history, context):
        return {"parameters": {"li6_enrichment": 0.5}, "reasoning": "fake"}


class _FlakyRunner:
    """Fails the first get_result per job lineage, succeeds on resubmission."""

    def __init__(self, fail_first: int = 1, error: str = "node failure (transient)"):
        self.submissions: list[dict] = []
        self._results: dict[str, dict] = {}
        self._fail_first = fail_first
        self._error = error
        self._counter = 0

    async def submit_flow(self, parameters, objectives, constraints=None, metadata=None):
        self._counter += 1
        job_id = f"job-{self._counter}"
        self.submissions.append({"job_id": job_id, "metadata": metadata or {}})
        attempt = (metadata or {}).get("attempt", 0)
        if attempt >= self._fail_first:
            self._results[job_id] = {
                "status": "completed",
                "parameters": dict(parameters),
                "outputs": {"tbr": 1.1},
            }
        else:
            self._results[job_id] = {"status": "error", "error": self._error, "job_id": job_id}
        return job_id

    async def get_result(self, job_id, timeout_s=3600.0):
        result = self._results[job_id]
        if result.get("status") == "error":
            raise RuntimeError(result["error"])
        return result

    async def cancel(self, job_id):
        return True

    async def health(self):
        return {"status": "ok"}


def _agent(runner) -> ExpGenerationAgent:
    return ExpGenerationAgent(flow_runner=runner, vista_backend=_FakeVista(), verbose=False)


async def test_failed_flow_is_resubmitted_once(stub_env):
    runner = _FlakyRunner(fail_first=1)
    agent = _agent(runner)
    results = await agent.generate_and_launch(
        search_space={"li6_enrichment": [0.1, 0.9]},
        campaign_history=[],
        objectives=OBJECTIVES,
        constraints={"max_flow_retries": 1, "retry_backoff_s": 0.0},
        n_experiments=1,
        cycle_number=1,
    )
    assert len(results) == 1
    assert results[0]["status"] == "completed"
    assert results[0]["attempts"] == 1
    # Two submissions: the original plus one retry carrying lineage metadata.
    assert len(runner.submissions) == 2
    retry_meta = runner.submissions[1]["metadata"]
    assert retry_meta["retry_of"] == runner.submissions[0]["job_id"]
    assert retry_meta["attempt"] == 1


async def test_retries_exhausted_returns_error(stub_env):
    runner = _FlakyRunner(fail_first=99)
    agent = _agent(runner)
    results = await agent.generate_and_launch(
        search_space={"li6_enrichment": [0.1, 0.9]},
        campaign_history=[],
        objectives=OBJECTIVES,
        constraints={"max_flow_retries": 2, "retry_backoff_s": 0.0},
        n_experiments=1,
        cycle_number=1,
    )
    assert results[0]["status"] == "error"
    assert results[0]["attempts"] == 2
    assert len(runner.submissions) == 3  # original + 2 retries


async def test_timeout_not_retried_by_default(stub_env):
    runner = _FlakyRunner(fail_first=99, error="Flow timed out after 3600s")
    agent = _agent(runner)
    results = await agent.generate_and_launch(
        search_space={"li6_enrichment": [0.1, 0.9]},
        campaign_history=[],
        objectives=OBJECTIVES,
        constraints={"max_flow_retries": 2, "retry_backoff_s": 0.0},
        n_experiments=1,
        cycle_number=1,
    )
    assert results[0]["status"] == "error"
    assert len(runner.submissions) == 1  # no resubmission for timeouts
    assert _is_timeout_error(results[0])


async def test_zero_retries_disables_resubmission(stub_env):
    runner = _FlakyRunner(fail_first=99)
    agent = _agent(runner)
    results = await agent.generate_and_launch(
        search_space={"li6_enrichment": [0.1, 0.9]},
        campaign_history=[],
        objectives=OBJECTIVES,
        constraints={"max_flow_retries": 0, "retry_backoff_s": 0.0},
        n_experiments=1,
        cycle_number=1,
    )
    assert results[0]["status"] == "error"
    assert len(runner.submissions) == 1


async def test_evaluator_marks_empty_and_all_failed_cycles_retryable(stub_env):
    evaluator = EvaluatorAgent(verbose=False)

    empty = await evaluator.evaluate(
        new_results=[],
        campaign_history=[],
        objectives=OBJECTIVES,
        constraints={},
        cycle_number=1,
    )
    assert empty["decision"] == "failed"
    assert empty["retryable"] is True

    all_failed = await evaluator.evaluate(
        new_results=[{"status": "error", "error": "boom"}],
        campaign_history=[],
        objectives=OBJECTIVES,
        constraints={},
        cycle_number=1,
    )
    assert all_failed["decision"] == "failed"
    assert all_failed["retryable"] is True


async def test_evaluator_min_successful_flows_gate(stub_env):
    evaluator = EvaluatorAgent(verbose=False)
    results = [
        {"status": "completed", "parameters": {}, "outputs": {"tbr": 1.1}},
        {"status": "error", "error": "boom"},
    ]
    ok = await evaluator.evaluate(
        new_results=results,
        campaign_history=[],
        objectives=OBJECTIVES,
        constraints={"min_successful_flows": 1},
        cycle_number=1,
    )
    assert ok["decision"] != "failed"

    gated = await evaluator.evaluate(
        new_results=results,
        campaign_history=[],
        objectives=OBJECTIVES,
        constraints={"min_successful_flows": 2},
        cycle_number=1,
    )
    assert gated["decision"] == "failed"
    assert gated["retryable"] is True


async def test_coordinator_tolerates_retryable_cycles_then_fails(stub_env, tmp_path):
    """The campaign survives max_failed_cycles-1 consecutive retryable failures."""
    from src.agents.coordinator import CoordinatorAgent

    class _FailingExpGen:
        def __init__(self):
            self.calls = 0

        async def generate_and_launch(self, **kwargs):
            self.calls += 1
            return []

    class _RetryableEvaluator:
        async def evaluate(self, **kwargs):
            reason = "no usable flows"
            return {
                "decision": "failed",
                "retryable": True,
                "reason": reason,
                "best_result": {},
                "best_parameters": {},
                "objective_scores": {},
                "all_scores": [],
                "next_cycle_parameters": {},
                "summary": reason,
                "pareto_front_size": 0,
                "state_patch": {"status": "failed", "convergence_reason": reason},
            }

    coordinator = CoordinatorAgent(campaign_dir=str(tmp_path / "campaigns"), verbose=False)
    exp_gen = _FailingExpGen()
    coordinator._exp_gen = exp_gen
    coordinator._evaluator = _RetryableEvaluator()

    start = await coordinator.start_campaign(
        search_space={"li6_enrichment": [0.1, 0.9]},
        objectives=OBJECTIVES,
        constraints={"max_cycles": 10, "max_failed_cycles": 3},
        n_parallel=1,
    )
    assert start["status"] == "started"

    # Wait for the background loop to finish.
    import asyncio

    campaign = coordinator._campaigns[start["campaign_id"]]
    for _ in range(200):
        if campaign.status in ("failed", "converged", "paused"):
            break
        await asyncio.sleep(0.05)

    assert campaign.status == "failed"
    # Cycles 1 and 2 tolerated, cycle 3 fails the campaign.
    assert exp_gen.calls == 3
    assert campaign.iteration == 3
