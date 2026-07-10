"""VISTA subprocess-skill contract: frozen stdout sentinels + write discipline.

VISTA launches this checkout as a read-only sandboxed subprocess skill
(``db/skills/tritium-splash-orchestrator/SKILL.md`` in the VISTA repo). Its
success criteria grep our stdout for two exact sentinel strings and then read
``campaign-*.json`` out of ``--campaign-dir``. These tests freeze that
contract so a wording change here fails CI before it breaks VISTA. Full
contract: ``Docs/vista-integration.md``.

Frozen literals (do not reword without a VISTA-side coordinated change):
  1. ``"VISTA Backend: <mode>"``            — campaign banner, src/workflows/runner.py
  2. ``"[VISTA] Suggestion via responses API"`` — src/backends/vista_backend.py
"""

import json
from types import SimpleNamespace

from src.backends.vista_backend import VISTAResponsesBackend

SUGGESTION_SENTINEL = "[VISTA] Suggestion via responses API"
BANNER_SENTINEL = "VISTA Backend: "


class _StubResponses:
    """Stands in for AsyncOpenAI().responses — no network, no openai import."""

    def __init__(self, output_text: str) -> None:
        self._output_text = output_text
        self.calls: list[dict] = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(output_text=self._output_text)


async def test_responses_backend_prints_suggestion_sentinel(monkeypatch, capsys):
    """VISTAResponsesBackend prints the exact sentinel VISTA greps for."""
    backend = VISTAResponsesBackend(base_url="https://vista.invalid/v1", verbose=True)
    stub = SimpleNamespace(
        responses=_StubResponses(
            json.dumps({"parameters": {"li6_enrichment": 0.5}, "reasoning": "t"})
        )
    )
    monkeypatch.setattr(backend, "_client", lambda: stub)

    result = await backend.get_parameter_suggestion(
        {"li6_enrichment": [0.07, 1.0], "temperature_k": [700, 1000]}, [], {}
    )

    assert result["parameters"] == {"li6_enrichment": 0.5}
    assert result["reasoning"] == "t"
    assert stub.responses.calls, "responses.create was never called"
    out = capsys.readouterr().out
    assert SUGGESTION_SENTINEL in out


async def test_campaign_banner_prints_vista_backend_sentinel(stub_env, tmp_path, capsys):
    """The campaign banner prints 'VISTA Backend: <mode>' (mode 'stub' here)."""
    from src.workflows.runner import run_coordinator_campaign

    result = await run_coordinator_campaign(
        constraints={"max_cycles": 1},
        campaign_dir=str(tmp_path / "campaigns"),
        n_parallel=1,
        verbose=True,
    )

    assert result.get("status") != "error"
    out = capsys.readouterr().out
    assert BANNER_SENTINEL + "stub" in out


async def test_campaign_writes_stay_inside_designated_dirs(
    stub_env, tmp_path, monkeypatch
):
    """A campaign writes only under --campaign-dir and SPLASH_ARTIFACTS_DIR.

    This is the executable form of the sandbox contract: VISTA mounts the
    checkout read-only and expects every write under the run directory it
    controls. stub_env already points SPLASH_ARTIFACTS_DIR at
    tmp_path/artifacts; campaign state goes to tmp_path/campaigns. Nothing
    else may appear at the cwd top level.
    """
    from src.workflows.runner import run_coordinator_campaign

    monkeypatch.chdir(tmp_path)
    campaign_dir = tmp_path / "campaigns"
    before = {p.name for p in tmp_path.iterdir()}

    result = await run_coordinator_campaign(
        constraints={"max_cycles": 1},
        campaign_dir=str(campaign_dir),
        n_parallel=1,
        verbose=False,
    )

    assert result.get("status") != "error"
    new_entries = {p.name for p in tmp_path.iterdir()} - before
    # "artifacts" is SPLASH_ARTIFACTS_DIR (designated); it may or may not have
    # been pre-created by the stub_env fixture before the snapshot.
    assert new_entries <= {"campaigns", "artifacts"}, (
        f"campaign leaked writes outside designated dirs: {sorted(new_entries)}"
    )
    # The write VISTA actually consumes: campaign JSON in --campaign-dir.
    state_files = list(campaign_dir.glob("campaign-*.json"))
    assert state_files, "no campaign-*.json written to --campaign-dir"
    state = json.loads(state_files[0].read_text())
    assert state["schema_version"] == 1
