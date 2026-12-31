import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from token_bucket_cost_circuit_breaker import (
    BudgetConfig,
    CircuitBreakerError,
    CostCircuitBreaker,
    evaluate_usage_stream,
)
from token_bucket_cost_circuit_breaker.cli import main


class TestTokenBucketCostCircuitBreaker(unittest.TestCase):
    def test_soft_warning_then_hard_session_trip(self):
        cfg = BudgetConfig(max_session_usd=1.00, max_agent_usd=1.00, soft_warning_ratio=0.80)
        brk = CostCircuitBreaker(cfg)
        d1 = brk.record_usage("a1", 1000, 500, 0.85, now=0.0)
        self.assertTrue(d1.allowed)
        self.assertEqual(d1.state, "WARN")
        self.assertTrue(len(d1.warnings) >= 1)

        d2 = brk.record_usage("a1", 1000, 500, 0.25, now=1.0)
        self.assertFalse(d2.allowed)
        self.assertEqual(d2.state, "TRIPPED_BUDGET")

    def test_per_agent_cap_trips_before_session_cap(self):
        cfg = BudgetConfig(max_session_usd=5.0, max_agent_usd=0.50)
        brk = CostCircuitBreaker(cfg)
        self.assertTrue(brk.record_usage("worker_1", 100, 100, 0.40, now=0.0).allowed)
        d2 = brk.record_usage("worker_1", 100, 100, 0.20, now=1.0)
        self.assertFalse(d2.allowed)
        self.assertEqual(d2.state, "TRIPPED_BUDGET")

    def test_token_bucket_throttles_and_refills(self):
        cfg = BudgetConfig(bucket_capacity_tokens=1000.0, bucket_refill_tokens_per_sec=500.0)
        brk = CostCircuitBreaker(cfg)
        d1 = brk.record_usage("a1", 800, 0, 0.01, now=0.0)
        self.assertTrue(d1.allowed)
        d2 = brk.record_usage("a1", 500, 0, 0.01, now=0.0)
        self.assertFalse(d2.allowed)
        self.assertEqual(d2.state, "THROTTLED")
        d3 = brk.record_usage("a1", 500, 0, 0.01, now=1.0)
        self.assertTrue(d3.allowed)

    def test_runaway_loop_kill_signal(self):
        cfg = BudgetConfig(loop_window_calls=5, loop_repeat_threshold=3)
        brk = CostCircuitBreaker(cfg)
        self.assertEqual(brk.record_usage("a1", 100, 50, 0.01, "tool:x", now=0.0).state, "ALLOW")
        self.assertEqual(brk.record_usage("a1", 100, 50, 0.01, "tool:x", now=1.0).state, "ALLOW")
        d3 = brk.record_usage("a1", 100, 50, 0.01, "tool:x", now=2.0)
        self.assertFalse(d3.allowed)
        self.assertEqual(d3.state, "KILL_LOOP")

    def test_invalid_config_and_usage_raise(self):
        with self.assertRaises(CircuitBreakerError):
            BudgetConfig(soft_warning_ratio=1.2)
        brk = CostCircuitBreaker()
        with self.assertRaises(CircuitBreakerError):
            brk.record_usage("a1", -1, 0, 0.0)

    def test_evaluate_stream_and_cli(self):
        decisions = evaluate_usage_stream([
            {"agent_id": "a1", "input_tokens": 500, "output_tokens": 100, "cost_usd": 0.02}
        ])
        self.assertEqual(len(decisions), 1)
        self.assertTrue(decisions[0].allowed)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--demo", "--json"])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out[-1]["state"], "KILL_LOOP")

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "events.json"
            p.write_text(json.dumps({
                "config": {"max_session_usd": 2.0},
                "events": [{"agent_id": "x", "input_tokens": 100, "output_tokens": 50, "cost_usd": 0.01}],
            }), encoding="utf-8")
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = main(["--input", str(p), "--json"])
            self.assertEqual(rc2, 0)
            self.assertTrue(json.loads(buf2.getvalue())[0]["allowed"])


if __name__ == "__main__":
    unittest.main()
