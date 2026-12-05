/**
 * AURA Mission Control - Multi-Agent Visualizer Logic
 * Real-time orchestration, agent activation states, and telemetry streaming.
 */

// Agent Meta Dictionary
const AGENTS = {
  notepad: {
    id: "notepad",
    name: "Dexter",
    role: "Notepad Specialist",
    tagClass: "tag-dexter",
    badgeClass: "badge-dexter",
    color: "#f59e0b",
    defaultBalloon: "Waiting for document or text tasks...",
    defaultTool: "None",
    defaultTarget: "Notepad.exe"
  },
  settings: {
    id: "settings",
    name: "Vector",
    role: "System Operations",
    tagClass: "tag-vector",
    badgeClass: "badge-vector",
    color: "#a855f7",
    defaultBalloon: "Listening for system configuration...",
    defaultTool: "None",
    defaultTarget: "System Audio / Radio"
  },
  browser: {
    id: "browser",
    name: "Atlas",
    role: "Browser & Portal Master",
    tagClass: "tag-atlas",
    badgeClass: "badge-atlas",
    color: "#06b6d4",
    defaultBalloon: "CDP Session Hijacker in standby...",
    defaultTool: "None",
    defaultTarget: "MyUPES / Web Search"
  },
  explorer: {
    id: "explorer",
    name: "Cipher",
    role: "File System Explorer",
    tagClass: "tag-cipher",
    badgeClass: "badge-cipher",
    color: "#10b981",
    defaultBalloon: "Directory trees indexed and ready...",
    defaultTool: "None",
    defaultTarget: "File System"
  }
};

// Application State
const state = {
  mode: "simulation", // "simulation" | "live"
  isExecuting: false,
  soundEnabled: true,
  timerInterval: null,
  startTime: null,
  backendUrl: "http://127.0.0.1:5000",
  apiToken: localStorage.getItem("aura_api_token") || ""
};

// DOM Elements
const dom = {
  form: document.getElementById("commandForm"),
  input: document.getElementById("commandInput"),
  btnExecute: document.getElementById("btnExecute"),
  btnMic: document.getElementById("btnMic"),
  btnSimMode: document.getElementById("btnSimMode"),
  btnLiveMode: document.getElementById("btnLiveMode"),
  soundToggle: document.getElementById("soundToggle"),
  soundIconOn: document.getElementById("soundIconOn"),
  soundIconOff: document.getElementById("soundIconOff"),
  presetChips: document.querySelectorAll(".preset-chip"),
  timerVal: document.getElementById("timerVal"),
  orchestratorStatusText: document.getElementById("orchestratorStatusText"),
  subtasksList: document.getElementById("subtasksList"),
  stepCounter: document.getElementById("stepCounter"),
  telemetryConsole: document.getElementById("telemetryConsole"),
  btnClearLog: document.getElementById("btnClearLog"),
  liveFeedLabel: document.getElementById("liveFeedLabel"),
  
  // Pipeline steps
  pipeIntent: document.getElementById("pipeIntent"),
  pipePlan: document.getElementById("pipePlan"),
  pipeSafety: document.getElementById("pipeSafety"),
  pipeDispatch: document.getElementById("pipeDispatch"),
  intentDesc: document.getElementById("intentDesc"),
  planDesc: document.getElementById("planDesc"),
  safetyDesc: document.getElementById("safetyDesc"),
  dispatchDesc: document.getElementById("dispatchDesc"),
  pipeConn1: document.getElementById("pipeConn1"),
  pipeConn2: document.getElementById("pipeConn2"),
  pipeConn3: document.getElementById("pipeConn3")
};

// ==========================================================================
// Web Audio API Synthesized Feedback Chimes
// ==========================================================================
let audioCtx = null;

function initAudio() {
  if (!audioCtx) {
    const AudioContext = window.AudioContext || window.webkitAudioContext;
    if (AudioContext) audioCtx = new AudioContext();
  }
}

