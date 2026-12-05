"""Context-aware folder resolution, search, and file ranking for ExplorerAgent."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
import os
import re
import shutil
import time
from typing import Iterable, Optional
from urllib.parse import unquote, urlparse

# Media and document extensions grouped by user-intent category.
CATEGORY_EXTENSIONS: dict[str, set[str]] = {
    "video": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".mpg", ".mpeg", ".ts"},
    "image": {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic", ".heif", ".tiff", ".svg", ".raw", ".cr2", ".nef"},
    "audio": {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".wma", ".opus"},
    "document": {".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".odt", ".xls", ".xlsx", ".csv", ".ppt", ".pptx"},
    "archive": {".zip", ".rar", ".7z", ".tar", ".gz", ".iso"},
    "code": {".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css", ".json", ".java", ".cpp", ".c", ".cs"},
}

CATEGORY_KEYWORDS: dict[str, set[str]] = {
    "video": {"movie", "movies", "film", "films", "video", "videos", "clip", "clips", "episode", "series", "show", "cinema"},
    "image": {"photo", "photos", "pic", "pics", "picture", "pictures", "image", "images", "screenshot", "screenshots", "wallpaper", "snap", "selfie"},
    "audio": {"song", "songs", "music", "audio", "track", "tracks", "podcast", "recording", "voice"},
    "document": {"doc", "docs", "document", "documents", "file", "pdf", "notes", "note", "sheet", "spreadsheet", "slides", "presentation", "report", "resume", "cv"},
    "archive": {"zip", "archive", "compressed", "iso"},
}

# Filler and type words stripped when extracting the core name tokens from a natural-language query.
FILLER_WORDS = {
    "a", "an", "the", "my", "this", "that", "some", "any", "please", "open", "find", "search",
    "look", "for", "named", "called", "titled", "with", "from", "in", "on", "at", "to", "of",
    "file", "files", "item", "folder", "directory", "movie", "movies", "film", "films", "video",
    "videos", "clip", "photo", "photos", "pic", "pics", "picture", "pictures", "image", "images",
    "document", "documents", "doc", "song", "songs", "music", "audio", "track",
}

UNRELIABLE_EXTENSIONS = {".tmp", ".part", ".crdownload", ".download", ".lnk", ".url", ".ini", ".db", ".log", ".torrent"}
PREFERRED_GENERAL_EXTENSIONS = {
    ".pdf", ".docx", ".doc", ".txt", ".xlsx", ".pptx", ".mp4", ".mkv", ".avi", ".mov",
    ".jpg", ".jpeg", ".png", ".webp", ".mp3", ".wav", ".flac", ".zip", ".py", ".md",
}

SKIP_DIR_NAMES = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", "$recycle.bin",
    "system volume information", "appdata", "windows", "programdata", "recovery",
    "anaconda3", "miniconda3", "program files", "program files (x86)", "site-packages",
}

KNOWN_SHELL_GUIDS = {
    "desktop": "Desktop",
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "documents": "Personal",
    "pictures": "My Pictures",
    "videos": "My Video",
    "music": "My Music",
}

FOLDER_ALIASES: dict[str, list[str]] = {
    "movies": ["Videos", "Movies", "Downloads"],
    "films": ["Videos", "Movies", "Downloads"],
    "photos": ["Pictures", "Pictures\\Camera Roll", "Pictures\\Screenshots", "Downloads"],
    "images": ["Pictures", "Pictures\\Screenshots", "Downloads"],
    "screenshots": ["Pictures\\Screenshots", "OneDrive\\Pictures\\Screenshots", "Desktop"],
    "camera roll": ["Pictures\\Camera Roll", "OneDrive\\Pictures\\Camera Roll"],
}


@dataclass
class SearchCandidate:
    """A candidate file or folder discovered during search."""

    path: str
    name: str
    is_dir: bool = False
    size: int = 0
    mtime: float = 0.0
    source: str = "filesystem"
    kind: str = ""
    score: float = 0.0
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "name": self.name,
            "folder": os.path.dirname(self.path),
            "ext": os.path.splitext(self.name)[1].lower(),
            "is_dir": self.is_dir,
            "size": self.size,
            "source": self.source,
            "kind": self.kind,
            "score": round(self.score, 2),
            "reason": self.reason,
        }


def get_known_folders() -> dict[str, str]:
    """Return resolved Windows user shell folders (Desktop, Downloads, Documents, Pictures, Videos, Music)."""
    home = os.path.expanduser("~")
    onedrive = os.path.join(home, "OneDrive")
    folders: dict[str, str] = {}

    reg_paths: dict[str, str] = {}
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            for label, value_name in KNOWN_SHELL_GUIDS.items():
                try:
                    raw, _ = winreg.QueryValueEx(key, value_name)
                    expanded = os.path.expandvars(str(raw))
                    if os.path.isdir(expanded):
                        reg_paths[label] = expanded
                except OSError:
                    continue
    except Exception:
        pass

    for label in KNOWN_SHELL_GUIDS:
        cap = label.capitalize()
        candidates = [
            reg_paths.get(label, ""),
            os.path.join(onedrive, cap),
            os.path.join(home, cap),
        ]
        for cand in candidates:
            if cand and os.path.isdir(cand):
                folders[label] = cand
                break
        else:
            folders[label] = os.path.join(home, cap)
    return folders


def get_available_drives() -> list[str]:
    """List existing Windows drive roots such as ['C:\\\\', 'D:\\\\']."""
    drives = []
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        root = f"{letter}:\\"
        if os.path.isdir(root):
            drives.append(root)
    return drives


def _clean_folder_query(raw: str) -> str:
    cleaned = raw.strip().strip("'\"")
    cleaned = re.sub(r"^(?:in|to|into|at|from|inside|go\s+to|navigate\s+to|open)\s+", "", cleaned, flags=re.I).strip()
    cleaned = re.sub(r"^(?:the|my)\s+", "", cleaned, flags=re.I).strip()
    cleaned = re.sub(r"\s+(?:folder|directory|dir)$", "", cleaned, flags=re.I).strip()
    return cleaned


def _search_subdir(roots: Iterable[str], query: str, max_depth: int = 3, max_seconds: float = 1.2) -> Optional[str]:
    """Find the best matching subdirectory under `roots` using bounded BFS."""
    q_lower = query.lower().strip()
    if not q_lower:
        return None
    q_tokens = [t for t in re.split(r"[\s_\-]+", q_lower) if t]
    deadline = time.monotonic() + max_seconds
    best_path = None
    best_score = 0.0

    visited: set[str] = set()
    queue: list[tuple[str, int]] = []
    for r in roots:
        if r and os.path.isdir(r):
            norm = os.path.normcase(os.path.abspath(r))
            if norm not in visited:
                visited.add(norm)
                queue.append((r, 0))

    while queue and time.monotonic() < deadline:
        current, depth = queue.pop(0)
        if depth >= max_depth:
            continue
        try:
            with os.scandir(current) as it:
                for entry in it:
                    if time.monotonic() >= deadline:
                        break
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    name_low = entry.name.lower()
                    if name_low.startswith(".") or name_low in SKIP_DIR_NAMES:
                        continue
                    score = 0.0
                    if name_low == q_lower:
                        return entry.path
                    if name_low.startswith(q_lower):
                        score = 85.0 - depth * 3
                    elif q_tokens and all(t in name_low for t in q_tokens):
                        score = 72.0 - depth * 3
                    elif q_lower in name_low and len(q_lower) >= 3:
                        score = 60.0 - depth * 3
                    if score > best_score:
                        best_score = score
                        best_path = entry.path
                    norm = os.path.normcase(entry.path)
                    if norm not in visited:
                        visited.add(norm)
                        queue.append((entry.path, depth + 1))
        except OSError:
            continue

    return best_path


def resolve_folder(target: str, current_path: str = "", last_created: str = "") -> Optional[str]:
    """Resolve a user folder reference (exact path, drive, known folder, alias, or nested subfolder) to an existing directory."""
    if not target:
        return current_path if current_path and os.path.isdir(current_path) else os.path.expanduser("~")

    raw = target.strip().strip("'\"")
    expanded = os.path.expandvars(os.path.expanduser(raw))
    if os.path.isdir(expanded):
        return os.path.abspath(expanded)

    known = get_known_folders()
    home = os.path.expanduser("~")
    onedrive = os.path.join(home, "OneDrive")
    cleaned = _clean_folder_query(raw)
    c_low = cleaned.lower()

    if c_low in ("that", "this", "created", "that created", "last created") or "that folder" in raw.lower() or "this folder" in raw.lower():
        if last_created and os.path.isdir(last_created):
            return last_created

    if c_low in ("home", "user", "profile"):
        return home
    if c_low in known:
        return known[c_low]

    # "<letter> drive" or "<letter>:" (any drive letter)
    drive_only = re.fullmatch(r"([a-zA-Z])\s*(?:drive|:|\\|/)?", c_low)
    if drive_only:
        root = f"{drive_only.group(1).upper()}:\\"
        if os.path.isdir(root):
            return root

    # "<folder> in <drive> drive"
    in_drive = re.match(r"(.+?)\s+in\s+([a-zA-Z])\s*(?:drive|:)$", c_low, re.I)
    if in_drive:
        sub, letter = _clean_folder_query(in_drive.group(1)), in_drive.group(2).upper()
        drive_root = f"{letter}:\\"
        direct = os.path.join(drive_root, sub)
        if os.path.isdir(direct):
            return direct
        found = _search_subdir([drive_root], sub, max_depth=3)
        if found:
            return found

    # "<subfolder> in <parent>"
    in_parent = re.match(r"(.+?)\s+(?:in|inside|under|from)\s+(.+)$", c_low, re.I)
    if in_parent:
        sub = _clean_folder_query(in_parent.group(1))
        parent_resolved = resolve_folder(in_parent.group(2), current_path=current_path, last_created=last_created)
        if parent_resolved and os.path.isdir(parent_resolved):
            direct = os.path.join(parent_resolved, sub)
            if os.path.isdir(direct):
                return direct
            found = _search_subdir([parent_resolved], sub, max_depth=3)
            if found:
                return found

    # Slash-separated partial path such as "documents/projects" or "downloads/aura"
    if "/" in cleaned or "\\" in cleaned:
        parts = [p for p in re.split(r"[\\/]+", cleaned) if p]
        if parts:
            base = resolve_folder(parts[0], current_path=current_path, last_created=last_created)
            if base and os.path.isdir(base):
                cur = base
                for part in parts[1:]:
                    direct = os.path.join(cur, part)
                    if os.path.isdir(direct):
                        cur = direct
                    else:
                        matched = _search_subdir([cur], part, max_depth=2)
                        if not matched:
                            cur = None
                            break
                        cur = matched
                if cur and os.path.isdir(cur):
                    return cur

    if "program files" in c_low:
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        if os.path.isdir(pf):
            return pf

    # Category aliases such as "movies", "photos", "screenshots"
    if c_low in FOLDER_ALIASES:
        for rel in FOLDER_ALIASES[c_low]:
            for base in [home, onedrive, *get_available_drives()]:
                cand = os.path.join(base, rel)
                if os.path.isdir(cand):
                    return cand

    # General bounded folder search across current dir, known folders, home, and secondary drive roots.
    roots = [current_path, known.get("downloads", ""), known.get("documents", ""), known.get("desktop", ""),
             known.get("videos", ""), known.get("pictures", ""), home, onedrive]
    for drv in get_available_drives():
        if drv.upper() != "C:\\":
            roots.append(drv)
    return _search_subdir(roots, cleaned, max_depth=3, max_seconds=1.0)


def split_folder_and_query(raw: str, current_path: str = "", last_created: str = "") -> tuple[Optional[str], str]:
    """Split strings like 'documents/rep' or 'inception in downloads' into (folder_path_or_None, file_query)."""
    text = raw.strip().strip("'\"")
    if not text:
        return None, ""

    in_match = re.match(r"(.+?)\s+(?:in|inside|from|under)\s+(.+)$", text, re.I)
    if in_match:
        folder = resolve_folder(in_match.group(2), current_path=current_path, last_created=last_created)
        if folder:
            return folder, in_match.group(1).strip()

    if "/" in text or "\\" in text:
        parent, leaf = os.path.split(text.replace("/", "\\"))
        if parent and leaf:
            folder = resolve_folder(parent, current_path=current_path, last_created=last_created)
            if folder:
                return folder, leaf.strip()

    return None, text


def parse_media_context(query: str) -> tuple[Optional[str], list[str], list[str]]:
    """Extract (expected_category, core_tokens, all_tokens) from a user file/media query."""
    raw_tokens = [t for t in re.split(r"[\s_\-./\\,;:'\"]+", query.lower()) if t]
    expected_cat: Optional[str] = None
    for tok in raw_tokens:
        for cat, keywords in CATEGORY_KEYWORDS.items():
            if tok in keywords:
                expected_cat = cat
                break
        if expected_cat:
            break

    core_tokens = [t for t in raw_tokens if t not in FILLER_WORDS]
    if not core_tokens:
        core_tokens = raw_tokens[:]
    return expected_cat, core_tokens, raw_tokens


def _url_to_path(url: str) -> Optional[str]:
    if not url or not url.lower().startswith("file:///"):
        return None
    parsed = urlparse(url)
    path = unquote(parsed.path).lstrip("/").replace("/", "\\")
    return path if os.path.exists(path) else None


def get_open_explorer_windows() -> list[dict]:
    """Inspect open File Explorer windows via Shell.Application COM."""
    results = []
    try:
        import win32com.client
        shell = win32com.client.Dispatch("Shell.Application")
        windows = shell.Windows()
        for idx in range(windows.Count):
            win = windows.Item(idx)
            if win is None:
                continue
            try:
                loc_url = getattr(win, "LocationURL", "") or ""
                hwnd = getattr(win, "HWND", 0) or 0
                doc = getattr(win, "Document", None)
                items = []
                if doc is not None:
                    folder_items = doc.Folder.Items()
                    limit = min(folder_items.Count, 200)
                    for i in range(limit):
                        it = folder_items.Item(i)
                        items.append({
                            "name": (os.path.basename(it_path) if (it_path := getattr(it, "Path", "") or "") and os.path.isabs(it_path) else (getattr(it, "Name", "") or "")),
                            "path": it_path,
                            "is_dir": bool(getattr(it, "IsFolder", False)),
                            "size": int(getattr(it, "Size", 0) or 0),
                        })
                results.append({
                    "hwnd": hwnd,
                    "url": loc_url,
                    "folder_path": _url_to_path(loc_url),
                    "items": items,
                    "shell_window": win,
                })
            except Exception:
                continue
    except Exception:
        pass
    return results


def navigate_explorer_window(hwnd: int, target_path: str) -> bool:
    """Navigate an existing File Explorer window to `target_path` if present."""
    if not hwnd or not target_path:
        return False
    for info in get_open_explorer_windows():
        if info["hwnd"] == hwnd:
            try:
                info["shell_window"].Navigate(target_path)
                return True
            except Exception:
                return False
    return False


def get_selected_explorer_paths(hwnd: int = 0) -> list[str]:
    """Return full paths of currently selected items in an open File Explorer window."""
    paths: list[str] = []
    for info in get_open_explorer_windows():
        if hwnd and info.get("hwnd") != hwnd:
            continue
        if info.get("selected_paths"):
            for p in info["selected_paths"]:
                if p and os.path.exists(p):
                    paths.append(os.path.abspath(p))
            if paths:
                return paths
        win = info.get("shell_window")
        if win is None:
            continue
        try:
            doc = getattr(win, "Document", None)
            if doc is None:
                continue
            selected = doc.SelectedItems()
            count = int(getattr(selected, "Count", 0) or 0)
            for idx in range(min(count, 200)):
                it = selected.Item(idx)
                it_path = (getattr(it, "Path", "") or "").strip()
                if it_path and os.path.exists(it_path):
                    paths.append(os.path.abspath(it_path))
        except Exception:
            continue
        if paths:
            return paths
    return paths


def _read_uia_explorer_items(hwnd: int = 0) -> list[SearchCandidate]:
    """Fallback UIA reader for visible items in an active File Explorer window (e.g. search-ms results)."""
    candidates: list[SearchCandidate] = []
    try:
        import uiautomation as auto
        win = auto.ControlFromHandle(hwnd) if hwnd else auto.WindowControl(ClassName="CabinetWClass", searchDepth=1)
        if not win.Exists(0.5, 0.1):
            return candidates
        list_ctrl = win.ListControl(ClassName="UIItemsView", searchDepth=8)
        if not list_ctrl.Exists(0.5, 0.1):
            return candidates
        for child in list_ctrl.GetChildren()[:200]:
            name = (child.Name or "").strip()
            if name:
                candidates.append(SearchCandidate(path=name, name=name, source="explorer_ui"))
    except Exception:
        pass
    return candidates


def _query_windows_search_index(tokens: list[str], scope_folder: Optional[str] = None, limit: int = 80) -> list[SearchCandidate]:
    """Query Windows Search Index (SYSTEMINDEX) for fast whole-PC discovery."""
    if not tokens:
        return []
    candidates: list[SearchCandidate] = []
    try:
        import win32com.client
        conn = win32com.client.Dispatch("ADODB.Connection")
        conn.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
        safe_tokens = [t.replace("'", "''") for t in tokens if len(t) >= 2]
        if not safe_tokens:
            conn.Close()
            return []
        where_parts = [f"System.ItemName LIKE '%{t}%'" for t in safe_tokens[:4]]
        if scope_folder and os.path.isdir(scope_folder):
            safe_scope = scope_folder.replace("\\", "/").replace("'", "''")
            where_sql = f"SCOPE='file:{safe_scope}' AND ({' OR '.join(where_parts)})"
        else:
            where_sql = " OR ".join(where_parts)
        sql = (
            f"SELECT TOP {limit} System.ItemName, System.ItemPathDisplay, System.Kind, System.Size, System.DateModified "
            f"FROM SYSTEMINDEX WHERE {where_sql}"
        )
        rs, _ = conn.Execute(sql)
        while not rs.EOF:
            path = rs.Fields("System.ItemPathDisplay").Value
            name = rs.Fields("System.ItemName").Value
            kind_val = rs.Fields("System.Kind").Value
            size_val = rs.Fields("System.Size").Value
            if path and name and os.path.exists(path):
                low_path = path.lower()
                if any(f"\\{skip}\\" in low_path for skip in SKIP_DIR_NAMES):
                    rs.MoveNext()
                    continue
                kind_str = ",".join(kind_val) if isinstance(kind_val, (tuple, list)) else str(kind_val or "")
                is_dir = os.path.isdir(path)
                candidates.append(SearchCandidate(
                    path=path,
                    name=name,
                    is_dir=is_dir,
                    size=int(size_val or 0),
                    source="windows_index",
                    kind=kind_str.lower(),
                ))
            rs.MoveNext()
        conn.Close()
    except Exception:
        pass
    return candidates


def _scan_directories(
    roots: list[str],
    max_depth: int = 4,
    max_entries: int = 12000,
    max_seconds: float = 1.5,
) -> list[SearchCandidate]:
    """Fast bounded os.scandir traversal across `roots`."""
    candidates: list[SearchCandidate] = []
    seen_dirs: set[str] = set()
    queue: list[tuple[str, int]] = []
    for root in roots:
        if root and os.path.isdir(root):
            norm = os.path.normcase(os.path.abspath(root))
            if norm not in seen_dirs:
                seen_dirs.add(norm)
                queue.append((root, 0))

    deadline = time.monotonic() + max_seconds
    scanned = 0
    while queue and time.monotonic() < deadline and scanned < max_entries:
        cur, depth = queue.pop(0)
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    scanned += 1
                    if scanned >= max_entries or time.monotonic() >= deadline:
                        break
                    name_low = entry.name.lower()
                    if name_low.startswith("~$"):
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        continue
                    if is_dir:
                        if name_low.startswith(".") or name_low in SKIP_DIR_NAMES:
                            continue
                        candidates.append(SearchCandidate(path=entry.path, name=entry.name, is_dir=True, source="filesystem"))
                        if depth + 1 < max_depth:
                            norm = os.path.normcase(entry.path)
                            if norm not in seen_dirs:
                                seen_dirs.add(norm)
                                queue.append((entry.path, depth + 1))
                    else:
                        try:
                            st = entry.stat(follow_symlinks=False)
                            size, mtime = st.st_size, st.st_mtime
                        except OSError:
                            size, mtime = 0, 0.0
                        candidates.append(SearchCandidate(
                            path=entry.path,
                            name=entry.name,
                            is_dir=False,
                            size=size,
                            mtime=mtime,
                            source="filesystem",
                        ))
        except OSError:
            continue
    return candidates


def _default_search_roots(expected_cat: Optional[str], current_path: str = "", last_created: str = "") -> list[str]:
    """Order search roots by category context so media/documents are checked first."""
    known = get_known_folders()
    priority_by_cat = {
        "video": ["videos", "downloads", "desktop", "documents", "pictures", "music"],
        "image": ["pictures", "downloads", "desktop", "documents", "videos", "music"],
        "audio": ["music", "downloads", "videos", "documents", "desktop", "pictures"],
        "document": ["documents", "downloads", "desktop", "pictures", "videos", "music"],
    }
    order = priority_by_cat.get(expected_cat or "", ["downloads", "documents", "desktop", "videos", "pictures", "music"])
    roots = []
    if last_created and os.path.isdir(last_created):
        roots.append(last_created)
    if current_path and os.path.isdir(current_path):
        roots.append(current_path)
    for key in order:
        if key in known:
            roots.append(known[key])
    # Include Pictures subfolders explicitly for photo searches
    pics = known.get("pictures", "")
    if pics:
        for sub in ("Camera Roll", "Screenshots", "Saved Pictures"):
            sub_path = os.path.join(pics, sub)
            if os.path.isdir(sub_path):
                roots.append(sub_path)
    # Include secondary drive roots (D:\, E:\, etc.)
    for drv in get_available_drives():
        if drv.upper() != "C:\\":
            roots.append(drv)
    return roots


def _extension_category(ext: str) -> Optional[str]:
    for cat, exts in CATEGORY_EXTENSIONS.items():
        if ext in exts:
            return cat
    return None


def score_candidate(
    cand: SearchCandidate,
    query: str,
    expected_cat: Optional[str],
    core_tokens: list[str],
    preferred_folder: Optional[str] = None,
    prefer_files: bool = True,
) -> tuple[float, str]:
    """Score a candidate by partial/fuzzy name match, file-type context, and reliability."""
    name_low = cand.name.lower()
    stem, ext = os.path.splitext(name_low)
    stem_words = [w for w in re.split(r"[\s_\-.()\[\]]+", stem) if w]
    parent_low = os.path.dirname(cand.path).lower()
    q_clean = " ".join(core_tokens).strip() or query.strip().lower()
    reasons: list[str] = []

    # 1. Name matching (supports partial / half-names and fuzzy spelling)
    name_score = 0.0
    if name_low == query.strip().lower() or name_low == q_clean:
        name_score = 100.0
        reasons.append("exact filename")
    elif stem == q_clean:
        name_score = 92.0
        reasons.append("exact name")
    elif core_tokens and all(any(w.startswith(tok) for w in stem_words) for tok in core_tokens):
        name_score = 80.0
        reasons.append("word-prefix match")
    elif q_clean and stem.startswith(q_clean):
        name_score = 76.0
        reasons.append("name prefix")
    elif core_tokens and all(tok in stem for tok in core_tokens):
        name_score = 68.0
        reasons.append("all keywords in name")
    elif q_clean and len(q_clean) >= 2 and q_clean in stem:
        name_score = 60.0
        reasons.append("partial name match")
    elif core_tokens:
        matched = sum(1 for tok in core_tokens if len(tok) >= 2 and (tok in stem or any(w.startswith(tok) for w in stem_words)))
        if matched:
            name_score = 48.0 * (matched / len(core_tokens))
            reasons.append("partial keyword match")
        else:
            # Check parent folder name + stem combined (e.g. "goa photo" -> folder "Goa Trip" + IMG_01.jpg)
            combined = f"{os.path.basename(parent_low)} {stem}"
            combo_hits = sum(1 for tok in core_tokens if len(tok) >= 2 and tok in combined)
            if combo_hits:
                name_score = 40.0 * (combo_hits / len(core_tokens))
                reasons.append("folder+file context match")

    # Fuzzy similarity boost for minor transcription/spelling differences
    if q_clean:
        ratio = SequenceMatcher(None, q_clean, stem[: max(len(q_clean) + 8, len(stem))]).ratio()
        if ratio >= 0.65:
            name_score = max(name_score, 32.0 + ratio * 30.0)
            if "fuzzy" not in " ".join(reasons) and name_score < 60:
                reasons.append("fuzzy name match")

    if name_score <= 0.0:
        return 0.0, ""

    score = name_score

    # 2. File vs directory preference and Explorer visibility
    if cand.is_dir:
        if prefer_files:
            score -= 25.0
    else:
        if prefer_files:
            score += 10.0

    if cand.source in ("explorer_window", "explorer_ui"):
        score += 12.0
        reasons.append("visible in Explorer")

    # 3. Context / media type matching
    file_cat = _extension_category(ext)
    if expected_cat and not cand.is_dir:
        if file_cat == expected_cat or expected_cat in cand.kind:
            score += 35.0
            reasons.append(f"{expected_cat} match")
        elif ext in UNRELIABLE_EXTENSIONS or (expected_cat == "video" and ext in {".srt", ".nfo", ".txt", ".sub", ".idx"}):
            score -= 40.0
            reasons.append("auxiliary/non-media file")
        elif file_cat and file_cat != expected_cat:
            score -= 15.0

    # 4. Reliability signals (avoid shortcuts, temp files, samples, empty files)
    if not cand.is_dir:
        if ext in UNRELIABLE_EXTENSIONS:
            score -= 35.0
            reasons.append("shortcut/temp")
        elif ext in PREFERRED_GENERAL_EXTENSIONS and not expected_cat:
            score += 8.0

        if "sample" in stem_words or "trailer" in stem_words:
            if expected_cat == "video":
                score -= 25.0
                reasons.append("sample/trailer")

        if cand.size == 0 and os.path.isfile(cand.path):
            score -= 15.0
        elif expected_cat == "video" and cand.size > 10 * 1024 * 1024:
            score += 12.0
            reasons.append("full-size video")

    # 5. Location relevance & recency tie-breaker
    if preferred_folder and os.path.normcase(cand.path).startswith(os.path.normcase(os.path.abspath(preferred_folder))):
        score += 22.0
        reasons.append("in requested folder")

    if cand.mtime:
        age_days = max(0.0, (time.time() - cand.mtime) / 86400.0)
        score += max(0.0, 5.0 - min(age_days / 30.0, 5.0))

    return score, ", ".join(reasons)


def search_and_rank(
    query: str,
    folder: Optional[str] = None,
    current_path: str = "",
    last_created: str = "",
    explorer_hwnd: int = 0,
    prefer_files: bool = True,
    limit: int = 10,
) -> list[SearchCandidate]:
    """Search live File Explorer items, local directories, and Windows Search Index, returning ranked results."""
    raw_query = query.strip()
    if not raw_query:
        return []

    resolved_folder = resolve_folder(folder, current_path=current_path, last_created=last_created) if folder else None
    if not resolved_folder:
        split_folder, split_query = split_folder_and_query(raw_query, current_path=current_path, last_created=last_created)
        if split_folder:
            resolved_folder = split_folder
            raw_query = split_query

    expected_cat, core_tokens, _ = parse_media_context(raw_query)

    # Deduplicate by normalized path (preserving richer metadata).
    pool: dict[str, SearchCandidate] = {}

    def add_candidate(cand: SearchCandidate):
        if cand.source == "explorer_ui" and not os.path.isabs(cand.path):
            # Upgrade matching real candidate already in pool rather than adding a pathless UI label
            cand_low = cand.name.lower()
            for existing in pool.values():
                ex_low = existing.name.lower()
                if ex_low == cand_low or os.path.splitext(ex_low)[0] == cand_low:
                    existing.source = "explorer_ui"
                    return
            # Try resolving relative to active/requested folder before discarding
            base_dir = resolved_folder or (current_path if current_path and os.path.isdir(current_path) else "")
            if base_dir:
                direct = os.path.join(base_dir, cand.name)
                if os.path.exists(direct):
                    cand.path = os.path.abspath(direct)
                    cand.is_dir = os.path.isdir(cand.path)
                else:
                    try:
                        with os.scandir(base_dir) as it:
                            for entry in it:
                                if os.path.splitext(entry.name)[0].lower() == cand_low:
                                    cand.path = entry.path
                                    cand.name = entry.name
                                    cand.is_dir = entry.is_dir(follow_symlinks=False)
                                    break
                    except OSError:
                        pass
            if not os.path.isabs(cand.path) or not os.path.exists(cand.path):
                return

        key = os.path.normcase(os.path.abspath(cand.path)) if os.path.isabs(cand.path) else cand.name.lower()
        existing = pool.get(key)
        if existing is None:
            pool[key] = cand
        else:
            if cand.source in ("explorer_window", "explorer_ui"):
                existing.source = cand.source
            if cand.size and not existing.size:
                existing.size = cand.size
            if cand.kind and not existing.kind:
                existing.kind = cand.kind

    # 1. Inspect open File Explorer window items (live "results showing" in Explorer)
    for win_info in get_open_explorer_windows():
        if explorer_hwnd and win_info["hwnd"] != explorer_hwnd:
            continue
        for item in win_info["items"]:
            p = item["path"] or item["name"]
            if p:
                add_candidate(SearchCandidate(
                    path=p,
                    name=item["name"] or os.path.basename(p),
                    is_dir=item["is_dir"],
                    size=item["size"],
                    source="explorer_window",
                ))
    if explorer_hwnd:
        for ui_cand in _read_uia_explorer_items(explorer_hwnd):
            add_candidate(ui_cand)

    # 2. Scan target folder (deep) or user priority folders (two passes so large secondary drives don't starve user libs)
    if resolved_folder and os.path.isdir(resolved_folder):
        for fs_cand in _scan_directories([resolved_folder], max_depth=5, max_seconds=1.5):
            add_candidate(fs_cand)
    else:
        all_roots = _default_search_roots(expected_cat, current_path=current_path, last_created=last_created)
        user_roots = [r for r in all_roots if os.path.normcase(r).startswith(os.path.normcase(os.path.expanduser("~")))]
        drive_roots = [r for r in all_roots if r not in user_roots]
        for fs_cand in _scan_directories(user_roots, max_depth=4, max_seconds=0.9):
            add_candidate(fs_cand)
        if drive_roots:
            for fs_cand in _scan_directories(drive_roots, max_depth=2, max_seconds=0.5):
                add_candidate(fs_cand)

    # 3. Query Windows Search Index for whole-PC/deep matches
    for idx_cand in _query_windows_search_index(core_tokens, scope_folder=resolved_folder):
        add_candidate(idx_cand)

    # 4. Score and rank all gathered candidates
    ranked: list[SearchCandidate] = []
    for cand in pool.values():
        sc, reason = score_candidate(
            cand,
            query=raw_query,
            expected_cat=expected_cat,
            core_tokens=core_tokens,
            preferred_folder=resolved_folder,
            prefer_files=prefer_files,
        )
        if sc >= 32.0:
            cand.score = sc
            cand.reason = reason
            ranked.append(cand)

    ranked.sort(key=lambda c: (c.score, c.size if expected_cat == "video" else 0, c.mtime), reverse=True)
    return ranked[:limit]


_CANCEL_WORDS = {"cancel", "no", "nope", "none", "neither", "never mind", "nevermind", "stop", "skip", "abort"}
_ORDINAL_MAP = {
    "1": 0, "one": 0, "first": 0, "1st": 0,
    "2": 1, "two": 1, "second": 1, "2nd": 1,
    "3": 2, "three": 2, "third": 2, "3rd": 2,
    "4": 3, "four": 3, "fourth": 3, "4th": 3,
    "5": 4, "five": 4, "fifth": 4, "5th": 4,
}


def needs_disambiguation(
    ranked: list[SearchCandidate],
    margin: float = 12.0,
    min_score: float = 55.0,
    max_choices: int = 4,
) -> list[SearchCandidate]:
    """Return close competing candidates when the top match is ambiguous, else []."""
    valid = [
        c for c in ranked
        if not c.is_dir
        and os.path.isfile(c.path)
        and os.path.splitext(c.name)[1].lower() not in UNRELIABLE_EXTENSIONS
    ]
    if len(valid) < 2:
        return []

    top_score = valid[0].score
    if top_score < min_score:
        return []

    close = [valid[0]]
    for cand in valid[1:]:
        if cand.score >= min_score and (top_score - cand.score) < margin:
            close.append(cand)
        if len(close) >= max_choices:
            break

    return close if len(close) >= 2 else []


def format_disambiguation_question(query: str, choices: list[SearchCandidate]) -> str:
    """Format a natural, speech-friendly clarification question listing candidate files."""
    parts = []
    for idx, cand in enumerate(choices, 1):
        folder_name = os.path.basename(os.path.dirname(cand.path)) or os.path.dirname(cand.path)
        parts.append(f"{idx}, {cand.name} in {folder_name}")
    if len(parts) == 2:
        listed = f"{parts[0]}, or {parts[1]}"
    else:
        listed = ", ".join(parts[:-1]) + f", or {parts[-1]}"
    return f"I found {len(choices)} matches for '{query}': {listed}. Which one should I open?"


def resolve_choice(answer: str, options: list[dict]) -> Optional[dict]:
    """Match a user's spoken/typed clarification answer against `options` (returns None on cancel/no match)."""
    if not answer or not options:
        return None
    cleaned = re.sub(r"[^\w\s.\-]", " ", answer.lower()).strip()
    tokens = [t for t in cleaned.split() if t]
    if not tokens:
        return None
    if cleaned in _CANCEL_WORDS or (len(tokens) <= 2 and any(t in _CANCEL_WORDS for t in tokens)):
        return None

    if "last" in tokens:
        return options[-1]

    for tok in tokens:
        if tok in _ORDINAL_MAP and tok != "one":
            idx = _ORDINAL_MAP[tok]
            if 0 <= idx < len(options):
                return options[idx]

    # Match against option filename, extension, or folder name
    best_opt = None
    best_hits = 0
    for opt in options:
        haystack = f"{opt.get('name', '')} {opt.get('folder', '')}".lower()
        hits = sum(1 for tok in tokens if len(tok) >= 2 and tok != "one" and tok in haystack)
        if hits > best_hits:
            best_hits = hits
            best_opt = opt
    if best_hits > 0:
        return best_opt

    if "one" in tokens:
        return options[0]
    return None


