"""
Record what normal agent work looks like, for training UEBA Layer B.

Runs the real Master graph for every demo vehicle (and the post-service
feedback graph wherever a booking came out of it) with the real tool registry
and the real guard, and writes down every tool call each agent made: which
tool, how big its arguments were, which vehicle and customer it touched, and
what the guard decided. Nothing else (no argument values, no names, no
phone numbers) is kept.

    cd backend && python scripts/capture_agent_runs.py

Needs the seeded demo database (see docs/running.md). It books service slots
and writes predictions as a real run does, so use a demo database, not one
with data you care about. The output, ml/train/agent_runs.json, is committed:
train_ueba_baseline.py reads it, so training needs no database.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.tools import core  # noqa: E402,F401 — importing registers every tool
from app.ueba import baseline, guard, sequence  # noqa: E402
from app.ueba.policy import engine  # noqa: E402

OUT = ROOT / "ml" / "train" / "agent_runs.json"

VINS = [
    "MH12AB1001", "MH12AB1002", "DL8CA1003", "UP16CD1004", "GJ01EF1005",
    "KA03GH1006", "MH14IJ1007", "TS09KL1008", "RJ14MN1009", "TN09ZZ1010",
]


def _reset() -> None:
    guard.install()
    engine.reload()
    engine.limiter.reset()
    engine.scope.quarantined.clear()
    baseline.reset()
    sequence.reset()


async def main() -> None:
    from app.graph.master import run_fleet_graph, run_feedback_graph  # noqa: PLC0415

    calls: list[dict] = []
    real_record = baseline.record

    def spy(spec, args, ctx, decision: str = "ALLOW") -> None:
        real_record(spec, args, ctx, decision)
        a = args.model_dump() if hasattr(args, "model_dump") else dict(args)
        calls.append({
            "t": time.perf_counter(),
            "run_id": ctx.run_id,
            "agent": ctx.agent_id,
            "tool": spec.name,
            "bytes": len(str(a)),
            "vin": a.get("vin") or getattr(ctx, "vin", None),
            "customer": a.get("customer_id") or getattr(ctx, "customer_id", None),
            "decision": decision,
        })

    baseline.record = spy
    runs: list[dict] = []
    try:
        for vin in VINS:
            for kind in ("fleet", "feedback"):
                _reset()
                calls.clear()
                if kind == "fleet":
                    state = await run_fleet_graph(vin, "manual")
                    booking = state.get("booking") or {}
                else:
                    if not booking.get("appointment_id"):
                        continue
                    state = await run_feedback_graph(vin, booking, state.get("diagnosis"))
                if not calls:
                    continue
                t0 = calls[0]["t"]
                customers = {c["customer"] for c in calls if c["customer"]}
                runs.append({
                    "kind": kind,
                    "outcome": state.get("service_status"),
                    "calls": [{
                        "dt": round(c["t"] - t0, 3),
                        "agent": c["agent"],
                        "tool": c["tool"],
                        "bytes": c["bytes"],
                        # The run's own vehicle and customer, or someone else's.
                        "vin": None if not c["vin"] else ("self" if c["vin"] == vin else "other"),
                        "customer": None if not c["customer"] else (
                            "self" if len(customers) == 1 else "other"),
                        "decision": c["decision"],
                    } for c in calls],
                })
                print(f"{vin} {kind:8} {len(calls):3} calls  outcome={state.get('service_status')}")
    finally:
        baseline.record = real_record

    OUT.write_text(json.dumps({
        "about": "Tool calls made by real agent runs over the demo fleet. "
                 "Written by backend/scripts/capture_agent_runs.py; read by "
                 "ml/train/train_ueba_baseline.py. No argument values are kept.",
        "runs": runs,
    }, indent=1) + "\n")
    print(f"wrote {len(runs)} runs to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    asyncio.run(main())
