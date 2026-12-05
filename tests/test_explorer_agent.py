"""Offline tests for Explorer search, contextual ranking, and routing: run with `python -m pytest tests`."""

import asyncio
import json
import os

from automation.agents import explorer_agent, explorer_search
from automation.core.planner import SimplePlanner
from automation.mcp import slm_client


def test_open_item_is_in_capabilities():
    caps = explorer_agent.ExplorerAgent().get_capabilities()["actions"]
    assert "open_item" in caps
    assert "filename" in caps["open_item"]["parameters"]
    assert "path" in caps["search"]["parameters"]


def test_partial_name_and_movie_context_prefers_reliable_video(tmp_path):
    movies = tmp_path / "Videos" / "Movies"
    movies.mkdir(parents=True)
    # Junk / auxiliary / tiny files that share the same partial prefix
    (movies / "Inception.srt").write_text("subtitles", encoding="utf-8")
    (movies / "Inception.txt").write_text("notes", encoding="utf-8")
    (movies / "Inception.mp4.lnk").write_text("shortcut", encoding="utf-8")
    (movies / "Inception_sample.mp4").write_bytes(b"0" * 1024)
    real_movie = movies / "Inception.2010.1080p.mkv"
    real_movie.write_bytes(b"0" * (20 * 1024 * 1024))

    ranked = explorer_search.search_and_rank("movie incep", folder=str(movies))
    assert ranked
    assert ranked[0].path == str(real_movie)


def test_photo_context_matches_folder_and_image_extension(tmp_path):
    pics = tmp_path / "Pictures"
    goa_dir = pics / "Goa Trip 2025"
    goa_dir.mkdir(parents=True)
    (goa_dir / "itinerary.txt").write_text("day 1", encoding="utf-8")
    (goa_dir / "IMG_1024.tmp").write_bytes(b"tmp")
    photo = goa_dir / "IMG_1024.jpg"
    photo.write_bytes(b"jpegdata")

    ranked = explorer_search.search_and_rank("goa photo", folder=str(pics))
    assert ranked
    assert ranked[0].path == str(photo)


def test_nested_folder_resolution_and_half_filename_open(tmp_path, monkeypatch):
    docs = tmp_path / "Documents"
    sub = docs / "Quarterly Reports"
    sub.mkdir(parents=True)
    target = sub / "Report_Q4_Final.pdf"
    target.write_bytes(b"%PDF-1.4")

    monkeypatch.setattr(explorer_search, "get_known_folders", lambda: {"documents": str(docs), "downloads": str(tmp_path)})
    monkeypatch.setattr(explorer_search, "_query_windows_search_index", lambda *a, **kw: [])
    monkeypatch.setattr(explorer_search, "get_open_explorer_windows", lambda: [])

    opened = []
    shown = []
    monkeypatch.setattr(explorer_agent.os, "startfile", opened.append, raising=False)

    agent = explorer_agent.ExplorerAgent()
    monkeypatch.setattr(agent, "_show_in_explorer", lambda p, select_item=False: shown.append((p, select_item)))

    # 1. Nested partial folder navigation
    nav = agent.execute("navigate", {"path": "quarterly in documents"})
    assert nav["status"] == "success"
    assert os.path.normcase(agent._current_path) == os.path.normcase(str(sub))

    # 2. Half-name file open via "documents/rep" (how small models often emit it)
    res = agent.execute("open", {"path": "documents/rep"})
    assert res["status"] == "success"
    assert opened == [str(target)]
    assert shown[-1] == (str(target), True)


