# Synopsis Report
on
AURA: Agentic UI Routing Assistant for Cross-Application Task Automation

Submitted by:
Somansh Goel (500123667, R2142230744)
Ambrish Chaurasiya (500..., R2142230...)
Satwik Sharma (500..., R2142230...)
Tanvi Singhal (500..., R2142230...)

Under the supervision of:
Mr. Lalit Sachan

School of Computer Science (SoCS)
UPES, Dehradun
Energy Acres: Bidholi via Prem Nagar, Dehradun - 248007
August, 2026

---

### 1. Introduction
In the modern digital workspace, productivity is often hampered by the need to continuously context-switch between various applications. A typical workflow involves multiple disparate steps: researching a topic in an authenticated web portal, summarizing findings in a text editor, adjusting system settings, and organizing files in a local directory. While conversational Artificial Intelligence (AI) assistants have become highly adept at complex reasoning, answering domain-specific questions, and drafting extensive text, they remain fundamentally siloed within their specific application windows or proprietary chat interfaces. They lack the intrinsic ability to take direct, meaningful action across the user's native operating system.

To bridge this operational gap, this project proposes AURA: Agentic UI Routing Assistant. AURA is an autonomous software companion designed to accept natural-language goals, plan multi-step tasks, and execute them across native Windows applications and complex web portals seamlessly. By leveraging the recently introduced Model Context Protocol (MCP) [1], AURA securely connects the advanced reasoning capabilities of Large Language Models (LLMs) with a robust, custom-built local execution engine. This architecture transforms abstract natural language instructions into concrete, cross-application actions, fundamentally redefining how users interact with their computer systems by providing a hands-free, intent-driven experience.

### 2. Problem Statement
Current productivity workflows require users to manually context-switch between multiple desktop applications and websites to complete a single overarching task. Existing AI assistants are conversational but operationally isolated; they can reason and chat, but they cannot act across the operating system natively.

Furthermore, pure vision-based computer-use agents (which rely entirely on interpreting screenshots to predict mouse clicks and keystrokes) often suffer from high operational latency, frequent visual hallucinations, and a severe lack of determinism [4]. Attempting to automate authenticated web portals introduces additional critical hurdles, such as restrictive session timeouts, CAPTCHAs, and dynamic, asynchronous UI frameworks (e.g., Kendo UI) that change unpredictably. There is a critical need for a hybrid execution framework that relies on direct UI automation (UIA) [2] and headless browser control for faster, cheaper, and highly reliable execution, while continuing to utilize the LLM as the intelligent overarching orchestrator.

