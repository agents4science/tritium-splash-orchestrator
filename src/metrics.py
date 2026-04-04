"""Metrics collection for tracking agent computations.

Tracks:
- Number of computations per agent/backend
- Compute time for each operation
- Site where computation ran (local, sophia, polaris)
- Data transfer sizes (bytes sent/received)

Usage:
    from src.metrics import get_metrics, record_computation

    # Record a computation
    record_computation(
        agent="neutronics",
        operation="run_transport",
        site="sophia",
        compute_time_s=12.5,
        bytes_sent=1024,
        bytes_received=2048,
    )

    # Get summary
    metrics = get_metrics()
    metrics.print_summary()
"""

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock


@dataclass
class ComputationRecord:
    """Record of a single computation."""
    agent: str
    operation: str
    site: str
    compute_time_s: float
    bytes_sent: int
    bytes_received: int
    timestamp: str
    success: bool = True
    error: str | None = None


@dataclass
class AgentMetrics:
    """Aggregated metrics for a single agent."""
    agent: str
    computation_count: int = 0
    total_compute_time_s: float = 0.0
    total_bytes_sent: int = 0
    total_bytes_received: int = 0
    computations_by_site: dict = field(default_factory=dict)
    computations_by_operation: dict = field(default_factory=dict)
    errors: int = 0


class MetricsCollector:
    """Collects and aggregates computation metrics."""

    def __init__(self):
        self._records: list[ComputationRecord] = []
        self._lock = Lock()
        self._start_time = datetime.now(timezone.utc)

    def record(
        self,
        agent: str,
        operation: str,
        site: str,
        compute_time_s: float,
        bytes_sent: int = 0,
        bytes_received: int = 0,
        success: bool = True,
        error: str | None = None,
    ) -> None:
        """Record a computation.

        Args:
            agent: Agent name (neutronics, chemistry, quantum, etc.)
            operation: Operation name (run_transport, analyze_retention, etc.)
            site: Where it ran (local, sophia, polaris)
            compute_time_s: Wall-clock time in seconds
            bytes_sent: Bytes sent to remote (for Globus Compute)
            bytes_received: Bytes received from remote
            success: Whether computation succeeded
            error: Error message if failed
        """
        record = ComputationRecord(
            agent=agent,
            operation=operation,
            site=site,
            compute_time_s=compute_time_s,
            bytes_sent=bytes_sent,
            bytes_received=bytes_received,
            timestamp=datetime.now(timezone.utc).isoformat(),
            success=success,
            error=error,
        )

        with self._lock:
            self._records.append(record)

    def get_agent_metrics(self, agent: str) -> AgentMetrics:
        """Get aggregated metrics for a specific agent."""
        metrics = AgentMetrics(agent=agent)

        with self._lock:
            for record in self._records:
                if record.agent != agent:
                    continue

                metrics.computation_count += 1
                metrics.total_compute_time_s += record.compute_time_s
                metrics.total_bytes_sent += record.bytes_sent
                metrics.total_bytes_received += record.bytes_received

                if not record.success:
                    metrics.errors += 1

                # Count by site
                site = record.site
                metrics.computations_by_site[site] = metrics.computations_by_site.get(site, 0) + 1

                # Count by operation
                op = record.operation
                metrics.computations_by_operation[op] = metrics.computations_by_operation.get(op, 0) + 1

        return metrics

    def get_all_agents(self) -> list[str]:
        """Get list of all agents that have recorded computations."""
        with self._lock:
            return list(set(r.agent for r in self._records))

    def get_summary(self) -> dict:
        """Get full metrics summary."""
        agents = self.get_all_agents()
        summary = {
            "start_time": self._start_time.isoformat(),
            "current_time": datetime.now(timezone.utc).isoformat(),
            "total_computations": len(self._records),
            "agents": {},
        }

        for agent in agents:
            metrics = self.get_agent_metrics(agent)
            summary["agents"][agent] = {
                "computation_count": metrics.computation_count,
                "total_compute_time_s": round(metrics.total_compute_time_s, 2),
                "total_bytes_sent": metrics.total_bytes_sent,
                "total_bytes_received": metrics.total_bytes_received,
                "errors": metrics.errors,
                "by_site": metrics.computations_by_site,
                "by_operation": metrics.computations_by_operation,
            }

        # Totals across all agents
        summary["totals"] = {
            "compute_time_s": round(sum(
                summary["agents"][a]["total_compute_time_s"] for a in agents
            ), 2),
            "bytes_sent": sum(summary["agents"][a]["total_bytes_sent"] for a in agents),
            "bytes_received": sum(summary["agents"][a]["total_bytes_received"] for a in agents),
            "errors": sum(summary["agents"][a]["errors"] for a in agents),
        }

        # By site across all agents
        site_totals = {}
        for agent in agents:
            for site, count in summary["agents"][agent]["by_site"].items():
                site_totals[site] = site_totals.get(site, 0) + count
        summary["totals"]["by_site"] = site_totals

        return summary

    def print_summary(self) -> None:
        """Print a formatted metrics summary."""
        summary = self.get_summary()

        print("\n" + "=" * 60)
        print("  COMPUTATION METRICS SUMMARY")
        print("=" * 60)

        print(f"\nTotal computations: {summary['total_computations']}")
        print(f"Total compute time: {summary['totals']['compute_time_s']:.1f}s")
        print(f"Total data sent: {_format_bytes(summary['totals']['bytes_sent'])}")
        print(f"Total data received: {_format_bytes(summary['totals']['bytes_received'])}")

        if summary['totals']['errors'] > 0:
            print(f"Errors: {summary['totals']['errors']}")

        print("\nBy Site:")
        for site, count in summary['totals']['by_site'].items():
            print(f"  {site}: {count} computations")

        print("\nBy Agent:")
        for agent, metrics in summary['agents'].items():
            print(f"\n  {agent}:")
            print(f"    Computations: {metrics['computation_count']}")
            print(f"    Compute time: {metrics['total_compute_time_s']:.1f}s")
            print(f"    Data sent: {_format_bytes(metrics['total_bytes_sent'])}")
            print(f"    Data received: {_format_bytes(metrics['total_bytes_received'])}")
            if metrics['by_site']:
                sites = ", ".join(f"{s}={c}" for s, c in metrics['by_site'].items())
                print(f"    Sites: {sites}")

        print("\n" + "=" * 60)

    def save(self, path: str | Path) -> None:
        """Save metrics to JSON file."""
        path = Path(path)
        summary = self.get_summary()
        summary["records"] = [
            {
                "agent": r.agent,
                "operation": r.operation,
                "site": r.site,
                "compute_time_s": r.compute_time_s,
                "bytes_sent": r.bytes_sent,
                "bytes_received": r.bytes_received,
                "timestamp": r.timestamp,
                "success": r.success,
                "error": r.error,
            }
            for r in self._records
        ]
        path.write_text(json.dumps(summary, indent=2))
        print(f"[Metrics] Saved to {path}")

    def reset(self) -> None:
        """Clear all recorded metrics."""
        with self._lock:
            self._records.clear()
            self._start_time = datetime.now(timezone.utc)