def test_search_then_empty_open_opens_best_result(tmp_path, monkeypatch):
    dl = tmp_path / "Downloads"
    dl.mkdir()
    (dl / "budget_notes.tmp").write_text("temp", encoding="utf-8")
    budget = dl / "Budget_2026_Final.xlsx"
    budget.write_bytes(b"xlsx")

    monkeypatch.setattr(explorer_search, "get_known_folders", lambda: {"downloads": str(dl)})
    monkeypatch.setattr(explorer_search, "_query_windows_search_index", lambda *a, **kw: [])
    monkeypatch.setattr(explorer_search, "get_open_explorer_windows", lambda: [])

    opened = []
    monkeypatch.setattr(explorer_agent.os, "startfile", opened.append, raising=False)

    agent = explorer_agent.ExplorerAgent()
    monkeypatch.setattr(agent, "get_window", lambda: None)
    monkeypatch.setattr(agent, "_show_in_explorer", lambda *a, **kw: None)

    search_res = agent.execute("search", {"query": "budg", "path": "downloads"})
    assert search_res["status"] == "success"
    assert search_res["data"]["best"]["path"] == str(budget)

    open_res = agent.execute("open", {})
    assert open_res["status"] == "success"
    assert opened == [str(budget)]


def test_missing_path_returns_failure_instead_of_opening_home(tmp_path, monkeypatch):
    monkeypatch.setattr(explorer_search, "get_known_folders", lambda: {"downloads": str(tmp_path)})
    monkeypatch.setattr(explorer_search, "_query_windows_search_index", lambda *a, **kw: [])
    monkeypatch.setattr(explorer_search, "get_open_explorer_windows", lambda: [])
    monkeypatch.setattr(explorer_search, "_default_search_roots", lambda *a, **kw: [str(tmp_path)])

    agent = explorer_agent.ExplorerAgent()
    res = agent.execute("open", {"path": "definitely_nonexistent_xyz_999"})
    assert res["status"] == "failure"


def test_slm_refines_dropped_file_and_local_movie_searches():
    info = {
        "explorer": {"actions": explorer_agent.ExplorerAgent().get_capabilities()["actions"]},
        "browser": {"actions": {"search": {"description": "Search web", "parameters": {"query": "string"}, "safety": "safe"}}},
    }
    calls = []

    async def call_tool(name, arguments):
        if name == "aura_list_agents":
            return json.dumps({"agents": list(info)})
        if name == "aura_get_agent_info":
            return json.dumps(info[arguments["agent_name"]])
        calls.append((arguments["agent_name"], arguments["action_name"], json.loads(arguments["params_json"])))
        return json.dumps({"status": "success"})

    # Simulate 0.5B dropping "resume" when calling explorer.open on "open my resume in documents"
    replies1 = iter([{"steps": ["open my resume in documents"]}, {"choice": "explorer.open"}, {"path": "documents"}])
    asyncio.run(slm_client.run("open my resume in documents", call_tool, lambda q, s: next(replies1)))
    assert calls[-1] == ("explorer", "open_item", {"filename": "resume", "path": "documents"})

    # Simulate 0.5B mistaking "find the movie inception and open it" for browser.search
    calls.clear()
    replies2 = iter([
        {"steps": ["find the movie inception", "open it"]},
        {"choice": "browser.search"}, {"query": "movie inception"},
        {"choice": "explorer.open"}, {"path": ""},
    ])
    asyncio.run(slm_client.run("find the movie inception and open it", call_tool, lambda q, s: next(replies2)))
    assert calls[0] == ("explorer", "open_item", {"filename": "movie inception"})


def test_simple_planner_routes_partial_media_and_folder():
    plan = SimplePlanner().plan("go to pictures and open goa photo")
    assert len(plan) == 2
    assert plan[0]["agent"] == "explorer" and plan[0]["action"] == "navigate"
    assert plan[0]["params"]["path"].lower() == "pictures"
    assert plan[1]["agent"] == "explorer" and plan[1]["action"] == "open_item"
    assert plan[1]["params"]["filename"].lower() in ("goa", "goa photo")
    assert plan[1]["params"]["path"].lower() == "pictures"