### 3. Objectives of the Work
The primary objectives of this project are as follows:
1. Bridge LLMs with Local OS Control: Utilize the Model Context Protocol (MCP) [1] to establish a secure, bidirectional communication channel between an LLM frontend (e.g., Anthropic's Claude Desktop) and a local Python execution engine.
2. Automate Native Desktop Applications: Develop deterministic App Agents utilizing pywinauto [5] to seamlessly control native Windows applications through Microsoft UIA patterns [2], specifically targeting Windows Settings, Notepad, and File Explorer.
3. Automate Authenticated Web Portals: Develop a robust Browser Agent using Playwright [3] capable of bypassing CAPTCHAs and 2FA by hijacking existing Chrome DevTools Protocol (CDP) sessions, enabling autonomous navigation of complex university portals.
4. Solve Dynamic UI Race Conditions: Implement robust asynchronous waiting mechanisms and "fast-travel" UI logic to reliably interact with slow-loading, highly dynamic web components (e.g., Kendo UI Calendars) without triggering timeouts.
5. Cross-Application Task Chaining: Support multi-step tasks driven by a single natural-language instruction (e.g., "Check my timetable for tomorrow, save it to Notepad, and file a WiFi service request").

### 4. Literature Review
The landscape of AI agents has rapidly evolved from purely text-based conversational models to sophisticated agentic systems capable of planning and taking actions. However, interacting reliably with desktop graphical user interfaces (GUIs) remains a significant technical challenge.

Recent comprehensive benchmarks, such as OSWorld and WindowsAgentArena [4], focus heavily on multimodal agents executing tasks on desktop operating systems. These systems typically rely almost entirely on Vision-Language Models (VLMs) processing continuous streams of screenshots. While highly generalized and capable of handling unforeseen interfaces, these pure vision-based approaches introduce high latency, elevated API costs, and lower reliability due to the non-deterministic nature of visual coordinate grounding [4].

Alternatively, traditional Robotic Process Automation (RPA) tools use deterministic, hard-coded logic via frameworks like Microsoft UI Automation [2] or browser automation tools like Playwright [3]. However, RPA lacks the semantic understanding required to handle natural language goals or map abstract user intents (e.g., "Fix my WiFi") to strict UI dropdown classifications. AURA combines the semantic intelligence of LLMs with the absolute precision of RPA by utilizing the LLM to dynamically parse intent and map parameters, which are then passed to a highly deterministic, programmatic execution engine built on Playwright [3] and pywinauto [5].

### 5. Proposed Methodology
AURA employs a modular, highly decoupled architecture consisting of an LLM Orchestrator and multiple, application-specific App Agents. 

A. Orchestrator and Chat Interface (MCP Layer)
The system utilizes Claude Desktop as the frontend Chat Interface and primary reasoning engine. A custom-built mcp_wrapper.py acts as the server implementing the MCP standard [1], translating the LLM's natural language tool calls into Python execution commands and securely routing them to the correct local agent.

B. Native Desktop Agents (pywinauto)
These isolated modules communicate directly with the Windows OS via accessibility APIs [5] to execute tasks deterministically:
* Settings Agent: Autonomously navigates the Windows Control Panel and UWP Settings app to toggle system states (e.g., modifying sleep timeouts, display properties, or Bluetooth).
* Notepad Agent: Interacts with legacy Win32 text editors to write, read, and manipulate text documents seamlessly on behalf of the user.
* File Explorer Agent: Maps and navigates the local file system tree, allowing the AI to search, organize, open, and read files dynamically on the user's hard drive.

C. Web & Portal Agents (Playwright)
Designed to handle complex web interactions [3] that traditional web scraping APIs cannot manage:
* Session State Manager (portal_session.py): Bypasses CAPTCHA and login hurdles by attaching to a live browser tab via CDP, utilizing stored browser profiles and session states (myupes_session.json).
* Browser Agent (Ticketing): Translates abstract user requests into concrete portal actions. For example, it utilizes fuzzy text matching to map a user prompt about "WiFi issues" to the precise "Information Technology -> Network -> LAN/WiFi" dropdown hierarchy required by the university service portal.
* Timetable Agent: Navigates dynamic Kendo UI frameworks. It implements a unique "fast-travel" methodology—interacting directly with the calendar UI to skip intermediate network loads—and uses robust state-monitoring (networkidle and .k-loading-mask) to reliably extract academic schedules without falling victim to race conditions.

### 6. Expected Outcomes
The successful implementation of AURA is expected to yield the following measurable outcomes:
* High Reliability: A near 100% success rate on strictly mapped tasks like filing portal tickets and extracting timetables, entirely sidestepping vision-model hallucination issues.
* Seamless Authentication: Zero manual login interventions required during workflow execution due to the resilient CDP session management system.
* Execution Efficiency & Low Latency: Sub-second action latency for native desktop tasks (Notepad, File Explorer, Settings) and highly optimized network-bound tasks.
* Ecosystem Integration: Fully functional, deeply integrated automation across four distinct environments: Web Browser (MyUPES Portal), Windows Settings, Notepad, and File Explorer.

### 7. Work Plan / Timeline
The project was executed over an accelerated 8-week (2-month) development timeline, progressing from simple scripts to a fully agentic framework:
* Weeks 1-2 (Foundation): Initial exploration and development of small, standalone Python automation scripts to establish proof-of-concept for local OS execution.
* Weeks 3-4 (Desktop Automation): Development of Native Desktop Automation, specifically targeting Windows Notepad utilizing `pywinauto` [5] to reliably read and write text files deterministically.
* Weeks 5-6 (Web & API Integration): Transition to complex web automation; building frontend-based scripts to interact with university portal APIs, implementing CDP session hijacking to bypass CAPTCHAs, and extracting dynamic timetables.
* Weeks 7-8 (MCP & Agentic Architecture): Architectural overhaul to integrate the Model Context Protocol (MCP) [1] wrapper. Connected Claude Desktop as the central orchestrator and decoupled the standalone scripts into specialized, isolated App Agents (Settings, Browser, Timetable, and File Explorer).

### 8. References
[1] Anthropic, "Model Context Protocol (MCP) Documentation," Anthropic Docs, 2024. [Online]. Available: https://modelcontextprotocol.io
[2] Microsoft Corporation, "UI Automation Framework," Microsoft Learn. [Online]. Available: https://learn.microsoft.com/en-us/windows/win32/winauto/ui-automation-client-programmer-s-guide
[3] Playwright Contributors, "Playwright: Fast and reliable end-to-end testing for modern web apps," Playwright.dev. [Online]. Available: https://playwright.dev/
[4] T. Wu et al., "OSWorld: Benchmarking Multimodal Agents for Open-Ended Tasks in Real Computer Environments," arXiv preprint arXiv:2404.07972, 2024.
[5] Pywinauto Contributors, "Pywinauto: Windows GUI Automation module for Python," Read the Docs. [Online]. Available: https://pywinauto.readthedocs.io/