function playChime(type = "chime") {
  if (!state.soundEnabled) return;
  try {
    initAudio();
    if (!audioCtx) return;
    if (audioCtx.state === "suspended") audioCtx.resume();

    const now = audioCtx.currentTime;
    const osc = audioCtx.createOscillator();
    const gain = audioCtx.createGain();
    osc.connect(gain);
    gain.connect(audioCtx.destination);

    if (type === "wake") {
      // Pleasant multi-tone chord like AURA's wake
      osc.type = "sine";
      osc.frequency.setValueAtTime(587.33, now); // D5
      osc.frequency.exponentialRampToValueAtTime(880, now + 0.15); // A5
      gain.gain.setValueAtTime(0.08, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.35);
      osc.start(now);
      osc.stop(now + 0.35);
    } else if (type === "step") {
      // Crisp subtle step click
      osc.type = "triangle";
      osc.frequency.setValueAtTime(659.25, now); // E5
      gain.gain.setValueAtTime(0.05, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.12);
      osc.start(now);
      osc.stop(now + 0.12);
    } else if (type === "success") {
      // Cheerful success chord
      osc.type = "sine";
      osc.frequency.setValueAtTime(523.25, now); // C5
      osc.frequency.exponentialRampToValueAtTime(1046.50, now + 0.25); // C6
      gain.gain.setValueAtTime(0.08, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.45);
      osc.start(now);
      osc.stop(now + 0.45);
    }
  } catch (e) {
    // Audio context not allowed or failed
  }
}

// ==========================================================================
// Telemetry Logger
// ==========================================================================
function logTelemetry(tag, message, type = "info") {
  const now = new Date();
  const timeStr = `[${now.toTimeString().split(" ")[0]}]`;
  
  const entry = document.createElement("div");
  entry.className = `log-entry log-${type}`;

  let tagHtml = "";
  if (tag === "SYS") {
    tagHtml = `<span class="log-tag tag-sys">SYS</span>`;
  } else if (tag === "MCP") {
    tagHtml = `<span class="log-tag tag-mcp">MCP</span>`;
  } else if (AGENTS[tag]) {
    tagHtml = `<span class="log-tag ${AGENTS[tag].tagClass}">${AGENTS[tag].name.toUpperCase()}</span>`;
  } else {
    tagHtml = `<span class="log-tag tag-sys">${tag}</span>`;
  }

  entry.innerHTML = `
    <span class="log-time">${timeStr}</span>
    ${tagHtml}
    <span class="log-msg">${escapeHtml(message)}</span>
  `;

  dom.telemetryConsole.appendChild(entry);
  dom.telemetryConsole.scrollTop = dom.telemetryConsole.scrollHeight;
}

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// ==========================================================================
// Timer Logic
// ==========================================================================
function startTimer() {
  state.startTime = performance.now();
  if (state.timerInterval) clearInterval(state.timerInterval);
  state.timerInterval = setInterval(() => {
    const elapsedSec = ((performance.now() - state.startTime) / 1000).toFixed(2);
    dom.timerVal.textContent = `${elapsedSec}s`;
  }, 50);
}

function stopTimer() {
  if (state.timerInterval) clearInterval(state.timerInterval);
}

// ==========================================================================
// Agent Card Visual State Managers
// ==========================================================================
function setAgentStatus(agentKey, status, balloonText = null, toolName = null, targetName = null) {
  const card = document.getElementById(`agent-${agentKey}`);
  const badge = document.getElementById(`badge-${agentKey}`);
  const balloon = document.getElementById(`text-${agentKey}`);
  const toolEl = document.getElementById(`tool-${agentKey}`);
  const targetEl = document.getElementById(`target-${agentKey}`);

  if (!card) return;

  // Reset classes
  card.classList.remove("working", "completed");
  badge.classList.remove("badge-idle", "badge-working", "badge-success");

  if (status === "working") {
    card.classList.add("working");
    badge.classList.add("badge-working");
    badge.textContent = "WORKING";
  } else if (status === "completed") {
    card.classList.add("completed");
    badge.classList.add("badge-success");
    badge.textContent = "DONE";
  } else {
    badge.classList.add("badge-idle");
    badge.textContent = "IDLE";
  }

  if (balloonText !== null && balloon) {
    balloon.textContent = balloonText;
  }
  if (toolName !== null && toolEl) {
    toolEl.textContent = toolName;
  }
  if (targetName !== null && targetEl) {
    targetEl.textContent = targetName;
  }
}