def test_ambiguous_matches_ask_for_clarification_and_resolve_choice(tmp_path, monkeypatch):
    docs = tmp_path / "Documents"
    dl = tmp_path / "Downloads"
    docs.mkdir()
    dl.mkdir()
    r26 = docs / "Resume_2026.pdf"
    r25 = dl / "Resume_2025.pdf"
    r26.write_bytes(b"%PDF-1.4")
    r25.write_bytes(b"%PDF-1.4")

    monkeypatch.setattr(explorer_search, "get_known_folders", lambda: {"documents": str(docs), "downloads": str(dl)})
    monkeypatch.setattr(explorer_search, "_query_windows_search_index", lambda *a, **kw: [])
    monkeypatch.setattr(explorer_search, "get_open_explorer_windows", lambda: [])
    monkeypatch.setattr(explorer_search, "_default_search_roots", lambda *a, **kw: [str(docs), str(dl)])

    opened = []
    monkeypatch.setattr(explorer_agent.os, "startfile", opened.append, raising=False)
    agent = explorer_agent.ExplorerAgent()
    monkeypatch.setattr(agent, "get_window", lambda: None)
    monkeypatch.setattr(agent, "_show_in_explorer", lambda *a, **kw: None)

    res = agent.execute("open_item", {"filename": "resume"})
    assert res["status"] == "needs_clarification"
    options = res["data"]["options"]
    assert len(options) == 2
    assert "Resume_2026.pdf" in res["details"] and "Resume_2025.pdf" in res["details"]
    assert opened == []

    # Follow-up selection by folder/year/ordinal opens the chosen file
    picked = agent.execute("open_item", {"filename": "the 2025 one in downloads"})
    assert picked["status"] == "success"
    assert opened == [str(r25)]


def test_slm_clarify_callback_opens_selected_option_or_cancels():
    r1 = "C:\\Users\\test\\Documents\\Resume_2026.pdf"
    r2 = "C:\\Users\\test\\Downloads\\Resume_2025.pdf"
    info = {"explorer": {"actions": explorer_agent.ExplorerAgent().get_capabilities()["actions"]}}
    executed = []

    async def call_tool(name, arguments):
        if name == "aura_list_agents":
            return json.dumps({"agents": ["explorer"]})
        if name == "aura_get_agent_info":
            return json.dumps(info["explorer"])
        params = json.loads(arguments["params_json"])
        executed.append((arguments["action_name"], params))
        if params.get("filename") == "resume":
            return json.dumps({
                "status": "needs_clarification",
                "action": "open_item",
                "details": "I found 2 matches for 'resume': 1, Resume_2026.pdf in Documents, or 2, Resume_2025.pdf in Downloads. Which one should I open?",
                "data": {
                    "needs_clarification": True,
                    "options": [
                        {"index": 1, "name": "Resume_2026.pdf", "folder": "C:\\Users\\test\\Documents", "path": r1},
                        {"index": 2, "name": "Resume_2025.pdf", "folder": "C:\\Users\\test\\Downloads", "path": r2},
                    ],
                },
            })
        return json.dumps({"status": "success", "action": "open_item", "details": f"Opened '{params.get('filename')}'"})

    replies = iter([{"steps": ["open resume"]}, {"choice": "explorer.open_item"}, {"filename": "resume", "path": None}])
    done = asyncio.run(slm_client.run(
        "open resume",
        call_tool,
        lambda q, s: next(replies),
        clarify=lambda question, options: "the second one",
    ))
    assert executed == [("open_item", {"filename": "resume"}), ("open_item", {"filename": r2})]
    assert done[-1]["status"] == "success"

    executed.clear()
    replies2 = iter([{"steps": ["open resume"]}, {"choice": "explorer.open_item"}, {"filename": "resume", "path": None}])
    done2 = asyncio.run(slm_client.run(
        "open resume",
        call_tool,
        lambda q, s: next(replies2),
        clarify=lambda question, options: "cancel",
    ))
    assert done2[-1]["status"] == "skipped"