def _format_bytes(n: int) -> str:
    """Format bytes as human-readable string."""
    if n < 1024:
        return f"{n} B"
    elif n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    elif n < 1024 * 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB"
    else:
        return f"{n / (1024 * 1024 * 1024):.1f} GB"


# Global metrics instance
_metrics_instance: MetricsCollector | None = None


def get_metrics() -> MetricsCollector:
    """Get the global metrics collector instance."""
    global _metrics_instance
    if _metrics_instance is None:
        _metrics_instance = MetricsCollector()
    return _metrics_instance


def reset_metrics() -> None:
    """Reset the global metrics collector."""
    global _metrics_instance
    _metrics_instance = MetricsCollector()


def record_computation(
    agent: str,
    operation: str,
    site: str,
    compute_time_s: float,
    bytes_sent: int = 0,
    bytes_received: int = 0,
    success: bool = True,
    error: str | None = None,
) -> None:
    """Convenience function to record a computation to global metrics."""
    get_metrics().record(
        agent=agent,
        operation=operation,
        site=site,
        compute_time_s=compute_time_s,
        bytes_sent=bytes_sent,
        bytes_received=bytes_received,
        success=success,
        error=error,
    )


class MetricsTimer:
    """Context manager for timing computations.

    Usage:
        with MetricsTimer("neutronics", "run_transport", "sophia") as timer:
            result = do_computation()
            timer.set_data_sizes(bytes_sent=1024, bytes_received=2048)
    """

    def __init__(self, agent: str, operation: str, site: str):
        self.agent = agent
        self.operation = operation
        self.site = site
        self.bytes_sent = 0
        self.bytes_received = 0
        self.success = True
        self.error = None
        self._start_time = None

    def __enter__(self):
        self._start_time = time.time()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        compute_time = time.time() - self._start_time

        if exc_type is not None:
            self.success = False
            self.error = str(exc_val)

        record_computation(
            agent=self.agent,
            operation=self.operation,
            site=self.site,
            compute_time_s=compute_time,
            bytes_sent=self.bytes_sent,
            bytes_received=self.bytes_received,
            success=self.success,
            error=self.error,
        )

        return False  # Don't suppress exceptions

    def set_data_sizes(self, bytes_sent: int = 0, bytes_received: int = 0) -> None:
        """Set the data transfer sizes."""
        self.bytes_sent = bytes_sent
        self.bytes_received = bytes_received
