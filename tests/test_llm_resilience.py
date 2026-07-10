"""LLM chain resilience: retry/backoff, failover, Argonne token refresh (Phase 1.6)."""

import pytest

from src.llm_fallback import (
    ArgonneLLM,
    LLMError,
    MockLLM,
    ResilientLLM,
    _is_retryable_llm_error,
    create_llm,
)


class _ScriptedProvider:
    """Raises the scripted errors in order, then succeeds."""

    def __init__(self, name: str, errors: list[str], reply: str = "ok"):
        self._name = name
        self._errors = list(errors)
        self._reply = reply
        self.calls = 0

    @property
    def name(self) -> str:
        return self._name

    def complete(self, system, user, max_tokens=1024):
        self.calls += 1
        if self._errors:
            raise LLMError(self._errors.pop(0), self._name)
        return self._reply


def test_retries_on_429_then_succeeds():
    provider = _ScriptedProvider("fake", ["429 rate limit exceeded", "503 overloaded"])
    llm = ResilientLLM([provider], max_retries=3, base_backoff_s=0.0, verbose=False)
    assert llm.complete("s", "u") == "ok"
    assert provider.calls == 3


def test_non_retryable_error_does_not_retry():
    provider = _ScriptedProvider("fake", ["401 invalid api key"])
    llm = ResilientLLM([provider], max_retries=3, base_backoff_s=0.0, failover=False, verbose=False)
    with pytest.raises(LLMError, match="401"):
        llm.complete("s", "u")
    assert provider.calls == 1


def test_failover_to_next_provider():
    dead = _ScriptedProvider("dead", ["401 invalid api key"])
    alive = _ScriptedProvider("alive", [], reply="from-alive")
    llm = ResilientLLM([dead, alive], max_retries=2, base_backoff_s=0.0, verbose=False)
    assert llm.complete("s", "u") == "from-alive"
    assert dead.calls == 1
    assert llm.failover_events and "dead" in llm.failover_events[0]


def test_forced_provider_never_fails_over():
    dead = _ScriptedProvider("dead", ["500 err", "500 err", "500 err", "500 err"])
    alive = _ScriptedProvider("alive", [])
    llm = ResilientLLM([dead, alive], max_retries=2, base_backoff_s=0.0, failover=False, verbose=False)
    with pytest.raises(LLMError):
        llm.complete("s", "u")
    assert alive.calls == 0


def test_retryable_marker_detection():
    assert _is_retryable_llm_error(LLMError("429 Too Many Requests", "x"))
    assert _is_retryable_llm_error(LLMError("connection reset by peer", "x"))
    assert _is_retryable_llm_error(LLMError("Request timed out", "x"))
    assert not _is_retryable_llm_error(LLMError("401 Unauthorized", "x"))
    assert not _is_retryable_llm_error(LLMError("model not found", "x"))


def test_argonne_rebuilds_client_when_token_rotates(monkeypatch):
    import src.llm_fallback as mod

    tokens = iter(["token-aaaaaaaaaaaaaaaaaaaaa", "token-bbbbbbbbbbbbbbbbbbbbb"])
    monkeypatch.setattr(mod, "_get_argonne_api_key", lambda: next(tokens))

    llm = ArgonneLLM(model="test-model")
    assert llm.api_key == "token-aaaaaaaaaaaaaaaaaaaaa"
    llm._client = object()  # pretend a client was built

    llm._refresh_key()
    assert llm.api_key == "token-bbbbbbbbbbbbbbbbbbbbb"
    assert llm._client is None  # rebuilt lazily with the rotated token


def test_mock_provider_is_never_wrapped(clean_config, monkeypatch):
    monkeypatch.delenv("SPLASH_LLM_PROVIDER", raising=False)
    llm = create_llm(provider="mock", verbose=False)
    assert isinstance(llm, MockLLM)


def test_resilient_disabled_env_returns_bare_provider(monkeypatch):
    monkeypatch.setenv("SPLASH_LLM_RESILIENT", "0")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    monkeypatch.delenv("SPLASH_LLM_PROVIDER", raising=False)
    llm = create_llm(verbose=False)
    assert not isinstance(llm, ResilientLLM)
    assert "openai" in llm.name


def test_fallback_chain_is_wrapped(monkeypatch):
    monkeypatch.delenv("SPLASH_LLM_RESILIENT", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    monkeypatch.delenv("SPLASH_LLM_PROVIDER", raising=False)
    llm = create_llm(verbose=False)
    assert isinstance(llm, ResilientLLM)
    assert llm.name.startswith("resilient(")
