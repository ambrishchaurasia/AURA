"""Offline tests for /api/execute step details, data fallback, and multi-turn clarification."""
import importlib
import sys
import types

import pytest

pytest.importorskip("flask")
pytest.importorskip("flask_cors")

TOKEN = "test-token"
HEADERS = {"X-AURA-Token": TOKEN}


@pytest.fixture
def api_env(monkeypatch):
    """Load automation.api with controllable fake planner and fake agents."""
    state = types.SimpleNamespace(planned=[], calls=[], plans={})

    class FakePlanner:
        def plan(self, prompt):
            state.planned.append(prompt)
            return state.plans.get(prompt, {"actions": [], "message": "ok"})

    class FakeAgent:
        def __init__(self, name, handler):
            self.name = name
            self.handler = handler

        def execute(self, action, params):
            state.calls.append((self.name, action, dict(params or {})))
            return self.handler(action, params or {})

    agents = {}

    def register(name, handler):
        agents[name] = FakeAgent(name, handler)

    monkeypatch.setitem(
        sys.modules,
        "automation.core.llm_orchestrator",
        types.SimpleNamespace(LLMOrchestrator=FakePlanner),
    )
    monkeypatch.setitem(
        sys.modules,
        "automation.core.registry",
        types.SimpleNamespace(registry=types.SimpleNamespace(get_agent=lambda name: agents.get(name))),
    )
    monkeypatch.setenv("AURA_API_TOKEN", TOKEN)
    monkeypatch.setenv("AURA_ALLOWED_ORIGINS", "http://localhost:5173")
    monkeypatch.delitem(sys.modules, "automation.api", raising=False)
    module = importlib.import_module("automation.api")
    yield types.SimpleNamespace(
        client=module.app.test_client(),
        state=state,
        register=register,
    )
    sys.modules.pop("automation.api", None)


def test_step_data_fallback_populates_details_and_preserves_data(api_env):
    api_env.register(
        "settings",
        lambda action, params: {
            "status": "success",
            "details": "",
            "data": {"networks": ["CampusWiFi", "Lab5G"]},
            "duration_ms": 12,
        },
    )
    api_env.state.plans["list wifi"] = {
        "message": "Listing networks.",
        "actions": [{"agent": "settings", "action": "list_wifi_networks", "params": {}}],
    }

    res = api_env.client.post("/api/execute", json={"prompt": "list wifi"}, headers=HEADERS)
    assert res.status_code == 200
    body = res.get_json()
    assert body["status"] == "COMPLETED"
    assert "CampusWiFi" in body["steps"][0]["details"]
    assert body["steps"][0]["data"] == {"networks": ["CampusWiFi", "Lab5G"]}


def test_explorer_clarification_pauses_and_resumes_on_numeric_reply(api_env):
    options = [
        {"index": 1, "name": "resume_v1.pdf", "path": r"C:\Docs\resume_v1.pdf", "folder": "Docs"},
        {"index": 2, "name": "resume_v2.pdf", "path": r"C:\Docs\resume_v2.pdf", "folder": "Docs"},
    ]

    def explorer_handler(action, params):
        if action == "open_item" and params.get("filename") == "resume pdf":
            return {
                "status": "needs_clarification",
                "details": "I found 2 matches for 'resume pdf': 1, resume_v1.pdf, or 2, resume_v2.pdf. Which one should I open?",
                "data": {"needs_clarification": True, "options": options},
                "duration_ms": 20,
            }
        return {
            "status": "success",
            "details": f"Opened '{params.get('filename')}'",
            "data": {"opened": {"path": params.get("filename")}},
            "duration_ms": 15,
        }

    api_env.register("explorer", explorer_handler)
    api_env.state.plans["open resume pdf"] = {
        "message": "Opening resume.pdf.",
        "actions": [
            {"agent": "explorer", "action": "open_item", "params": {"filename": "resume pdf"}},
            {"agent": "explorer", "action": "copy_path", "params": {"target": "{{step_1.details}}"}},
        ],
    }

    # First call pauses at step 1 and does not execute step 2 yet
    first = api_env.client.post("/api/execute", json={"prompt": "open resume pdf"}, headers=HEADERS)
    assert first.status_code == 200
    b1 = first.get_json()
    assert b1["status"] == "NEEDS_CLARIFICATION"
    assert "Which one should I open?" in b1["message"]
    assert b1["clarification"]["options"] == options
    assert len(api_env.state.calls) == 1

    # Invalid short reply ("3") re-asks without calling planner
    bad = api_env.client.post("/api/execute", json={"prompt": "3"}, headers=HEADERS)
    assert bad.status_code == 200
    b_bad = bad.get_json()
    assert b_bad["status"] == "NEEDS_CLARIFICATION"
    assert len(api_env.state.planned) == 1

    # Valid reply ("2") opens option 2 and executes remaining step 2
    second = api_env.client.post("/api/execute", json={"prompt": "2"}, headers=HEADERS)
    assert second.status_code == 200
    b2 = second.get_json()
    assert b2["status"] == "COMPLETED"
    assert len(api_env.state.planned) == 1
    assert api_env.state.calls[1] == ("explorer", "open_item", {"filename": r"C:\Docs\resume_v2.pdf"})
    assert api_env.state.calls[2] == ("explorer", "copy_path", {"target": r"Opened 'C:\Docs\resume_v2.pdf'"})