function resetAllAgents() {
  for (const key of Object.keys(AGENTS)) {
    const meta = AGENTS[key];
    setAgentStatus(key, "idle", meta.defaultBalloon, meta.defaultTool, meta.defaultTarget);
  }
}

// ==========================================================================
// Cognitive Reasoning Pipeline Visuals
// ==========================================================================
function resetPipeline() {
  [dom.pipeIntent, dom.pipePlan, dom.pipeSafety, dom.pipeDispatch].forEach(el => {
    el.classList.remove("active", "completed");
  });
  [dom.pipeConn1, dom.pipeConn2, dom.pipeConn3].forEach(el => el.classList.remove("active"));
  dom.intentDesc.textContent = "Awaiting user command input...";
  dom.planDesc.textContent = "Dependency graph pending...";
  dom.safetyDesc.textContent = "Safe operations verified";
  dom.dispatchDesc.textContent = "Standing by for assignment";
}

function updatePipelineStep(stepIdx, desc) {
  if (stepIdx >= 1) {
    dom.pipeIntent.classList.add("active");
    if (desc) dom.intentDesc.textContent = desc;
  }
  if (stepIdx >= 2) {
    dom.pipeIntent.classList.add("completed");
    dom.pipeConn1.classList.add("active");
    dom.pipePlan.classList.add("active");
    if (desc) dom.planDesc.textContent = desc;
  }
  if (stepIdx >= 3) {
    dom.pipePlan.classList.add("completed");
    dom.pipeConn2.classList.add("active");
    dom.pipeSafety.classList.add("active");
    if (desc) dom.safetyDesc.textContent = desc;
  }
  if (stepIdx >= 4) {
    dom.pipeSafety.classList.add("completed");
    dom.pipeConn3.classList.add("active");
    dom.pipeDispatch.classList.add("active");
    if (desc) dom.dispatchDesc.textContent = desc;
  }
  if (stepIdx === 5) {
    dom.pipeDispatch.classList.add("completed");
  }
}

