"""Stateful token-bucket rate limiter, spend cap, and runaway-loop circuit breaker."""
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Deque, Dict, List, Optional, Sequence, Tuple


class CircuitBreakerError(ValueError):
    """Raised when circuit breaker configuration or usage events are invalid."""


@dataclass(frozen=True)
class BudgetConfig:
    """Thresholds and token-bucket parameters for session and per-agent FinOps control."""

    max_session_tokens: int = 200_000
    max_session_usd: float = 5.0
    max_agent_tokens: int = 100_000
    max_agent_usd: float = 2.5
    soft_warning_ratio: float = 0.80
    bucket_capacity_tokens: float = 40_000.0
    bucket_refill_tokens_per_sec: float = 5_000.0
    loop_window_calls: int = 6
    loop_repeat_threshold: int = 3

    def __post_init__(self) -> None:
        if self.max_session_tokens <= 0 or self.max_agent_tokens <= 0:
            raise CircuitBreakerError("Token caps must be positive.")
        if self.max_session_usd <= 0 or self.max_agent_usd <= 0:
            raise CircuitBreakerError("USD caps must be positive.")
        if not 0.0 < self.soft_warning_ratio < 1.0:
            raise CircuitBreakerError("soft_warning_ratio must be in (0, 1).")
        if self.bucket_capacity_tokens <= 0 or self.bucket_refill_tokens_per_sec < 0:
            raise CircuitBreakerError("Invalid token bucket capacity or refill rate.")
        if self.loop_window_calls < 2 or self.loop_repeat_threshold < 2:
            raise CircuitBreakerError("Loop detection window and threshold must be >= 2.")


@dataclass(frozen=True)
class UsageEvent:
    """Single LLM or tool usage event submitted to the circuit breaker."""

    agent_id: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    call_signature: str = ""
    timestamp: Optional[float] = None

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "UsageEvent":
        if not isinstance(raw, dict):
            raise CircuitBreakerError("UsageEvent must be a dict.")
        agent_id = str(raw.get("agent_id") or "").strip()
        if not agent_id:
            raise CircuitBreakerError("UsageEvent missing 'agent_id'.")
        in_tok = int(raw.get("input_tokens", 0))
        out_tok = int(raw.get("output_tokens", 0))
        cost = float(raw.get("cost_usd", 0.0))
        if in_tok < 0 or out_tok < 0 or cost < 0:
            raise CircuitBreakerError("UsageEvent tokens and cost_usd must be non-negative.")
        ts = raw.get("timestamp")
        return cls(
            agent_id=agent_id,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=cost,
            call_signature=str(raw.get("call_signature") or ""),
            timestamp=float(ts) if ts is not None else None,
        )


@dataclass(frozen=True)
class BucketSnapshot:
    """Current cumulative session/agent spend and bucket credit telemetry."""

    session_tokens: int
    session_usd: float
    agent_tokens: int
    agent_usd: float
    bucket_remaining_tokens: float


@dataclass(frozen=True)
class BreakerDecision:
    """Decision returned after evaluating a usage event."""

    allowed: bool
    state: str  # "ALLOW", "WARN", "THROTTLED", "TRIPPED_BUDGET", "KILL_LOOP"
    reason: str
    warnings: Tuple[str, ...]
    snapshot: BucketSnapshot

    def to_dict(self) -> Dict[str, Any]:
        return {
            "allowed": self.allowed,
            "state": self.state,
            "reason": self.reason,
            "warnings": list(self.warnings),
            "snapshot": {
                "session_tokens": self.snapshot.session_tokens,
                "session_usd": round(self.snapshot.session_usd, 6),
                "agent_tokens": self.snapshot.agent_tokens,
                "agent_usd": round(self.snapshot.agent_usd, 6),
                "bucket_remaining_tokens": round(self.snapshot.bucket_remaining_tokens, 2),
            },
        }


