"""CLI entrypoint for token-bucket-cost-circuit-breaker."""
import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .core import BudgetConfig, CircuitBreakerError, evaluate_usage_stream


def _demo_events() -> List[Dict[str, Any]]:
    return [
        {"agent_id": "researcher", "input_tokens": 5000, "output_tokens": 1000, "cost_usd": 0.15, "call_signature": "search:q1", "timestamp": 0.0},
        {"agent_id": "coder", "input_tokens": 10000, "output_tokens": 4000, "cost_usd": 0.70, "call_signature": "edit:svc.py", "timestamp": 1.0},
        {"agent_id": "coder", "input_tokens": 3000, "output_tokens": 500, "cost_usd": 0.05, "call_signature": "retry:pytest", "timestamp": 2.0},
        {"agent_id": "coder", "input_tokens": 3000, "output_tokens": 500, "cost_usd": 0.05, "call_signature": "retry:pytest", "timestamp": 3.0},
        {"agent_id": "coder", "input_tokens": 3000, "output_tokens": 500, "cost_usd": 0.05, "call_signature": "retry:pytest", "timestamp": 4.0},
    ]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Enforce token-bucket and USD spend circuit breakers.")
    parser.add_argument("--demo", action="store_true", help="Run built-in FinOps circuit breaker demo.")
    parser.add_argument("--input", type=str, help="Path to JSON file with 'config' and 'events'.")
    parser.add_argument("--json", action="store_true", help="Output JSON.")
    args = parser.parse_args(argv)

    if not args.demo and not args.input:
        parser.error("Provide --demo or --input <path>.")

    try:
        if args.demo:
            cfg = BudgetConfig(max_session_usd=1.0, max_agent_usd=0.9, soft_warning_ratio=0.75)
            events = _demo_events()
        else:
            raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
            cfg = BudgetConfig(**raw.get("config", {})) if isinstance(raw, dict) else BudgetConfig()
            events = raw["events"] if isinstance(raw, dict) else raw
        decisions = [d.to_dict() for d in evaluate_usage_stream(events, config=cfg)]
    except (OSError, KeyError, TypeError, json.JSONDecodeError, CircuitBreakerError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(decisions, indent=2))
    else:
        for i, d in enumerate(decisions, start=1):
            print(f"event={i} allowed={d['allowed']} state={d['state']} reason={d['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
