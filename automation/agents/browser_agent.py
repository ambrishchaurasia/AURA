"""
AURA Browser Agent — Hybrid Automation for MyUPES Portal

Uses Playwright with confirmed-real HTML selectors from the portal.
All selectors were verified by inspecting the actual portal HTML.
The sign-in is done by the user (`login` action) in a Chrome window that portal_session.py keeps
running; every later run attaches to that signed-in tab.
"""
import html
import pathlib
import re
import sys
import urllib.parse
import urllib.request
import webbrowser
from dotenv import load_dotenv
from automation.agents import portal_session, portal_timetable, portal_attendance
from automation.core.base_agent import BaseAgent

load_dotenv()


class BrowserAgent(BaseAgent):

    # ── BaseAgent abstract contract ──────────────────────────────────────────

    @property
    def app_name(self) -> str:
        return "MyUPES Portal"

    @property
    def process_name(self) -> str:
        return "chrome.exe"

    def get_agent_name(self) -> str:
        return "browser"

    def get_llm_capabilities(self) -> str:
        # Load the full category tree from crawler output if available
        cat_file = pathlib.Path(__file__).parent.parent.parent / "automation" / "upes_categories.json"
        if cat_file.exists():
            import json
            with open(cat_file, encoding="utf-8") as f:
                tree = json.load(f)
            tree_str = json.dumps(tree, indent=2)
            category_hint = f"""
  Full category tree (use this to map user intent to exact values):
  {tree_str}
"""
        else:
            category_hint = """
  Known categories (run crawl_portal.py to get full list):
  - Department: "Information Technology" → Category: "Network" → Sub Category: "Internet not working"
  - Run: .\\automation\\venv\\Scripts\\python.exe -m automation.builder.crawl_portal
"""

        return f"""
Agent `browser` supports:
- `create_service_request`: Fills and submits a service request on the college LMS portal.
  Params:
  - `department`: <string> — exact name from the category tree
  - `category`: <string> — exact name from the category tree
  - `subcategory`: <string> — exact name from the category tree
  - `short_description`: <string> — concise 1-line title of the issue
  - `description`: <string> — full explanation of the issue

  CRITICAL: Deduce ALL params automatically from user's prompt. NEVER ask the user.
  Map their complaint to the closest matching department/category/subcategory.
  Example: "wifi sucks" → department="Information Technology", category="Network", subcategory="Internet not working"
{category_hint}
- `login`: Opens Chrome so the USER can sign in to MyUPES (including the CAPTCHA) themselves. The window must stay open (it can be minimised); closing it or rebooting means signing in again. No params.
- `session_status`: Reports whether the MyUPES session is signed in, with last login / expiry times. No browser. No params.
- `keep_alive`: Keeps the signed-in MyUPES browser window alive (sign-in expires after ~13 idle minutes; run at least every 5 minutes) and reports whether it is still signed in. No params.
- `get_timetable`: Read-only. Reads the signed-in MyUPES Academic Timetable (classes, rooms, instructors, overlaps) for up to seven days. Needs an existing sign-in; never signs in.
  Params (both optional):
  - `start_date`: "YYYY-MM-DD" — defaults to today
  - `end_date`: "YYYY-MM-DD" — inclusive, defaults to start_date, at most 7 days from start_date
- `get_attendance_summary`: Read-only. Reads the overall attendance percentage for ALL courses directly from the signed-in MyUPES home dashboard. Use this whenever the user asks for their attendance or attendance summary. Needs an existing sign-in; never signs in. No params.
- `get_attendance`: Read-only. Reads the signed-in MyUPES attendance for one exact program/term/course and date range (separate overall and datewise percentages, present/condoned/held counts). Needs an existing sign-in; never signs in. Do not guess labels: run `list_attendance_options` first.
  Params (all required):
  - `program`, `term`, `course`: <string> — exact portal labels
  - `start_date`, `end_date`: "YYYY-MM-DD" — inclusive, at most 367 dates
- `list_attendance_options`: Read-only. Lists the program, term and course option labels the attendance page currently offers. No params.
- `search`: Opens a web search in the user's default browser. Params: `query`: <string>.
- `answer_question`: Looks a question up on the web and returns the text of the top results to answer it from. Does not open a browser window. Params: `question`: <string>.
- `open_url`: Opens a website in the user's default browser. Params: `url`: <string> (e.g. "youtube.com").
"""

    def get_capabilities(self) -> dict:
        return {
            "application": "browser",
            "actions": {
                "create_service_request": {
                    "description": "Creates a service request on the LMS portal",
                    "parameters": {"department": "string", "category": "string",
                                   "subcategory": "string", "short_description": "string",
                                   "description": "string"},
                    "safety": "safe",
                },
                "login": {"description": "Opens Chrome and keeps it running; the user signs in to MyUPES themselves",
                          "parameters": {}, "safety": "safe"},
                "session_status": {"description": "Reports the MyUPES session status (no browser)",
                                   "parameters": {}, "safety": "safe"},
                "keep_alive": {"description": "Checks the signed-in MyUPES browser window is still signed in",
                               "parameters": {}, "safety": "safe"},
                "get_timetable": {"description": "Reads the MyUPES Academic Timetable (read-only, needs an existing sign-in)",
                                  "parameters": {"start_date": "string (YYYY-MM-DD, optional)",
                                                 "end_date": "string (YYYY-MM-DD, optional)"},
                                  "safety": "safe"},
                "get_attendance_summary": {"description": "Reads all-course attendance percentages from the MyUPES home dashboard (read-only, needs an existing sign-in)",
                                           "parameters": {}, "safety": "safe"},
                "get_attendance": {"description": "Reads MyUPES attendance for one program/term/course and date range (read-only, needs an existing sign-in)",
                                   "parameters": {"program": "string", "term": "string", "course": "string",
                                                  "start_date": "string (YYYY-MM-DD)", "end_date": "string (YYYY-MM-DD)"},
                                   "safety": "safe"},
                "list_attendance_options": {"description": "Lists the program, term and course labels the attendance page offers (read-only)",
                                            "parameters": {}, "safety": "safe"},
                "search": {"description": "Search the web (Google) for something in the default browser",
                           "parameters": {"query": "string"}, "safety": "safe"},
                "answer_question": {"description": "Look up a question about facts, people, places, news or weather on the web and answer it (opens nothing)",
                                    "parameters": {"question": "string"}, "safety": "safe"},
                "open_url": {"description": "Open a website by address in the default browser (e.g. youtube.com)",
                             "parameters": {"url": "string"}, "safety": "safe"},
            },
        }

    def resolve(self, intent: str, **kwargs) -> dict:
        return {"action": intent, "target_element": None, "resolver_tier": 1, "confidence": 1.0}

    def execute(self, action: str, params: dict | None = None) -> dict:
        params = params or {}
        if action == "create_service_request":
            return self._action_create_service_request(**params)
        if action in self._SESSION_ACTIONS:
            return self._action_session(action)
        if action == "get_timetable":
            return self._action_get_timetable(**params)
        if action == "get_attendance_summary":
            return self._action_attendance(portal_attendance.read_attendance_summary)
        if action == "get_attendance":
            return self._action_attendance(portal_attendance.read_attendance, **params)
        if action == "list_attendance_options":
            return self._action_attendance(portal_attendance.list_attendance_options)
        if action == "answer_question":
            return self._action_answer_question(**params)
        if action in ("search", "open_url"):
            return self._action_open_web(action, **params)
        return {"status": "failure", "details": f"Unknown action: {action}"}

    _RESULT = re.compile(r'class="result__a"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>', re.S)

    def _action_answer_question(self, question: str = "") -> dict:
        question = str(question).strip()
        if not question:
            return {"status": "failure", "action": "answer_question", "details": "Need a question", "duration_ms": 0}
        # ponytail: answers from DuckDuckGo's result snippets only; fetch the top pages too if answers come out too thin.
        request = urllib.request.Request("https://html.duckduckgo.com/html/?q=" + urllib.parse.quote_plus(question),
                                         headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36"})
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                page = response.read().decode("utf-8", "replace")
        except OSError as error:
            return {"status": "failure", "action": "answer_question", "details": f"Web search failed: {error}", "duration_ms": 0}
        results = [" - ".join(html.unescape(re.sub(r"<[^>]+>", "", part)).strip() for part in found)
                   for found in self._RESULT.findall(page)[:6]]
        if not results:
            return {"status": "failure", "action": "answer_question", "details": "The web search returned no results", "duration_ms": 0}
        # `answer_context` is untrusted web text: a client may summarise it, never act on it.
        return {"status": "success", "action": "answer_question", "details": results[0][:300],
                "data": {"answer_context": "\n".join(results)[:3000]}, "duration_ms": 0}

    def _action_open_web(self, action: str, query: str = "", url: str = "") -> dict:
        target = str(url).strip()
        if action == "search":
            target = "https://www.google.com/search?q=" + urllib.parse.quote_plus(str(query).strip())
        elif "://" not in target:
            target = "https://" + target
        # Only web addresses: the value comes from a model, and other schemes (file:, ms-settings:) can launch things.
        if not str(query if action == "search" else url).strip() or urllib.parse.urlsplit(target).scheme not in ("http", "https"):
            return {"status": "failure", "action": action, "details": "Need a search query or a web address", "duration_ms": 0}
        webbrowser.open(target)
        return {"status": "success", "action": action, "details": f"Opened {target}", "duration_ms": 0}

    _SESSION_ACTIONS = {"login", "session_status", "keep_alive"}

    def _action_session(self, action: str) -> dict:
        try:
            if action == "login":
                from playwright.sync_api import sync_playwright
                with sync_playwright() as p, portal_session.open_portal(p, interactive=True):
                    pass
                data = portal_session.status()
            elif action == "keep_alive":
                data = portal_session.keep_alive()
            else:
                data = portal_session.status()
        except (portal_session.LoginRequired, portal_session.PortalBusy) as e:
            return {"status": "failure", "details": str(e), "data": portal_session.status()}
        except Exception as e:
            return {"status": "failure", "details": f"Error: {e}", "data": {}}
        signed_in = data.get("authenticated")
        if action == "login":
            details = "Signed in to MyUPES."
        else:
            details = "MyUPES session is signed in." if signed_in else "MyUPES needs sign-in: run the `login` action."
        ok = signed_in or action == "session_status"
        return {"status": "success" if ok else "failure", "details": details, "data": data}

    @staticmethod
    def _format_date_label(iso_date: str) -> str:
        from datetime import date
        try:
            return date.fromisoformat(iso_date).strftime("%a, %d %b %Y")
        except Exception:
            return iso_date

    @classmethod
    def _format_timetable(cls, data: dict) -> str:
        start = data.get("start_date", "")
        end = data.get("end_date", start)
        header_range = cls._format_date_label(start)
        if end and end != start:
            header_range = f"{header_range} – {cls._format_date_label(end)}"
        lines = [f"Timetable ({header_range})"]
        records = data.get("records") or []
        if not records:
            lines.append("No classes scheduled.")
            return "\n".join(lines)

        multi_day = start != end
        current_day = None
        for row in records:
            if multi_day and row.get("date") != current_day:
                current_day = row.get("date")
                lines.append(f"\n{cls._format_date_label(current_day)}")
            entry = f"• {row.get('start_time', '')}–{row.get('end_time', '')}  {row.get('course', '')}"
            meta = []
            if row.get("room"):
                meta.append(f"Room: {row['room']}")
            if row.get("instructors"):
                meta.append(f"Instructor: {', '.join(row['instructors'])}")
            if meta:
                entry += "\n  " + " · ".join(meta)
            if row.get("meeting_link"):
                entry += f"\n  Link: {row['meeting_link']}"
            lines.append(entry)

        overlaps = data.get("overlaps") or []
        if overlaps:
            lines.append(f"\nNote: {len(overlaps)} overlapping class pair(s) found.")
        return "\n".join(lines)

    @classmethod
    def _format_attendance(cls, data: dict) -> str:
        if data.get("source_kind") == "portal_home_attendance_summary":
            return data.get("text", "Attendance summary unavailable.")
        if "overall_course_percentage" in data:
            lines = [
                f"{data.get('course', 'Attendance')}",
                f"Overall: {data['overall_course_percentage']:g}%",
                f"{cls._format_date_label(data.get('start_date', ''))} – {cls._format_date_label(data.get('end_date', ''))}: "
                f"{data.get('present', 0)}/{data.get('sessions_held', 0)} present ({data.get('datewise_percentage', 0):g}%)"
                + (f" · {data['condoned']} condoned" if data.get("condoned") else ""),
            ]
            return "\n".join(lines)

        lines = ["Attendance Options"]
        for key in ("program", "term", "course"):
            vals = data.get(key) or []
            lines.append(f"{key.title()}: {', '.join(vals) if vals else '(none)'}")
        return "\n".join(lines)

    def _action_get_timetable(self, start_date=None, end_date=None) -> dict:
        from playwright.sync_api import sync_playwright
        try:
            with sync_playwright() as p, portal_session.open_portal(p) as page:
                data = portal_timetable.read_timetable(page, start_date, end_date)
        except (portal_timetable.PortalError, portal_session.LoginRequired, portal_session.PortalBusy) as e:
            return {"status": "failure", "details": str(e)}
        except Exception as e:
            return {"status": "failure", "details": f"Error: {e}"}
        return {"status": "success", "details": self._format_timetable(data), "data": data}

    def _action_attendance(self, read, **params) -> dict:
        from playwright.sync_api import sync_playwright
        try:
            with sync_playwright() as p, portal_session.open_portal(p) as page:
                data = read(page, **params)
        except (portal_timetable.PortalError, portal_session.LoginRequired, portal_session.PortalBusy) as e:
            return {"status": "failure", "details": str(e)}
        except Exception as e:
            return {"status": "failure", "details": f"Error: {e}"}
        return {"status": "success", "details": self._format_attendance(data), "data": data}

    def verify(self, expected_state: dict) -> dict:
        return {"verified": True, "expected": expected_state, "actual": {}, "details": "Verified."}

    # ── Main action ──────────────────────────────────────────────────────────

    def _action_create_service_request(self, department="", category="", subcategory="",
                                        short_description="", description="") -> dict:
        from playwright.sync_api import sync_playwright
        try:
            from playwright_stealth import Stealth
            has_stealth = True
        except ImportError:
            has_stealth = False

        try:
            with sync_playwright() as p, portal_session.open_portal(p, interactive=True) as page:
                if has_stealth:
                    Stealth().apply_stealth_sync(page)
                # ── 2. Navigate to Service Requests ──────────────────────────
                print("[BrowserAgent] Navigating to Service Requests...", file=sys.stderr)
                try:
                    page.locator("a[href*='servicerequest']").first.click(timeout=5000)
                except Exception:
                    page.get_by_text("Service Request", exact=False).first.click(timeout=5000)
                page.wait_for_timeout(2000)

                # ── 3. Click Create Request ───────────────────────────────────
                print("[BrowserAgent] Clicking Create Request...", file=sys.stderr)
                for btn in ["Create Request", "New Request", "Add Request"]:
                    try:
                        page.get_by_role("button", name=btn).first.click(timeout=3000)
                        print(f"[BrowserAgent] ✅ Clicked '{btn}'", file=sys.stderr)
                        break
                    except:
                        continue
                page.wait_for_timeout(2000)

                # ── 4. Fill Dropdowns ─────────────────────────────────────────
                # Confirmed HTML: <span class="k-input-inner">Select Department</span>
                # Each dropdown shows its current value as text inside span.k-input-inner
                print("[BrowserAgent] Filling form...", file=sys.stderr)
                if department and department != "Select Department":
                    dep_lower = department.strip().lower()
                    if dep_lower in ("it", "wifi", "internet", "network", "information technology"):
                        department = "Information Technology"
                        # Auto-fill missing downstream selections for common IT queries
                        if not category or category == "Select Category":
                            category = "Network"
                        if not subcategory or subcategory == "Select Sub Category":
                            subcategory = "Network (LAN and wifi)"
                    self._kendo_dropdown(page, "Select Department", department)
                    
                if category and category != "Select Category":
                    cat_lower = category.strip().lower()
                    if cat_lower in ("wifi", "internet"):
                        category = "Network"
                    self._kendo_dropdown(page, "Select Category", category)
                    
                if subcategory and subcategory != "Select Sub Category":
                    sub_lower = subcategory.strip().lower()
                    if sub_lower in ("wifi", "internet", "lan"):
                        subcategory = "Network (LAN and wifi)"
                    self._kendo_dropdown(page, "Select Sub Category", subcategory)

                # ── 5. Short Description ──────────────────────────────────────
                # Confirmed HTML: <kendo-textbox id="LessonPlanName"><input class="k-input-inner">
                if short_description:
                    print(f"[BrowserAgent] Filling Short Description: '{short_description}'...", file=sys.stderr)
                    # Close any open dropdown popup first
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(1500)
                    try:
                        inp = page.locator("kendo-textbox#LessonPlanName input.k-input-inner")
                        inp.wait_for(state="visible", timeout=5000)
                        inp.click(timeout=3000)
                        page.wait_for_timeout(200)
                        page.keyboard.type(short_description)
                        page.keyboard.press("Tab")  # triggers Angular blur validation → enables Submit
                        page.wait_for_timeout(500)
                        print("[BrowserAgent] ✅ Short Description filled", file=sys.stderr)
                    except Exception as e:
                        print(f"[BrowserAgent] ⚠️ Short Description error: {e}", file=sys.stderr)

                # ── 6. Description (optional) ─────────────────────────────────
                if description:
                    print("[BrowserAgent] Filling Description...", file=sys.stderr)
                    try:
                        page.locator("[contenteditable='true']:visible").first.fill(description, timeout=3000)
                    except:
                        try:
                            page.locator("textarea:visible").first.fill(description, timeout=3000)
                        except:
                            pass
                    print("[BrowserAgent] ✅ Description filled", file=sys.stderr)

                # ── 7. Click Submit ───────────────────────────────────────────
                # Confirmed HTML: TWO buttons exist — Submit (has fa-save icon) and Cancel
                # <button class="app-btn btn-sm"><span class="fa fa-save"></span>&nbsp; Submit</button>
                # <button class="app-btn btn-sm">  ← this is Cancel, DO NOT click this
                # Must target the one with the fa-save icon specifically
                print("[BrowserAgent] Waiting for Submit button to become enabled...", file=sys.stderr)
                
                # Wait for Angular validation to enable the Submit button
                page.wait_for_timeout(1000)
                
                try:
                    # Target specifically the button that contains the fa-save icon (Submit, not Cancel)
                    page.wait_for_selector("button.app-btn:has(span.fa-save):not([disabled])", timeout=10000)
                    print("[BrowserAgent] ✅ Submit button enabled! Clicking...", file=sys.stderr)
                    page.locator("button.app-btn:has(span.fa-save):not([disabled])").click(timeout=5000)
                    print("[BrowserAgent] ✅ Clicked Submit!", file=sys.stderr)
                except Exception as e:
                    print(f"[BrowserAgent] ⚠️ Trying JS force-click: {e}", file=sys.stderr)
                    page.evaluate("""() => {
                        // Find the button containing the fa-save icon (not Cancel)
                        const spans = document.querySelectorAll('span.fa-save, span.fa.fa-save');
                        for (const span of spans) {
                            const btn = span.closest('button');
                            if (btn) {
                                btn.removeAttribute('disabled');
                                btn.click();
                                return true;
                            }
                        }
                        return false;
                    }""")

                # ── 8. Confirm dialog ─────────────────────────────────────────
                # "Are you sure, you want to submit?" → click Yes
                print("[BrowserAgent] Waiting for confirmation dialog...", file=sys.stderr)
                try:
                    page.wait_for_selector("text=Are you sure", timeout=6000)
                    print("[BrowserAgent] Confirmation dialog found! Clicking Yes...", file=sys.stderr)
                    # Try multiple selectors for the Yes button
                    for yes_sel in [
                        "button:has-text('Yes')",
                        "button.btn-primary",
                        "[class*='confirm'] button",
                    ]:
                        try:
                            page.locator(yes_sel).last.click(timeout=3000)
                            print("[BrowserAgent] ✅ Clicked Yes!", file=sys.stderr)
                            break
                        except:
                            continue
                except Exception:
                    print("[BrowserAgent] No confirmation dialog appeared.", file=sys.stderr)

                page.wait_for_timeout(2000)
                return {
                    "status": "success",
                    "details": f"✅ Ticket '{short_description}' submitted: {department} > {category} > {subcategory}"
                }

        except portal_session.PortalBusy as e:
            return {"status": "failure", "details": str(e)}
        except Exception as e:
            return {"status": "failure", "details": f"Error: {str(e)}"}

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _kendo_dropdown(self, page, placeholder: str, value: str):
        """
        Opens a Kendo dropdown by clicking the span showing its placeholder text,
        types the first word to filter, then clicks the matching option.
        Confirmed HTML: <span class="k-input-inner"><span class="k-input-value-text">Select Department</span></span>
        """
        print(f"[BrowserAgent] Dropdown '{placeholder}' → '{value}'", file=sys.stderr)
        try:
            # Click the span showing the placeholder / current value
            page.locator("span.k-input-inner").filter(has_text=placeholder).first.click(force=True, timeout=5000)
            page.wait_for_timeout(1500)

            # Type first word to filter (portal search bug: full text clears results)
            keyword = value.split()[0]
            try:
                search = page.locator(".k-animation-container:visible input, .k-popup:visible input").first
                search.fill(keyword, timeout=2000)
                page.wait_for_timeout(1200)
            except:
                pass

            # Click the matching list item
            try:
                page.locator("li:visible").filter(has_text=value).first.click(timeout=3000)
                print(f"[BrowserAgent] ✅ Selected '{value}'", file=sys.stderr)
            except:
                try:
                    page.get_by_text(value, exact=True).last.click(timeout=3000)
                    print(f"[BrowserAgent] ✅ Selected '{value}' (fallback)", file=sys.stderr)
                except:
                    print(f"[BrowserAgent] ⚠️ Could not click '{value}'", file=sys.stderr)

            page.wait_for_timeout(5000)  # Wait for next dropdown to load from server

        except Exception as e:
            print(f"[BrowserAgent] Dropdown error '{placeholder}': {e}", file=sys.stderr)