// ==========================================================================
// Natural Language Planner (High-Fidelity Client-Side Reasoning)
// ==========================================================================
function planCommand(prompt) {
  const p = prompt.trim().toLowerCase();
  const actions = [];

  // 1. Notepad + Save Flow
  if (p.includes("notepad") || p.includes("type") || p.includes("write")) {
    actions.push({
      agent: "notepad",
      action: "open",
      params: {},
      thought: "Opening Notepad editor window via pywinauto",
      desc: "Launch Notepad application"
    });

    // Extract text snippet
    let textToType = "Meeting Notes:\n- AURA Architecture Approved\n- 4 App Agents Verified\n- MCP Server Active";
    if (p.includes("write") || p.includes("type")) {
      const match = prompt.match(/(?:write|type)\s+['"]?([^'"]+?)['"]?(?:\s+(?:and|in|on|to|save)|[,.;]|$)/i);
      if (match && match[1]) textToType = match[1];
    }

    actions.push({
      agent: "notepad",
      action: "type",
      params: { text: textToType },
      thought: `Typing content: "${textToType.substring(0, 32)}..."`,
      desc: `Type formatted text buffer`
    });

    if (p.includes("save") || p.includes("notes.txt") || p.includes("report.txt")) {
      let filename = "untitled.txt";
      const fnMatch = prompt.match(/([a-zA-Z0-9_\-]+\.(?:txt|md|docx|json))/i);
      if (fnMatch) filename = fnMatch[1];
      else if (p.includes("report")) filename = "report.txt";
      else if (p.includes("notes")) filename = "notes.txt";

      let folder = p.includes("downloads") ? "Downloads" : (p.includes("documents") ? "Documents" : "Documents");

      actions.push({
        agent: "notepad",
        action: "save_as",
        params: { filename, path: folder },
        thought: `Navigating Save-As dialog: saving ${filename} to ${folder}`,
        desc: `Save document as ${filename}`
      });
    }
  }

  // 2. Settings Flow
  if (p.includes("volume") || p.includes("brightness") || p.includes("wifi") || p.includes("dark mode") || p.includes("bluetooth")) {
    if (p.includes("volume")) {
      const volMatch = p.match(/(\d+)%/);
      const level = volMatch ? parseInt(volMatch[1]) : 75;
      actions.push({
        agent: "settings",
        action: "change_volume",
        params: { amount: level },
        thought: `Connecting to Windows CoreAudio API: setting master volume to ${level}%`,
        desc: `Adjust System Master Volume to ${level}%`
      });
    }
    if (p.includes("dark mode")) {
      actions.push({
        agent: "settings",
        action: "set_dark_mode",
        params: { enabled: true },
        thought: "Querying Windows Theme Registry: enabling System Dark Mode",
        desc: "Enable Windows Dark Theme"
      });
    }
    if (p.includes("wifi")) {
      actions.push({
        agent: "settings",
        action: "wifi_status",
        params: {},
        thought: "Diagnosing Network Adapters: reading Wi-Fi signal & IP address",
        desc: "Query Wi-Fi adapter diagnosis"
      });
    }
  }

  // 3. Browser & Portal Flow
  if (p.includes("portal") || p.includes("timetable") || p.includes("attendance") || p.includes("search") || p.includes("google")) {
    if (p.includes("timetable") || p.includes("attendance") || p.includes("portal")) {
      actions.push({
        agent: "browser",
        action: "open_portal",
        params: { url: "https://myupes.in" },
        thought: "Launching Playwright CDP session with anti-detection profile",
        desc: "Navigate to Student Portal"
      });
      actions.push({
        agent: "browser",
        action: "get_timetable",
        params: { filter: "today" },
        thought: "Extracting Kendo UI grid timetable items via calendar fast-travel",
        desc: "Extract Today's Timetable"
      });
    }
    if (p.includes("search")) {
      actions.push({
        agent: "browser",
        action: "search",
        params: { query: "AURA Agentic UI Routing" },
        thought: "Executing web search query and parsing summary snippet",
        desc: "Search web in default browser"
      });
    }
  }

  // 4. Explorer Flow
  if (p.includes("download") || p.includes("explorer") || p.includes("folder") || p.includes("file") && !p.includes("notepad")) {
    let folder = "Downloads";
    if (p.includes("documents")) folder = "Documents";
    actions.push({
      agent: "explorer",
      action: "navigate",
      params: { path: folder },
      thought: `Querying Windows Shell: navigating File Explorer to ${folder}`,
      desc: `Open File Explorer in ${folder}`
    });

    let targetFile = "report.docx";
    const fMatch = prompt.match(/([a-zA-Z0-9_\-]+\.(?:docx|pdf|txt|xlsx|png))/i);
    if (fMatch) targetFile = fMatch[1];

    actions.push({
      agent: "explorer",
      action: "open_item",
      params: { filename: targetFile },
      thought: `Locating ${targetFile} and launching via ShellExecuteAssociation`,
      desc: `Open file: ${targetFile}`
    });
  }

  // Fallback if generic prompt
  if (actions.length === 0) {
    actions.push({
      agent: "notepad",
      action: "open",
      params: {},
      thought: "Defaulting to Notepad workspace",
      desc: "Open Notepad"
    });
    actions.push({
      agent: "notepad",
      action: "type",
      params: { text: `Executed task: "${prompt}"` },
      thought: "Typing natural language response",
      desc: "Write task verification text"
    });
  }

  return actions;
}

