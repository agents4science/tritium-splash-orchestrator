"""
================================================================
llm_fallback.py - LLM provider with automatic fallback chain.

Tries providers in order:
1. OpenAI (if OPENAI_API_KEY is set)
2. Anthropic (if ANTHROPIC_API_KEY is set)
3. Argonne ALCF (if ARGONNE_API_KEY or Globus tokens available)
4. LM Studio (if LMSTUDIO_BASE_URL is set, or server detected at localhost:1234)
5. Mock (final fallback)

Dependencies: pip install openai anthropic

Usage:
from llm_fallback import create_llm

llm = create_llm()
response = llm.complete(system="You are helpful.", user="Hello!")
================================================================
"""

import json
import os
from abc import ABC, abstractmethod


class LLMError(Exception):
    """Serializable LLM error that can be pickled through Academy/Redis."""

    def __init__(self, message: str, provider: str = "unknown"):
        self.message = message
        self.provider = provider
        super().__init__(message)

    def __str__(self):
        return f"[{self.provider}] {self.message}"


class LLMProvider(ABC):
    """Abstract base class for LLM providers."""

    @abstractmethod
    def complete(self, system: str, user: str, max_tokens: int = 1024) -> str:
        """Get completion from LLM."""
        pass

    @property
    @abstractmethod
    def name(self) -> str:
        """Provider name for logging."""
        pass


class MockLLM(LLMProvider):
    """Mock LLM for testing without API calls."""

    def __init__(self, seed: int = 42):
        self.seed = seed

    @property
    def name(self) -> str:
        return "mock"

    def complete(self, system: str, user: str, max_tokens: int = 1024) -> str:
        return f"[Mock response to: {user[:50]}...]"


def _default_llm_timeout() -> float:
    """Per-call LLM timeout in seconds (SPLASH_LLM_TIMEOUT_S overrides)."""
    try:
        return float(os.getenv("SPLASH_LLM_TIMEOUT_S", "120"))
    except ValueError:
        return 120.0


class AnthropicLLM(LLMProvider):
    """Anthropic Claude API provider."""

    def __init__(
        self,
        model: str = "claude-3-haiku-20240307",
        api_key: str = None,
        timeout: float | None = None,
    ):
        self.model = model
        self.api_key = api_key or os.getenv("ANTHROPIC_API_KEY")
        self.timeout = timeout if timeout is not None else _default_llm_timeout()
        self._client = None

    @property
    def name(self) -> str:
        return f"anthropic/{self.model}"

    @property
    def client(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic(api_key=self.api_key, timeout=self.timeout)
        return self._client

    def complete(self, system: str, user: str, max_tokens: int = 1024) -> str:
        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
            )
            return response.content[0].text
        except Exception as e:
            # Wrap in serializable error for Academy/Redis compatibility
            raise LLMError(f"{type(e).__name__}: {e}", self.name) from None


class OpenAICompatibleLLM(LLMProvider):
    """OpenAI-compatible API provider (works with OpenAI, Argonne, vLLM, etc.)."""

    def __init__(
        self,
        model: str = "gpt-4o-mini",
        base_url: str = "https://api.openai.com/v1",
        api_key: str = None,
        timeout: float | None = None,
    ):
        self.model = model
        self.base_url = base_url
        self.api_key = api_key or os.getenv("OPENAI_API_KEY", "not-needed")
        self.timeout = timeout if timeout is not None else _default_llm_timeout()
        self._client = None

    @property
    def name(self) -> str:
        return f"openai-compatible/{self.model}"

    @property
    def client(self):
        if self._client is None:
            from openai import OpenAI
            self._client = OpenAI(
                base_url=self.base_url, api_key=self.api_key, timeout=self.timeout
            )
        return self._client

    def complete(self, system: str, user: str, max_tokens: int = 1024) -> str:
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                max_tokens=max_tokens,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            )
            return response.choices[0].message.content
        except Exception as e:
            # Wrap in serializable error for Academy/Redis compatibility
            raise LLMError(f"{type(e).__name__}: {e}", self.name) from None


