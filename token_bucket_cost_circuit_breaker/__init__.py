"""Token-bucket FinOps circuit breaker with loop kill signals for AI agents."""
from .core import (
    BreakerDecision,
    BucketSnapshot,
    BudgetConfig,
    CircuitBreakerError,
    CostCircuitBreaker,
    UsageEvent,
    evaluate_usage_stream,
)

__version__ = "0.1.0"
__all__ = [
    "BreakerDecision",
    "BucketSnapshot",
    "BudgetConfig",
    "CircuitBreakerError",
    "CostCircuitBreaker",
    "UsageEvent",
    "evaluate_usage_stream",
]
