"""Checks on the workflow definitions and deployment files that cannot be run without Azure."""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_FILES = sorted((ROOT / "workflows").glob("*.json"))


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def all_actions(actions):
    for name, action in actions.items():
        yield name, action
        yield from all_actions(action.get("actions", {}))
        yield from all_actions(action.get("else", {}).get("actions", {}))


def action_groups(actions):
    yield actions
    for action in actions.values():
        if "actions" in action:
            yield from action_groups(action["actions"])
        if "else" in action:
            yield from action_groups(action["else"].get("actions", {}))


@pytest.mark.parametrize("path", WORKFLOW_FILES, ids=lambda p: p.name)
def test_run_after_points_to_an_existing_sibling_action(path):
    definition = load(path)
    for group in action_groups(definition["actions"]):
        for name, action in group.items():
            for target in action.get("runAfter", {}):
                assert target in group, f"{name} runs after unknown action {target}"


@pytest.mark.parametrize("path", WORKFLOW_FILES, ids=lambda p: p.name)
def test_http_actions_retry_and_hide_the_function_key(path):
    definition = load(path)
    http_actions = [(n, a) for n, a in all_actions(definition["actions"]) if a["type"] == "Http"]
    assert http_actions
    for name, action in http_actions:
        assert action["inputs"]["retryPolicy"]["type"] == "exponential", name
        assert action["inputs"]["headers"]["x-functions-key"] == "@parameters('functionKey')", name
        assert "inputs" in action["runtimeConfiguration"]["secureData"]["properties"], name


@pytest.mark.parametrize("path", WORKFLOW_FILES, ids=lambda p: p.name)
def test_request_trigger_with_a_response_action_has_no_concurrency_limit(path):
    definition = load(path)
    has_response = any(a["type"] == "Response" for _, a in all_actions(definition["actions"]))
    for trigger in definition["triggers"].values():
        if trigger["type"] == "Request" and has_response:
            assert "concurrency" not in trigger.get("runtimeConfiguration", {})


@pytest.mark.parametrize("path", WORKFLOW_FILES, ids=lambda p: p.name)
def test_workflow_expressions_do_not_call_functions_without_required_arguments(path):
    text = path.read_text(encoding="utf-8")
    assert "createArray()" not in text


def test_registration_workflow_acknowledges_storage_events_before_processing():
    definition = load(ROOT / "workflows" / "la-registration.json")
    check = definition["actions"]["CheckSubscriptionValidation"]
    acknowledge = check["else"]["actions"]["AcknowledgeEvent"]
    assert acknowledge["type"] == "Response"
    assert acknowledge["inputs"]["statusCode"] == 200
    assert acknowledge["runAfter"] == {}
    assert definition["actions"]["MainProcessing"]["runAfter"] == {"CheckSubscriptionValidation": ["Succeeded"]}


def test_registration_workflow_has_the_required_building_blocks():
    actions = dict(all_actions(load(ROOT / "workflows" / "la-registration.json")["actions"]))
    types = {a["type"] for a in actions.values()}
    assert {"If", "Foreach", "Scope", "Terminate", "Http"} <= types
    parallel = [actions[n]["runAfter"] for n in ("CheckStudent", "GetAcademicHistory", "GetCurrentEnrollments")]
    assert parallel[0] == parallel[1] == parallel[2]
    assert "Failed" in actions["FailRun"]["runAfter"]["HandleFailure"]


def sql_connection_strings():
    found = []
    for relative, pattern in (("infra/main.bicep", r"'(Server=[^']+)'"), ("scripts/deploy.ps1", r'"(Server=[^"]+)"')):
        text = (ROOT / relative).read_text(encoding="utf-8")
        found.extend((relative, match) for match in re.findall(pattern, text))
    return found


def test_sql_connection_strings_only_use_keywords_the_driver_accepts():
    constants = pytest.importorskip("mssql_python.constants")
    allowed = getattr(constants, "_ALLOWED_CONNECTION_STRING_PARAMS", None)
    if allowed is None:
        pytest.skip("this mssql-python version does not expose its keyword list")
    strings = sql_connection_strings()
    assert len(strings) >= 2
    for relative, value in strings:
        for part in value.split(";"):
            keyword = part.split("=", 1)[0].strip().lower()
            assert keyword in allowed, f"{relative}: unsupported keyword {keyword!r}"
