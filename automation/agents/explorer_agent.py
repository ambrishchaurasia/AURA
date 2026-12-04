"""
AURA File Explorer Agent — Automation agent for Windows File Explorer.

Implements the BaseAgent contract with operations:
- open: Launch File Explorer or open a specific path
- navigate: Navigate to a directory path
- create_folder: Create a new folder
- create_file: Create a new file with optional content
- search: Search for files within File Explorer
- select_all: Select all items (Ctrl+A)
- copy: Copy selected items (Ctrl+C)
- paste: Paste copied items (Ctrl+V)
- delete: Delete selected items (Delete)
- close: Close File Explorer window
- verify: Check path existence or window state
"""

from __future__ import annotations
import os
import re
import subprocess
import time
from typing import Optional

from pywinauto import Application

from automation.core.base_agent import BaseAgent
from automation.core import window_manager
from automation.core import input_handler
from automation.core import verifier as verify_module
from automation.agents import explorer_search


class ExplorerAgent(BaseAgent):
    """Agent for automating Windows File Explorer."""

    _last_created_folder: str = ""

    @classmethod
    def get_last_created_folder(cls) -> str:
        return cls._last_created_folder

    def __init__(self):
        self._app = None
        self._window = None
        self._current_path = os.path.expanduser("~")
        self._last_search_results: list[explorer_search.SearchCandidate] = []
        self._last_search_query: str = ""
        self._pending_choices: list[dict] = []
        self._pending_query: str = ""
        try:
            from automation.core.app_map import load_app_map
            from automation.core.resolver import TieredResolver
            self.app_map = load_app_map("explorer")
            self.resolver = TieredResolver(self.app_map)
        except Exception:
            self.app_map = None
            self.resolver = None

    def get_agent_name(self) -> str:
        return "explorer"

    @property
    def app_name(self) -> str:
        return "File Explorer"

    @property
    def process_name(self) -> str:
        return "explorer.exe"

    def get_llm_capabilities(self) -> str:
        return """
Agent `explorer` supports:
- `open`: Opens File Explorer or a specific folder path (supports nested/partial folder names, drives, and falls back to opening a matching file). Params: `{"path": "<optional_folder_or_file_path>"}`.
- `navigate`: Navigates to any folder path in File Explorer (supports drives, subfolders, and partial folder names). Params: `{"path": "<folder_path>"}`.
- `create_folder`: Creates a new folder. Params: `{"folder_name": "<string>", "path": "<optional_parent_path>"}`.
- `create_file`: Creates a new file. Params: `{"file_name": "<string>", "content": "<optional_content>", "path": "<optional_parent_path>"}`.
- `search`: Searches inside a folder (or across user folders/PC) in File Explorer, inspects visible results with file-type context, and optionally opens the best match. Params: `{"query": "<string>", "path": "<optional_folder_path>", "open_best": <optional_bool>}`.
- `open_item`: Goes to the target folder (if specified), searches for any file, movie, photo, or document by full or partial name, understands file context, and opens the most reliable match. Params: `{"filename": "<string>", "path": "<optional_folder_path>"}`.
- `select_all`: Selects all files/folders in the active directory (Ctrl+A). Params: none.
- `copy`: Copies selected item(s) to clipboard (Ctrl+C). Params: none.
- `paste`: Pastes items from clipboard (Ctrl+V). Params: none.
- `delete`: Deletes selected item(s) (Delete key). Params: none.
- `close`: Closes the active File Explorer window. Params: none.
"""

    def get_capabilities(self) -> dict:
        return {
            "application": "explorer",
            "actions": {
                "open": {
                    "description": "Open File Explorer or a folder path (also opens the matched file if given a file/media name)",
                    "parameters": {"path": "string (optional)"},
                    "safety": "safe",
                },
                "navigate": {
                    "description": "Navigate to a specific directory in File Explorer (supports any drive, subfolder, or partial folder name)",
                    "parameters": {"path": "string"},
                    "safety": "safe",
                },
                "create_folder": {
                    "description": "Create a new folder in File Explorer",
                    "parameters": {"folder_name": "string", "path": "string (optional)"},
                    "safety": "safe",
                },
                "create_file": {
                    "description": "Create a new file in File Explorer",
                    "parameters": {"file_name": "string", "content": "string (optional)", "path": "string (optional)"},
                    "safety": "safe",
                },
                "search": {
                    "description": "Search for files, movies, photos, or documents in a folder or across the PC and inspect the matching results",
                    "parameters": {"query": "string", "path": "string (optional)"},
                    "safety": "safe",
                },
                "open_item": {
                    "description": "Go to a folder (if given), search for a file, movie, photo, or document by full or partial name, and open the most reliable match",
                    "parameters": {"filename": "string", "path": "string (optional)"},
                    "safety": "safe",
                },
                "select_all": {
                    "description": "Select all items in the folder",
                    "parameters": {},
                    "safety": "safe",
                },
                "copy": {
                    "description": "Copy selected items to clipboard",
                    "parameters": {},
                    "safety": "safe",
                },
                "paste": {
                    "description": "Paste items from clipboard",
                    "parameters": {},
                    "safety": "safe",
                },
                "delete": {
                    "description": "Delete selected items",
                    "parameters": {},
                    "safety": "needs_confirmation",
                },
                "close": {
                    "description": "Close File Explorer window",
                    "parameters": {},
                    "safety": "safe",
                },
            },
        }

    def get_window(self):
        """Get or refresh the visible File Explorer window handle."""
        if self._window is not None:
            try:
                if self._window.is_visible():
                    return self._window
            except Exception:
                pass
            self._window = None

        import win32gui
        found_hwnd = None

        def enum_cb(hwnd, extra):
            nonlocal found_hwnd
            if win32gui.IsWindowVisible(hwnd):
                cls = win32gui.GetClassName(hwnd) or ""
                wt = (win32gui.GetWindowText(hwnd) or "").strip()
                if cls == "CabinetWClass" or "file explorer" in wt.lower():
                    found_hwnd = hwnd
                    return False
            return True

        try:
            win32gui.EnumWindows(enum_cb, None)
        except Exception:
            pass

        if found_hwnd:
            from pywinauto import Desktop
            self._window = Desktop(backend="win32").window(handle=found_hwnd)
            return self._window

        return None

    def resolve(self, intent: str, **kwargs) -> dict:
        """Resolve intent to target element."""
        window = self.get_window()
        return {
            "action": intent,
            "target_element": window,
            "resolver_tier": 1,
            "confidence": 0.9 if window else 0.0,
        }

    @classmethod
    def _normalize_path(cls, target_path: str, default_path: str = "") -> str:
        """Resolve a folder or path reference (known folders, drives, aliases, or nested subfolders)."""
        if not target_path:
            return default_path or os.path.expanduser("~")
        resolved = explorer_search.resolve_folder(
            target_path,
            current_path=default_path,
            last_created=cls.get_last_created_folder(),
        )
        if resolved:
            return resolved
        expanded = os.path.expandvars(os.path.expanduser(target_path.strip().strip("'\"")))
        return os.path.abspath(expanded)

    @classmethod
    def _find_matching_file(cls, sdir: str, filename_query: str) -> Optional[str]:
        """Find best contextual matching file in `sdir` for full or partial `filename_query`."""
        if not sdir or not os.path.isdir(sdir) or not filename_query:
            return None
        ranked = explorer_search.search_and_rank(filename_query, folder=sdir, current_path=sdir, limit=3)
        for cand in ranked:
            if not cand.is_dir and os.path.isfile(cand.path):
                return cand.path
        return None

    def _window_hwnd(self, window) -> int:
        if window is None:
            return 0
        try:
            return int(window.element_info.handle)
        except Exception:
            try:
                h = window.handle
                return int(h() if callable(h) else h)
            except Exception:
                return 0

    def _show_in_explorer(self, folder_or_file: str, select_item: bool = False):
        """Open or reuse File Explorer to display `folder_or_file`."""
        window = self.get_window()
        if select_item and os.path.exists(folder_or_file):
            subprocess.Popen(f'explorer.exe /select,"{folder_or_file}"')
            time.sleep(0.5)
            window = self.get_window()
            if window:
                window_manager.focus_window(window)
            return

        if os.path.isdir(folder_or_file):
            hwnd = self._window_hwnd(window)
            if hwnd and explorer_search.navigate_explorer_window(hwnd, folder_or_file):
                window_manager.focus_window(window)
                time.sleep(0.4)
                return
            subprocess.Popen(f'explorer.exe "{folder_or_file}"')
            time.sleep(0.7)
            window = self.get_window()
            if window:
                window_manager.focus_window(window)

    def _open_candidate(self, cand: explorer_search.SearchCandidate) -> str:
        """Reveal and open a matched candidate file or folder."""
        if cand.is_dir and os.path.isdir(cand.path):
            self._current_path = cand.path
            self._show_in_explorer(cand.path, select_item=False)
            return f"Opened folder '{cand.path}'"

        if os.path.exists(cand.path):
            self._current_path = os.path.dirname(cand.path) or self._current_path
            self._show_in_explorer(cand.path, select_item=True)
            os.startfile(cand.path)
            return f"Opened '{cand.name}' ({cand.path})"

        raise FileNotFoundError(f"Matched item '{cand.name}' is not accessible at '{cand.path}'")

    def _open_or_clarify(self, ranked: list[explorer_search.SearchCandidate], query: str, action_name: str, start_time: float) -> dict:
        """Open the top match when unambiguous, or ask the user to choose among close candidates."""
        self._last_search_results = ranked
        self._last_search_query = query
        close = explorer_search.needs_disambiguation(ranked)
        if close:
            options = [{**c.to_dict(), "index": idx} for idx, c in enumerate(close, 1)]
            self._pending_choices = options
            self._pending_query = query
            question = explorer_search.format_disambiguation_question(query, close)
            return {
                "status": "needs_clarification",
                "action": action_name,
                "details": question,
                "data": {
                    "needs_clarification": True,
                    "query": query,
                    "options": options,
                    "candidates": [c.to_dict() for c in ranked[:5]],
                },
                "duration_ms": int((time.time() - start_time) * 1000),
            }

        self._pending_choices = []
        best = ranked[0]
        details = self._open_candidate(best)
        return {
            "status": "success",
            "action": action_name,
            "details": details,
            "data": {"opened": best.to_dict(), "candidates": [c.to_dict() for c in ranked[:5]]},
            "duration_ms": int((time.time() - start_time) * 1000),
        }

    def _resolve_pending_choice(self, answer: str, action_name: str, start_time: float) -> Optional[dict]:
        """If pending disambiguation options exist and `answer` selects one, open it and clear pending state."""
        if not answer or not self._pending_choices:
            return None
        chosen = explorer_search.resolve_choice(answer, self._pending_choices)
        if not chosen:
            return None
        self._pending_choices = []
        cand = explorer_search.SearchCandidate(
            path=chosen["path"],
            name=chosen["name"],
            is_dir=bool(chosen.get("is_dir", False)),
            size=int(chosen.get("size", 0) or 0),
        )
        details = self._open_candidate(cand)
        return {
            "status": "success",
            "action": action_name,
            "details": details,
            "data": {"opened": cand.to_dict()},
            "duration_ms": int((time.time() - start_time) * 1000),
        }

    def execute(self, action: str, params: dict | None = None) -> dict:
        """Execute action on File Explorer."""
        params = params or {}
        start_time = time.time()
        action_lower = action.lower()

        try:
            if action_lower in ("open", "navigate", "goto"):
                path = str(params.get("path", params.get("filepath", params.get("filename", ""))) or "").strip()

                # Pending disambiguation selection (e.g. "first one", "2", "2026")
                if action_lower == "open" and path:
                    picked = self._resolve_pending_choice(path, "open_item", start_time)
                    if picked is not None:
                        return picked

                # Empty open right after a search -> open or clarify top results.
                if not path and action_lower == "open" and self._last_search_results:
                    return self._open_or_clarify(self._last_search_results, self._last_search_query, "open_item", start_time)

                if not path:
                    target_path = os.path.expanduser("~")
                    self._show_in_explorer(target_path)
                    self._current_path = target_path
                    return {
                        "status": "success",
                        "action": action_lower,
                        "details": f"Opened File Explorer at '{target_path}'",
                        "duration_ms": int((time.time() - start_time) * 1000),
                    }

                # Direct existing file
                expanded = os.path.expandvars(os.path.expanduser(path.strip("'\"")))
                if os.path.isfile(expanded):
                    cand = explorer_search.SearchCandidate(path=os.path.abspath(expanded), name=os.path.basename(expanded))
                    details = self._open_candidate(cand)
                    return {
                        "status": "success",
                        "action": "open_item",
                        "details": details,
                        "data": {"opened": cand.to_dict()},
                        "duration_ms": int((time.time() - start_time) * 1000),
                    }

                # Try resolving as a folder
                resolved_dir = explorer_search.resolve_folder(
                    path,
                    current_path=self._current_path,
                    last_created=ExplorerAgent.get_last_created_folder(),
                )
                if action_lower in ("navigate", "goto"):
                    if resolved_dir and os.path.isdir(resolved_dir):
                        self._current_path = resolved_dir
                        self._show_in_explorer(resolved_dir)
                        return {
                            "status": "success",
                            "action": action_lower,
                            "details": f"Opened File Explorer at '{resolved_dir}'",
                            "duration_ms": int((time.time() - start_time) * 1000),
                        }
                    return {
                        "status": "failure",
                        "action": action_lower,
                        "details": f"Could not find folder '{path}'",
                        "duration_ms": int((time.time() - start_time) * 1000),
                    }

                leaf_name = os.path.basename(path.rstrip("\\/").replace("/", "\\")).lower()
                is_exact_folder = bool(
                    resolved_dir
                    and (
                        os.path.basename(resolved_dir).lower() == leaf_name
                        or leaf_name in explorer_search.get_known_folders()
                        or leaf_name in explorer_search.FOLDER_ALIASES
                        or re.fullmatch(r"[a-zA-Z]\s*(?:drive|:)?", leaf_name)
                    )
                )
                if resolved_dir and os.path.isdir(resolved_dir) and is_exact_folder:
                    self._current_path = resolved_dir
                    self._show_in_explorer(resolved_dir)
                    return {
                        "status": "success",
                        "action": action_lower,
                        "details": f"Opened File Explorer at '{resolved_dir}'",
                        "duration_ms": int((time.time() - start_time) * 1000),
                    }

                # Search for a matching file/media item (e.g. "documents/rep", "goa", "inception")
                hwnd = self._window_hwnd(self.get_window())
                ranked = explorer_search.search_and_rank(
                    path,
                    current_path=self._current_path,
                    last_created=ExplorerAgent.get_last_created_folder(),
                    explorer_hwnd=hwnd,
                    prefer_files=True,
                )
                if ranked and (not resolved_dir or ranked[0].score >= 65.0):
                    return self._open_or_clarify(ranked, path, "open_item", start_time)

                if resolved_dir and os.path.isdir(resolved_dir):
                    self._current_path = resolved_dir
                    self._show_in_explorer(resolved_dir)
                    return {
                        "status": "success",
                        "action": action_lower,
                        "details": f"Opened File Explorer at '{resolved_dir}'",
                        "duration_ms": int((time.time() - start_time) * 1000),
                    }

                return {
                    "status": "failure",
                    "action": action_lower,
                    "details": f"Could not find folder or file matching '{path}'",
                    "duration_ms": int((time.time() - start_time) * 1000),
                }

            elif action_lower in ("create_folder", "new_folder", "mkdir"):
                folder_name = params.get("folder_name", params.get("name", "New Folder"))
                folder_name = re.sub(r"^(?:named\s+|called\s+)", "", folder_name, flags=re.IGNORECASE).strip()
                
                base_path = params.get("path", "")
                target_dir = self._normalize_path(base_path) if base_path else self._current_path

                full_folder_path = os.path.join(target_dir, folder_name)
                os.makedirs(full_folder_path, exist_ok=True)
                ExplorerAgent._last_created_folder = full_folder_path

                window = self.get_window()
                if window:
                    window_manager.focus_window(window)
                    # Refresh active Explorer window (F5) so single new folder appears
                    input_handler.send_key("f5")
                else:
                    subprocess.Popen(f'explorer.exe "{target_dir}"')
                    time.sleep(1.0)
                    window = self.get_window()
                    if window:
                        window_manager.focus_window(window)

                return {
                    "status": "success",
                    "action": "create_folder",
                    "details": f"Created folder '{full_folder_path}'",
                    "duration_ms": int((time.time() - start_time) * 1000),
                }

            elif action_lower in ("create_file", "new_file", "touch"):
                file_name = params.get("file_name", params.get("name", "new_file.txt"))
                file_name = re.sub(r"^(?:named\s+|called\s+)", "", file_name, flags=re.IGNORECASE).strip()
                if not os.path.splitext(file_name)[1]:
                    file_name += ".txt"

                content = params.get("content", "")
                base_path = params.get("path", "")
                target_dir = self._normalize_path(base_path) if base_path else self._current_path

                full_file_path = os.path.join(target_dir, file_name)

                try:
                    os.makedirs(target_dir, exist_ok=True)
                    with open(full_file_path, "w", encoding="utf-8") as f:
                        f.write(content)
                    details = f"Created file '{full_file_path}'"
                except PermissionError:
                    # Windows UAC protects Program Files; fallback to Desktop and inform user
                    fallback_dir = os.path.join(os.path.expanduser("~"), "Desktop")
                    full_file_path = os.path.join(fallback_dir, file_name)
                    with open(full_file_path, "w", encoding="utf-8") as f:
                        f.write(content)
                    details = f"Created file '{full_file_path}' on Desktop (System folder '{target_dir}' is write-protected without Admin privileges)"

                window = self.get_window()
                if window:
                    window_manager.focus_window(window)
                    # Refresh active Explorer window (F5) so new file appears immediately
                    input_handler.send_key("f5")
                else:
                    subprocess.Popen(f'explorer.exe "{target_dir}"')
                    time.sleep(1.0)
                    window = self.get_window()
                    if window:
                        window_manager.focus_window(window)

                return {
                    "status": "success",
                    "action": "create_file",
                    "details": details,
                    "duration_ms": int((time.time() - start_time) * 1000),
                }

            elif action_lower in ("search", "find"):
                query = str(params.get("query", params.get("filename", "")) or "").strip()
                folder_param = str(params.get("path", "") or "").strip()
                open_best = bool(params.get("open_best", params.get("open", False)))
                if not query:
                    return {
                        "status": "failure",
                        "action": "search",
                        "details": "Need a search query",
                        "duration_ms": int((time.time() - start_time) * 1000),
                    }

                target_folder = None
                clean_query = query
                if folder_param:
                    target_folder = explorer_search.resolve_folder(
                        folder_param,
                        current_path=self._current_path,
                        last_created=ExplorerAgent.get_last_created_folder(),
                    )
                else:
                    split_folder, split_query = explorer_search.split_folder_and_query(
                        query,
                        current_path=self._current_path,
                        last_created=ExplorerAgent.get_last_created_folder(),
                    )
                    if split_folder:
                        target_folder = split_folder
                        clean_query = split_query

                if target_folder and os.path.isdir(target_folder):
                    self._current_path = target_folder
                    self._show_in_explorer(target_folder)

                # Trigger File Explorer's own search UI so results are visible in the window as well
                window = self.get_window()
                if not window:
                    self._show_in_explorer(self._current_path)
                    window = self.get_window()
                if window:
                    window_manager.focus_window(window)
                    _, core_tokens, _ = explorer_search.parse_media_context(clean_query)
                    ui_query = " ".join(core_tokens) or clean_query
                    input_handler.send_hotkey("ctrl", "f")
                    time.sleep(0.25)
                    input_handler.type_text(ui_query)
                    input_handler.send_key("enter")
                    time.sleep(1.0)

                hwnd = self._window_hwnd(window)
                ranked = explorer_search.search_and_rank(
                    clean_query,
                    folder=target_folder,
                    current_path=self._current_path,
                    last_created=ExplorerAgent.get_last_created_folder(),
                    explorer_hwnd=hwnd,
                    prefer_files=True,
                )
                self._last_search_results = ranked
                self._last_search_query = clean_query

                if not ranked:
                    return {
                        "status": "failure",
                        "action": "search",
                        "details": f"No files matched '{query}'",
                        "duration_ms": int((time.time() - start_time) * 1000),
                    }

                if open_best:
                    return self._open_or_clarify(ranked, clean_query, "search", start_time)

                top_names = ", ".join(c.name for c in ranked[:3])
                close = explorer_search.needs_disambiguation(ranked)
                options = [{**c.to_dict(), "index": idx} for idx, c in enumerate(close, 1)] if close else []
                return {
                    "status": "success",
                    "action": "search",
                    "details": f"Found {len(ranked)} match(es) for '{clean_query}': {top_names} (best in {os.path.dirname(ranked[0].path)})",
                    "data": {
                        "best": ranked[0].to_dict(),
                        "results": [c.to_dict() for c in ranked[:8]],
                        "needs_clarification": bool(options),
                        "options": options,
                    },
                    "duration_ms": int((time.time() - start_time) * 1000),
                }

            elif action_lower in ("open_item", "open_file", "open_selected"):
                filename = str(params.get("filename", params.get("path", params.get("name", params.get("query", "")))) or "").strip()
                folder_param = str(params.get("path", "") if "filename" in params or "name" in params or "query" in params else "").strip()
                choice = str(params.get("choice", "") or "").strip()

                if choice:
                    picked = self._resolve_pending_choice(choice, "open_item", start_time)
                    if picked is not None:
                        return picked

                if not filename and self._last_search_results:
                    return self._open_or_clarify(self._last_search_results, self._last_search_query, "open_item", start_time)

                if filename:
                    if not folder_param:
                        picked = self._resolve_pending_choice(filename, "open_item", start_time)
                        if picked is not None:
                            return picked

                    expanded = os.path.expandvars(os.path.expanduser(filename.strip("'\"")))
                    if os.path.isfile(expanded) and not folder_param:
                        cand = explorer_search.SearchCandidate(path=os.path.abspath(expanded), name=os.path.basename(expanded))
                        details = self._open_candidate(cand)
                        return {
                            "status": "success",
                            "action": "open_item",
                            "details": details,
                            "data": {"opened": cand.to_dict()},
                            "duration_ms": int((time.time() - start_time) * 1000),
                        }

                    target_folder = None
                    clean_query = filename
                    if folder_param:
                        target_folder = explorer_search.resolve_folder(
                            folder_param,
                            current_path=self._current_path,
                            last_created=ExplorerAgent.get_last_created_folder(),
                        )
                    else:
                        split_folder, split_query = explorer_search.split_folder_and_query(
                            filename,
                            current_path=self._current_path,
                            last_created=ExplorerAgent.get_last_created_folder(),
                        )
                        if split_folder:
                            target_folder = split_folder
                            clean_query = split_query

                    if target_folder and os.path.isdir(target_folder):
                        self._current_path = target_folder
                        self._show_in_explorer(target_folder)

                    hwnd = self._window_hwnd(self.get_window())
                    ranked = explorer_search.search_and_rank(
                        clean_query,
                        folder=target_folder,
                        current_path=self._current_path,
                        last_created=ExplorerAgent.get_last_created_folder(),
                        explorer_hwnd=hwnd,
                        prefer_files=True,
                    )
                    if not ranked and target_folder:
                        # Retry broadly across user folders if nothing matched inside the hinted folder
                        ranked = explorer_search.search_and_rank(
                            clean_query,
                            current_path=self._current_path,
                            last_created=ExplorerAgent.get_last_created_folder(),
                            explorer_hwnd=hwnd,
                            prefer_files=True,
                        )

                    if ranked:
                        return self._open_or_clarify(ranked, clean_query, "open_item", start_time)

                    return {
                        "status": "failure",
                        "action": "open_item",
                        "details": f"Could not find a reliable file matching '{filename}'",
                        "duration_ms": int((time.time() - start_time) * 1000),
                    }

                # No filename and no prior search results -> open currently selected item in Explorer UI
                window = self.get_window()
                if window:
                    window_manager.focus_window(window)
                    input_handler.send_key("enter")
                    return {
                        "status": "success",
                        "action": "open_item",
                        "details": "Opened selected item in File Explorer",
                        "duration_ms": int((time.time() - start_time) * 1000),
                    }
                return {
                    "status": "failure",
                    "action": "open_item",
                    "details": "No filename or open File Explorer selection to open",
                    "duration_ms": int((time.time() - start_time) * 1000),
                }

            elif action_lower == "select_all":
                window = self.get_window()
                if window:
                    window_manager.focus_window(window)
                    input_handler.send_hotkey("ctrl", "a")

                return {
                    "status": "success",
                    "action": "select_all",
                    "details": "Selected all items in File Explorer",
                    "duration_ms": int((time.time() - start_time) * 1000),
                }

            elif action_lower == "copy":
                window = self.get_window()
                if window:
                    window_manager.focus_window(window)
                    input_handler.send_hotkey("ctrl", "c")

                return {
                    "status": "success",
                    "action": "copy",
                    "details": "Copied selected items in File Explorer",
                    "duration_ms": int((time.time() - start_time) * 1000),
                }

            elif action_lower == "paste":
                window = self.get_window()
                if window:
                    window_manager.focus_window(window)
                    input_handler.send_hotkey("ctrl", "v")

                return {
                    "status": "success",
                    "action": "paste",
                    "details": "Pasted items in File Explorer",
                    "duration_ms": int((time.time() - start_time) * 1000),
                }

            elif action_lower in ("delete", "remove"):
                window = self.get_window()
                if window:
                    window_manager.focus_window(window)
                    input_handler.send_key("delete")

                return {
                    "status": "success",
                    "action": "delete",
                    "details": "Triggered delete action in File Explorer",
                    "duration_ms": int((time.time() - start_time) * 1000),
                }

            elif action_lower == "close":
                window = self.get_window()
                if window:
                    window_manager.close_window(window)
                    self._window = None

                return {
                    "status": "success",
                    "action": "close",
                    "details": "Closed File Explorer window",
                    "duration_ms": int((time.time() - start_time) * 1000),
                }

            else:
                return {
                    "status": "failure",
                    "action": action,
                    "details": f"Unknown action '{action}' for ExplorerAgent",
                    "duration_ms": int((time.time() - start_time) * 1000),
                }

        except Exception as e:
            return {
                "status": "failure",
                "action": action,
                "details": f"ExplorerAgent execution error: {str(e)}",
                "duration_ms": int((time.time() - start_time) * 1000),
            }

    def verify(self, expected_state: dict) -> dict:
        """Verify Explorer state."""
        window = self.get_window()
        actual = {"window_exists": window is not None}

        if "folder_exists" in expected_state:
            folder_path = self._normalize_path(expected_state["folder_exists"])
            actual["folder_exists"] = os.path.isdir(folder_path)

        if "file_exists" in expected_state:
            file_path = self._normalize_path(expected_state["file_exists"])
            actual["file_exists"] = os.path.isfile(file_path)

        verified = True
        for k, v in expected_state.items():
            if actual.get(k) != v:
                verified = False
                break

        return {
            "verified": verified,
            "expected": expected_state,
            "actual": actual,
            "details": f"Verified Explorer state: {verified}",
        }