def test_clarification_cancel_clears_pending_state(api_env):
    options = [
        {"index": 1, "name": "a.pdf", "path": r"C:\Docs\a.pdf", "folder": "Docs"},
        {"index": 2, "name": "b.pdf", "path": r"C:\Docs\b.pdf", "folder": "Docs"},
    ]
    api_env.register(
        "explorer",
        lambda action, params: {
            "status": "needs_clarification",
            "details": "Which file?",
            "data": {"needs_clarification": True, "options": options},
            "duration_ms": 5,
        },
    )
    api_env.state.plans["open file"] = {
        "message": "Opening.",
        "actions": [{"agent": "explorer", "action": "open_item", "params": {"filename": "file"}}],
    }

    r1 = api_env.client.post("/api/execute", json={"prompt": "open file"}, headers=HEADERS)
    assert r1.get_json()["status"] == "NEEDS_CLARIFICATION"

    r2 = api_env.client.post("/api/execute", json={"prompt": "cancel"}, headers=HEADERS)
    assert r2.status_code == 200
    assert r2.get_json()["status"] == "CANCELLED"
    assert len(api_env.state.calls) == 1


def test_notepad_clarification_uses_option_action_and_params(api_env):
    def notepad_handler(action, params):
        if action == "type" and not params.get("target"):
            return {
                "status": "needs_clarification",
                "details": "Notepad is already open. Existing or new tab?",
                "data": {
                    "needs_clarification": True,
                    "options": [
                        {"index": 1, "name": "Existing", "folder": "existing", "action": "type", "params": {"text": "hi", "target": "existing"}},
                        {"index": 2, "name": "New tab", "folder": "new tab", "action": "type", "params": {"text": "hi", "target": "new"}},
                    ],
                },
                "duration_ms": 5,
            }
        return {"status": "success", "details": f"{action} ok", "duration_ms": 5}

    api_env.register("notepad", notepad_handler)
    api_env.state.plans["write hi"] = {
        "message": "Writing.",
        "actions": [
            {"agent": "notepad", "action": "type", "params": {"text": "hi"}},
            {"agent": "notepad", "action": "save_as", "params": {"filename": "hi.txt"}},
        ],
    }

    r1 = api_env.client.post("/api/execute", json={"prompt": "write hi"}, headers=HEADERS)
    assert r1.get_json()["status"] == "NEEDS_CLARIFICATION"

    r2 = api_env.client.post("/api/execute", json={"prompt": "2"}, headers=HEADERS)
    b2 = r2.get_json()
    assert b2["status"] == "COMPLETED"
    assert api_env.state.calls[1] == ("notepad", "type", {"text": "hi", "target": "new"})
    assert api_env.state.calls[2] == ("notepad", "save_as", {"filename": "hi.txt"})


def test_new_multiword_command_overrides_pending_clarification(api_env):
    options = [
        {"index": 1, "name": "a.pdf", "path": r"C:\Docs\a.pdf", "folder": "Docs"},
        {"index": 2, "name": "b.pdf", "path": r"C:\Docs\b.pdf", "folder": "Docs"},
    ]
    api_env.register(
        "explorer",
        lambda action, params: (
            {
                "status": "needs_clarification",
                "details": "Which?",
                "data": {"needs_clarification": True, "options": options},
                "duration_ms": 5,
            }
            if action == "open_item"
            else {"status": "success", "details": "Folder Documents: 5 items.", "duration_ms": 5}
        ),
    )
    api_env.state.plans["open file"] = {
        "message": "Opening.",
        "actions": [{"agent": "explorer", "action": "open_item", "params": {"filename": "file"}}],
    }
    api_env.state.plans["give info on documents"] = {
        "message": "Getting info.",
        "actions": [{"agent": "explorer", "action": "get_info", "params": {"path": "Documents"}}],
    }

    r1 = api_env.client.post("/api/execute", json={"prompt": "open file"}, headers=HEADERS)
    assert r1.get_json()["status"] == "NEEDS_CLARIFICATION"

    r2 = api_env.client.post("/api/execute", json={"prompt": "give info on documents"}, headers=HEADERS)
    b2 = r2.get_json()
    assert b2["status"] == "COMPLETED"
    assert b2["steps"][0]["details"] == "Folder Documents: 5 items."
