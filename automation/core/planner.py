"""
AURA Rule-Based Sequential Planner (Fallback when LLM is offline)

Parses natural language prompts and translates them into an ordered sequence
of actionable steps for Notepad and Explorer agents, preserving context across steps.
"""

import re
from typing import List, Dict

class SimplePlanner:
    def plan(self, prompt: str) -> List[Dict]:
        """
        Parses multi-app prompts and translates them into an ordered sequence
        of actions based on clause sequence and intent keywords.
        """
        prompt_trim = prompt.strip()
        if not prompt_trim:
            return []

        # Split on sequential conjunctions and multi-verb "and"
        split_pattern = r'\b(?:and\s+then|then|after\s+that|next|also)\b|(?<=\w)\s+and\s+(?=(?:open|write|type|edit|save|go|navigate|create))\b|[,;]'
        raw_segments = re.split(split_pattern, prompt_trim, flags=re.IGNORECASE)
        segments = [s.strip() for s in raw_segments if s.strip()]

        # Secondary split for un-punctuated multi-action phrases e.g. "go to documents open hello.txt"
        sub_segments = []
        for seg in segments:
            parts = re.split(r'\s+(?=(?:open|go\s+to|navigate|edit|write|type|save|create)\b)', seg, flags=re.IGNORECASE)
            for p in parts:
                if p.strip():
                    sub_segments.append(p.strip())

        actions = []
        last_filename = "hello.txt"
        last_folder = ""
        is_file_saved = False

        for seg in sub_segments:
            seg_lower = seg.lower()

            # 1. Extract potential filename if present in this clause
            fn_named_match = re.search(
                r"(?:text\s+)?(?:document|file|image|picture|photo|video)\s+(?:named|called)\s+['\"]?([a-zA-Z0-9_\-\.\s]+?)['\"]?(?:\s+in|\s+and|\s+with|$)",
                seg,
                re.IGNORECASE
            )
            if fn_named_match:
                last_filename = fn_named_match.group(1).strip()
            else:
                open_item_match = re.search(
                    r"\bopen\s+(?:the\s+|my\s+)?(?:file|document|movie|film|video|photo|pic|picture|image|text\s+document)?\s*['\"]?([a-zA-Z0-9_\-\.\s]+?)['\"]?(?:\s+in|\s+and|\s+with|$)",
                    seg,
                    re.IGNORECASE
                )
                if open_item_match and open_item_match.group(1).strip().lower() not in ("file explorer", "explorer", "notepad", "it", "file", "document", "the file", "the"):
                    last_filename = open_item_match.group(1).strip()
                else:
                    fn_match = re.search(r"\b([a-zA-Z0-9_\-]+\.[a-zA-Z0-9]{2,4})\b", seg)
                    if fn_match:
                        last_filename = fn_match.group(1).strip()
                    else:
                        fn_save = re.search(
                            r"save(?:\s+it)?\s+(?:as\s+)?['\"]?([a-zA-Z0-9_\-\.]+)",
                            seg,
                            re.IGNORECASE
                        )
                        if fn_save:
                            cand = fn_save.group(1).strip()
                            if cand.lower() not in ("it", "the", "file", "text", "document", "in", "to", "on", "as"):
                                last_filename = cand

            # 2. Extract potential folder if present
            go_to_match = re.search(r"(?:go\s+to|navigate\s+(?:to\s+)?)\s+(.+?)(?:\s+and\s+open|\s+and|\s+open\s+|$)", seg, re.IGNORECASE)
            if go_to_match:
                cand_folder = go_to_match.group(1).strip()
                if cand_folder and not any(w in cand_folder.lower() for w in ["file explorer", "notepad"]) and not re.search(r"\.[a-zA-Z0-9]{2,4}$", cand_folder):
                    last_folder = cand_folder

            if not last_folder:
                for folder_kw in ["downloads", "documents", "desktop", "pictures", "videos", "music"]:
                    if folder_kw in seg_lower:
                        last_folder = folder_kw.capitalize()
                        break

            # 3. Check actions in chronological order within segment

            # Open Notepad
            if "open notepad" in seg_lower or "launch notepad" in seg_lower or "in notepad" in seg_lower:
                actions.append({"agent": "notepad", "action": "open", "params": {}})

            # Open or Navigate File Explorer (e.g. "open file explorer", "go to downloads")
            elif re.search(r"\b(?:open|launch)\s+(?:file\s+explorer|explorer)\b", seg_lower) or (("go to" in seg_lower or "navigate" in seg_lower) and not "open " in seg_lower):
                if last_folder:
                    actions.append({"agent": "explorer", "action": "navigate", "params": {"path": last_folder}})
                else:
                    actions.append({"agent": "explorer", "action": "open", "params": {}})

            # Copy full path (e.g. "copy path of resume.pdf", "copy the path")
            elif re.search(r"\bcopy\s+(?:the\s+|full\s+)?path\b", seg_lower):
                cp_match = re.search(r"\bcopy\s+(?:the\s+|full\s+)?path\s+(?:of|for)\s+(.+)$", seg, re.IGNORECASE)
                cp_params = {"target": cp_match.group(1).strip("'\" ")} if cp_match else {}
                actions.append({"agent": "explorer", "action": "copy_path", "params": cp_params})

            # File/folder/drive properties & disk info
            elif re.search(r"\b(?:properties|file\s+info|folder\s+info|get\s+info|free\s+(?:disk\s+)?space|disk\s+space|size\s+of)\b", seg_lower):
                info_match = re.search(r"(?:properties|info|size)\s+(?:of|for|about)\s+(.+)$|free\s+(?:disk\s+)?space\s+(?:on|in)\s+(.+)$", seg, re.IGNORECASE)
                target_val = ((info_match.group(1) or info_match.group(2)).strip("'\" ") if info_match else (last_folder or ""))
                info_params = {}
                if target_val:
                    info_params["target"] = target_val
                if "open" in seg_lower and "properties" in seg_lower:
                    info_params["open_dialog"] = True
                actions.append({"agent": "explorer", "action": "get_info", "params": info_params})

            # Sort items in File Explorer (e.g. "sort downloads by size descending", "sort by date descending", "sort in descending order")
            elif re.search(r"\bsort\b", seg_lower):
                sort_params = {}
                if any(w in seg_lower for w in ("descending", "desc", "reverse", "z to a", "z-a", "high to low")):
                    sort_params["order"] = "desc"
                elif any(w in seg_lower for w in ("ascending", "asc", "a to z", "a-z", "low to high")):
                    sort_params["order"] = "asc"

                if any(w in seg_lower for w in ("date created", "created")):
                    sort_params["sort_by"] = "created"
                elif any(w in seg_lower for w in ("date", "modified", "newest", "oldest", "recent", "latest")):
                    sort_params["sort_by"] = "oldest" if "oldest" in seg_lower else "date"
                elif any(w in seg_lower for w in ("size", "largest", "smallest", "biggest")):
                    sort_params["sort_by"] = "smallest" if "smallest" in seg_lower else "size"
                elif any(w in seg_lower for w in ("type", "kind", "extension")):
                    sort_params["sort_by"] = "type"
                else:
                    sort_params["sort_by"] = "name"

                if last_folder:
                    sort_params["path"] = last_folder
                else:
                    folder_match = re.search(r"\bsort\s+(?:the\s+|my\s+)?([a-zA-Z0-9_\-\s]+?)\s+(?:folder\s+)?by\b", seg, re.IGNORECASE)
                    if folder_match:
                        cand_dir = folder_match.group(1).strip()
                        if cand_dir.lower() not in ("items", "files", "folders", "this", "it", "everything"):
                            sort_params["path"] = cand_dir
                actions.append({"agent": "explorer", "action": "sort", "params": sort_params})

            # List items in folder (e.g. "what's in my downloads?", "show my 5 most recent screenshots")
            elif re.search(r"\b(?:what(?:'s|\s+is)\s+in|list\s+(?:the\s+)?(?:files|items|folders)|show\s+(?:my\s+)?(?:\d+\s+)?(?:most\s+)?(?:recent|newest|oldest|largest|smallest|latest)?\s*(?:files|folders|items|screenshots|photos|pictures|videos|documents))\b", seg_lower):
                list_params = {}
                lim_match = re.search(r"\b(\d+)\b", seg_lower)
                if lim_match:
                    list_params["limit"] = int(lim_match.group(1))
                if any(w in seg_lower for w in ("descending", "desc", "reverse", "z to a", "z-a")):
                    list_params["order"] = "desc"
                elif any(w in seg_lower for w in ("ascending", "asc", "a to z", "a-z")):
                    list_params["order"] = "asc"
                if any(w in seg_lower for w in ("recent", "newest", "latest")):
                    list_params["sort_by"] = "newest"
                elif "oldest" in seg_lower:
                    list_params["sort_by"] = "oldest"
                elif any(w in seg_lower for w in ("largest", "biggest")):
                    list_params["sort_by"] = "largest"
                elif "smallest" in seg_lower:
                    list_params["sort_by"] = "smallest"
                elif "size" in seg_lower:
                    list_params["sort_by"] = "size"
                elif any(w in seg_lower for w in ("date", "modified")):
                    list_params["sort_by"] = "date"
                if "folders only" in seg_lower or re.search(r"\blist\s+(?:the\s+)?folders\b", seg_lower):
                    list_params["filter"] = "folders"
                elif "screenshots" in seg_lower:
                    list_params["path"] = "screenshots"
                elif any(w in seg_lower for w in ("photos", "pictures")):
                    list_params["filter"] = "images"
                elif "videos" in seg_lower:
                    list_params["filter"] = "videos"
                elif "documents" in seg_lower and "in documents" not in seg_lower:
                    list_params["filter"] = "documents"
                if "path" not in list_params:
                    if last_folder:
                        list_params["path"] = last_folder
                    else:
                        in_match = re.search(r"(?:what(?:'s|\s+is)\s+in|list\s+(?:the\s+)?(?:files|items|folders)\s+in)\s+(?:the\s+|my\s+)?(.+?)(?:\s+folder|\s+directory|[?!.]|$)", seg, re.IGNORECASE)
                        if in_match:
                            list_params["path"] = in_match.group(1).strip("'\" ")
                actions.append({"agent": "explorer", "action": "list_items", "params": list_params})

            # Open bare known folder (e.g. "open downloads", "open my documents folder")
            elif re.fullmatch(r"open\s+(?:the\s+|my\s+)?(?:downloads|documents|desktop|pictures|videos|music|screenshots)(?:\s+folder|\s+directory)?", seg_lower):
                actions.append({"agent": "explorer", "action": "open", "params": {"path": last_folder or seg_lower.split()[-1]}})

            # Open Item / File / Movie / Photo / Ordinal choice (e.g. "open hello.txt", "open the first one", "open resume in documents")
            elif bool(re.search(r"\bopen\s+(?:the\s+|my\s+)?(?:it|first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|last|\d+|file\b(?!\s+explorer)|document|text\s+document|movie|film|video|photo|pic|picture|image|resume|['\"]?[a-zA-Z0-9_\-\.]+\.[a-zA-Z0-9]{2,4}['\"]?)\b", seg_lower)) or ("open " in seg_lower and last_filename.lower() in seg_lower and not "notepad" in seg_lower and not "file explorer" in seg_lower):
                item_params = {"filename": last_filename}
                if last_folder:
                    item_params["path"] = last_folder
                actions.append({"agent": "explorer", "action": "open_item", "params": item_params})
                is_file_saved = True

            # Search / Find local files (e.g. "search for inception in videos", "find resume")
            elif re.search(r"\b(?:search(?:\s+for)?|find|look\s+for)\s+(.+)", seg_lower) and not any(w in seg_lower for w in ["google", "web", "online", "internet"]):
                s_match = re.search(r"\b(?:search(?:\s+for)?|find|look\s+for)\s+(.+?)(?:\s+in\s+(?:file\s+explorer|my\s+files|downloads|documents|pictures|videos|desktop|music).*)?$", seg, re.IGNORECASE)
                q_str = (s_match.group(1).strip() if s_match else seg).strip("'\"")
                search_params = {"query": q_str}
                if last_folder:
                    search_params["path"] = last_folder
                actions.append({"agent": "explorer", "action": "search", "params": search_params})

            # General Go to / Navigate fallback
            elif ("go to" in seg_lower or "navigate" in seg_lower) and last_folder:
                actions.append({"agent": "explorer", "action": "navigate", "params": {"path": last_folder}})

            # Type / Write / Edit
            if any(w in seg_lower for w in ["type", "write", "edit", "add text", "append"]):
                match = re.search(
                    r"(?:type|write|edit|add\s+text|append)\s+(?:['\"](?P<quoted>[^'\"]+)['\"]|(?P<unquoted>.+?))(?:\s+(?:and|like|save)|[,.;]|$)",
                    seg,
                    re.IGNORECASE,
                )
                raw_unquoted = (match.group("unquoted") or "") if match else ""
                if raw_unquoted:
                    raw_unquoted = re.sub(
                        r"\s+(?:in|on|to)\s+(?:the\s+|this\s+|that\s+)?(?:already\s+open(?:ed)?\s+|open(?:ed)?\s+|existing\s+|current\s+|same\s+)?(?:notepad(?:\s+(?:window|tab|file))?|opened\s+one|existing\s+one|new\s+(?:tab|file))\s*$",
                        "",
                        raw_unquoted,
                        flags=re.IGNORECASE,
                    ).strip()
                text_to_type = ((match.group("quoted") if match else None) or raw_unquoted or "Edited content from AURA.").strip()
                if text_to_type.lower() in ("it", "the file", "file", last_filename.lower(), "like that", "it like that", "it and save", "it and save it"):
                    text_to_type = "\nEdited text added by AURA."
                # Handle essay / story generation in rule planner
                essay_match = re.search(r"(?:an?\s+)?(?:essay|story|article|notes|paragraph)\s+(?:on|about)\s+([a-zA-Z0-9_\s]+)", text_to_type, re.IGNORECASE)
                if essay_match:
                    topic = essay_match.group(1).replace("using ai", "").replace("ai", "").replace("with ai", "").strip()
                    if not topic:
                        topic = "Nature"
                    text_to_type = (
                        f"{topic.title()}: An Overview\n\n"
                        f"{topic.title()} is a captivating subject with profound significance in our natural and modern world. "
                        f"From historical roots to present-day discoveries, understanding {topic} reveals intricate patterns, "
                        f"behaviors, and evolutionary wonders that continue to fascinate researchers and observers alike.\n\n"
                        f"Key characteristics include remarkable adaptability, diverse behaviors across environments, and "
                        f"an essential role in their broader ecosystem. Exploring this topic provides invaluable insights into "
                        f"nature, science, and the interconnectedness of our planet.\n\n"
                        f"In conclusion, studying and appreciating {topic} helps foster greater curiosity, awareness, and "
                        f"conservation for the future."
                    )
                    if last_filename in ("hello.txt", "notes.txt"):
                        last_filename = f"{topic.replace(' ', '_').lower()}.txt"

                type_params = {"text": text_to_type}
                existing_hint = re.search(
                    r"\b(?:already\s+open(?:ed)?|opened\s+(?:notepad|one|tab|window)|"
                    r"(?:in|on|to)\s+(?:the\s+)?open\s+(?:notepad|one|tab|window)|"
                    r"(?:existing|current|same|this)\s+(?:notepad|tab|window|one))\b",
                    seg_lower + " " + prompt_trim.lower(),
                )
                new_hint = re.search(r"\b(?:new\s+(?:tab|file|notepad|window)|fresh\s+(?:tab|notepad))\b", seg_lower)
                if new_hint:
                    type_params["target"] = "new"
                elif existing_hint or any(a["agent"] == "notepad" and a["action"] in ("open", "new_file", "type") for a in actions):
                    type_params["target"] = "existing"
                actions.append({"agent": "notepad", "action": "type", "params": type_params})

            # Save As vs Save
            if "save as" in seg_lower or ("save" in seg_lower and not is_file_saved):
                path = last_folder if any(k in seg_lower for k in ["in downloads", "to downloads", "in documents", "on desktop"]) else ""
                actions.append({"agent": "notepad", "action": "save_as", "params": {"filename": last_filename, "path": path}})
                is_file_saved = True
            elif "save" in seg_lower and is_file_saved and not any(w in seg_lower for w in ["save as"]):
                actions.append({"agent": "notepad", "action": "save", "params": {}})

        # Fallback if no specific clause actions were parsed
        if not actions:
            p_low = prompt_trim.lower()
            if any(w in p_low for w in ["timetable", "schedule", "classes today", "today's classes"]):
                actions.append({"agent": "browser", "action": "get_timetable", "params": {}})
                return actions
            if "attendance" in p_low:
                actions.append({"agent": "browser", "action": "get_attendance_summary", "params": {}})
                return actions
            if any(w in p_low for w in ["sign in", "login", "log in"]) and any(w in p_low for w in ["portal", "myupes"]):
                actions.append({"agent": "browser", "action": "login", "params": {}})
                return actions
            has_notepad = "notepad" in p_low or any(w in p_low for w in ["type", "write", "save as"])
            has_explorer = any(w in p_low for w in ["explorer", "folder", "downloads", "directory"])
            if has_notepad:
                actions.append({"agent": "notepad", "action": "open", "params": {}})
            if has_explorer:
                actions.append({"agent": "explorer", "action": "open", "params": {}})

        return actions