def test_list_items_sorting_filtering_and_limit(tmp_path, monkeypatch):
    dl = tmp_path / "Downloads"
    sub = dl / "Projects"
    sub.mkdir(parents=True)
    old_pic = dl / "old_shot.png"
    new_pic = dl / "new_shot.png"
    big_zip = dl / "archive.zip"
    old_pic.write_bytes(b"a" * 100)
    new_pic.write_bytes(b"b" * 200)
    big_zip.write_bytes(b"z" * 5000)

    os.utime(old_pic, (1000, 1000))
    os.utime(new_pic, (3000, 3000))
    os.utime(big_zip, (2000, 2000))

    monkeypatch.setattr(explorer_search, "get_known_folders", lambda: {"downloads": str(dl)})
    monkeypatch.setattr(explorer_search, "get_open_explorer_windows", lambda: [])

    agent = explorer_agent.ExplorerAgent()
    monkeypatch.setattr(agent, "get_window", lambda: None)

    # Newest images with limit=1
    res_pics = agent.execute("list_items", {"path": "downloads", "sort_by": "newest", "filter": "images", "limit": 1})
    assert res_pics["status"] == "success"
    assert res_pics["data"]["total_count"] == 2
    assert [it["name"] for it in res_pics["data"]["items"]] == ["new_shot.png"]

    # Largest overall
    res_big = agent.execute("list_items", {"path": "downloads", "sort_by": "largest"})
    assert res_big["status"] == "success"
    assert res_big["data"]["items"][0]["name"] == "archive.zip"

    # Folders only
    res_dirs = agent.execute("list_items", {"path": "downloads", "filter": "folders"})
    assert res_dirs["status"] == "success"
    assert [it["name"] for it in res_dirs["data"]["items"]] == ["Projects"]


def test_get_info_file_folder_drive_and_properties_dialog(tmp_path, monkeypatch):
    docs = tmp_path / "Documents"
    sub = docs / "Taxes"
    sub.mkdir(parents=True)
    f1 = sub / "return_2026.pdf"
    f1.write_bytes(b"1234567890")

    monkeypatch.setattr(explorer_search, "get_known_folders", lambda: {"documents": str(docs)})
    monkeypatch.setattr(explorer_search, "_query_windows_search_index", lambda *a, **kw: [])
    monkeypatch.setattr(explorer_search, "get_open_explorer_windows", lambda: [])

    shown = []
    hotkeys = []
    agent = explorer_agent.ExplorerAgent()
    monkeypatch.setattr(agent, "get_window", lambda: None)
    monkeypatch.setattr(agent, "_show_in_explorer", lambda p, select_item=False: shown.append((p, select_item)))
    monkeypatch.setattr(explorer_agent.input_handler, "send_hotkey", lambda *keys: hotkeys.append(keys) or True)

    # File info
    file_info = agent.execute("get_info", {"target": str(f1)})
    assert file_info["status"] == "success"
    assert file_info["data"]["size_bytes"] == 10
    assert "modified" in file_info["data"] and "created" in file_info["data"]

    # Folder info + open Properties dialog
    folder_info = agent.execute("properties", {"target": "taxes in documents", "open_dialog": True})
    assert folder_info["status"] == "success"
    assert folder_info["data"]["kind"] == "folder"
    assert folder_info["data"]["file_count"] == 1
    assert folder_info["data"]["size_bytes"] == 10
    assert shown[-1] == (str(sub), True)
    assert ("alt", "enter") in hotkeys

    # Drive info (real C:\ drive usage)
    drive_info = agent.execute("get_info", {"target": "C:"})
    assert drive_info["status"] == "success"
    assert drive_info["data"]["kind"] == "drive"
    assert drive_info["data"]["disk_free_bytes"] > 0