_LIST_SKIP_NAMES = {"desktop.ini", "thumbs.db", "$recycle.bin", "system volume information"}


def format_bytes(size: int) -> str:
    """Format a byte count as a human-readable string."""
    val = float(max(0, size))
    if val < 1024:
        return f"{int(val)} B"
    for unit in ("KB", "MB", "GB", "TB"):
        val /= 1024.0
        if val < 1024.0 or unit == "TB":
            fmt = f"{val:.1f}" if unit in ("KB", "MB") else f"{val:.2f}"
            return f"{fmt} {unit}"
    return f"{int(size)} B"


def _resolve_filter_category(filter_by: str) -> tuple[str, Optional[str], Optional[str]]:
    """Classify `filter_by` into (mode, category, ext). mode in {'all','folders','files','category','ext'}."""
    raw = (filter_by or "").strip().lower()
    if not raw or raw in ("all", "*"):
        return "all", None, None
    if raw in ("folder", "folders", "folders_only", "folders-only", "dir", "dirs", "directory", "directories"):
        return "folders", None, None
    if raw in ("file", "files", "files_only", "files-only"):
        return "files", None, None

    # Direct category names or keyword plurals ("photos", "screenshots", "videos", "code", etc.)
    if raw in CATEGORY_EXTENSIONS:
        return "category", raw, None
    singular = raw.rstrip("s") if len(raw) > 3 else raw
    for cat, keywords in CATEGORY_KEYWORDS.items():
        if raw in keywords or singular in keywords:
            return "category", cat, None
    if raw in ("code", "scripts", "source"):
        return "category", "code", None

    ext = raw if raw.startswith(".") else f".{raw}"
    if re.fullmatch(r"\.[a-z0-9]{1,8}", ext):
        return "ext", None, ext
    return "all", None, None