class CostCircuitBreaker:
    """Enforces token-bucket smoothing, soft warnings, hard caps, and loop kill switches."""

    def __init__(self, config: Optional[BudgetConfig] = None) -> None:
        self.config = config or BudgetConfig()
        self._session_tokens = 0
        self._session_usd = 0.0
        self._agent_tokens: Dict[str, int] = {}
        self._agent_usd: Dict[str, float] = {}
        self._bucket_tokens = float(self.config.bucket_capacity_tokens)
        self._last_refill_ts: Optional[float] = None
        self._recent_sigs: Dict[str, Deque[str]] = {}
        self._tripped = False
        self._trip_reason = ""

    def reset_trip(self) -> None:
        """Reset hard trip state after operator intervention."""
        self._tripped = False
        self._trip_reason = ""

    def _refill(self, now: float) -> None:
        if self._last_refill_ts is None:
            self._last_refill_ts = now
            return
        elapsed = max(0.0, now - self._last_refill_ts)
        self._last_refill_ts = now
        self._bucket_tokens = min(
            float(self.config.bucket_capacity_tokens),
            self._bucket_tokens + elapsed * self.config.bucket_refill_tokens_per_sec,
        )

    def record_usage(
        self,
        agent_id: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        call_signature: str = "",
        now: Optional[float] = None,
    ) -> BreakerDecision:
        """Evaluate and record one usage event against active circuit breaker limits."""
        if not agent_id or not agent_id.strip():
            raise CircuitBreakerError("agent_id must be non-empty.")
        if input_tokens < 0 or output_tokens < 0 or cost_usd < 0:
            raise CircuitBreakerError("Token counts and cost_usd must be non-negative.")

        ts = time.monotonic() if now is None else float(now)
        self._refill(ts)
        total_tok = input_tokens + output_tokens

        cur_agent_tok = self._agent_tokens.get(agent_id, 0)
        cur_agent_usd = self._agent_usd.get(agent_id, 0.0)

        def _snap() -> BucketSnapshot:
            return BucketSnapshot(
                session_tokens=self._session_tokens,
                session_usd=self._session_usd,
                agent_tokens=self._agent_tokens.get(agent_id, 0),
                agent_usd=self._agent_usd.get(agent_id, 0.0),
                bucket_remaining_tokens=self._bucket_tokens,
            )

        if self._tripped:
            return BreakerDecision(
                allowed=False,
                state="TRIPPED_BUDGET",
                reason=f"Circuit already open: {self._trip_reason}",
                warnings=(),
                snapshot=_snap(),
            )

        # 1. Runaway loop signature check
        if call_signature:
            window = self._recent_sigs.setdefault(agent_id, deque(maxlen=self.config.loop_window_calls))
            window.append(call_signature)
            repeats = sum(1 for sig in window if sig == call_signature)
            if repeats >= self.config.loop_repeat_threshold:
                self._tripped = True
                self._trip_reason = f"Runaway loop detected for agent '{agent_id}' ({repeats}x '{call_signature}')."
                return BreakerDecision(
                    allowed=False,
                    state="KILL_LOOP",
                    reason=self._trip_reason,
                    warnings=(),
                    snapshot=_snap(),
                )

        # 2. Hard session & per-agent budget checks
        next_sess_tok = self._session_tokens + total_tok
        next_sess_usd = self._session_usd + cost_usd
        next_agent_tok = cur_agent_tok + total_tok
        next_agent_usd = cur_agent_usd + cost_usd

        if next_sess_tok > self.config.max_session_tokens or next_sess_usd > self.config.max_session_usd:
            self._tripped = True
            self._trip_reason = "Session token or USD hard cap exceeded."
            return BreakerDecision(
                allowed=False,
                state="TRIPPED_BUDGET",
                reason=self._trip_reason,
                warnings=(),
                snapshot=_snap(),
            )

        if next_agent_tok > self.config.max_agent_tokens or next_agent_usd > self.config.max_agent_usd:
            self._tripped = True
            self._trip_reason = f"Agent '{agent_id}' token or USD hard cap exceeded."
            return BreakerDecision(
                allowed=False,
                state="TRIPPED_BUDGET",
                reason=self._trip_reason,
                warnings=(),
                snapshot=_snap(),
            )

        # 3. Token bucket rate smoothing check (does not permanently trip circuit)
        if total_tok > self._bucket_tokens:
            return BreakerDecision(
                allowed=False,
                state="THROTTLED",
                reason=f"Token bucket exhausted ({total_tok} needed, {self._bucket_tokens:.1f} available).",
                warnings=(),
                snapshot=_snap(),
            )

        # Commit usage
        self._bucket_tokens -= total_tok
        self._session_tokens = next_sess_tok
        self._session_usd = next_sess_usd
        self._agent_tokens[agent_id] = next_agent_tok
        self._agent_usd[agent_id] = next_agent_usd

        # 4. Soft warning watermark checks
        warnings: List[str] = []
        warn = self.config.soft_warning_ratio
        if next_sess_usd >= self.config.max_session_usd * warn:
            warnings.append(f"Session USD at {next_sess_usd / self.config.max_session_usd:.0%} of cap.")
        if next_sess_tok >= self.config.max_session_tokens * warn:
            warnings.append(f"Session tokens at {next_sess_tok / self.config.max_session_tokens:.0%} of cap.")
        if next_agent_usd >= self.config.max_agent_usd * warn:
            warnings.append(f"Agent '{agent_id}' USD at {next_agent_usd / self.config.max_agent_usd:.0%} of cap.")

        state = "WARN" if warnings else "ALLOW"
        reason = "; ".join(warnings) if warnings else "Within budget and rate limits."
        return BreakerDecision(
            allowed=True,
            state=state,
            reason=reason,
            warnings=tuple(warnings),
            snapshot=_snap(),
        )


def evaluate_usage_stream(
    events: Sequence[Dict[str, Any]],
    config: Optional[BudgetConfig] = None,
) -> List[BreakerDecision]:
    """Evaluate a sequence of usage event dicts against a CostCircuitBreaker."""
    if not isinstance(events, Sequence) or isinstance(events, (str, bytes)):
        raise CircuitBreakerError("events must be a sequence of usage dicts.")
    breaker = CostCircuitBreaker(config=config)
    decisions: List[BreakerDecision] = []
    for idx, raw in enumerate(events):
        ev = UsageEvent.from_dict(raw)
        ts = float(idx) if ev.timestamp is None else ev.timestamp
        decisions.append(
            breaker.record_usage(
                agent_id=ev.agent_id,
                input_tokens=ev.input_tokens,
                output_tokens=ev.output_tokens,
                cost_usd=ev.cost_usd,
                call_signature=ev.call_signature,
                now=ts,
            )
        )
    return decisions