def test_copy_path_matched_selected_and_active_folder(tmp_path, monkeypatch):
    docs = tmp_path / "Documents"
    docs.mkdir()
    target = docs / "Resume_Final.pdf"
    target.write_bytes(b"%PDF")
    other = docs / "Notes.txt"
    other.write_text("hi", encoding="utf-8")

    monkeypatch.setattr(explorer_search, "get_known_folders", lambda: {"documents": str(docs)})
    monkeypatch.setattr(explorer_search, "_query_windows_search_index", lambda *a, **kw: [])
    monkeypatch.setattr(explorer_search, "get_open_explorer_windows", lambda: [])

    copied = []
    monkeypatch.setattr(explorer_agent, "_copy_to_clipboard", lambda text: copied.append(text) or True)

    agent = explorer_agent.ExplorerAgent()
    monkeypatch.setattr(agent, "get_window", lambda: None)

    # 1. Copy path of matched file
    res_match = agent.execute("copy_path", {"target": "resume"})
    assert res_match["status"] == "success"
    assert copied[-1] == str(target)

    # 2. Copy path of selected item in open Explorer window
    monkeypatch.setattr(explorer_search, "get_selected_explorer_paths", lambda hwnd=0: [str(other)])
    res_sel = agent.execute("copy_path", {})
    assert res_sel["status"] == "success"
    assert copied[-1] == str(other)

    # 3. Fallback to active folder when nothing is selected
    monkeypatch.setattr(explorer_search, "get_selected_explorer_paths", lambda hwnd=0: [])
    agent._current_path = str(docs)
    res_dir = agent.execute("copy_path", {})
    assert res_dir["status"] == "success"
    assert copied[-1] == str(docs)


def test_get_window_syncs_current_path_from_foreground_explorer(tmp_path, monkeypatch):
    manual_dir = tmp_path / "ManuallyOpened"
    manual_dir.mkdir()

    class FakeWin:
        handle = 4242

        def is_visible(self):
            return True

    import win32gui
    monkeypatch.setattr(win32gui, "GetForegroundWindow", lambda: 4242)
    monkeypatch.setattr(win32gui, "IsWindowVisible", lambda hwnd: hwnd == 4242)
    monkeypatch.setattr(win32gui, "GetClassName", lambda hwnd: "CabinetWClass")
    monkeypatch.setattr(win32gui, "GetWindowText", lambda hwnd: "ManuallyOpened")

    import pywinauto
    monkeypatch.setattr(pywinauto, "Desktop", lambda backend="win32": type("D", (), {"window": lambda self, handle: FakeWin()})())
    monkeypatch.setattr(
        explorer_search,
        "get_open_explorer_windows",
        lambda: [{"hwnd": 4242, "folder_path": str(manual_dir), "items": [], "url": "", "shell_window": None}],
    )

    agent = explorer_agent.ExplorerAgent()
    assert agent._current_path != str(manual_dir)
    win = agent.get_window()
    assert win is not None
    assert os.path.normcase(agent._current_path) == os.path.normcase(str(manual_dir))


def test_simple_planner_routes_list_info_and_copy_path():
    planner = SimplePlanner()

    p_list = planner.plan("show my 5 most recent screenshots")
    assert p_list == [{"agent": "explorer", "action": "list_items", "params": {"limit": 5, "sort_by": "newest", "path": "screenshots"}}]

    p_info = planner.plan("open properties of resume.pdf")
    assert p_info == [{"agent": "explorer", "action": "get_info", "params": {"target": "resume.pdf", "open_dialog": True}}]

    p_copy = planner.plan("copy path of resume.pdf")
    assert p_copy == [{"agent": "explorer", "action": "copy_path", "params": {"target": "resume.pdf"}}]


