"""Safe arithmetic formula evaluation in orchestrator aggregate_results (Phase 1.8).

Replaces eval() (a code-execution surface fed by LLM-plannable compositions)
with an AST-whitelisted arithmetic walker.
"""

import pytest

from src.agents.orchestrator import _safe_eval_arithmetic


def test_simple_passthrough_formula():
    assert _safe_eval_arithmetic("tritium_produced", {"tritium_produced": 1.23}) == 1.23


def test_arithmetic_formula_matches_python():
    variables = {"tritium_produced": 1.4, "tritium_retained": 0.25}
    got = _safe_eval_arithmetic("tritium_produced * (1 - tritium_retained)", variables)
    assert got == pytest.approx(1.4 * 0.75)


def test_power_and_unary_minus():
    assert _safe_eval_arithmetic("-(x ** 2) + 1", {"x": 3}) == -8.0


def test_overlapping_variable_names_resolve_correctly():
    # The old textual substitution corrupted `tbr_std` when substituting `tbr`.
    variables = {"tbr": 1.1, "tbr_std": 0.02}
    assert _safe_eval_arithmetic("tbr + tbr_std", variables) == pytest.approx(1.12)


def test_rejects_call_nodes():
    with pytest.raises(ValueError, match="disallowed"):
        _safe_eval_arithmetic("__import__('os').system('true')", {})


def test_rejects_attribute_access():
    with pytest.raises(ValueError, match="disallowed"):
        _safe_eval_arithmetic("x.__class__", {"x": 1})


def test_unknown_variable_is_reported():
    with pytest.raises(ValueError, match="unknown variable 'missing'"):
        _safe_eval_arithmetic("missing + 1", {})


def test_non_numeric_constant_rejected():
    with pytest.raises(ValueError, match="non-numeric"):
        _safe_eval_arithmetic("'shell'", {})
