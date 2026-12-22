"""A run that could not assess a car must leave the car's warning alone.

`predictions.write` replaces everything stored for a VIN, so writing an empty list
is how a repaired car gets its warning cleared. It must not happen when the empty
list means "there was nothing to look at".
"""

from __future__ import annotations

import asyncio

import pytest

from app.graph.nodes import diagnosis
from app.tools.registry import ToolResult

WARNING = {"component": "water_pump", "failure_prob": 0.99, "days_to_failure": 8, "severity": "P2"}


def run_diagnosis(monkeypatch, prediction: ToolResult) -> tuple[dict, list]:
    written: list = []

    async def fake_invoke(agent_id, tool, args, ctx):
        if tool == "ml.predict_component_failure":
            return prediction
        if tool == "predictions.write":
            written.append(args["predictions"])
        return ToolResult(ok=True, data={"records": []})

    monkeypatch.setattr(diagnosis, "invoke", fake_invoke)
    state = asyncio.run(diagnosis.run({"run_id": "run-test", "vin": "MH12AB1001"}))
    return state, written


@pytest.mark.parametrize("prediction", [
    ToolResult(ok=True, data={"predictions": [], "reason": "no telemetry in window"}),
    ToolResult(ok=True, data={"predictions": [], "model": "M2-OBD", "reason": "needs 5 minutes"}),
    ToolResult(ok=True, data={"predictions": [], "error": "models not trained"}),
    ToolResult(ok=False, error="ml.predict_component_failure timed out after 30.0s"),
], ids=["no-readings", "too-little-driving", "not-trained", "tool-failed"])
def test_not_assessed_keeps_the_stored_warning(monkeypatch, prediction):
    state, written = run_diagnosis(monkeypatch, prediction)

    assert written == []
    assert state["diagnosis"]["not_assessed"]
    assert any(e.startswith("Not assessed") for e in state["diagnosis"]["evidence"])
    assert "diagnosis" in state["completed"]


@pytest.mark.parametrize("data, stored", [
    ({"predictions": [], "healthy": True, "p_none": 0.9}, []),
    ({"predictions": [WARNING]}, [WARNING]),
], ids=["healthy-clears", "at-risk-saves"])
def test_an_assessed_car_is_written(monkeypatch, data, stored):
    state, written = run_diagnosis(monkeypatch, ToolResult(ok=True, data=data))

    assert written == [stored]
    assert state["diagnosis"]["not_assessed"] is None
