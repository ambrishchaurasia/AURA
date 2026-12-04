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