LMSTUDIO_DEFAULT_URL = "http://localhost:1234/v1"


class LMStudioLLM(LLMProvider):
    """LM Studio local inference provider (OpenAI-compatible API).

    Defaults to http://localhost:1234/v1. Override with LMSTUDIO_BASE_URL.
    Model defaults to the first loaded model reported by the server; override
    with LMSTUDIO_MODEL or --model on the CLI.
    """

    def __init__(self, model: str | None = None, base_url: str | None = None):
        self.base_url = base_url or os.getenv("LMSTUDIO_BASE_URL", LMSTUDIO_DEFAULT_URL)
        self._model = model or os.getenv("LMSTUDIO_MODEL")
        self._client = None

    @property
    def name(self) -> str:
        return f"lmstudio/{self._model or 'auto'}"

    @property
    def client(self):
        if self._client is None:
            from openai import OpenAI
            # LM Studio doesn't need a real key
            self._client = OpenAI(base_url=self.base_url, api_key="lm-studio")
        return self._client

    def _resolve_model(self) -> str:
        """Return model name, auto-detecting from server if not set."""
        if self._model:
            return self._model
        try:
            models = self.client.models.list()
            first = next(iter(models), None)
            if first:
                self._model = first.id
                return self._model
        except Exception:
            pass
        return "local-model"

    def complete(self, system: str, user: str, max_tokens: int = 1024) -> str:
        try:
            model = self._resolve_model()
            response = self.client.chat.completions.create(
                model=model,
                max_tokens=max_tokens,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            )
            return response.choices[0].message.content
        except Exception as e:
            raise LLMError(f"{type(e).__name__}: {e}", self.name) from None


def _detect_lmstudio(base_url: str = LMSTUDIO_DEFAULT_URL) -> bool:
    """Return True if an LM Studio server is reachable at base_url."""
    try:
        from openai import OpenAI
        client = OpenAI(base_url=base_url, api_key="lm-studio", timeout=3.0)
        client.models.list()
        return True
    except Exception:
        return False


# --- Argonne ALCF helpers ---

# ALCF Inference Service (production May 2026): OpenAI-compatible gateway,
# Globus auth. Legacy per-cluster vLLM path (pre-gateway) if needed:
#   https://inference-api.alcf.anl.gov/resource_server/sophia/vllm/v1
ARGONNE_BASE_URL = os.getenv("ARGONNE_BASE_URL", "https://inference.alcf.anl.gov/v1")
ARGONNE_TOKENS_PATH = os.path.expanduser(
    "~/.globus/app/58fdd3bc-e1c3-4ce5-80ea-8d6b87cfb944/inference_app/tokens.json"
)


def _load_globus_token(token_path: str) -> str | None:
    """Load access token from Globus tokens.json file."""
    try:
        with open(token_path) as f:
            tokens = json.load(f)
        # Token is nested under the gateway client ID
        gateway_id = "681c10cc-f684-4540-bcd7-0b4df3bc26ef"

        # Handle new Globus SDK format (v2.0): data.DEFAULT.<resource_server>
        if "data" in tokens:
            data = tokens.get("data", {}).get("DEFAULT", {})
            return data.get(gateway_id, {}).get("access_token")

        # Handle old format: <resource_server>.access_token
        return tokens.get(gateway_id, {}).get("access_token")
    except (FileNotFoundError, json.JSONDecodeError, KeyError):
        return None


def _get_argonne_api_key() -> str | None:
    """Get Argonne API key from env var or Globus tokens file."""
    api_key = os.getenv("ARGONNE_API_KEY") or os.getenv("LLM_API_KEY")

    if api_key:
        # Clean up any newlines or whitespace
        api_key = api_key.strip().split('\n')[0].strip()

        # Check if it's a path to tokens.json
        if "tokens.json" in api_key and os.path.isfile(api_key):
            return _load_globus_token(api_key)

        # If it looks like a valid token (no path separators), use it directly
        if "/" not in api_key and len(api_key) > 20:
            return api_key

    # Fall back to default tokens path
    if os.path.isfile(ARGONNE_TOKENS_PATH):
        return _load_globus_token(ARGONNE_TOKENS_PATH)

    return None


