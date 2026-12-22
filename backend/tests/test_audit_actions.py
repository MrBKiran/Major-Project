"""Every action the code records must be one the access log saves.

audit.record() writes only the actions listed in AUDITED, so a call with a new
name would otherwise vanish without anyone noticing.
"""

from __future__ import annotations

import ast
from pathlib import Path

from app.auth import audit

from .auth.helpers import login, make_user

APP = Path(audit.__file__).resolve().parents[1]

# Which positional argument of each helper is the action name.
ACTION_ARG = {"record_principal": 1, "require_vin": 2, "_audit": 0, "AccessEvent": 0}

# Names built at run time, with every value they can take.
BUILT_AT_RUN_TIME = {"service.": ("book", "reschedule", "cancel")}


def _actions(node: ast.expr, where: str) -> list[str]:
    if isinstance(node, ast.Constant):
        return [node.value]
    if isinstance(node, ast.Name) and node.id == "action":
        return []                       # a helper passing its own argument on
    if isinstance(node, ast.JoinedStr) and isinstance(node.values[0], ast.Constant):
        prefix = node.values[0].value
        if prefix in BUILT_AT_RUN_TIME:
            return [prefix + kind for kind in BUILT_AT_RUN_TIME[prefix]]
    raise AssertionError(f"{where}: cannot tell which audit action this records")


def _recorded() -> dict[str, str]:
    """{action: first place it is recorded} across the whole application."""
    found: dict[str, str] = {}
    for path in sorted(APP.rglob("*.py")):
        for call in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(call, ast.Call):
                continue
            name = getattr(call.func, "id", getattr(call.func, "attr", None))
            if name not in ACTION_ARG:
                continue
            node = next((k.value for k in call.keywords if k.arg == "action"), None)
            if node is None and len(call.args) > ACTION_ARG[name]:
                node = call.args[ACTION_ARG[name]]
            if node is None:
                continue
            where = f"{path.relative_to(APP)}:{call.lineno}"
            for action in _actions(node, where):
                found.setdefault(action, where)
    return found


def test_every_recorded_action_is_saved():
    recorded = _recorded()
    assert {"auth.login", "service.book", "car.screen"} <= set(recorded), "the scan missed calls"
    dropped = {a: where for a, where in recorded.items() if a not in audit.AUDITED}
    assert not dropped, f"recorded but never saved: {dropped}"


def test_a_token_refresh_reaches_the_log(client):
    user = make_user()
    assert login(client, user["email"], user["password"]).status_code == 200
    assert client.post("/api/auth/refresh").status_code == 200
    actions = [row["action"] for row in audit.tail(limit=20, subject=user["email"])]
    assert "auth.token_refreshed" in actions


def test_an_unlisted_action_is_reported_not_swallowed(caplog):
    audit.record(audit.AccessEvent(action="nobody.listed_this", principal_id=None, org_id=None,
                                   role=None, subject=None, outcome="allowed"))
    assert "nobody.listed_this" in caplog.text
