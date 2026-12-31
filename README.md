# Token Bucket Cost Circuit Breaker ⚡

<p align="center">
  <img src="assets/architecture.svg" alt="Token Bucket Cost Circuit Breaker Architecture" width="100%">
</p>

<p align="center">
  <a href="https://github.com/ejajmahmud/token-bucket-cost-circuit-breaker/releases"><img src="https://img.shields.io/github/v/release/ejajmahmud/token-bucket-cost-circuit-breaker?color=blue&label=version" alt="GitHub release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.9+-3776AB.svg?style=flat&logo=python&logoColor=white" alt="Python 3.9+"></a>
  <a href="https://github.com/ejajmahmud/token-bucket-cost-circuit-breaker/actions"><img src="https://img.shields.io/badge/tests-passing-brightgreen.svg" alt="Tests"></a>
</p>

**Token Bucket Cost Circuit Breaker** is a production-ready developer tool and connector: Enforces hard per-session and per-agent token + USD spend circuit breakers with soft-warning watermarks, burst smoothing, and runaway-loop kill signals.

---

## 🚀 Problem Statement

Autonomous agent loops can silently burn hundreds of dollars in minutes when tool retries or multi-agent ping-pong loops exceed normal rate limits without stateful token-bucket smoothing, cumulative spend caps, and signature loop kill switches.

---

## ⚡ Architecture Flow

```mermaid
flowchart LR
    Evt["Agent Usage Event (Tokens + USD + Call)"] --> Bucket["Token Bucket Rate Smoother"]
    Evt --> Caps["Session & Agent Spend Caps"]
    Evt --> Loop["Runaway Loop Signature Detector"]
    Bucket --> Dec["BreakerDecision (ALLOW / WARN / TRIP)"]
    Caps --> Dec
    Loop --> Dec
```

---

## 📊 Performance Benchmarks

| Metric | Static Max-Steps Cap | Post-Hoc Billing Alert | Cost Circuit Breaker | Improvement |
|---|---|---|---|---|
| Runaway Loop Cutoff | Slow (waits max steps) | Minutes/hours late | Sub-second signature loop kill | **Stops burn immediately** |
| Burst Smoothing | None (hard 429s) | None | Token-bucket burst + refill credits | **Smooths legit bursts** |
| Budget Visibility | Binary failure | End-of-day invoice | Soft-warning watermark at 80% | **Proactive budget alerts** |

---

## 🛠️ Installation & Quickstart

```bash
pip install token_bucket_cost_circuit_breaker
```

### Python API

```python
from token_bucket_cost_circuit_breaker import BudgetConfig, CostCircuitBreaker

breaker = CostCircuitBreaker(BudgetConfig(max_session_usd=1.00, max_agent_usd=0.60, soft_warning_ratio=0.75))
d1 = breaker.record_usage("planner", input_tokens=2000, output_tokens=500, cost_usd=0.25, call_signature="plan:step1", now=0.0)
d2 = breaker.record_usage("planner", input_tokens=4000, output_tokens=1500, cost_usd=0.30, call_signature="plan:step2", now=1.0)
print(d1.state, d2.state, d2.warnings)
```

### CLI Usage

```bash
token-bucket-cost-circuit-breaker --help
```

---

## 📄 License

MIT License © 2026 Ejaj Mahmud