// ==========================================================================
// Subtasks List Rendering
// ==========================================================================
function renderSubtasksList(actions) {
  dom.subtasksList.innerHTML = "";
  dom.stepCounter.textContent = `0 of ${actions.length} Steps Executed`;

  actions.forEach((act, idx) => {
    const meta = AGENTS[act.agent] || { name: act.agent, badgeClass: "badge-dexter" };
    const item = document.createElement("div");
    item.className = "task-item";
    item.id = `subtask-item-${idx}`;

    const paramStr = Object.keys(act.params).length ? JSON.stringify(act.params) : "";

    item.innerHTML = `
      <div class="task-left">
        <span class="step-num">${idx + 1}</span>
        <span class="task-agent-badge ${meta.badgeClass}">${meta.name}</span>
        <div>
          <span class="task-action-name">${act.action}()</span>
          <span class="task-params">${paramStr}</span>
        </div>
      </div>
      <div class="task-status-pill" id="subtask-status-${idx}">
        <span class="dot dot-idle"></span>
        <span>Pending</span>
      </div>
    `;

    dom.subtasksList.appendChild(item);
  });
}

function updateSubtaskItem(idx, status) {
  const item = document.getElementById(`subtask-item-${idx}`);
  const statusEl = document.getElementById(`subtask-status-${idx}`);
  if (!item || !statusEl) return;

  item.classList.remove("active", "completed");

  if (status === "active") {
    item.classList.add("active");
    statusEl.innerHTML = `<span class="dot dot-working"></span> <span style="color:#38bdf8;">Working...</span>`;
  } else if (status === "completed") {
    item.classList.add("completed");
    statusEl.innerHTML = `<span class="dot dot-success"></span> <span style="color:#10b981;">Done</span>`;
  }
}

// ==========================================================================
// Interactive Execution Simulator
// ==========================================================================
async function runSimulation(prompt) {
  state.isExecuting = true;
  dom.btnExecute.disabled = true;
  dom.btnExecute.innerHTML = `<span>Reasoning...</span>`;
  dom.orchestratorStatusText.textContent = "Analyzing Goal & Synthesizing Steps...";
  dom.liveFeedLabel.textContent = "Stream: Processing";

  resetPipeline();
  resetAllAgents();
  startTimer();
  playChime("wake");

  logTelemetry("SYS", `Received goal: "${prompt}"`, "system");

  // Step 1: Intent Parsing
  updatePipelineStep(1, `Parsed intent: Multi-app task`);
  await delay(450);

  // Step 2: Planning
  const actions = planCommand(prompt);
  updatePipelineStep(2, `Decomposed into ${actions.length} sequential actions`);
  renderSubtasksList(actions);
  logTelemetry("MCP", `Orchestrator planned ${actions.length} steps across ${new Set(actions.map(a => a.agent)).size} agents`, "mcp");
  await delay(450);

  // Step 3: Safety Gate
  updatePipelineStep(3, `Verified: 0 destructive actions`);
  logTelemetry("SYS", "Safety gate: All requested actions verified safe.", "system");
  await delay(400);

  // Step 4: Dispatch
  updatePipelineStep(4, `Dispatching to specialized agent workers`);

  // Execute each action step
  for (let i = 0; i < actions.length; i++) {
    const act = actions[i];
    const agentMeta = AGENTS[act.agent];

    dom.stepCounter.textContent = `${i + 1} of ${actions.length} Steps Executed`;
    dom.orchestratorStatusText.textContent = `Orchestrating Step ${i + 1}: ${agentMeta.name} (${act.agent})`;
    updateSubtaskItem(i, "active");

    // Activate the specific agent card
    setAgentStatus(act.agent, "working", act.thought, `${act.action}()`);
    logTelemetry(act.agent, `Executing: ${act.action}(${JSON.stringify(act.params)})`, "working");
    playChime("step");

    // Realistic execution delay for each action
    const stepDuration = Math.floor(Math.random() * 600) + 900;
    await delay(stepDuration);

    // Complete the step
    updateSubtaskItem(i, "completed");
    setAgentStatus(act.agent, "completed", `Completed: ${act.desc}`, `${act.action}()`);
    logTelemetry(act.agent, `Success: ${act.desc} (in ${stepDuration}ms)`, "success");

    await delay(300);
  }

  // Finish Workflow
  updatePipelineStep(5);
  stopTimer();
  playChime("success");

  dom.orchestratorStatusText.textContent = "Goal Completed Successfully!";
  dom.liveFeedLabel.textContent = "Stream: Completed";
  logTelemetry("SYS", `Task pipeline finished successfully in ${dom.timerVal.textContent}.`, "system");

  dom.btnExecute.disabled = false;
  dom.btnExecute.innerHTML = `<span>Execute Goal</span><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><line x1="5" y1="12" x2="19" y2="12"></line><polyline points="12 5 19 12 12 19"></polyline></svg>`;
  state.isExecuting = false;
}

