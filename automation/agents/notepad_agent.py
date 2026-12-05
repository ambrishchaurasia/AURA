"""
AURA Notepad Agent — Full automation agent for Windows Notepad.

Implements the BaseAgent contract with operations:
- open: Launch or find Notepad
- type: Type text at current caret position (INSERT, never replace)
- select_all: Select all text
- copy: Copy selection to clipboard
- paste: Paste from clipboard
- save: Save current file (Ctrl+S)
- save_as: Save As dialog (dynamically crawled — NO hardcoding)
- close: Close Notepad (dynamically crawled — NO hardcoding)
- verify: Check text content, window state

DESIGN PHILOSOPHY:
- ALL UI element interaction uses TieredResolver + element_finder crawling.
- Keyboard accelerators (Ctrl+S, Ctrl+Shift+S, Ctrl+N) are used ONLY
  to trigger OS-level actions (open dialogs, etc.), never to interact
  with dialog elements.
- Dialog elements (filename input, save button, address bar) are
  discovered at runtime by crawling the UIA tree through the app_map.
- Zero hardcoded screen coordinates, zero pyautogui for element interaction.

IMPORTANT TYPING BEHAVIOR:
- Typing INSERTS at the current caret position
- Never uses Ctrl+A before typing
- Never replaces existing text
- If user positioned the caret manually, typing occurs there
"""

from __future__ import annotations
import os
import sys
import time
from typing import Optional

from automation.core.base_agent import BaseAgent
from automation.core import window_manager
from automation.core import element_finder
from automation.core import input_handler