class ArgonneLLM(OpenAICompatibleLLM):
    """ALCF Inference Service provider with per-call Globus-token refresh.

    Globus tokens rotate; checking only at startup means long campaigns die
    mid-run. Every complete() re-resolves the key and rebuilds the client
    when it changed; a decisively expired token raises a clean, NON-retryable
    LLMError so ResilientLLM fails over instead of hammering the gateway.
    """

    def __init__(self, model: str | None = None, api_key: str | None = None, **kwargs):
        super().__init__(
            model=model or os.getenv("ARGONNE_MODEL", "meta-llama/Meta-Llama-3.1-70B-Instruct"),
            base_url=ARGONNE_BASE_URL,
            api_key=api_key or _get_argonne_api_key(),
            **kwargs,
        )

    @property
    def name(self) -> str:
        return f"argonne/{self.model}"

    def _refresh_key(self) -> None:
        key = _get_argonne_api_key()
        if key and key != self.api_key:
            self.api_key = key
            self._client = None  # rebuild with the rotated token
        try:
            from inference_auth_token import get_time_until_token_expiration  # type: ignore

            if get_time_until_token_expiration(units="seconds") <= 0:
                raise LLMError(
                    "Argonne token expired — renew with: "
                    "python inference_auth_token.py authenticate",
                    "argonne",
                )
        except ImportError:
            pass  # expiry helper not installed; rely on the gateway's 401

    def complete(self, system: str, user: str, max_tokens: int = 1024) -> str:
        self._refresh_key()
        return super().complete(system, user, max_tokens)


# --- Resilience wrapper ---

#: Error-text markers treated as transient (retried with backoff).
_RETRYABLE_MARKERS = (
    "429",
    "rate limit",
    "rate_limit",
    "overloaded",
    "500",
    "502",
    "503",
    "504",
    "timeout",
    "timed out",
    "connection",
)


def _is_retryable_llm_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(marker in text for marker in _RETRYABLE_MARKERS)


class ResilientLLM(LLMProvider):
    """Retry-with-backoff + provider-failover wrapper around LLMProvider(s).

    Each provider gets ``max_retries`` attempts (exponential backoff with
    jitter) on transient errors; non-transient errors, or exhausted retries,
    move to the next provider when ``failover`` is enabled. Failover events
    are recorded (and printed) so silent provider substitution never happens.
    """

    def __init__(
        self,
        providers: list[LLMProvider],
        max_retries: int = 3,
        base_backoff_s: float = 2.0,
        failover: bool = True,
        verbose: bool = True,
    ) -> None:
        if not providers:
            raise ValueError("ResilientLLM requires at least one provider")
        self.providers = list(providers)
        self.max_retries = max(1, int(max_retries))
        self.base_backoff_s = float(base_backoff_s)
        self.failover = failover
        self.verbose = verbose
        self.failover_events: list[str] = []
        self._current = self.providers[0]

    @property
    def name(self) -> str:
        return f"resilient({self._current.name})"

    def complete(self, system: str, user: str, max_tokens: int = 1024) -> str:
        import random as _random
        import time as _time

        last_error: Exception | None = None
        candidates = self.providers if self.failover else self.providers[:1]

        for provider in candidates:
            self._current = provider
            for attempt in range(self.max_retries):
                try:
                    return provider.complete(system, user, max_tokens)
                except Exception as exc:
                    last_error = exc
                    if not _is_retryable_llm_error(exc) or attempt == self.max_retries - 1:
                        break
                    wait = self.base_backoff_s * (2 ** attempt) + _random.uniform(0, 1)
                    if self.verbose:
                        print(
                            f"[LLM] {provider.name} transient error "
                            f"({str(exc)[:80]}); retry {attempt + 1}/"
                            f"{self.max_retries - 1} in {wait:.1f}s"
                        )
                    _time.sleep(wait)
            event = f"{provider.name} exhausted: {str(last_error)[:120]}"
            self.failover_events.append(event)
            if self.failover and provider is not candidates[-1]:
                print(f"[LLM] WARNING: failing over from {provider.name} ({str(last_error)[:80]})")

        if isinstance(last_error, LLMError):
            raise last_error
        raise LLMError(f"{type(last_error).__name__}: {last_error}", self.name)