_SHELL_SORT_PROPS: dict[str, str] = {
    "name": "System.ItemNameDisplay",
    "date": "System.DateModified",
    "created": "System.DateCreated",
    "size": "System.Size",
    "type": "System.ItemTypeText",
}

_PROP_TO_SORT_KEY = {v.lower(): k for k, v in _SHELL_SORT_PROPS.items()}


def parse_sort_spec(sort_by: str = "name", order: str = "", default_key: str = "name") -> tuple[str, str]:
    """Parse user/model `sort_by` and `order` into canonical `(sort_key, 'asc'|'desc')`."""
    raw_sort = (sort_by or "").strip().lower()
    raw_order = (order or "").strip().lower()

    detected_order: Optional[str] = None
    for token in (raw_order, raw_sort):
        if not token:
            continue
        if any(w in token for w in ("descending", "desc", "reverse", "z to a", "z-a", "high to low", "newest first", "largest first")):
            detected_order = "desc"
            break
        if any(w in token for w in ("ascending", "asc", "a to z", "a-z", "low to high", "oldest first", "smallest first")):
            detected_order = "asc"
            break

    clean_sort = re.sub(
        r"\b(?:in\s+)?(?:descending|ascending|desc|asc|order|reverse|z\s*to\s*a|a\s*to\s*z|z-a|a-z)\b",
        " ",
        raw_sort,
    )
    clean_sort = re.sub(r"\s+", " ", clean_sort).strip()

    if not clean_sort:
        key = default_key if default_key in _SHELL_SORT_PROPS else "name"
        default_dir = "desc" if key in ("date", "created", "size") and not detected_order else "asc"
        return key, detected_order or default_dir

    if clean_sort in ("newest", "recent", "latest"):
        return "date", detected_order or "desc"
    if clean_sort in ("oldest",):
        return "date", detected_order or "asc"
    if clean_sort in ("date", "modified", "date modified", "time", "mtime"):
        return "date", detected_order or "desc"
    if clean_sort in ("created", "date created", "ctime"):
        return "created", detected_order or "desc"
    if clean_sort in ("largest", "biggest"):
        return "size", detected_order or "desc"
    if clean_sort in ("smallest",):
        return "size", detected_order or "asc"
    if clean_sort in ("size",):
        return "size", detected_order or "desc"
    if clean_sort in ("type", "kind", "extension", "ext"):
        return "type", detected_order or "asc"

    return "name", detected_order or "asc"


