"""Offline tests for NotepadAgent (including already-open Win11 Notepad scenarios)."""

from types import SimpleNamespace

from automation.agents import notepad_agent
from automation.core import input_handler, window_manager


def test_notepad_capabilities_include_new_file_and_clear_text():
    caps = notepad_agent.NotepadAgent().get_capabilities()["actions"]
    assert "new_file" in caps
    assert "clear_text" in caps
    assert "filepath" in caps["open"]["parameters"]
    assert "path" in caps["save_as"]["parameters"]


def test_focus_window_restores_minimized_and_set_focus_calls_element_set_focus(monkeypatch):
    import win32gui, win32con

    shown = []
    monkeypatch.setattr(win32gui, "IsIconic", lambda hwnd: hwnd == 101)
    monkeypatch.setattr(win32gui, "ShowWindow", lambda hwnd, cmd: shown.append((hwnd, cmd)) or True)
    monkeypatch.setattr(win32gui, "GetForegroundWindow", lambda: 101)

    assert window_manager.focus_window(101) is True
    assert (101, win32con.SW_RESTORE) in shown

    focused_calls = []

    class FakeEditor:
        element_info = SimpleNamespace(handle=101)

        def set_focus(self):
            focused_calls.append("editor.set_focus")

    assert input_handler.set_focus(FakeEditor()) is True
    assert focused_calls == ["editor.set_focus"]


def test_find_editor_skips_hidden_inactive_tab(monkeypatch):
    hidden_rect = SimpleNamespace(left=0, top=0, right=0, bottom=0)
    visible_rect = SimpleNamespace(left=10, top=50, right=800, bottom=600)

    class FakeEl:
        def __init__(self, rect, visible):
            self.element_info = SimpleNamespace(
                name="Text editor",
                control_type="Document",
                class_name="RichEditD2DPT",
                automation_id="",
                rectangle=rect,
            )
            self._visible = visible

        def is_visible(self):
            return self._visible

    hidden_tab_editor = FakeEl(hidden_rect, False)
    active_tab_editor = FakeEl(visible_rect, True)

    monkeypatch.setattr(
        notepad_agent.element_finder,
        "find_all_elements",
        lambda *a, **kw: [(hidden_tab_editor, 1.0), (active_tab_editor, 1.0)],
    )

    agent = notepad_agent.NotepadAgent()
    editor, tier = agent._find_editor(object())
    assert editor is active_tab_editor
    assert tier == 1


def test_get_window_prefers_foreground_notepad_and_refreshes_hidden_cache(monkeypatch):
    import win32gui

    class FakeWin:
        def __init__(self, hwnd, visible=True):
            self.element_info = SimpleNamespace(handle=hwnd)
            self._visible = visible

        def window_text(self):
            return "notes.txt - Notepad"

        def is_visible(self):
            return self._visible

    fg_win = FakeWin(202, True)
    monkeypatch.setattr(win32gui, "GetForegroundWindow", lambda: 202)
    monkeypatch.setattr(notepad_agent.NotepadAgent, "_is_notepad_hwnd", staticmethod(lambda hwnd: hwnd == 202))

    import pywinauto
    monkeypatch.setattr(
        pywinauto,
        "Desktop",
        lambda backend="uia": SimpleNamespace(window=lambda handle: fg_win),
    )

    agent = notepad_agent.NotepadAgent()
    agent._window = FakeWin(101, False)  # stale cached window
    assert agent.get_window() is fg_win