// ==========================================================================
// Live Backend Runner (Connecting to Flask API at Port 5000)
// ==========================================================================
async function runLiveBackend(prompt) {
  state.isExecuting = true;
  dom.btnExecute.disabled = true;
  dom.btnExecute.innerHTML = `<span>Calling Backend...</span>`;
  dom.orchestratorStatusText.textContent = "Calling local AURA API (Port 5000)...";
  dom.liveFeedLabel.textContent = "Stream: Connecting";

  resetPipeline();
  resetAllAgents();
  startTimer();
  playChime("wake");

  logTelemetry("SYS", `Connecting to ${state.backendUrl}/api/execute...`, "system");

  updatePipelineStep(1, "Sending payload to API");
  updatePipelineStep(2, "Server LLMOrchestrator");

  try {
    const headers = { "Content-Type": "application/json" };
    if (state.apiToken) {
      headers["X-AURA-Token"] = state.apiToken;
    }

    const response = await fetch(`${state.backendUrl}/api/execute`, {
      method: "POST",
      headers: headers,
      body: JSON.stringify({ prompt: prompt })
    });

    if (response.status === 401) {
      const enteredToken = prompt("AURA API requires an X-AURA-Token. Please enter the token printed in your terminal:");
      if (enteredToken) {
        state.apiToken = enteredToken.trim();
        localStorage.setItem("aura_api_token", state.apiToken);
        logTelemetry("SYS", "Saved API token. Retrying...", "system");
        return runLiveBackend(prompt);
      }
      throw new Error("Authentication failed: Missing or invalid X-AURA-Token.");
    }

    if (!response.ok) {
      throw new Error(`Server returned HTTP ${response.status}: ${response.statusText}`);
    }

    const data = await response.json();
    logTelemetry("MCP", `Received server response: status=${data.status}`, "mcp");

    updatePipelineStep(3, "Safety verified by API");
    updatePipelineStep(4, "Executing received steps");

    const steps = data.steps || [];
    renderSubtasksList(steps);

    for (let i = 0; i < steps.length; i++) {
      const step = steps[i];
      const agentKey = step.agent.toLowerCase();
      const meta = AGENTS[agentKey] || { name: step.agent };

      dom.stepCounter.textContent = `${i + 1} of ${steps.length} Steps Executed`;
      updateSubtaskItem(i, "active");
      setAgentStatus(agentKey, "working", `Executing ${step.action}...`, `${step.action}()`);
      logTelemetry(agentKey, `Action ${step.action}: ${step.details || "In progress"}`, "working");
      playChime("step");

      await delay(Math.max(step.duration_ms || 800, 700));

      updateSubtaskItem(i, "completed");
      setAgentStatus(agentKey, "completed", step.details || "Executed", `${step.action}()`);
      logTelemetry(agentKey, `Result: ${step.status} - ${step.details}`, "success");
    }

    updatePipelineStep(5);
    stopTimer();
    playChime("success");
    dom.orchestratorStatusText.textContent = `Backend Task Finished (${data.status})`;
    dom.liveFeedLabel.textContent = "Stream: Ready";

  } catch (err) {
    stopTimer();
    logTelemetry("SYS", `Live execution error: ${err.message}`, "error");
    dom.orchestratorStatusText.textContent = "Backend Connection Error";
    alert(`Could not reach AURA Backend at ${state.backendUrl}.\n\nError: ${err.message}\n\nTip: You can switch to "Interactive Demo" mode at the top right to see full agent simulation without starting the Python server!`);
  } finally {
    dom.btnExecute.disabled = false;
    dom.btnExecute.innerHTML = `<span>Execute Goal</span><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><line x1="5" y1="12" x2="19" y2="12"></line><polyline points="12 5 19 12 12 19"></polyline></svg>`;
    state.isExecuting = false;
  }
}

