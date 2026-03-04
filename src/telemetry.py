"""OpenTelemetry instrumentation for Splash.

Enable via environment variable:
    SPLASH_TELEMETRY=true python -m src.main

Or via CLI flag:
    python -m src.main --telemetry

Configure the collector endpoint:
    OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317
"""

import os
from functools import wraps
from typing import Any

# Telemetry state
_telemetry_enabled = False
_tracer = None
_propagator = None
_provider = None


def is_enabled() -> bool:
    """Check if telemetry is enabled."""
    return _telemetry_enabled


def configure(
    enabled: bool = True,
    service_name: str = "splash",
    endpoint: str | None = None,
) -> bool:
    """Configure OpenTelemetry tracing.

    Args:
        enabled: Whether to enable telemetry
        service_name: Service name for traces
        endpoint: OTLP endpoint (default: from env or localhost:4317)

    Returns:
        True if telemetry was successfully configured
    """
    global _telemetry_enabled, _tracer, _propagator, _provider

    if not enabled:
        _telemetry_enabled = False
        print("[Telemetry] Disabled")
        return False

    try:
        from opentelemetry import trace
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

        # Get endpoint from param, env, or default
        endpoint = endpoint or os.environ.get(
            "OTEL_EXPORTER_OTLP_ENDPOINT",
            "http://localhost:4317"
        )

        # Create resource with service name
        resource = Resource.create({"service.name": service_name})

        # Set up tracer provider
        provider = TracerProvider(resource=resource)

        # Add OTLP exporter
        exporter = OTLPSpanExporter(endpoint=endpoint, insecure=True)
        provider.add_span_processor(BatchSpanProcessor(exporter))

        # Set as global tracer provider
        trace.set_tracer_provider(provider)

        # Store references
        _provider = provider
        _tracer = trace.get_tracer(service_name)
        _propagator = TraceContextTextMapPropagator()
        _telemetry_enabled = True

        print(f"[Telemetry] Enabled - exporting to {endpoint}")
        return True

    except ImportError as e:
        print(f"[Telemetry] OpenTelemetry packages not installed: {e}")
        print("[Telemetry] Install with: pip install opentelemetry-api opentelemetry-sdk opentelemetry-exporter-otlp")
        _telemetry_enabled = False
        return False
    except Exception as e:
        print(f"[Telemetry] Failed to configure: {e}")
        _telemetry_enabled = False
        return False


def get_tracer():
    """Get the configured tracer, or None if telemetry is disabled."""
    return _tracer


def get_propagator():
    """Get the trace context propagator."""
    return _propagator


class TracedHandle:
    """Wrapper that adds OpenTelemetry tracing to Academy Handle calls.

    When telemetry is enabled, wraps each action call in a span and
    propagates trace context to the receiving agent.

    Usage:
        handle = await manager.launch(SomeAgent)
        traced = TracedHandle(handle, "some-agent")
        result = await traced.some_action(param="value")
    """

    def __init__(self, handle: Any, service_name: str):
        """Initialize traced handle.

        Args:
            handle: Academy Handle to wrap
            service_name: Name for this service in traces
        """
        self._handle = handle
        self._service_name = service_name

    def __getattr__(self, action_name: str):
        """Intercept action calls and wrap with tracing."""
        # Get the original action
        original = getattr(self._handle, action_name)

        if not _telemetry_enabled or _tracer is None:
            # Telemetry disabled, return original
            return original

        async def traced_call(*args, **kwargs):
            with _tracer.start_as_current_span(
                f"{self._service_name}.{action_name}"
            ) as span:
                # Add attributes
                span.set_attribute("service.name", self._service_name)
                span.set_attribute("action.name", action_name)

                # Note: Context propagation to receiving agents would require
                # Academy-level support. For now, we trace on the caller side.

                try:
                    result = await original(*args, **kwargs)
                    span.set_attribute("action.success", True)
                    return result
                except Exception as e:
                    span.set_attribute("action.success", False)
                    span.set_attribute("error.message", str(e))
                    span.record_exception(e)
                    raise

        return traced_call


from contextlib import asynccontextmanager


@asynccontextmanager
async def trace_workflow(name: str, attributes: dict | None = None):
    """Create a parent span for an entire workflow execution.

    All agent calls within this context will be children of this span.

    Usage:
        async with trace_workflow("tritium-breeding", {"composition_id": "abc"}):
            await orchestrator.execute_composition(...)
    """
    if not _telemetry_enabled or _tracer is None:
        yield
        return

    with _tracer.start_as_current_span(name) as span:
        if attributes:
            for key, value in attributes.items():
                span.set_attribute(key, value)
        try:
            yield span
        except Exception as e:
            span.set_attribute("error", True)
            span.record_exception(e)
            raise


def wrap_handle(handle: Any, service_name: str) -> Any:
    """Wrap a handle with tracing if telemetry is enabled.

    Args:
        handle: Academy Handle to potentially wrap
        service_name: Name for this service in traces

    Returns:
        TracedHandle if telemetry enabled, original handle otherwise
    """
    if _telemetry_enabled:
        return TracedHandle(handle, service_name)
    return handle


def trace_action(service_name: str):
    """Decorator to trace an action method.

    Usage:
        @action
        @trace_action("director")
        async def plan_workflow(self, objective: str) -> dict:
            ...
    """
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            if not _telemetry_enabled or _tracer is None:
                return await func(*args, **kwargs)

            # Extract trace context if provided
            trace_ctx = kwargs.pop("_trace_ctx", None)
            context = None
            if trace_ctx and _propagator:
                context = _propagator.extract(trace_ctx)

            with _tracer.start_as_current_span(
                f"{service_name}.{func.__name__}",
                context=context,
            ) as span:
                span.set_attribute("service.name", service_name)
                span.set_attribute("action.name", func.__name__)

                try:
                    result = await func(*args, **kwargs)
                    span.set_attribute("action.success", True)
                    return result
                except Exception as e:
                    span.set_attribute("action.success", False)
                    span.record_exception(e)
                    raise

        return wrapper
    return decorator


def should_enable_from_env() -> bool:
    """Check if telemetry should be enabled based on environment."""
    env_value = os.environ.get("SPLASH_TELEMETRY", "").lower()
    return env_value in ("true", "1", "yes", "on")


def shutdown() -> None:
    """Flush and shut down the tracer provider.

    Call this before program exit to ensure all spans are exported.
    """
    global _provider
    if _provider is not None:
        _provider.force_flush()
        _provider.shutdown()
        print("[Telemetry] Shutdown complete")