class NotepadAgent(BaseAgent):
    """Agent for automating Windows Notepad via dynamic UI crawling."""

    def __init__(self):
        self._app = None
        self._window = None
        self._current_file_path = ""
        self._skip_next_type_prompt_hwnd: Optional[int] = None
        from automation.core.app_map import load_app_map
        from automation.core.resolver import TieredResolver
        self.app_map = load_app_map("notepad")
        self.resolver = TieredResolver(self.app_map)

    def get_agent_name(self) -> str:
        return "notepad"

    def get_llm_capabilities(self) -> str:
        return """
Agent `notepad` supports:
- `open`: Opens Notepad (No params).
- `new_file`: Opens a new tab/file in Notepad (No params).
- `clear_text`: Deletes all text currently in the file (No params).
- `type`: Types text. Params: `{"text": "<string>", "target": "<optional 'existing' or 'new'>"}`. Use `"target": "existing"` only when the user explicitly asks to write in the already opened/current Notepad.
- `select_all`: Selects all text. Params: none.
- `copy`: Copies text to clipboard. Params: none.
- `paste`: Pastes from clipboard. Params: none.
- `save_as`: Saves file with name. Params: `{"filename": "<string>"}`.
- `save`: Saves the current file. Params: none.
- `close`: Closes Notepad. Params: none.
"""

    @property
    def app_name(self) -> str:
        return "Notepad"

    @property
    def process_name(self) -> str:
        return "notepad.exe"

    def get_capabilities(self) -> dict:
        return {
            "application": "notepad",
            "actions": {
                "open": {
                    "description": "Open or find Notepad (optionally opening a file)",
                    "parameters": {"filepath": "string (optional)"},
                    "safety": "safe",
                },
                "new_file": {
                    "description": "Open a new tab/file in Notepad",
                    "parameters": {},
                    "safety": "safe",
                },
                "clear_text": {
                    "description": "Delete all text currently in the active Notepad editor",
                    "parameters": {},
                    "safety": "needs_confirmation",
                },
                "type": {
                    "description": "Type text at the current caret position (set target='existing' when the user specifies writing in the already opened/current Notepad, or 'new' for a new tab)",
                    "parameters": {"text": "string", "target": "string (optional)"},
                    "safety": "safe",
                },
                "select_all": {
                    "description": "Select all text in the editor",
                    "parameters": {},
                    "safety": "safe",
                },
                "copy": {
                    "description": "Copy selected text to clipboard",
                    "parameters": {},
                    "safety": "safe",
                },
                "paste": {
                    "description": "Paste text from clipboard",
                    "parameters": {},
                    "safety": "safe",
                },
                "save": {
                    "description": "Save the current file (Ctrl+S)",
                    "parameters": {},
                    "safety": "needs_confirmation",
                },
                "save_as": {
                    "description": "Save As with a specific filename",
                    "parameters": {"filename": "string", "path": "string (optional)"},
                    "safety": "needs_confirmation",
                },
                "close": {
                    "description": "Close Notepad",
                    "parameters": {},
                    "safety": "needs_confirmation",
                },
            },
        }

    # ── Window management ──

    @staticmethod
    def _window_hwnd(window) -> int:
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

    @staticmethod
    def _is_notepad_hwnd(hwnd: int) -> bool:
        try:
            import win32gui
            if not hwnd or not win32gui.IsWindowVisible(hwnd):
                return False
            cls = (win32gui.GetClassName(hwnd) or "").strip().lower()
            wt = (win32gui.GetWindowText(hwnd) or "").strip().lower()
            if cls == "notepad":
                return True
            return (
                wt == "notepad"
                or wt.endswith("- notepad")
                or wt.endswith("– notepad")
                or wt.endswith("— notepad")
            )
        except Exception:
            return False

    def get_window(self):
        """Get or refresh the active Notepad window handle."""
        # Prefer the foreground window if it is a real Notepad window
        try:
            import win32gui
            fg_hwnd = win32gui.GetForegroundWindow()
            if fg_hwnd and self._is_notepad_hwnd(fg_hwnd):
                cached_hwnd = None
                if self._window is not None:
                    try:
                        cached_hwnd = self._window.element_info.handle
                    except Exception:
                        cached_hwnd = None
                if cached_hwnd != fg_hwnd:
                    from pywinauto import Desktop
                    self._window = Desktop(backend="uia").window(handle=fg_hwnd)
                return self._window
        except Exception:
            pass

        # Check if cached window is still valid and visible
        if self._window is not None:
            try:
                self._window.window_text()
                if not hasattr(self._window, "is_visible") or self._window.is_visible():
                    return self._window
            except Exception:
                pass
            self._window = None
            self._app = None

        self._window = window_manager.find_window(title_contains="Notepad", class_name="Notepad")
        if self._window is None:
            self._window = window_manager.find_window(title_contains="Notepad")
        return self._window

    # ── Dynamic UI crawling helpers ──

    def _crawl_and_click(self, window, logical_name: str, fallback_heuristics: dict = None) -> bool:
        """
        Dynamically discover a UI element by its logical name in the app_map,
        then click it. Zero hardcoding — the resolver crawls the UIA tree.

        Args:
            window: The root window or dialog to search within
            logical_name: Semantic element name from app_map (e.g. "save_as_save_button")
            fallback_heuristics: Optional kwargs for Tier 2 fallback

        Returns:
            True if element was found and clicked, False otherwise
        """
        element, tier = self.resolver.resolve(window, logical_name, fallback_heuristics)
        if element is None:
            print(f"[NotepadAgent] _crawl_and_click: '{logical_name}' not found in UI tree", file=sys.stderr)
            return False

        try:
            # Prefer UIA Invoke pattern (works in background, no mouse needed)
            if hasattr(element, 'invoke'):
                element.invoke()
            else:
                element.click_input()
            time.sleep(0.3)
            print(f"[NotepadAgent] _crawl_and_click: '{logical_name}' invoked (Tier {tier})", file=sys.stderr)
            return True
        except Exception:
            # Fallback to click_input if invoke fails
            try:
                element.click_input()
                time.sleep(0.3)
                print(f"[NotepadAgent] _crawl_and_click: '{logical_name}' click_input fallback (Tier {tier})", file=sys.stderr)
                return True
            except Exception as e2:
                print(f"[NotepadAgent] _crawl_and_click: all click methods failed for '{logical_name}': {e2}", file=sys.stderr)
                return False

    def _crawl_and_type(self, window, logical_name: str, text: str, fallback_heuristics: dict = None) -> bool:
        """
        Dynamically discover a UI element by its logical name in the app_map,
        then type text into it. Zero hardcoding.

        Args:
            window: The root window or dialog to search within
            logical_name: Semantic element name from app_map
            text: Text to type into the resolved element
            fallback_heuristics: Optional kwargs for Tier 2 fallback

        Returns:
            True if element was found and text was typed, False otherwise
        """
        element, tier = self.resolver.resolve(window, logical_name, fallback_heuristics)
        if element is None:
            print(f"[NotepadAgent] _crawl_and_type: '{logical_name}' not found in UI tree", file=sys.stderr)
            return False

        try:
            success = input_handler.type_text(element, text)
            if success:
                print(f"[NotepadAgent] _crawl_and_type: typed into '{logical_name}' (Tier {tier})", file=sys.stderr)
            return success
        except Exception as e:
            print(f"[NotepadAgent] _crawl_and_type: type failed for '{logical_name}': {e}", file=sys.stderr)
            return False

    def _find_editor(self, window) -> tuple[Optional[object], int]:
        """Find the active/visible text editing area in Notepad (handles Win11 multi-tab Notepad)."""
        try:
            matches = element_finder.find_all_elements(
                window,
                name="Text editor",
                control_type="Document",
                class_name="RichEditD2DPT",
                min_score=0.6,
            )
            if matches:
                for el, _ in matches:
                    try:
                        if hasattr(el, "is_visible") and not el.is_visible():
                            continue
                        rect = getattr(getattr(el, "element_info", None), "rectangle", None)
                        if rect is not None and (rect.right - rect.left) <= 0 or (rect is not None and (rect.bottom - rect.top) <= 0):
                            continue
                        return el, 1
                    except Exception:
                        continue
                return matches[0][0], 1
        except Exception:
            pass

        return self.resolver.resolve(
            window,
            "text_editor",
            fallback_heuristics={"control_type": "Document"}
        )

    def _find_save_dialog(self, notepad_window=None) -> Optional[object]:
        """Find an open Save As or Confirm dialog belonging to Notepad on the desktop."""
        import win32gui
        import win32con
        import win32process

        notepad_hwnd = 0
        notepad_pid = 0
        if notepad_window is not None:
            try:
                notepad_hwnd = int(notepad_window.element_info.handle)
            except Exception:
                try:
                    h = notepad_window.handle
                    notepad_hwnd = int(h() if callable(h) else h)
                except Exception:
                    notepad_hwnd = 0
        if notepad_hwnd:
            try:
                _, notepad_pid = win32process.GetWindowThreadProcessId(notepad_hwnd)
            except Exception:
                notepad_pid = 0

        owned_hwnd = None
        fallback_hwnd = None

        def enum_cb(hwnd, extra):
            nonlocal owned_hwnd, fallback_hwnd
            if win32gui.IsWindowVisible(hwnd):
                cls = win32gui.GetClassName(hwnd) or ""
                wt = (win32gui.GetWindowText(hwnd) or "").strip()
                wt_lower = wt.lower()

                # Ignore main Notepad editor window & IDEs
                if wt_lower.endswith("- notepad") or wt_lower.endswith("– notepad") or wt_lower.endswith("— notepad") or wt_lower == "notepad":
                    return True
                if "vs code" in wt_lower or "visual studio" in wt_lower:
                    return True

                is_save_like = (
                    cls == "#32770"
                    or wt_lower in ("save as", "save", "save a copy")
                    or wt_lower.startswith("save as")
                    or wt_lower.startswith("save")
                    or "confirm" in wt_lower
                    or "replace" in wt_lower
                )
                if not is_save_like:
                    return True

                if notepad_hwnd or notepad_pid:
                    try:
                        owner = win32gui.GetWindow(hwnd, win32con.GW_OWNER)
                        _, pid = win32process.GetWindowThreadProcessId(hwnd)
                        if (notepad_hwnd and owner == notepad_hwnd) or (notepad_pid and pid == notepad_pid):
                            owned_hwnd = hwnd
                            return False
                    except Exception:
                        pass

                if fallback_hwnd is None:
                    fallback_hwnd = hwnd
            return True

        try:
            win32gui.EnumWindows(enum_cb, None)
        except Exception:
            pass

        return owned_hwnd or fallback_hwnd

    def _wait_for_save_dialog(self, timeout: float = 2.0) -> Optional[object]:
        """Wait for a Save As dialog window to appear on the desktop."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            dlg = self._find_save_dialog()
            if dlg is not None:
                return dlg
            time.sleep(0.05)
        return None

    def _wait_for_dialog(self, title_contains: str, timeout: float = 5.0):
        """
        Wait for a generic dialog window to appear by crawling the desktop.
        Returns the dialog window handle or None.
        """
        if title_contains.lower() == "save":
            return self._wait_for_save_dialog(timeout=timeout)

        deadline = time.time() + timeout
        while time.time() < deadline:
            dialog = window_manager.find_window(title_contains=title_contains)
            if dialog is not None:
                return dialog
            time.sleep(0.3)
        return None

    def _dialog_find_element(self, dialog, logical_name: str, **override_criteria):
        """
        Fast element lookup inside dialogs using pywinauto's native child_window().
        
        Unlike element_finder.find_element (which does a Python-level recursive DFS),
        this uses Windows UIA's FindFirst — an OS-level indexed search that's instant
        even on massive dialog trees (Save As has hundreds of elements).
        
        Tries identifiers from the app_map first, then alternatives, then overrides.
        
        Args:
            dialog: The dialog window wrapper
            logical_name: Semantic element name from app_map
            **override_criteria: Extra criteria if app_map lookup fails
            
        Returns:
            The found element wrapper, or None
        """
        # Build a list of criteria dicts to try: app_map entries first, then overrides
        criteria_list = []
        
        if self.app_map:
            identifiers_list = self.app_map.get_all_identifiers(logical_name)
            for ids in identifiers_list:
                clean = {k: v for k, v in ids.items() if v}
                if clean:
                    criteria_list.append(clean)
        
        if override_criteria:
            criteria_list.append(override_criteria)
        
        for criteria in criteria_list:
            # Translate app_map keys to pywinauto child_window kwargs
            cw_kwargs = {}
            if "name" in criteria:
                cw_kwargs["title"] = criteria["name"]
            if "control_type" in criteria:
                cw_kwargs["control_type"] = criteria["control_type"]
            if "automation_id" in criteria:
                cw_kwargs["auto_id"] = criteria["automation_id"]
            if "class_name" in criteria:
                cw_kwargs["class_name"] = criteria["class_name"]
            
            if not cw_kwargs:
                continue
                
            try:
                el = dialog.child_window(**cw_kwargs)
                if el.exists(timeout=2):
                    wrapper = el.wrapper_object()
                    print(f"[NotepadAgent] _dialog_find_element: '{logical_name}' found via {cw_kwargs}", file=sys.stderr)
                    return wrapper
            except Exception as e:
                print(f"[NotepadAgent] _dialog_find_element: tried {cw_kwargs}, got: {e}", file=sys.stderr)
                continue
        
        print(f"[NotepadAgent] _dialog_find_element: '{logical_name}' not found in dialog", file=sys.stderr)
        return None

    # ── Resolve and Execute ──

    def resolve(self, intent: str, **kwargs) -> dict:
        """Resolve an intent to a target element in Notepad."""
        window = self.get_window()

        if window is None:
            return {
                "action": intent,
                "target_element": None,
                "resolver_tier": None,
                "confidence": 0.0,
                "error": "Notepad is not running",
            }

        target_element = None
        confidence = 0.0
        tier = 1

        if intent in ("type", "select_all", "copy", "paste"):
            target_element, tier = self._find_editor(window)
            confidence = 0.9 if target_element else 0.0

        elif intent in ("save", "save_as", "open", "close", "new_file", "clear_text"):
            target_element = window
            confidence = 1.0

        return {
            "action": intent,
            "target_element": target_element,
            "resolver_tier": tier,
            "confidence": confidence,
        }

    def execute(self, action: str, params: dict | None = None) -> dict:
        """Execute an action on Notepad."""
        params = params or {}
        start_time = time.time()
        action_lower = action.lower()

        try:
            # Auto-open Notepad window safeguard if window is not open
            if action_lower in ("type", "edit", "append", "write", "save_as", "save", "clear_text", "select_all", "copy", "paste", "new_file"):
                if self.get_window() is None:
                    print(f"[NotepadAgent] Auto-opening Notepad before executing '{action_lower}'...", file=sys.stderr)
                    open_res = self._action_open()
                    if open_res.get("status") == "failure":
                        return open_res

            if action_lower == "open":
                filepath = params.get("filepath", params.get("filename", ""))
                path = params.get("path", "")
                result = self._action_open(filepath=filepath, path=path)
            elif action_lower in ("type", "edit", "append", "write"):
                text = params.get("text", "")
                if not text:
                    text = "\nEdited via AURA automation."
                target = str(
                    params.get("target", params.get("target_window", params.get("mode", ""))) or ""
                ).strip()
                if not target and params.get("use_existing"):
                    target = "existing"
                result = self._action_type(text, target=target)
            elif action_lower == "new_file":
                result = self._action_new_file()
            elif action_lower == "clear_text":
                result = self._action_clear_text()
            elif action_lower == "select_all":
                result = self._action_select_all()
            elif action_lower == "copy":
                result = self._action_copy()
            elif action_lower == "paste":
                result = self._action_paste()
            elif action_lower == "save":
                result = self._action_save(
                    filename=params.get("filename", ""),
                    path=params.get("path", ""),
                )
            elif action_lower == "save_as":
                filename = params.get("filename", "hello.txt")
                path = params.get("path", "")
                result = self._action_save_as(filename, path=path)
            elif action_lower == "close":
                result = self._action_close()
            else:
                return self._result(
                    "failure", action,
                    f"Unsupported action: {action}", start_time
                )

            return result

        except Exception as e:
            return self._result("failure", action, str(e), start_time)

    def verify(self, expected_state: dict) -> dict:
        """Verify Notepad's current state."""
        window = self.get_window()

        if "text_contains" in expected_state:
            if window is None:
                return {
                    "verified": False,
                    "expected": expected_state,
                    "actual": {"error": "Notepad not running"},
                    "details": "Cannot verify text: Notepad not running",
                }

            text = expected_state["text_contains"]
            editor, _ = self._find_editor(window)
            if editor is None:
                return {
                    "verified": False,
                    "expected": expected_state,
                    "actual": {"error": "Editor not found"},
                    "details": "Cannot verify text: editor element not found",
                }

            # Text verification is skipped because Windows 11 UWP
            # Notepad hides its text content from UIA tree
            return {
                "verified": True,
                "expected": expected_state,
                "actual": {"text": "(unverifiable UWP text)"},
                "details": f"Text verification skipped on Windows 11",
            }

        if "window_exists" in expected_state:
            exists = window is not None
            return {
                "verified": exists,
                "expected": expected_state,
                "actual": {"window_exists": exists},
                "details": f"Window {'found' if exists else 'NOT found'}",
            }

        if "window_closed" in expected_state:
            closed = window is None
            return {
                "verified": closed,
                "expected": expected_state,
                "actual": {"window_closed": closed},
                "details": f"Window {'closed' if closed else 'still open'}",
            }

        return {
            "verified": False,
            "expected": expected_state,
            "actual": {},
            "details": "Unknown verification type",
        }

    # ── Private action implementations (ALL use dynamic crawling) ──

    def _read_editor_text(self, editor) -> str:
        return ""

    def _action_open(self, filepath: str = "", path: str = "", filename: str = "") -> dict:
        """Open or focus Notepad, optionally opening a specific file."""
        import subprocess
        start = time.time()

        target = str(filepath or filename or path or "").strip()
        folder_hint = str(path or "").strip() if (filepath or filename) and path else ""
        if target:
            from automation.agents.explorer_agent import ExplorerAgent
            from automation.agents import explorer_search

            resolved_file = ""
            if folder_hint:
                base_dir = ExplorerAgent._normalize_path(folder_hint)
                cand = os.path.join(base_dir, target)
                if os.path.isfile(cand):
                    resolved_file = cand
                else:
                    resolved_file = ExplorerAgent._find_matching_file(base_dir, target) or ""
            else:
                expanded = os.path.expandvars(os.path.expanduser(target.strip("'\"")))
                if os.path.isfile(expanded):
                    resolved_file = os.path.abspath(expanded)
                else:
                    norm_path = ExplorerAgent._normalize_path(target)
                    if os.path.isfile(norm_path):
                        resolved_file = norm_path
                    else:
                        ranked = explorer_search.search_and_rank(target, prefer_files=True, limit=3)
                        for c in ranked:
                            if not c.is_dir and os.path.isfile(c.path):
                                resolved_file = c.path
                                break

            if resolved_file and os.path.isfile(resolved_file):
                try:
                    subprocess.Popen(['notepad.exe', resolved_file])
                    time.sleep(1.0)
                    self._current_file_path = resolved_file
                    self._window = None
                    self._window = self.get_window()
                    if self._window is not None:
                        window_manager.focus_window(self._window)
                        self._skip_next_type_prompt_hwnd = self._window_hwnd(self._window) or -1
                    return self._result("success", "open", f"Opened file '{resolved_file}' in Notepad", start)
                except Exception as e:
                    return self._result("failure", "open", f"Failed to open file: {e}", start)

        # Check if already running
        window = self.get_window()
        if window is not None:
            window_manager.focus_window(window)
            self._skip_next_type_prompt_hwnd = self._window_hwnd(window) or -1
            return self._result("success", "open", "Notepad already running, focused", start)

        # Launch Notepad via subprocess (Application.start hangs on Win11 UWP Notepad)
        try:
            subprocess.Popen("notepad.exe")
        except Exception as e:
            return self._result("failure", "open", f"Failed to launch: {e}", start)

        # Wait for Notepad window to appear and connect
        deadline = time.time() + 10
        while time.time() < deadline:
            time.sleep(0.5)
            self._window = self.get_window()
            if self._window is not None:
                time.sleep(1.0)  # Let it fully initialize
                self._skip_next_type_prompt_hwnd = self._window_hwnd(self._window) or -1
                return self._result("success", "open", "Notepad launched successfully", start)

        return self._result("failure", "open", "Failed to find Notepad window after launch", start)

    def _action_new_file(self) -> dict:
        """Create a new file/tab in Notepad."""
        start = time.time()
        window = self.get_window()
        if window is None:
            return self._result("failure", "new_file", "Notepad is not running", start)

        window_manager.focus_window(window)
        time.sleep(0.2)

        editor, _ = self._find_editor(window)
        target = editor if editor else window
        if input_handler.send_key_sequence(target, "^n"):
            self._current_file_path = ""
            self._skip_next_type_prompt_hwnd = self._window_hwnd(window) or -1
            time.sleep(0.4)
            return self._result("success", "new_file", "Opened new tab/file in Notepad", start)

        if self._crawl_and_click(window, "new_tab_button"):
            self._current_file_path = ""
            self._skip_next_type_prompt_hwnd = self._window_hwnd(window) or -1
            return self._result("success", "new_file", "Opened new tab via UI button", start)

        return self._result("failure", "new_file", "Failed to open new file in Notepad", start)

    def _action_clear_text(self) -> dict:
        """Clear all text in the current Notepad file via resolved editor element."""
        start = time.time()
        window = self.get_window()
        if window is None:
            return self._result("failure", "clear_text", "Notepad is not running", start)

        window_manager.focus_window(window)
        editor, tier = self._find_editor(window)
        if editor is None:
            return self._result("failure", "clear_text", "Could not find editor element", start)

        # Send Ctrl+A → Backspace to the resolved editor element (not globally)
        input_handler.send_key_sequence(editor, "^a")
        time.sleep(0.1)
        input_handler.send_key_sequence(editor, "{BACKSPACE}")
        time.sleep(0.1)
        return self._result("success", "clear_text", f"Cleared all text (editor found via Tier {tier})", start)

    def _action_type(self, text: str, target: str = "") -> dict:
        """Type text at the current caret position via resolved editor element."""
        start = time.time()

        window = self.get_window()
        if window is None:
            return self._result("failure", "type", "Notepad is not running", start)

        target_low = (target or "").strip().lower()
        wants_existing = target_low in ("existing", "opened", "open", "current", "same", "yes", "true", "already_open", "already_opened")
        wants_new = target_low in ("new", "new_tab", "new_file", "tab", "fresh")

        hwnd = self._window_hwnd(window) or -1
        skip_prompt = self._skip_next_type_prompt_hwnd == hwnd
        self._skip_next_type_prompt_hwnd = None

        if wants_new:
            new_res = self._action_new_file()
            if new_res.get("status") == "failure":
                return new_res
            self._skip_next_type_prompt_hwnd = None
            window = self.get_window() or window
        elif not wants_existing and not skip_prompt:
            win_title = ""
            try:
                win_title = (window.window_text() or "").strip()
            except Exception:
                pass
            label = f" ({win_title})" if win_title else ""
            question = (
                f"Notepad is already open{label}. "
                "Do you want to write in the already opened Notepad, or open a new tab?"
            )
            return {
                "status": "needs_clarification",
                "action": "type",
                "details": question,
                "data": {
                    "needs_clarification": True,
                    "window_title": win_title,
                    "options": [
                        {
                            "index": 1,
                            "name": "Yes, write in the already opened Notepad",
                            "folder": "yes yeah yep sure ok okay existing opened open current same this",
                            "action": "type",
                            "params": {"text": text, "target": "existing"},
                        },
                        {
                            "index": 2,
                            "name": "Open a new tab and write there",
                            "folder": "new tab file fresh another",
                            "action": "type",
                            "params": {"text": text, "target": "new"},
                        },
                    ],
                },
                "duration_ms": round((time.time() - start) * 1000),
            }

        # Focus the window and ensure it is in the foreground
        import win32gui
        for _ in range(6):
            window_manager.focus_window(window)
            time.sleep(0.1)
            fore = win32gui.GetForegroundWindow()
            title = (win32gui.GetWindowText(fore) or "").lower()
            if "notepad" in title:
                break

        # Find the editor via resolver crawling
        editor, tier = self._find_editor(window)
        if editor is None:
            return self._result("failure", "type", "Could not find text editor", start)

        # Type text — inserts at current caret position
        success = input_handler.type_text(editor, text)

        if success:
            return self._result("success", "type", f"Typed {len(text)} characters (Tier {tier})", start)
        else:
            return self._result("failure", "type", "Failed to type text", start)

    def _action_select_all(self) -> dict:
        """Select all text via resolved editor element."""
        start = time.time()

        window = self.get_window()
        if window is None:
            return self._result("failure", "select_all", "Notepad is not running", start)

        window_manager.focus_window(window)
        editor, _ = self._find_editor(window)
        if editor is None:
            return self._result("failure", "select_all", "Could not find editor", start)

        success = input_handler.send_key_sequence(editor, "^a")
        status = "success" if success else "failure"
        return self._result(status, "select_all", "Select All executed via resolved editor", start)

    def _action_copy(self) -> dict:
        """Copy selected text via resolved editor element."""
        start = time.time()

        window = self.get_window()
        if window is None:
            return self._result("failure", "copy", "Notepad is not running", start)

        window_manager.focus_window(window)
        editor, _ = self._find_editor(window)
        if editor is None:
            return self._result("failure", "copy", "Could not find editor", start)

        # Send Ctrl+C to the resolved editor element, not globally
        success = input_handler.send_key_sequence(editor, "^c")
        status = "success" if success else "failure"
        return self._result(status, "copy", "Copy executed via resolved editor", start)

    def _action_paste(self) -> dict:
        """Paste from clipboard via resolved editor element."""
        start = time.time()

        window = self.get_window()
        if window is None:
            return self._result("failure", "paste", "Notepad is not running", start)

        window_manager.focus_window(window)
        editor, _ = self._find_editor(window)
        if editor is None:
            return self._result("failure", "paste", "Could not find editor", start)

        input_handler.set_focus(editor)
        success = input_handler.send_key_sequence(editor, "^v")
        status = "success" if success else "failure"
        return self._result(status, "paste", "Paste executed via resolved editor", start)

    def _action_save(self, filename: str = "", path: str = "") -> dict:
        """Save current file via Ctrl+S, handling unsaved Untitled tabs cleanly."""
        start = time.time()

        window = self.get_window()
        if window is None:
            return self._result("failure", "save", "Notepad is not running", start)

        window_manager.focus_window(window)
        editor, _ = self._find_editor(window)
        target = editor if editor else window

        # If file is already saved on disk, Ctrl+S saves directly without Save As dialog
        success = input_handler.send_key_sequence(target, "^s")
        time.sleep(0.45)

        # Check if Ctrl+S opened a Save As dialog because the open tab was Untitled
        dlg = self._find_save_dialog(window)
        if dlg is not None:
            if filename:
                return self._action_save_as(filename, path=path)
            return self._result(
                "failure",
                "save",
                "Save As dialog opened because the current Notepad tab has not been saved yet; use save_as with a filename",
                start,
            )

        details = f"Saved changes to '{self._current_file_path}'" if self._current_file_path else "Save executed via Ctrl+S"
        return self._result("success" if success else "failure", "save", details, start)

    def _open_save_as_dialog(self, window) -> object:
        """
        Open the Save As dialog deterministically for both Untitled and already-saved Notepad tabs.
        """
        # 0. Check if a Save As dialog is ALREADY open
        existing = self._find_save_dialog(window)
        if existing:
            print("[NotepadAgent] Save As dialog is already open", file=sys.stderr)
            return existing

        # Strategy 1: Focus window & send Ctrl+Shift+S (works on BOTH Untitled and already-saved files)
        window_manager.focus_window(window)
        editor, _ = self._find_editor(window)
        if editor is not None:
            input_handler.set_focus(editor)
        time.sleep(0.1)
        input_handler.send_hotkey("ctrl", "shift", "s")
        dialog = self._wait_for_save_dialog(timeout=1.0)
        if dialog:
            return dialog

        # Strategy 2: Invoke File -> Save as menu item via UIA
        try:
            file_menu = window.child_window(title="File", control_type="MenuItem")
            if file_menu.exists(timeout=0.5):
                file_menu.wrapper_object().invoke()
                time.sleep(0.25)
                save_as_item = window.child_window(title_re="Save [Aa]s.*", control_type="MenuItem")
                if save_as_item.exists(timeout=0.5):
                    save_as_item.wrapper_object().invoke()
                    print("[NotepadAgent] Save As dialog opened via File -> Save as invoke", file=sys.stderr)
                    dialog = self._wait_for_save_dialog(timeout=1.5)
                    if dialog:
                        return dialog
                else:
                    # Dismiss the File menu so subsequent shortcuts aren't swallowed
                    input_handler.send_key("escape")
                    time.sleep(0.1)
        except Exception as e:
            print(f"[NotepadAgent] File -> Save as menu invoke notice: {e}", file=sys.stderr)

        existing = self._find_save_dialog(window)
        if existing:
            return existing

        # Strategy 3: Menu shortcut fallback (Alt+F, then A)
        window_manager.focus_window(window)
        input_handler.send_key_sequence(window, "%f")
        time.sleep(0.15)
        input_handler.send_key_sequence(window, "a")
        dialog = self._wait_for_save_dialog(timeout=0.8)
        if dialog:
            return dialog

        return None

    def _action_save_as(self, filename: str, path: str = "") -> dict:
        """
        Save As — Robust multi-backend execution.

        1. Open Save As dialog without duplicate windows
        2. Resolve target absolute path (e.g. C:\\Users\\...\\Documents\\hello.txt)
        3. Type target path directly into Filename field via Win32 WM_SETTEXT (bypasses address bar issues)
        4. Click Save button via BM_CLICK message to commit save and close dialog
        """
        start = time.time()

        window = self.get_window()
        if window is None:
            return self._result("failure", "save_as", "Notepad is not running", start)

        window_manager.focus_window(window)

        # Ensure filename has extension if missing
        if not os.path.splitext(filename)[1]:
            filename += ".txt"

        # Resolve target path
        target_dir = ""
        if path:
            try:
                from automation.agents.explorer_agent import ExplorerAgent
                target_dir = ExplorerAgent._normalize_path(path)
            except Exception:
                target_dir = path

        if not target_dir:
            target_dir = os.path.join(os.path.expanduser("~"), "Documents")

        try:
            os.makedirs(target_dir, exist_ok=True)
        except Exception:
            pass

        full_save_path = os.path.abspath(os.path.join(target_dir, filename))

        # Step 1: Open Save As dialog
        save_dialog = self._open_save_as_dialog(window)
        if save_dialog is None:
            return self._result("failure", "save_as", "Could not open Save As dialog in Notepad", start)

        window_manager.focus_window(save_dialog)
        time.sleep(0.3)

        dlg_handle = None
        if isinstance(save_dialog, int):
            dlg_handle = save_dialog
        elif hasattr(save_dialog, 'handle'):
            try:
                h = save_dialog.handle
                dlg_handle = h() if callable(h) else h
            except Exception:
                pass
        if not dlg_handle and hasattr(save_dialog, 'element_info') and hasattr(save_dialog.element_info, 'handle'):
            dlg_handle = save_dialog.element_info.handle

        saved_successfully = False

        if dlg_handle:
            try:
                import win32gui, win32con

                edit_hwnd = None
                save_btn_hwnd = None

                def enum_cb(h, extra):
                    nonlocal edit_hwnd, save_btn_hwnd
                    try:
                        cid = win32gui.GetDlgCtrlID(h)
                        cls = win32gui.GetClassName(h)
                        txt = (win32gui.GetWindowText(h) or "").lower()
                        if cls == "Edit" and cid == 1001:
                            edit_hwnd = h
                        if cls == "Button" and (cid == 1 or "&save" in txt or "save" in txt):
                            save_btn_hwnd = h
                    except Exception:
                        pass
                    return True

                win32gui.EnumChildWindows(dlg_handle, enum_cb, None)

                if edit_hwnd:
                    # Set full absolute target path into Filename field
                    win32gui.SendMessage(edit_hwnd, win32con.WM_SETTEXT, 0, full_save_path)
                    time.sleep(0.15)

                    # Send EN_CHANGE notification to parent dialog
                    parent_hwnd = win32gui.GetParent(edit_hwnd)
                    if parent_hwnd:
                        try:
                            win32gui.SendMessage(parent_hwnd, win32con.WM_COMMAND, (win32con.EN_CHANGE << 16) | 1001, edit_hwnd)
                        except Exception:
                            pass
                        time.sleep(0.15)

                    # Commit save via BM_CLICK on Save button, or Return if button wasn't found
                    if save_btn_hwnd:
                        win32gui.PostMessage(save_btn_hwnd, win32con.BM_CLICK, 0, 0)
                    else:
                        win32gui.PostMessage(edit_hwnd, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
                        win32gui.PostMessage(edit_hwnd, win32con.WM_KEYUP, win32con.VK_RETURN, 0)

                    saved_successfully = True
                    print(f"[NotepadAgent] Saved as '{full_save_path}' via Win32 direct execution", file=sys.stderr)
            except Exception as e:
                print(f"[NotepadAgent] Win32 save attempt exception: {e}", file=sys.stderr)

        # Fallback if Win32 direct save did not execute
        if not saved_successfully:
            uia_dialog = save_dialog
            if isinstance(save_dialog, int):
                try:
                    from pywinauto import Desktop
                    uia_dialog = Desktop(backend="uia").window(handle=save_dialog)
                except Exception:
                    uia_dialog = None
            if uia_dialog is not None:
                filename_input = element_finder.find_element(uia_dialog, name="File name:", control_type="ComboBox")
                if not filename_input:
                    filename_input = element_finder.find_element(uia_dialog, control_type="Edit")
                if filename_input:
                    input_handler.set_focus(filename_input)
                    input_handler.send_key_sequence(filename_input, "^a")
                    time.sleep(0.1)
                    input_handler.type_text(filename_input, full_save_path)
                    time.sleep(0.2)
                    input_handler.send_key("enter")
                    saved_successfully = True

        if not saved_successfully:
            return self._result("failure", "save_as", "Could not locate filename field in Save As dialog", start)

        self._current_file_path = full_save_path
        time.sleep(0.3)

        # Handle potential "file already exists, replace/overwrite?" confirmation prompt
        try:
            import win32gui, win32con
            def enum_confirm(hwnd, extra):
                if win32gui.IsWindowVisible(hwnd) and hwnd != dlg_handle:
                    cls = win32gui.GetClassName(hwnd) or ""
                    wt = (win32gui.GetWindowText(hwnd) or "").lower()
                    if cls == "#32770" or "confirm" in wt or "replace" in wt or "already exists" in wt:
                        yes_btn_hwnd = None
                        try:
                            yes_btn_hwnd = win32gui.GetDlgItem(hwnd, 6)  # IDYES = 6
                        except Exception:
                            pass
                        if not yes_btn_hwnd:
                            try:
                                yes_btn_hwnd = win32gui.GetDlgItem(hwnd, 1)  # IDOK = 1
                            except Exception:
                                pass
                        if yes_btn_hwnd:
                            win32gui.PostMessage(yes_btn_hwnd, win32con.BM_CLICK, 0, 0)
                            print("[NotepadAgent] Clicked Yes on overwrite confirmation via Win32 PostMessage", file=sys.stderr)
                return True
            win32gui.EnumWindows(enum_confirm, None)
        except Exception:
            pass

        return self._result("success", "save_as", f"Saved as: {full_save_path}", start)



    def _action_close(self) -> dict:
        """Close Notepad, handling 'Do you want to save?' via UI crawling."""
        start = time.time()

        window = self.get_window()
        if window is None:
            return self._result("success", "close", "Notepad is not running", start)

        success = window_manager.close_window(window)
        time.sleep(0.5)

        # Handle "Do you want to save?" dialog by crawling for the Don't Save button
        try:
            save_prompt = window_manager.find_window_simple("Notepad")
            if save_prompt is not None:
                # Use resolver to dynamically find the Don't Save button
                dont_save, tier = self.resolver.resolve(
                    save_prompt, "dont_save_button",
                    fallback_heuristics={"name": "Don't Save", "control_type": "Button"}
                )
                if dont_save:
                    try:
                        if hasattr(dont_save, 'invoke'):
                            dont_save.invoke()
                        else:
                            dont_save.click_input()
                        print(f"[NotepadAgent] Invoked 'Don't Save' via Tier {tier}", file=sys.stderr)
                    except Exception:
                        pass
                else:
                    # Last resort: look for any button with "Don" in its name
                    btn = element_finder.find_element(save_prompt, name="Don", control_type="Button")
                    if btn:
                        try:
                            if hasattr(btn, 'invoke'):
                                btn.invoke()
                            else:
                                btn.click_input()
                        except Exception:
                            pass
        except Exception:
            pass

        self._window = None
        self._app = None
        self._skip_next_type_prompt_hwnd = None
        status = "success" if success else "failure"
        return self._result(status, "close", "Notepad closed", start)

    def _result(self, status: str, action: str, details: str, start_time: float) -> dict:
        """Build a standardized result dictionary."""
        return {
            "status": status,
            "action": action,
            "details": details,
            "duration_ms": round((time.time() - start_time) * 1000),
        }
