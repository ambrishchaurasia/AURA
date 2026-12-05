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
import threading
import time
from typing import Optional

from pywinauto import Application

from automation.core.base_agent import BaseAgent
from automation.core import window_manager
from automation.core import input_handler
from automation.core import verifier as verify_module
from automation.agents import explorer_search


_REAL_STARTFILE = getattr(os, "startfile", None)


def _launch_path(path: str) -> None:
    """Open `path` with Windows Shell using an STA COM thread so UWP/AppX handlers work from MTA workers."""
    startfile_fn = getattr(os, "startfile", None)
    if startfile_fn is not None and startfile_fn is not _REAL_STARTFILE:
        startfile_fn(path)
        return

    err: list[BaseException] = []

    def _run_sta():
        com_inited = False
        try:
            import pythoncom
            pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
            com_inited = True
        except Exception:
            pass
        try:
            if startfile_fn is not None:
                startfile_fn(path)
            else:
                raise OSError("os.startfile unavailable")
        except BaseException as exc:
            err.append(exc)
        finally:
            if com_inited:
                try:
                    import pythoncom
                    pythoncom.CoUninitialize()
                except Exception:
                    pass

    thread = threading.Thread(target=_run_sta, daemon=True)
    thread.start()
    thread.join(timeout=3.0)

    if err:
        try:
            subprocess.Popen(
                ["cmd", "/c", "start", "", path],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            raise err[0]


def _copy_to_clipboard(text: str) -> bool:
    """Copy `text` to the Windows clipboard."""
    try:
        import pyperclip
        pyperclip.copy(text)
        return True
    except Exception:
        pass
    try:
        import win32clipboard
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(text, win32clipboard.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()
        return True
    except Exception:
        return False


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
        self._pending_from_disambiguation: bool = False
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
- `list_items`: Lists files and subfolders in the active or requested folder (and sorts the open File Explorer window if sorting is requested), with `sort_by` (`name`, `date`, `size`, `type`, `created`, `newest`, `oldest`, `largest`, `smallest`), `order` (`asc` or `desc`), `filter` (`all`, `folders`, `files`, category like `images`/`videos`/`documents`, or extension), and `limit`. Params: `{"path": "<optional_folder_path>", "sort_by": "<optional>", "order": "<optional_asc_or_desc>", "filter": "<optional>", "limit": <optional_int>}`.
- `sort`: Sorts the items inside the live File Explorer window (opening or navigating to `path` if given) by `name`, `date`, `size`, `type`, or `created` in `asc` or `desc` (descending) order. Params: `{"sort_by": "<name|date|size|type|created>", "order": "<optional_asc_or_desc>", "path": "<optional_folder_path>"}`.
- `get_info`: Returns file size, item count, modified/created timestamps, or free disk space for a file, folder, or drive, and can optionally open the Windows Properties dialog (`Alt+Enter`). Params: `{"target": "<optional_file_folder_or_drive>", "open_dialog": <optional_bool>}`.
- `copy_path`: Copies the full path of a matched file/folder, the currently selected Explorer item(s), or the active folder to the clipboard. Params: `{"target": "<optional_file_or_folder>"}`.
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
                "list_items": {
                    "description": "List files and subfolders in the active or requested folder (and sort the open File Explorer window when sort_by/order is specified)",
                    "parameters": {
                        "path": "string (optional)",
                        "sort_by": "string (optional)",
                        "order": "string (optional)",
                        "filter": "string (optional)",
                        "limit": "int (optional)",
                    },
                    "safety": "safe",
                },
                "sort": {
                    "description": "Sort items inside the File Explorer window by name, date, size, type, or created in ascending or descending order",
                    "parameters": {
                        "sort_by": "name|date|size|type|created",
                        "order": "string (optional)",
                        "path": "string (optional)",
                    },
                    "safety": "safe",
                },
                "get_info": {
                    "description": "Get properties for a file, folder, or drive (size, item count, modified/created timestamps, free disk space) and optionally open the Windows Properties dialog",
                    "parameters": {
                        "target": "string (optional)",
                        "open_dialog": "bool (optional)",
                    },
                    "safety": "safe",
                },
                "copy_path": {
                    "description": "Copy the full path of a matched file/folder, the selected item in File Explorer, or the current folder to the clipboard",
                    "parameters": {"target": "string (optional)"},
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

    def _sync_current_path(self, hwnd: int = 0) -> Optional[str]:
        """Sync `_current_path` with the open File Explorer window's actual folder."""
        try:
            windows = explorer_search.get_open_explorer_windows()
        except Exception:
            return None
        if not windows:
            return None
        match = None
        if hwnd:
            for info in windows:
                if info.get("hwnd") == hwnd:
                    match = info
                    break
        if match is None:
            match = windows[0]
        folder_path = match.get("folder_path")
        if folder_path and os.path.isdir(folder_path):
            self._current_path = folder_path
            return folder_path
        return None

    def get_window(self):
        """Get or refresh the visible File Explorer window handle and sync `_current_path`."""
        import win32gui

        def _is_explorer_hwnd(hwnd: int) -> bool:
            try:
                if not hwnd or not win32gui.IsWindowVisible(hwnd):
                    return False
                cls = win32gui.GetClassName(hwnd) or ""
                wt = (win32gui.GetWindowText(hwnd) or "").strip()
                return cls == "CabinetWClass" or "file explorer" in wt.lower()
            except Exception:
                return False

        fg_hwnd = 0
        try:
            fg_hwnd = win32gui.GetForegroundWindow()
        except Exception:
            fg_hwnd = 0

        if fg_hwnd and _is_explorer_hwnd(fg_hwnd):
            if self._window is None or self._window_hwnd(self._window) != fg_hwnd:
                from pywinauto import Desktop
                self._window = Desktop(backend="win32").window(handle=fg_hwnd)
            self._sync_current_path(fg_hwnd)
            return self._window

        if self._window is not None:
            try:
                if self._window.is_visible():
                    self._sync_current_path(self._window_hwnd(self._window))
                    return self._window
            except Exception:
                pass
            self._window = None

        found_hwnd = None

        def enum_cb(hwnd, extra):
            nonlocal found_hwnd
            if _is_explorer_hwnd(hwnd):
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
            self._sync_current_path(found_hwnd)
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
            time.sleep(0.7)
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
            try:
                self._show_in_explorer(cand.path, select_item=True)
            except Exception:
                pass
            _launch_path(cand.path)
            return f"Opened '{cand.name}' ({cand.path})"

        raise FileNotFoundError(f"Matched item '{cand.name}' is not accessible at '{cand.path}'")

    def _open_or_clarify(self, ranked: list[explorer_search.SearchCandidate], query: str, action_name: str, start_time: float) -> dict:
        """Open the top match when unambiguous, or ask the user to choose among close candidates."""
        existing = [c for c in ranked if os.path.exists(c.path)]
        if existing:
            ranked = existing
        self._last_search_results = ranked
        self._last_search_query = query
        close = explorer_search.needs_disambiguation(ranked)
        if close:
            options = [{**c.to_dict(), "index": idx} for idx, c in enumerate(close, 1)]
            self._pending_choices = options
            self._pending_query = query
            self._pending_from_disambiguation = True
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
        self._pending_from_disambiguation = False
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
        if not self._pending_from_disambiguation:
            # For choices populated by list_items/sort, only resolve ordinals ("first", "2", "last") or exact item names
            cleaned = re.sub(r"[^\w\s.\-]", " ", answer.lower()).strip()
            toks = [t for t in cleaned.split() if t]
            is_ordinal = "last" in toks or any(t in explorer_search._ORDINAL_MAP for t in toks)
            if not is_ordinal:
                exact = any(
                    cleaned == opt.get("name", "").lower()
                    or cleaned == os.path.splitext(opt.get("name", "").lower())[0]
                    for opt in self._pending_choices
                )
                if not exact:
                    return None
        chosen = explorer_search.resolve_choice(answer, self._pending_choices)
        if not chosen:
            return None
        self._pending_choices = []
        self._pending_from_disambiguation = False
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

    def _resolve_target_path(self, target: str) -> Optional[str]:
        """Resolve a user-supplied file, folder, or drive reference to an existing path."""
        raw = (target or "").strip()
        if not raw:
            if self._current_path and os.path.exists(self._current_path):
                return self._current_path
            return os.path.expanduser("~")

        expanded = os.path.expandvars(os.path.expanduser(raw.strip("'\"")))
        if re.fullmatch(r"[a-zA-Z]:", expanded):
            expanded += "\\"
        if os.path.exists(expanded):
            return os.path.abspath(expanded)

        resolved_dir = explorer_search.resolve_folder(
            raw,
            current_path=self._current_path,
            last_created=ExplorerAgent.get_last_created_folder(),
        )
        leaf_name = os.path.basename(raw.rstrip("\\/").replace("/", "\\")).lower()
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
            return resolved_dir

        hwnd = self._window_hwnd(self.get_window())
        ranked = explorer_search.search_and_rank(
            raw,
            current_path=self._current_path,
            last_created=ExplorerAgent.get_last_created_folder(),
            explorer_hwnd=hwnd,
            prefer_files=True,
        )
        if ranked and (not resolved_dir or ranked[0].score >= 65.0):
            return ranked[0].path

        if resolved_dir and os.path.exists(resolved_dir):
            return resolved_dir
        return None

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
                window = self.get_window()
                folder_name = params.get("folder_name", params.get("name", "New Folder"))
                folder_name = re.sub(r"^(?:named\s+|called\s+)", "", folder_name, flags=re.IGNORECASE).strip()
                
                base_path = params.get("path", "")
                target_dir = self._normalize_path(base_path) if base_path else self._current_path

                full_folder_path = os.path.join(target_dir, folder_name)
                os.makedirs(full_folder_path, exist_ok=True)
                ExplorerAgent._last_created_folder = full_folder_path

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
                window = self.get_window()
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
                    if not folder_param or any(
                        tok in explorer_search._ORDINAL_MAP or tok == "last"
                        for tok in re.sub(r"[^\w\s.\-]", " ", filename.lower()).split()
                    ):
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
                    selected = explorer_search.get_selected_explorer_paths(self._window_hwnd(window))
                    if selected:
                        sel_path = selected[0]
                        cand = explorer_search.SearchCandidate(
                            path=sel_path,
                            name=os.path.basename(sel_path) or sel_path,
                            is_dir=os.path.isdir(sel_path),
                        )
                        details = self._open_candidate(cand)
                        return {
                            "status": "success",
                            "action": "open_item",
                            "details": details,
                            "data": {"opened": cand.to_dict()},
                            "duration_ms": int((time.time() - start_time) * 1000),
                        }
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

            elif action_lower in ("list_items", "list", "ls", "dir", "list_files", "list_folder", "sort", "sort_items", "sort_by", "order"):
                is_sort_action = action_lower in ("sort", "sort_items", "sort_by", "order")
                window = self.get_window()
                raw_path = str(params.get("path", params.get("folder", "")) or "").strip()
                has_explicit_sort = is_sort_action or bool(params.get("sort_by") or params.get("sort") or params.get("order") or params.get("direction"))
                sort_by = str(params.get("sort_by", params.get("sort", "")) or ("name" if not is_sort_action else "")).strip()
                order = str(params.get("order", params.get("direction", "")) or "").strip()
                filter_by = str(params.get("filter", params.get("item_type", params.get("kind", "all"))) or "all").strip()
                if params.get("folders_only"):
                    filter_by = "folders"
                elif params.get("files_only"):
                    filter_by = "files"
                try:
                    limit = int(params.get("limit") or 25)
                except (TypeError, ValueError):
                    limit = 25

                if raw_path:
                    target_dir = explorer_search.resolve_folder(
                        raw_path,
                        current_path=self._current_path,
                        last_created=ExplorerAgent.get_last_created_folder(),
                    )
                    if not target_dir or not os.path.isdir(target_dir):
                        return {
                            "status": "failure",
                            "action": "sort" if is_sort_action else "list_items",
                            "details": f"Could not find folder '{raw_path}'",
                            "duration_ms": int((time.time() - start_time) * 1000),
                        }
                else:
                    target_dir = self._current_path if os.path.isdir(self._current_path) else os.path.expanduser("~")

                # If sorting in File Explorer (explicit sort action, or list_items while Explorer is open with sort requested)
                sorted_ui_info = None
                if is_sort_action:
                    if not window or (raw_path and os.path.normcase(self._current_path) != os.path.normcase(target_dir)):
                        self._current_path = target_dir
                        self._show_in_explorer(target_dir)
                        window = self.get_window()
                    if window:
                        window_manager.focus_window(window)
                    sorted_ui_info = explorer_search.sort_explorer_window(
                        self._window_hwnd(window),
                        sort_by=sort_by,
                        order=order,
                    )
                    if not sort_by:
                        sort_by = sorted_ui_info["sort_by"]
                        order = sorted_ui_info["order"]
                elif has_explicit_sort and window is not None:
                    if raw_path and os.path.normcase(self._current_path) != os.path.normcase(target_dir):
                        self._current_path = target_dir
                        self._show_in_explorer(target_dir)
                        window = self.get_window()
                    sorted_ui_info = explorer_search.sort_explorer_window(
                        self._window_hwnd(window),
                        sort_by=sort_by,
                        order=order,
                    )

                listing = explorer_search.list_directory_items(
                    target_dir,
                    sort_by=sort_by or "name",
                    filter_by=filter_by,
                    limit=limit,
                    order=order,
                )
                folder_label = os.path.basename(listing["path"]) or listing["path"]
                self._pending_choices = [
                    {**it, "folder": os.path.dirname(it["path"]), "index": idx}
                    for idx, it in enumerate(listing["items"][:10], 1)
                ]
                self._pending_query = folder_label
                self._pending_from_disambiguation = False

                if sorted_ui_info is not None:
                    listing["sorted_in_explorer"] = bool(sorted_ui_info.get("applied"))
                    listing["sort_columns"] = sorted_ui_info.get("sort_columns", "")

                order_word = "descending" if listing["order"] == "desc" else "ascending"
                if listing["total_count"] == 0:
                    if is_sort_action and sorted_ui_info and sorted_ui_info.get("applied"):
                        details = f"Sorted '{folder_label}' in File Explorer by {listing['sort_by']} ({order_word}); folder is empty."
                    elif listing["filter"] != "all":
                        details = f"No items matching filter '{listing['filter']}' in '{folder_label}' ({listing['path']})."
                    else:
                        details = f"Folder '{folder_label}' ({listing['path']}) is empty."
                else:
                    preview = []
                    for it in listing["items"][:8]:
                        if it["is_dir"]:
                            preview.append(f"{it['name']}/")
                        elif listing["sort_by"] == "size" and it["size_human"]:
                            preview.append(f"{it['name']} ({it['size_human']})")
                        elif listing["sort_by"] in ("date", "created") and it["modified"]:
                            preview.append(f"{it['name']} ({it['modified']})")
                        else:
                            preview.append(it["name"])
                    more = f", ... (+{listing['total_count'] - len(preview)} more)" if listing["total_count"] > len(preview) else ""
                    if is_sort_action:
                        prefix = (
                            f"Sorted '{folder_label}' in File Explorer by {listing['sort_by']} ({order_word})"
                            if (sorted_ui_info and sorted_ui_info.get("applied"))
                            else f"Sorted '{folder_label}' listing by {listing['sort_by']} ({order_word})"
                        )
                        details = f"{prefix}: {', '.join(preview)}{more}"
                    else:
                        sort_note = f", sorted by {listing['sort_by']} {order_word}" if has_explicit_sort else ""
                        ui_note = " in File Explorer" if (sorted_ui_info and sorted_ui_info.get("applied")) else ""
                        details = (
                            f"{folder_label} ({listing['total_count']} matching; "
                            f"{listing['folder_count']} folders, {listing['file_count']} files{sort_note}{ui_note}): "
                            f"{', '.join(preview)}{more}"
                        )

                return {
                    "status": "success",
                    "action": "sort" if is_sort_action else "list_items",
                    "details": details,
                    "data": listing,
                    "duration_ms": int((time.time() - start_time) * 1000),
                }

            elif action_lower in ("get_info", "properties", "info", "details", "stat", "disk_space"):
                self.get_window()
                raw_target = str(
                    params.get("target", params.get("path", params.get("filename", params.get("name", params.get("query", ""))))) or ""
                ).strip()
                open_dialog = bool(params.get("open_dialog", False))

                resolved_path = self._resolve_target_path(raw_target)
                if not resolved_path or not os.path.exists(resolved_path):
                    return {
                        "status": "failure",
                        "action": "get_info",
                        "details": f"Could not find file, folder, or drive matching '{raw_target}'",
                        "duration_ms": int((time.time() - start_time) * 1000),
                    }

                info = explorer_search.inspect_path_info(resolved_path)
                if info["kind"] == "drive":
                    details = (
                        f"Drive {info['path']}: {info.get('disk_free_human', '?')} free of "
                        f"{info.get('disk_total_human', '?')} ({info.get('disk_used_percent', 0)}% used); "
                        f"{info.get('item_count', 0)} top-level items "
                        f"({info.get('folder_count', 0)} folders, {info.get('file_count', 0)} files)."
                    )
                elif info["kind"] == "folder":
                    approx = "+" if info.get("size_truncated") else ""
                    disk_note = f", {info['disk_free_human']} free on drive" if info.get("disk_free_human") else ""
                    details = (
                        f"Folder '{info['name']}' ({info['path']}): {info['size_human']}{approx}, "
                        f"{info['item_count']} items ({info['folder_count']} folders, {info['file_count']} files), "
                        f"modified {info['modified']}, created {info['created']}{disk_note}."
                    )
                else:
                    details = (
                        f"File '{info['name']}' ({info['path']}): {info['size_human']} ({info['size_bytes']} bytes), "
                        f"modified {info['modified']}, created {info['created']}."
                    )

                if open_dialog:
                    self._show_in_explorer(resolved_path, select_item=not info.get("is_drive"))
                    window = self.get_window()
                    if window:
                        window_manager.focus_window(window)
                    input_handler.send_hotkey("alt", "enter")
                    details += " Opened Properties dialog."

                return {
                    "status": "success",
                    "action": "get_info",
                    "details": details,
                    "data": info,
                    "duration_ms": int((time.time() - start_time) * 1000),
                }

            elif action_lower in ("copy_path", "copy_full_path", "get_path"):
                window = self.get_window()
                raw_target = str(
                    params.get("target", params.get("filename", params.get("path", params.get("name", params.get("query", ""))))) or ""
                ).strip()

                if raw_target:
                    resolved = self._resolve_target_path(raw_target)
                    if not resolved or not os.path.exists(resolved):
                        return {
                            "status": "failure",
                            "action": "copy_path",
                            "details": f"Could not find file or folder matching '{raw_target}'",
                            "duration_ms": int((time.time() - start_time) * 1000),
                        }
                    paths = [os.path.abspath(resolved)]
                else:
                    hwnd = self._window_hwnd(window)
                    selected = explorer_search.get_selected_explorer_paths(hwnd)
                    if selected:
                        paths = selected
                    elif self._current_path and os.path.exists(self._current_path):
                        paths = [os.path.abspath(self._current_path)]
                    else:
                        return {
                            "status": "failure",
                            "action": "copy_path",
                            "details": "No file, folder, or active File Explorer path available to copy",
                            "duration_ms": int((time.time() - start_time) * 1000),
                        }

                clipboard_text = "\n".join(paths)
                if not _copy_to_clipboard(clipboard_text):
                    return {
                        "status": "failure",
                        "action": "copy_path",
                        "details": f"Failed to copy '{clipboard_text}' to clipboard",
                        "duration_ms": int((time.time() - start_time) * 1000),
                    }

                details = (
                    f"Copied path '{paths[0]}' to clipboard"
                    if len(paths) == 1
                    else f"Copied {len(paths)} paths to clipboard (first: '{paths[0]}')"
                )
                return {
                    "status": "success",
                    "action": "copy_path",
                    "details": details,
                    "data": {"path": paths[0], "paths": paths},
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