def sort_explorer_window(hwnd: int = 0, sort_by: str = "", order: str = "") -> dict:
    """Sort an open Windows File Explorer window in-place via Shell COM `Document.SortColumns`."""
    windows = get_open_explorer_windows()
    target_win = None
    for info in windows:
        if hwnd and info.get("hwnd") != hwnd:
            continue
        target_win = info
        break
    if target_win is None and windows:
        target_win = windows[0]

    default_key = "name"
    doc = None
    if target_win is not None:
        shell_win = target_win.get("shell_window")
        doc = getattr(shell_win, "Document", None) if shell_win is not None else None
        if doc is not None:
            try:
                cur_cols = str(getattr(doc, "SortColumns", "") or "").lower()
                for prop_low, key_name in _PROP_TO_SORT_KEY.items():
                    if prop_low in cur_cols:
                        default_key = key_name
                        break
            except Exception:
                pass

    norm_key, norm_order = parse_sort_spec(sort_by, order, default_key=default_key)
    prop = _SHELL_SORT_PROPS[norm_key]
    sign = "-" if norm_order == "desc" else ""
    desired_spec = f"prop:{sign}{prop};"

    if doc is None:
        return {"applied": False, "sort_by": norm_key, "order": norm_order, "sort_columns": desired_spec}

    candidates = [desired_spec] if norm_order == "desc" else [desired_spec, f"prop:+{prop};"]
    for spec in candidates:
        try:
            doc.SortColumns = spec
            actual = str(getattr(doc, "SortColumns", "") or "")
            actual_low = actual.lower()
            if prop.lower() in actual_low:
                has_minus = f"-{prop}".lower() in actual_low
                if (norm_order == "desc" and has_minus) or (norm_order == "asc" and not has_minus):
                    return {
                        "applied": True,
                        "sort_by": norm_key,
                        "order": norm_order,
                        "sort_columns": actual or spec,
                    }
        except Exception:
            continue

    return {"applied": False, "sort_by": norm_key, "order": norm_order, "sort_columns": desired_spec}