def test_descending_sort_and_live_explorer_sort_columns(tmp_path, monkeypatch):
    dl = tmp_path / "Downloads"
    dl.mkdir()
    a_txt = dl / "alpha.txt"
    z_txt = dl / "zebra.txt"
    m_txt = dl / "middle.txt"
    a_txt.write_bytes(b"a" * 300)
    m_txt.write_bytes(b"m" * 100)
    z_txt.write_bytes(b"z" * 200)
    os.utime(a_txt, (1000, 1000))
    os.utime(m_txt, (3000, 3000))
    os.utime(z_txt, (2000, 2000))

    class FakeDoc:
        SortColumns = "prop:System.ItemNameDisplay;"

    class FakeShellWin:
        Document = FakeDoc()

    class FakePywinautoWin:
        handle = 9090

        def is_visible(self):
            return True

    monkeypatch.setattr(explorer_search, "get_known_folders", lambda: {"downloads": str(dl)})
    monkeypatch.setattr(
        explorer_search,
        "get_open_explorer_windows",
        lambda: [{"hwnd": 9090, "folder_path": str(dl), "items": [], "url": "", "shell_window": FakeShellWin()}],
    )
    monkeypatch.setattr(explorer_agent.window_manager, "focus_window", lambda w: True)

    agent = explorer_agent.ExplorerAgent()
    monkeypatch.setattr(agent, "get_window", lambda: FakePywinautoWin())
    monkeypatch.setattr(agent, "_show_in_explorer", lambda *a, **kw: None)
    agent._current_path = str(dl)

    # 1. Name descending (Z -> A) updates live Explorer SortColumns AND list order
    res_name_desc = agent.execute("sort", {"sort_by": "name", "order": "desc"})
    assert res_name_desc["status"] == "success"
    assert res_name_desc["data"]["sorted_in_explorer"] is True
    assert res_name_desc["data"]["sort_columns"] == "prop:-System.ItemNameDisplay;"
    assert [it["name"] for it in res_name_desc["data"]["items"]] == ["zebra.txt", "middle.txt", "alpha.txt"]

    # 2. Sort descending without repeating sort_by preserves current column (name -> -System.ItemNameDisplay)
    FakeShellWin.Document.SortColumns = "prop:System.Size;"
    res_keep_col = agent.execute("sort", {"order": "descending"})
    assert res_keep_col["status"] == "success"
    assert res_keep_col["data"]["sort_columns"] == "prop:-System.Size;"
    assert [it["name"] for it in res_keep_col["data"]["items"]] == ["alpha.txt", "zebra.txt", "middle.txt"]

    # 3. list_items with sort_by="date descending" also sorts Explorer window and returns newest first
    res_date_desc = agent.execute("list_items", {"path": "downloads", "sort_by": "date descending"})
    assert res_date_desc["status"] == "success"
    assert res_date_desc["data"]["order"] == "desc"
    assert res_date_desc["data"]["sorted_in_explorer"] is True
    assert res_date_desc["data"]["sort_columns"] == "prop:-System.DateModified;"
    assert [it["name"] for it in res_date_desc["data"]["items"]] == ["middle.txt", "zebra.txt", "alpha.txt"]


def test_open_item_after_listing_and_ignoring_pathless_uia_item(tmp_path, monkeypatch):
    dl = tmp_path / "Downloads"
    dl.mkdir()
    f1 = dl / "notes_new.txt"
    f2 = dl / "notes_old.txt"
    f1.write_text("new", encoding="utf-8")
    f2.write_text("old", encoding="utf-8")
    os.utime(f1, (3000, 3000))
    os.utime(f2, (1000, 1000))

    monkeypatch.setattr(explorer_search, "get_known_folders", lambda: {"downloads": str(dl)})
    monkeypatch.setattr(explorer_search, "_query_windows_search_index", lambda *a, **kw: [])
    monkeypatch.setattr(explorer_search, "get_open_explorer_windows", lambda: [])

    opened = []
    monkeypatch.setattr(explorer_agent.os, "startfile", opened.append, raising=False)

    agent = explorer_agent.ExplorerAgent()
    monkeypatch.setattr(agent, "get_window", lambda: None)
    monkeypatch.setattr(agent, "_show_in_explorer", lambda *a, **kw: None)

    # 1. List newest first, then open "the first one"
    listed = agent.execute("list_items", {"path": "downloads", "sort_by": "newest"})
    assert listed["status"] == "success"
    picked = agent.execute("open_item", {"filename": "the first one", "path": "downloads"})
    assert picked["status"] == "success"
    assert opened[-1] == str(f1)

    # 2. Pathless UIA candidate (e.g. hidden extension "notes_new") should resolve to real file, never raise FileNotFoundError
    monkeypatch.setattr(
        explorer_search,
        "_read_uia_explorer_items",
        lambda hwnd=0: [
            explorer_search.SearchCandidate(path="notes_new", name="notes_new", source="explorer_ui"),
            explorer_search.SearchCandidate(path="ghost_only_ui", name="ghost_only_ui", source="explorer_ui"),
        ],
    )
    ranked = explorer_search.search_and_rank("notes_new", folder=str(dl), current_path=str(dl), explorer_hwnd=1234)
    assert ranked
    assert ranked[0].path == str(f1)
    assert all(os.path.exists(c.path) for c in ranked)

    res_open = agent.execute("open_item", {"filename": "notes_new", "path": "downloads"})
    assert res_open["status"] == "success"
    assert opened[-1] == str(f1)


