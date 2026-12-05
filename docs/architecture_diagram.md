# AURA Architecture Diagram

This diagram maps exactly to the image you provided, but the terminology has been updated to reflect our actual implementation (Claude Desktop, MCP, `pywinauto`, and `Playwright`).

You can copy this into any Mermaid visualizer (like [mermaid.live](https://mermaid.live)) to export a high-quality PNG for your PowerPoint, or if your markdown editor supports Mermaid, you can screenshot it directly!

```mermaid
flowchart TD
    User([User]) -->|Natural Language Goal| ChatUI[Claude Desktop / Frontend]
    
    subgraph CoreEngine [Core Engine & MCP Layer]
        ChatUI -->|Goal Context| Orchestrator[Claude LLM Planner]
        Orchestrator -->|Decomposes Task| MCPWrapper[mcp_wrapper.py / Router]
        MCPWrapper -->|Dispatches Sub-task| SafetyGate{MCP Tool Approval / Safety Gate}
        SafetyGate -.->|Destructive & Unconfirmed| ChatUI
    end
    
    SafetyGate -->|Safe / Confirmed| AppAgentsNode((App Agents))
    
    subgraph AgentsGroup [Python App Agents]
        AppAgentsNode --> FileExplorer[File Explorer Agent]
        AppAgentsNode --> NotepadAgent[Notepad Agent]
        AppAgentsNode --> SettingsAgent[Settings Agent]
        AppAgentsNode --> BrowserAgent[Browser & Timetable Agent]
    end
    
    subgraph ExecutionGroup [Execution Drivers]
        FileExplorer & NotepadAgent & SettingsAgent --> Pywinauto[pywinauto Engine<br>Native UI Automation]
        BrowserAgent --> Playwright[Playwright Engine<br>CDP Session Control]
    end
    
    classDef default fill:#f9f9ff,stroke:#8b90c7,stroke-width:1px,color:#333;
    classDef subgraphStyle fill:#fffdf0,stroke:#d6d4a8,stroke-width:1px;
    
    class CoreEngine,AgentsGroup subgraphStyle;
    class User,AppAgentsNode fill:#e9e8fa,stroke:#8b90c7;
    class SafetyGate fill:#f0f0fa,stroke:#8b90c7;
```