# --- Factory function ---

def _wrap_resilient(
    providers: list[LLMProvider],
    failover: bool,
    verbose: bool,
) -> LLMProvider:
    """Wrap providers in ResilientLLM unless disabled or mock-only.

    SPLASH_LLM_RESILIENT=0 returns the bare first provider (preserves exact
    legacy behavior for tests that assert provider identity).
    """
    if os.getenv("SPLASH_LLM_RESILIENT", "1").strip().lower() in {"0", "false", "no", "off"}:
        return providers[0]
    if len(providers) == 1 and isinstance(providers[0], MockLLM):
        return providers[0]
    return ResilientLLM(providers, failover=failover, verbose=verbose)


def validate_openai_key(api_key: str) -> bool:
    """Validate OpenAI API key by listing models."""
    try:
        from openai import OpenAI
        client = OpenAI(api_key=api_key, timeout=10.0)
        client.models.list()
        return True
    except Exception:
        return False


def check_llm_status(test_connection: bool = True) -> dict:
    """Check status of all LLM providers.

    Args:
        test_connection: If True, actually test each provider (slower but thorough)

    Returns:
        Dict with status for each provider:
        {
            "openai": {"configured": True, "working": True, "model": "gpt-4o-mini"},
            "anthropic": {"configured": False, "working": False},
            ...
        }
    """
    status = {}

    # OpenAI
    openai_key = os.getenv("OPENAI_API_KEY")
    openai_status = {"configured": bool(openai_key), "working": False, "model": None}
    if openai_key:
        openai_status["model"] = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
        openai_status["key_prefix"] = openai_key[:8] + "..." if len(openai_key) > 8 else "***"
        openai_status["source"] = "OPENAI_API_KEY env var"
        if test_connection:
            try:
                from openai import OpenAI
                client = OpenAI(api_key=openai_key, timeout=10.0)
                client.models.list()
                openai_status["working"] = True
            except Exception as e:
                openai_status["error"] = str(e)[:100]
    else:
        openai_status["reason"] = "OPENAI_API_KEY environment variable not set"
    status["openai"] = openai_status

    # Anthropic
    anthropic_key = os.getenv("ANTHROPIC_API_KEY")
    anthropic_status = {"configured": bool(anthropic_key), "working": False, "model": None}
    if anthropic_key:
        anthropic_status["model"] = "claude-3-haiku-20240307"
        anthropic_status["key_prefix"] = anthropic_key[:8] + "..." if len(anthropic_key) > 8 else "***"
        anthropic_status["source"] = "ANTHROPIC_API_KEY env var"
        if test_connection:
            try:
                import anthropic
                client = anthropic.Anthropic(api_key=anthropic_key, timeout=10.0)
                # Simple test - just create client, don't make a call
                anthropic_status["working"] = True
            except Exception as e:
                anthropic_status["error"] = str(e)[:100]
    else:
        anthropic_status["reason"] = "ANTHROPIC_API_KEY environment variable not set"
    status["anthropic"] = anthropic_status

    # Argonne ALCF - checks multiple sources
    argonne_key = None
    argonne_source = None
    token_expires_in = None

    # Check env vars first
    if os.getenv("ARGONNE_API_KEY"):
        argonne_key = os.getenv("ARGONNE_API_KEY")
        argonne_source = "ARGONNE_API_KEY env var"
    elif os.getenv("LLM_API_KEY"):
        argonne_key = os.getenv("LLM_API_KEY")
        argonne_source = "LLM_API_KEY env var"
    else:
        # Check Globus tokens file
        token = _load_globus_token(ARGONNE_TOKENS_PATH)
        if token:
            argonne_key = token
            argonne_source = f"Globus tokens"
            # Check token expiration using inference_auth_token if available
            try:
                import sys
                sys.path.insert(0, '.')
                from inference_auth_token import get_time_until_token_expiration
                token_expires_in = get_time_until_token_expiration(units="seconds")
            except Exception:
                pass

    argonne_status = {"configured": bool(argonne_key), "working": False, "model": None}
    if argonne_key:
        argonne_status["model"] = "meta-llama/Meta-Llama-3.1-70B-Instruct"
        argonne_status["key_prefix"] = argonne_key[:8] + "..." if len(argonne_key) > 8 else "***"
        argonne_status["endpoint"] = ARGONNE_BASE_URL
        argonne_status["source"] = argonne_source

        # Add token expiration info
        if token_expires_in is not None:
            if token_expires_in > 0:
                hours = int(token_expires_in // 3600)
                mins = int((token_expires_in % 3600) // 60)
                argonne_status["token_expires"] = f"{hours}h {mins}m"
            else:
                argonne_status["token_expires"] = "EXPIRED"
                argonne_status["error"] = "Token expired. Run: python inference_auth_token.py authenticate"

        if test_connection and (token_expires_in is None or token_expires_in > 0):
            try:
                from openai import OpenAI
                client = OpenAI(base_url=ARGONNE_BASE_URL, api_key=argonne_key, timeout=15.0)
                # Argonne doesn't support /models endpoint, so do a minimal completion test
                response = client.chat.completions.create(
                    model="meta-llama/Meta-Llama-3.1-70B-Instruct",
                    messages=[{"role": "user", "content": "Hi"}],
                    max_tokens=1,
                )
                argonne_status["working"] = True
            except Exception as e:
                argonne_status["error"] = str(e)[:100]
    else:
        argonne_status["reason"] = (
            "No Argonne credentials. Run: python inference_auth_token.py authenticate"
        )
    status["argonne"] = argonne_status

    # LM Studio
    lmstudio_url = os.getenv("LMSTUDIO_BASE_URL", LMSTUDIO_DEFAULT_URL)
    lmstudio_model = os.getenv("LMSTUDIO_MODEL")
    lmstudio_status = {"configured": False, "working": False, "model": lmstudio_model, "endpoint": lmstudio_url}
    if test_connection:
        if _detect_lmstudio(lmstudio_url):
            lmstudio_status["configured"] = True
            lmstudio_status["working"] = True
            lmstudio_status["source"] = "LMSTUDIO_BASE_URL" if os.getenv("LMSTUDIO_BASE_URL") else "auto-detected localhost:1234"
        else:
            lmstudio_status["reason"] = f"No LM Studio server reachable at {lmstudio_url}"
    else:
        configured = bool(os.getenv("LMSTUDIO_BASE_URL") or os.getenv("LMSTUDIO_MODEL"))
        lmstudio_status["configured"] = configured
        if configured:
            lmstudio_status["source"] = "LMSTUDIO_BASE_URL / LMSTUDIO_MODEL env var"
        else:
            lmstudio_status["reason"] = f"Set LMSTUDIO_BASE_URL or run LM Studio at {lmstudio_url}"
    status["lmstudio"] = lmstudio_status

    # Mock (always available)
    status["mock"] = {"configured": True, "working": True, "model": "mock"}

    # Summary
    working = [name for name, s in status.items() if s.get("working") and name != "_summary"]
    status["_summary"] = {
        "available": working,
        "default": working[0] if working else "mock",
    }

    return status


def print_llm_status():
    """Print a formatted status report of all LLM providers."""
    print("\n=== LLM Provider Status ===\n")
    status = check_llm_status(test_connection=True)

    for provider in ["openai", "anthropic", "argonne", "lmstudio", "mock"]:
        s = status[provider]

        if s["configured"]:
            icon = "OK" if s["working"] else "FAIL"
            print(f"  {provider.upper():12} [{icon}]")
            print(f"    Status:  {'Working' if s['working'] else 'FAILED'}")
            if s.get("source"):
                print(f"    Source:  {s['source']}")
            if s.get("model"):
                print(f"    Model:   {s['model']}")
            if s.get("key_prefix"):
                print(f"    Key:     {s['key_prefix']}")
            if s.get("endpoint"):
                print(f"    URL:     {s['endpoint']}")
            if s.get("token_expires"):
                print(f"    Expires: {s['token_expires']}")
            if s.get("error"):
                print(f"    Error:   {s['error']}")
        else:
            print(f"  {provider.upper():12} [--] Not configured")
            if s.get("reason"):
                print(f"    Reason:  {s['reason']}")
        print()

    summary = status["_summary"]
    print(f"  Will use: {summary['default']}")
    if len(summary['available']) > 1:
        print(f"  Fallbacks: {', '.join(summary['available'][1:])}")
    print()


def validate_provider(provider: str | None) -> None:
    """Reject reserved providers before credential lookup or automatic fallback."""
    if provider and provider.lower() == "exaserve":
        raise NotImplementedError(
            "exaserve is reserved for batched inference at a shared endpoint "
            "(EXASERVE_BASE_URL) and is not implemented yet"
        )
    if provider and provider.lower() == "amsc":
        raise NotImplementedError(
            "amsc is reserved for the Genesis Model Access Gateway and is not implemented yet"
        )


def create_llm(
    model: str = None,
    provider: str = None,
    verbose: bool = True,
    validate: bool = False,
) -> LLMProvider:
    """
    Create an LLM provider.

    If provider is specified (or SPLASH_LLM_PROVIDER env var), uses that provider directly.
    Otherwise uses fallback chain:
    1. OpenAI (if OPENAI_API_KEY is set)
    2. Anthropic (if ANTHROPIC_API_KEY is set)
    3. Argonne ALCF (if ARGONNE_API_KEY or Globus tokens available)
    4. Mock (final fallback)

    Args:
        model: Optional model override (or SPLASH_LLM_MODEL env var)
        provider: Force specific provider ("openai", "anthropic", "argonne", "mock")
                  Can also be set via SPLASH_LLM_PROVIDER env var
        verbose: Print provider selection
        validate: If True, validate API key before returning (slower but catches errors early)
    """
    # Check environment variables for overrides
    provider = provider or os.getenv("SPLASH_LLM_PROVIDER")
    validate_provider(provider)
    model = model or os.getenv("SPLASH_LLM_MODEL")

    openai_key = os.getenv("OPENAI_API_KEY")
    anthropic_key = os.getenv("ANTHROPIC_API_KEY")
    argonne_key = _get_argonne_api_key()

    # If provider is explicitly specified, use it directly (retries yes,
    # silent failover to a DIFFERENT provider no).
    if provider:
        provider = provider.lower()
        if provider == "openai":
            if not openai_key:
                raise LLMError("OPENAI_API_KEY not set", "openai")
            openai_model = model or os.getenv("OPENAI_MODEL", "gpt-4o-mini")
            if verbose:
                print(f"[LLM] Using OpenAI ({openai_model})")
            return _wrap_resilient(
                [OpenAICompatibleLLM(model=openai_model, base_url="https://api.openai.com/v1", api_key=openai_key)],
                failover=False,
                verbose=verbose,
            )
        elif provider == "anthropic":
            if not anthropic_key:
                raise LLMError("ANTHROPIC_API_KEY not set", "anthropic")
            anthropic_model = model or "claude-3-haiku-20240307"
            if verbose:
                print(f"[LLM] Using Anthropic ({anthropic_model})")
            return _wrap_resilient(
                [AnthropicLLM(model=anthropic_model, api_key=anthropic_key)],
                failover=False,
                verbose=verbose,
            )
        elif provider == "argonne":
            if not argonne_key:
                raise LLMError("No Argonne credentials found", "argonne")
            argonne = ArgonneLLM(model=model)
            if verbose:
                print(f"[LLM] Using Argonne ALCF ({argonne.model}) at {ARGONNE_BASE_URL}")
            return _wrap_resilient([argonne], failover=False, verbose=verbose)
        elif provider == "lmstudio":
            lmstudio_url = os.getenv("LMSTUDIO_BASE_URL", LMSTUDIO_DEFAULT_URL)
            lmstudio_model = model or os.getenv("LMSTUDIO_MODEL")
            if verbose:
                print(f"[LLM] Using LM Studio ({lmstudio_model or 'auto'}) at {lmstudio_url}")
            return _wrap_resilient(
                [LMStudioLLM(model=lmstudio_model, base_url=lmstudio_url)],
                failover=False,
                verbose=verbose,
            )
        elif provider == "mock":
            if verbose:
                print("[LLM] Using Mock")
            return MockLLM(seed=42)
        else:
            raise LLMError(f"Unknown provider: {provider}", "unknown")

    # Fallback chain
    if openai_key:
        if validate and not validate_openai_key(openai_key):
            if verbose:
                print("[LLM] WARNING: OpenAI key validation failed, trying fallback...")
            openai_key = None  # Fall through to next provider

    # Build the failover chain from every configured provider, in the
    # detection order. The `model` override applies to the FIRST provider
    # only (model names are provider-specific).
    chain: list[LLMProvider] = []
    if openai_key:
        chain.append(
            OpenAICompatibleLLM(
                model=(model if not chain else None) or os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                base_url="https://api.openai.com/v1",
                api_key=openai_key,
            )
        )
    if anthropic_key:
        chain.append(
            AnthropicLLM(
                model=(model if not chain else None) or "claude-3-haiku-20240307",
                api_key=anthropic_key,
            )
        )
    if argonne_key:
        chain.append(ArgonneLLM(model=model if not chain else None))

    if chain:
        if verbose:
            names = " -> ".join(p.name for p in chain)
            print(f"[LLM] Using {chain[0].name}" + (f" (failover: {names})" if len(chain) > 1 else ""))
        return _wrap_resilient(chain, failover=True, verbose=verbose)
    else:
        lmstudio_url = os.getenv("LMSTUDIO_BASE_URL", LMSTUDIO_DEFAULT_URL)
        lmstudio_model = model or os.getenv("LMSTUDIO_MODEL")
        if _detect_lmstudio(lmstudio_url):
            if verbose:
                print(f"[LLM] Using LM Studio ({lmstudio_model or 'auto'}) at {lmstudio_url}")
            return _wrap_resilient(
                [LMStudioLLM(model=lmstudio_model, base_url=lmstudio_url)],
                failover=False,
                verbose=verbose,
            )
        else:
            if verbose:
                print("[LLM] Using Mock (no API keys or LM Studio server found)")
            return MockLLM(seed=42)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="LLM provider with automatic fallback chain",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python -m src.llm_fallback status              # Check all providers
  python -m src.llm_fallback                     # Test with auto-selected provider
  python -m src.llm_fallback --provider argonne  # Force Argonne provider
  python -m src.llm_fallback --provider mock     # Use mock for testing
""",
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=["status", "test"],
        default="test",
        help="Command to run (default: test)",
    )
    parser.add_argument(
        "--provider", "-p",
        choices=["openai", "anthropic", "argonne", "lmstudio", "mock"],
        help="Force specific LLM provider",
    )
    parser.add_argument(
        "--model", "-m",
        help="Override model name",
    )

    args = parser.parse_args()

    if args.command == "status":
        print_llm_status()
    else:
        # Quick test
        try:
            llm = create_llm(provider=args.provider, model=args.model)
            response = llm.complete(
                system="You are a helpful assistant.",
                user="What is 2 + 2?",
                max_tokens=100,
            )
            print(f"Response from {llm.name}:\n{response}")
        except LLMError as e:
            print(f"Error: {e}")
            print("\nRun with 'status' to check available providers:")
            print("  python -m src.llm_fallback status")