def test_simple_planner_routes_sort_descending_and_ordinal_open():
    planner = SimplePlanner()

    p_sort = planner.plan("sort downloads by size descending")
    assert p_sort == [{"agent": "explorer", "action": "sort", "params": {"order": "desc", "sort_by": "size", "path": "Downloads"}}]

    p_sort_name = planner.plan("sort by name in descending order")
    assert p_sort_name == [{"agent": "explorer", "action": "sort", "params": {"order": "desc", "sort_by": "name"}}]

    p_ord = planner.plan("open the first one")
    assert p_ord == [{"agent": "explorer", "action": "open_item", "params": {"filename": "first one"}}]


def test_launch_path_uses_sta_com_and_opens_selected_explorer_item(tmp_path, monkeypatch):
    f = tmp_path / "photo.png"
    f.write_bytes(b"png")

    # 1. _launch_path initializes STA COM (COINIT_APARTMENTTHREADED) around os.startfile
    com_calls = []
    launched = []
    import pythoncom
    monkeypatch.setattr(pythoncom, "CoInitializeEx", lambda flag: com_calls.append(("init", flag)))
    monkeypatch.setattr(pythoncom, "CoUninitialize", lambda: com_calls.append(("uninit", None)))

    def fake_real_startfile(path):
        launched.append(path)

    monkeypatch.setattr(explorer_agent, "_REAL_STARTFILE", fake_real_startfile)
    monkeypatch.setattr(explorer_agent.os, "startfile", fake_real_startfile, raising=False)
    explorer_agent._launch_path(str(f))
    assert launched == [str(f)]
    assert com_calls == [("init", pythoncom.COINIT_APARTMENTTHREADED), ("uninit", None)]

    # 2. Fallback to cmd /c start if os.startfile raises
    popen_calls = []
    def failing_startfile(path):
        raise OSError("shell failure")

    monkeypatch.setattr(explorer_agent, "_REAL_STARTFILE", failing_startfile)
    monkeypatch.setattr(explorer_agent.os, "startfile", failing_startfile, raising=False)
    monkeypatch.setattr(explorer_agent.subprocess, "Popen", lambda args, **kw: popen_calls.append(args))
    explorer_agent._launch_path(str(f))
    assert popen_calls == [["cmd", "/c", "start", "", str(f)]]

    # 3. Empty open_item opens the selected item from File Explorer directly
    opened = []
    monkeypatch.setattr(explorer_agent.os, "startfile", opened.append, raising=False)

    class FakeWin:
        handle = 555

    agent = explorer_agent.ExplorerAgent()
    monkeypatch.setattr(agent, "get_window", lambda: FakeWin())
    monkeypatch.setattr(agent, "_show_in_explorer", lambda *a, **kw: None)
    monkeypatch.setattr(explorer_search, "get_selected_explorer_paths", lambda hwnd=0: [str(f)])

    res = agent.execute("open_item", {})
    assert res["status"] == "success"
    assert opened == [str(f)]