def list_directory_items(
    folder: str,
    sort_by: str = "name",
    filter_by: str = "all",
    limit: int = 25,
    order: str = "",
) -> dict:
    """List files and subfolders in `folder` with filtering and sorting."""
    abs_folder = os.path.abspath(folder)
    if not os.path.isdir(abs_folder):
        raise NotADirectoryError(f"Not a directory: '{folder}'")

    mode, cat, ext_filter = _resolve_filter_category(filter_by)
    entries: list[dict] = []
    folder_count = 0
    file_count = 0

    with os.scandir(abs_folder) as it:
        for entry in it:
            low = entry.name.lower()
            if low in _LIST_SKIP_NAMES or low.startswith("~$"):
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                st = entry.stat(follow_symlinks=False)
                mtime = float(st.st_mtime)
                ctime = float(st.st_ctime)
                size = 0 if is_dir else int(st.st_size)
            except OSError:
                continue

            if is_dir:
                folder_count += 1
            else:
                file_count += 1

            ext = "" if is_dir else os.path.splitext(entry.name)[1].lower()
            if mode == "folders" and not is_dir:
                continue
            if mode == "files" and is_dir:
                continue
            if mode == "category":
                if is_dir or ext not in CATEGORY_EXTENSIONS.get(cat or "", set()):
                    continue
            if mode == "ext":
                if is_dir or ext != ext_filter:
                    continue

            kind = "folder" if is_dir else (_extension_category(ext) or "file")
            modified = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M") if mtime else ""
            entries.append({
                "name": entry.name,
                "path": entry.path,
                "is_dir": is_dir,
                "ext": ext,
                "kind": kind,
                "size": size,
                "size_human": "" if is_dir else format_bytes(size),
                "mtime": mtime,
                "ctime": ctime,
                "modified": modified,
            })

    norm_key, norm_order = parse_sort_spec(sort_by, order)
    desc = norm_order == "desc"
    if norm_key == "date":
        entries.sort(key=lambda x: (x["mtime"], x["name"].lower()), reverse=desc)
    elif norm_key == "created":
        entries.sort(key=lambda x: (x["ctime"], x["name"].lower()), reverse=desc)
    elif norm_key == "size":
        if desc:
            entries.sort(key=lambda x: (not x["is_dir"], x["size"], x["name"].lower()), reverse=True)
        else:
            entries.sort(key=lambda x: (x["is_dir"], x["size"], x["name"].lower()))
    elif norm_key == "type":
        entries.sort(key=lambda x: (x["kind"], x["ext"], x["name"].lower()), reverse=desc)
    else:
        # Match Windows Explorer: keep folders grouped before files in both A-Z and Z-A
        entries.sort(key=lambda x: x["name"].lower(), reverse=desc)
        entries.sort(key=lambda x: not x["is_dir"])

    eff_limit = 25 if not limit or limit <= 0 else min(int(limit), 200)
    shown = entries[:eff_limit]
    return {
        "path": abs_folder,
        "total_count": len(entries),
        "folder_count": folder_count,
        "file_count": file_count,
        "returned_count": len(shown),
        "sort_by": norm_key,
        "order": norm_order,
        "filter": (filter_by or "all").strip().lower() or "all",
        "items": shown,
    }