// ==========================================================================
// Helper Utility Functions
// ==========================================================================
function delay(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

// ==========================================================================
// Event Listeners & Initialization
// ==========================================================================
function setupEventListeners() {
  // Submit Form
  dom.form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (state.isExecuting) return;
    const prompt = dom.input.value.trim();
    if (!prompt) return;

    if (state.mode === "live") {
      runLiveBackend(prompt);
    } else {
      runSimulation(prompt);
    }
  });

  // Preset Chips
  dom.presetChips.forEach(chip => {
    chip.addEventListener("click", () => {
      const prompt = chip.getAttribute("data-prompt");
      if (prompt) {
        dom.input.value = prompt;
        if (!state.isExecuting) {
          if (state.mode === "live") runLiveBackend(prompt);
          else runSimulation(prompt);
        }
      }
    });
  });

  // Mode Toggles
  dom.btnSimMode.addEventListener("click", () => {
    state.mode = "simulation";
    dom.btnSimMode.classList.add("active");
    dom.btnLiveMode.classList.remove("active");
    logTelemetry("SYS", "Switched to Interactive Simulation mode.", "system");
  });

  dom.btnLiveMode.addEventListener("click", () => {
    state.mode = "live";
    dom.btnLiveMode.classList.add("active");
    dom.btnSimMode.classList.remove("active");
    logTelemetry("SYS", "Switched to Live Backend mode (targeting http://127.0.0.1:5000).", "system");
  });

  // Sound Toggle
  dom.soundToggle.addEventListener("click", () => {
    state.soundEnabled = !state.soundEnabled;
    dom.soundIconOn.classList.toggle("hidden", !state.soundEnabled);
    dom.soundIconOff.classList.toggle("hidden", state.soundEnabled);
    if (state.soundEnabled) playChime("step");
  });

  // Mic Button Simulation
  dom.btnMic.addEventListener("click", () => {
    dom.btnMic.classList.toggle("active");
    playChime("wake");
    logTelemetry("SYS", 'Voice wake trigger: "Hey Aura" detected.', "system");
    dom.orchestratorStatusText.textContent = 'Voice Input Detected: "Hey Aura"';
    setTimeout(() => {
      dom.btnMic.classList.remove("active");
    }, 1500);
  });

  // Clear Log
  dom.btnClearLog.addEventListener("click", () => {
    dom.telemetryConsole.innerHTML = `
      <div class="log-entry log-system">
        <span class="log-time">[00:00:00]</span>
        <span class="log-tag tag-sys">SYS</span>
        <span class="log-msg">Telemetry console reset.</span>
      </div>
    `;
  });
}

// Auto-run initialization
document.addEventListener("DOMContentLoaded", () => {
  setupEventListeners();
  logTelemetry("SYS", "AURA Multi-Agent Visualizer ready. Choose a preset or type a prompt.", "system");
});