def test_save_and_save_as_handle_already_open_untitled_and_saved_tabs(tmp_path, monkeypatch):
    agent = notepad_agent.NotepadAgent()
    fake_win = SimpleNamespace(element_info=SimpleNamespace(handle=303))
    fake_editor = SimpleNamespace(element_info=SimpleNamespace(handle=303))

    monkeypatch.setattr(agent, "get_window", lambda: fake_win)
    monkeypatch.setattr(agent, "_find_editor", lambda w: (fake_editor, 1))
    monkeypatch.setattr(notepad_agent.window_manager, "focus_window", lambda w: True)
    monkeypatch.setattr(notepad_agent.input_handler, "set_focus", lambda el: True)
    monkeypatch.setattr(notepad_agent.input_handler, "send_key_sequence", lambda el, keys: True)
    monkeypatch.setattr(notepad_agent.time, "sleep", lambda s: None)

    # 1. Untitled tab pops Save As on Ctrl+S -> save should fail cleanly rather than claiming success
    monkeypatch.setattr(agent, "_find_save_dialog", lambda w=None: 999)
    res_untitled = agent.execute("save", {})
    assert res_untitled["status"] == "failure"
    assert "filename" in res_untitled["details"].lower()

    # 2. _open_save_as_dialog uses Ctrl+Shift+S first (works even on already-saved tabs)
    hotkeys = []
    monkeypatch.setattr(notepad_agent.input_handler, "send_hotkey", lambda *k: hotkeys.append(k) or True)
    monkeypatch.setattr(agent, "_find_save_dialog", lambda w=None: None)
    monkeypatch.setattr(agent, "_wait_for_save_dialog", lambda timeout=1.0: 777 if ("ctrl", "shift", "s") in hotkeys else None)
    dlg = agent._open_save_as_dialog(fake_win)
    assert dlg == 777
    assert ("ctrl", "shift", "s") in hotkeys

    # 3. save_as never silently writes hardcoded text when dialog cannot be opened
    monkeypatch.setattr(agent, "_open_save_as_dialog", lambda w: None)
    missing_file = tmp_path / "should_not_exist.txt"
    res_fail = agent.execute("save_as", {"filename": "should_not_exist.txt", "path": str(tmp_path)})
    assert res_fail["status"] == "failure"
    assert not missing_file.exists()


def test_open_with_file_only_opens_existing_file_and_focuses_window(tmp_path, monkeypatch):
    note = tmp_path / "todo.txt"
    note.write_text("buy milk", encoding="utf-8")

    popens = []
    focused = []
    fake_win = SimpleNamespace(element_info=SimpleNamespace(handle=404))

    import subprocess
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: popens.append(args))
    monkeypatch.setattr(notepad_agent.window_manager, "focus_window", lambda w: focused.append(w) or True)
    monkeypatch.setattr(notepad_agent.time, "sleep", lambda s: None)

    agent = notepad_agent.NotepadAgent()
    monkeypatch.setattr(agent, "get_window", lambda: fake_win)

    res = agent.execute("open", {"filepath": str(note)})
    assert res["status"] == "success"
    assert popens == [["notepad.exe", str(note)]]
    assert agent._current_file_path == str(note)
    assert focused == [fake_win]


def test_already_open_notepad_asks_unless_user_specifies_or_just_opened(monkeypatch):
    typed = []
    new_tabs = []

    class FakeWin:
        element_info = SimpleNamespace(handle=808)

        def window_text(self):
            return "notes.txt - Notepad"

        def is_visible(self):
            return True

    fake_win = FakeWin()
    fake_editor = SimpleNamespace(element_info=SimpleNamespace(handle=808))

    agent = notepad_agent.NotepadAgent()
    monkeypatch.setattr(agent, "get_window", lambda: fake_win)
    monkeypatch.setattr(agent, "_find_editor", lambda w: (fake_editor, 1))
    monkeypatch.setattr(notepad_agent.window_manager, "focus_window", lambda w: True)
    monkeypatch.setattr(notepad_agent.input_handler, "type_text", lambda el, text: typed.append(text) or True)
    monkeypatch.setattr(agent, "_action_new_file", lambda: new_tabs.append(True) or {"status": "success", "action": "new_file", "details": "ok", "duration_ms": 0})

    # 1. Notepad was already open -> type without target asks for clarification and does not type
    res_ask = agent.execute("type", {"text": "buy milk"})
    assert res_ask["status"] == "needs_clarification"
    assert "already open" in res_ask["details"].lower()
    assert len(res_ask["data"]["options"]) == 2
    assert typed == []

    # 2. Specifying target="existing" writes immediately without asking
    res_existing = agent.execute("type", {"text": "buy milk", "target": "existing"})
    assert res_existing["status"] == "success"
    assert typed == ["buy milk"]

    # 3. Specifying target="new" opens a new tab and writes there without asking
    res_new = agent.execute("type", {"text": "fresh note", "target": "new"})
    assert res_new["status"] == "success"
    assert new_tabs == [True]
    assert typed == ["buy milk", "fresh note"]

    # 4. Normal "open" -> "type" sequence skips the prompt once
    res_open = agent.execute("open", {})
    assert res_open["status"] == "success"
    res_type_after_open = agent.execute("type", {"text": "after open"})
    assert res_type_after_open["status"] == "success"
    assert typed[-1] == "after open"