def inspect_path_info(
    target_path: str,
    max_walk_seconds: float = 0.8,
    max_walk_entries: int = 10000,
) -> dict:
    """Return size, item count, timestamps, and disk space info for a file, folder, or drive."""
    abs_path = os.path.abspath(target_path)
    if not os.path.exists(abs_path):
        raise FileNotFoundError(f"Path does not exist: '{target_path}'")

    st = os.stat(abs_path)
    modified_dt = datetime.fromtimestamp(st.st_mtime)
    created_dt = datetime.fromtimestamp(st.st_ctime)
    is_drive = bool(re.fullmatch(r"[A-Za-z]:\\?", abs_path))

    info: dict = {
        "path": abs_path,
        "name": abs_path if is_drive else (os.path.basename(abs_path) or abs_path),
        "is_dir": os.path.isdir(abs_path),
        "is_drive": is_drive,
        "modified": modified_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "created": created_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "modified_iso": modified_dt.isoformat(timespec="seconds"),
        "created_iso": created_dt.isoformat(timespec="seconds"),
    }

    try:
        usage = shutil.disk_usage(abs_path)
        used_pct = round((usage.used / usage.total) * 100.0, 1) if usage.total else 0.0
        info.update({
            "disk_total_bytes": usage.total,
            "disk_used_bytes": usage.used,
            "disk_free_bytes": usage.free,
            "disk_total_human": format_bytes(usage.total),
            "disk_used_human": format_bytes(usage.used),
            "disk_free_human": format_bytes(usage.free),
            "disk_used_percent": used_pct,
        })
    except OSError:
        pass

    if is_drive:
        direct_folders = 0
        direct_files = 0
        try:
            with os.scandir(abs_path) as it:
                for entry in it:
                    if entry.name.lower() in _LIST_SKIP_NAMES:
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            direct_folders += 1
                        else:
                            direct_files += 1
                    except OSError:
                        continue
        except OSError:
            pass
        info.update({
            "kind": "drive",
            "folder_count": direct_folders,
            "file_count": direct_files,
            "item_count": direct_folders + direct_files,
        })
        return info

    if os.path.isdir(abs_path):
        direct_folders = 0
        direct_files = 0
        total_size = 0
        total_folders = 0
        total_files = 0
        truncated = False
        deadline = time.monotonic() + max_walk_seconds
        seen_entries = 0
        queue = [abs_path]

        while queue:
            if time.monotonic() >= deadline or seen_entries >= max_walk_entries:
                truncated = True
                break
            cur = queue.pop(0)
            is_root = cur == abs_path
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        seen_entries += 1
                        if time.monotonic() >= deadline or seen_entries >= max_walk_entries:
                            truncated = True
                            break
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                total_folders += 1
                                if is_root:
                                    direct_folders += 1
                                queue.append(entry.path)
                            else:
                                total_files += 1
                                if is_root:
                                    direct_files += 1
                                total_size += int(entry.stat(follow_symlinks=False).st_size)
                        except OSError:
                            continue
            except OSError:
                continue

        info.update({
            "kind": "folder",
            "size_bytes": total_size,
            "size_human": format_bytes(total_size),
            "size_truncated": truncated,
            "direct_folder_count": direct_folders,
            "direct_file_count": direct_files,
            "direct_item_count": direct_folders + direct_files,
            "folder_count": total_folders,
            "file_count": total_files,
            "item_count": total_folders + total_files,
        })
        return info

    ext = os.path.splitext(abs_path)[1].lower()
    size_bytes = int(st.st_size)
    info.update({
        "kind": _extension_category(ext) or "file",
        "ext": ext,
        "size_bytes": size_bytes,
        "size_human": format_bytes(size_bytes),
        "readonly": not os.access(abs_path, os.W_OK),
    })
    return info