def test_slm_and_planner_handle_already_open_notepad_clarification_and_explicit_target():
    import asyncio
    import json
    from automation.core.planner import SimplePlanner
    from automation.mcp import slm_client

    # 1. SimplePlanner sets target="existing" when user specifies writing in the opened notepad
    planner = SimplePlanner()
    plan_existing = planner.plan("write buy milk in the already opened notepad")
    assert plan_existing == [{"agent": "notepad", "action": "type", "params": {"text": "buy milk", "target": "existing"}}]

    plan_plain = planner.plan("write buy milk")
    assert plan_plain == [{"agent": "notepad", "action": "type", "params": {"text": "buy milk"}}]

    # 2. slm_client clarifies when NotepadAgent returns needs_clarification, and bypasses when user specified opened one
    info = {"notepad": {"actions": notepad_agent.NotepadAgent().get_capabilities()["actions"]}}
    calls = []

    async def call_tool(name, arguments):
        if name == "aura_list_agents":
            return json.dumps({"agents": ["notepad"]})
        if name == "aura_get_agent_info":
            return json.dumps(info["notepad"])
        params = json.loads(arguments["params_json"])
        calls.append((arguments["action_name"], params))
        if not params.get("target"):
            return json.dumps({
                "status": "needs_clarification",
                "action": "type",
                "details": "Notepad is already open. Do you want to write in the already opened Notepad, or open a new tab?",
                "data": {
                    "needs_clarification": True,
                    "options": [
                        {
                            "index": 1,
                            "name": "Yes, write in the already opened Notepad",
                            "folder": "yes yeah yep sure ok okay existing opened open current same this",
                            "action": "type",
                            "params": {"text": params["text"], "target": "existing"},
                        },
                        {
                            "index": 2,
                            "name": "Open a new tab and write there",
                            "folder": "new tab file fresh another",
                            "action": "type",
                            "params": {"text": params["text"], "target": "new"},
                        },
                    ],
                },
            })
        return json.dumps({"status": "success", "action": "type", "details": f"Typed {len(params['text'])} characters"})

    # User didn't specify -> asks -> user answers "yes, write in the opened one"
    replies1 = iter([{"steps": ["write hello"]}, {"choice": "notepad.type"}, {"text": "hello", "target": None}])
    done1 = asyncio.run(slm_client.run(
        "write hello",
        call_tool,
        lambda q, s: next(replies1),
        clarify=lambda q, opts: "yes, write in the opened one",
    ))
    assert calls == [("type", {"text": "hello"}), ("type", {"text": "hello", "target": "existing"})]
    assert done1[-1]["status"] == "success"

    # User explicitly said "in the already opened notepad" -> refines target="existing", does not ask
    calls.clear()
    asked = []
    replies2 = iter([
        {"steps": ["write hello in the already opened notepad"]},
        {"choice": "notepad.type"},
        {"text": "hello", "target": None},
    ])
    done2 = asyncio.run(slm_client.run(
        "write hello in the already opened notepad",
        call_tool,
        lambda q, s: next(replies2),
        clarify=lambda q, opts: asked.append(q) or "yes",
    ))
    assert asked == []
    assert calls == [("type", {"text": "hello", "target": "existing"})]
    assert done2[-1]["status"] == "success"


def test_agent_and_core_debug_logs_never_write_to_stdout(capsys, monkeypatch):
    from automation.core import resolver

    agent = notepad_agent.NotepadAgent()
    fake_win = SimpleNamespace(element_info=SimpleNamespace(handle=999))
    monkeypatch.setattr(notepad_agent.element_finder, "find_element", lambda *a, **kw: None)
    agent._crawl_and_click(fake_win, "missing_button")
    resolver.TieredResolver(None).resolve(fake_win, "missing_button")
    input_handler.send_keys("")
    window_manager.close_window(None)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "[NotepadAgent]" in captured.err
