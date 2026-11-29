/* JARVIS — Local Web Interface Client (Zero External Runtime Dependencies) */

(() => {
  "use strict";

  const state = {
    view: "chat",
    conversations: [],
    activeSessionId: null,
    messages: [],
    status: null,
    settings: null,
    generating: false,
    abortController: null,
    processSort: "memory",
    statusPollTimer: null,
    // Continuous multi-segment voice recording state
    voiceState: "idle", // idle | recording | paused | finalizing
    voiceSessionId: null,
    voiceSegmentIndex: 0,
    voiceUploadedSegments: 0,
    voiceUploadChain: Promise.resolve(),
    voicePartialTranscript: "",
    voiceFinalizing: false,
    voiceElapsedMs: 0,
    voiceRunStartTs: 0,
    voiceTimerInterval: null,
    voiceHasSpeechInBuffer: false,
    voiceSilenceMs: 0,
    voiceBufferDurationMs: 0,
    mediaStream: null,
    audioCtx: null,
    audioProcessor: null,
    audioSource: null,
    pcmChunks: [],
    // Streaming sentence-level TTS playback state
    currentAudio: null,
    currentAudioUrl: null,
    ttsRunId: 0,
    ttsQueue: [],
    ttsActiveControllers: [],
    ttsPlaying: false,
    ttsPending: false,
    ttsWarmupTriggered: false,
    assistantStateTimer: null,
    // Real-time conversational voice mode (Pipecat-style full-duplex turn loop with barge-in)
    rtActive: false,
    rtPhase: "idle", // idle | listening | hearing | transcribing | thinking | speaking
    rtMuted: false,
    rtNoiseFloor: 0.0035,
    rtPreRoll: [],
    rtSpeechChunks: [],
    rtSpeakingDetected: false,
    rtVoicedMs: 0,
    rtSilenceMs: 0,
    rtUtteranceMs: 0,
    rtUtterancePeakRms: 0,
    rtBargeInMs: 0,
    rtStream: null,
    rtAudioCtx: null,
    rtSource: null,
    rtProcessor: null,
    rtZeroGain: null,
    rtTranscribing: false,
    rtCaption: "",
    rtCooldownUntil: 0,
  };

  const el = {
    sidebar: document.getElementById("sidebar"),
    btnOpenSidebar: document.getElementById("btn-open-sidebar"),
    btnCloseSidebar: document.getElementById("btn-toggle-sidebar-close"),
    btnNewChat: document.getElementById("btn-new-chat"),
    searchInput: document.getElementById("input-search-conversations"),
    convList: document.getElementById("conversation-list"),
    navBtns: document.querySelectorAll(".nav-footer-btn"),
    topbarTitle: document.getElementById("topbar-title"),
    topbarMeta: document.getElementById("topbar-meta"),
    btnClearChat: document.getElementById("btn-clear-chat"),
    views: {
      chat: document.getElementById("view-chat"),
      status: document.getElementById("view-status"),
      settings: document.getElementById("view-settings"),
    },
    chatScroll: document.getElementById("chat-scroll"),
    welcomeScreen: document.getElementById("welcome-screen"),
    messageThread: document.getElementById("message-thread"),
    chatInput: document.getElementById("chat-input"),
    btnSend: document.getElementById("btn-send"),
    btnStopGen: document.getElementById("btn-stop-gen"),
    btnLiveVoice: document.getElementById("btn-live-voice"),
    btnMic: document.getElementById("btn-mic"),
    btnInterruptSpeech: document.getElementById("btn-interrupt-speech"),
    assistantStateBadge: document.getElementById("assistant-state-badge"),
    composerVoiceStatus: document.getElementById("composer-voice-status"),
    rtVoiceBar: document.getElementById("realtime-voice-bar"),
    rtVoiceOrb: document.getElementById("rt-voice-orb"),
    rtVoiceState: document.getElementById("rt-voice-state"),
    rtVoiceHint: document.getElementById("rt-voice-hint"),
    rtVoiceCaption: document.getElementById("rt-voice-caption"),
    btnRtSend: document.getElementById("btn-rt-send"),
    btnRtMute: document.getElementById("btn-rt-mute"),
    btnRtStop: document.getElementById("btn-rt-stop"),
    voiceBanner: document.getElementById("voice-banner"),
    voiceDot: document.getElementById("voice-dot"),
    voiceBannerText: document.getElementById("voice-banner-text"),
    voiceTimer: document.getElementById("voice-timer"),
    voiceVadFill: document.getElementById("voice-vad-fill"),
    voiceSegmentCount: document.getElementById("voice-segment-count"),
    voicePartialPreview: document.getElementById("voice-partial-preview"),
    btnVoicePause: document.getElementById("btn-voice-pause"),
    btnVoiceFinish: document.getElementById("btn-voice-finish"),
    btnVoiceCancel: document.getElementById("btn-voice-cancel"),
    // Status panel
    btnRefreshStatus: document.getElementById("btn-refresh-status"),
    metricsGrid: document.getElementById("status-metrics-grid"),
    subsystemsGrid: document.getElementById("status-subsystems"),
    processSortControls: document.getElementById("process-sort-controls"),
    processTableBody: document.getElementById("process-table-body"),
    // Settings panel
    btnSaveSettings: document.getElementById("btn-save-settings"),
    btnRefreshModels: document.getElementById("btn-refresh-models"),
    settingsNotice: document.getElementById("settings-notice"),
    setActiveModel: document.getElementById("set-active-model"),
    setTemperature: document.getElementById("set-temperature"),
    valTemperature: document.getElementById("val-temperature"),
    setResponsePref: document.getElementById("set-response-pref"),
    setVoiceEnabled: document.getElementById("set-voice-enabled"),
    setSttEnabled: document.getElementById("set-stt-enabled"),
    setTtsEnabled: document.getElementById("set-tts-enabled"),
    setAutoSpeak: document.getElementById("set-auto-speak"),
    setWakeWord: document.getElementById("set-wake-word"),
    setContinuousListening: document.getElementById("set-continuous-listening"),
    setMicDevice: document.getElementById("set-mic-device"),
    setSpeakerDevice: document.getElementById("set-speaker-device"),
    setSttModelSelect: document.getElementById("set-stt-model-select"),
    setSttModelPath: document.getElementById("set-stt-model-path"),
    btnToggleSttModel: document.getElementById("btn-toggle-stt-model"),
    setTtsVoicePath: document.getElementById("set-tts-voice-path"),
    setSpeechSpeed: document.getElementById("set-speech-speed"),
    valSpeechSpeed: document.getElementById("val-speech-speed"),
    setMaxCtx: document.getElementById("set-max-ctx"),
    valMaxCtx: document.getElementById("val-max-ctx"),
    setCrossSession: document.getElementById("set-cross-session"),
    setInternetSearch: document.getElementById("set-internet-search"),
    setOpenBrowser: document.getElementById("set-open-browser"),
    memoryFactsList: document.getElementById("memory-facts-list"),
    spotifyRedirectUri: document.getElementById("spotify-redirect-uri"),
    spotifyStatusSummary: document.getElementById("spotify-status-summary"),
    spotifyDevicesList: document.getElementById("spotify-devices-list"),
    btnSpotifyConnect: document.getElementById("btn-spotify-connect"),
    btnSpotifyDisconnect: document.getElementById("btn-spotify-disconnect"),
    btnSpotifyRefreshDevices: document.getElementById("btn-spotify-refresh-devices"),
    permissionsTableBody: document.getElementById("permissions-table-body"),
    highRiskPoliciesList: document.getElementById("high-risk-policies-list"),
    btnClearPermissions: document.getElementById("btn-clear-permissions"),
    // Modal
    modalBackdrop: document.getElementById("modal-backdrop"),
    modalTitle: document.getElementById("modal-title"),
    modalBody: document.getElementById("modal-body"),
    modalInput: document.getElementById("modal-input"),
    modalCancel: document.getElementById("modal-cancel"),
    modalConfirm: document.getElementById("modal-confirm"),
  };

  /* ============================================================
     SAFE HTML ESCAPING & LIGHTWEIGHT MARKDOWN RENDERER
     ============================================================ */

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function highlightCode(escapedCode) {
    return escapedCode
      .replace(/(#[^\n]*|\/\/[^\n]*)/g, '<span class="tok-com">$1</span>')
      .replace(/(&quot;[^&]*?&quot;|&#39;[^&]*?&#39;)/g, '<span class="tok-str">$1</span>')
      .replace(
        /\b(def|class|return|import|from|if|elif|else|for|while|try|except|with|as|async|await|const|let|var|function|true|false|null|None|True|False)\b/g,
        '<span class="tok-kw">$1</span>'
      )
      .replace(/\b(\d+(?:\.\d+)?)\b/g, '<span class="tok-num">$1</span>');
  }

  function renderInlineMarkdown(escapedLine) {
    let out = escapedLine;
    // Inline code
    out = out.replace(/`([^`]+)`/g, '<code class="inline-code">$1</code>');
    // Bold
    out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    // Italic
    out = out.replace(/(^|[^*])\*([^*]+)\*(?!\*)/g, "$1<em>$2</em>");
    // Safe http/https links only
    out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    return out;
  }

  function renderMarkdown(rawText) {
    const text = String(rawText || "");
    const parts = text.split(/(```[\s\S]*?```)/g);
    const htmlChunks = [];

    for (const part of parts) {
      if (part.startsWith("```") && part.endsWith("```")) {
        const inner = part.slice(3, -3);
        const firstNewline = inner.indexOf("\n");
        let lang = "code";
        let codeBody = inner;
        if (firstNewline !== -1) {
          lang = inner.slice(0, firstNewline).trim() || "code";
          codeBody = inner.slice(firstNewline + 1);
        }
        const escapedCode = escapeHtml(codeBody);
        const highlighted = highlightCode(escapedCode);
        const encodedCopy = encodeURIComponent(codeBody);
        htmlChunks.push(
          `<div class="code-block">` +
            `<div class="code-header"><span>${escapeHtml(lang)}</span>` +
            `<button type="button" class="code-copy-btn" data-copy-code="${encodedCopy}">Copy</button></div>` +
            `<pre><code>${highlighted}</code></pre></div>`
        );
        continue;
      }

      const lines = part.split("\n");
      let inUl = false;
      let inOl = false;

      const closeLists = () => {
        if (inUl) { htmlChunks.push("</ul>"); inUl = false; }
        if (inOl) { htmlChunks.push("</ol>"); inOl = false; }
      };

      for (const rawLine of lines) {
        const trimmed = rawLine.trim();
        if (!trimmed) {
          closeLists();
          continue;
        }
        const escaped = escapeHtml(trimmed);
        if (/^###\s+/.test(escaped)) {
          closeLists();
          htmlChunks.push(`<h3>${renderInlineMarkdown(escaped.replace(/^###\s+/, ""))}</h3>`);
        } else if (/^##\s+/.test(escaped)) {
          closeLists();
          htmlChunks.push(`<h2>${renderInlineMarkdown(escaped.replace(/^##\s+/, ""))}</h2>`);
        } else if (/^#\s+/.test(escaped)) {
          closeLists();
          htmlChunks.push(`<h1>${renderInlineMarkdown(escaped.replace(/^#\s+/, ""))}</h1>`);
        } else if (/^[-*•]\s+/.test(escaped)) {
          if (inOl) { htmlChunks.push("</ol>"); inOl = false; }
          if (!inUl) { htmlChunks.push("<ul>"); inUl = true; }
          htmlChunks.push(`<li>${renderInlineMarkdown(escaped.replace(/^[-*•]\s+/, ""))}</li>`);
        } else if (/^\d+\.\s+/.test(escaped)) {
          if (inUl) { htmlChunks.push("</ul>"); inUl = false; }
          if (!inOl) { htmlChunks.push("<ol>"); inOl = true; }
          htmlChunks.push(`<li>${renderInlineMarkdown(escaped.replace(/^\d+\.\s+/, ""))}</li>`);
        } else {
          closeLists();
          htmlChunks.push(`<p>${renderInlineMarkdown(escaped)}</p>`);
        }
      }
      closeLists();
    }

    return htmlChunks.join("");
  }

  function formatTimestamp(iso) {
    if (!iso) return "";
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return iso;
    return dt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  /* ============================================================
     MODAL HELPER (NO window.alert / window.confirm)
     ============================================================ */

  function openModal({ title, body, inputValue = null, confirmLabel = "Confirm", danger = false }) {
    return new Promise((resolve) => {
      el.modalTitle.textContent = title;
      el.modalBody.textContent = body;
      el.modalConfirm.textContent = confirmLabel;
      el.modalConfirm.className = danger ? "btn-danger-sm" : "btn-primary";

      if (inputValue !== null) {
        el.modalInput.classList.remove("hidden");
        el.modalInput.value = inputValue;
      } else {
        el.modalInput.classList.add("hidden");
      }

      el.modalBackdrop.classList.remove("hidden");
      if (inputValue !== null) {
        el.modalInput.focus();
        el.modalInput.select();
      }

      const cleanup = () => {
        el.modalBackdrop.classList.add("hidden");
        el.modalCancel.onclick = null;
        el.modalConfirm.onclick = null;
        el.modalInput.onkeydown = null;
      };

      el.modalCancel.onclick = () => {
        cleanup();
        resolve({ confirmed: false, value: null });
      };
      el.modalConfirm.onclick = () => {
        const val = inputValue !== null ? el.modalInput.value.trim() : true;
        cleanup();
        resolve({ confirmed: true, value: val });
      };
      el.modalInput.onkeydown = (ev) => {
        if (ev.key === "Enter") {
          ev.preventDefault();
          el.modalConfirm.click();
        } else if (ev.key === "Escape") {
          el.modalCancel.click();
        }
      };
    });
  }

  /* ============================================================
     API CALLS
     ============================================================ */

  async function apiJson(url, options = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.error || `Request failed (${resp.status})`);
    }
    return data;
  }

  /* ============================================================
     VIEW SWITCHING & RENDERING
     ============================================================ */

  function switchView(viewName) {
    state.view = viewName;
    for (const [key, node] of Object.entries(el.views)) {
      node.classList.toggle("active", key === viewName);
    }
    el.navBtns.forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === viewName);
    });
    el.btnClearChat.classList.toggle("hidden", viewName !== "chat");
    el.sidebar.classList.remove("open");

    if (viewName === "status") {
      el.topbarTitle.textContent = "System Status";
      refreshSystemStatus();
      refreshProcesses();
    } else if (viewName === "settings") {
      el.topbarTitle.textContent = "Settings";
      loadSettingsView();
    } else {
      updateChatTopbar();
    }
  }

  function updateChatTopbar() {
    const current = state.conversations.find((c) => c.id === state.activeSessionId);
    el.topbarTitle.textContent = current ? current.title : "New Conversation";
    if (state.status) {
      const model = state.status.model?.active || "No model";
      const ollama = state.status.ollama?.connected ? "Ollama connected" : "Ollama offline";
      const mem = state.status.system?.memory;
      const ramPart = mem && mem.total_gb ? ` · RAM ${mem.used_gb}/${mem.total_gb} GB` : "";
      el.topbarMeta.textContent = `${ollama} · ${model}${ramPart}`;
    }
  }

  /* ============================================================
     CONVERSATION SIDEBAR
     ============================================================ */

  async function loadConversations(searchQuery = "") {
    const url = searchQuery
      ? `/api/conversations/search?q=${encodeURIComponent(searchQuery)}`
      : "/api/conversations";
    const data = await apiJson(url);
    state.conversations = data.conversations || [];

    if (!state.activeSessionId && data.active_session_id) {
      state.activeSessionId = data.active_session_id;
    } else if (!state.activeSessionId && state.conversations.length > 0) {
      state.activeSessionId = state.conversations[0].id;
    }
    renderConversationList();
  }

  function renderConversationList() {
    el.convList.innerHTML = "";
    if (state.conversations.length === 0) {
      const empty = document.createElement("div");
      empty.className = "topbar-meta";
      empty.style.padding = "12px 10px";
      empty.textContent = "No conversations found.";
      el.convList.appendChild(empty);
      return;
    }

    for (const conv of state.conversations) {
      const item = document.createElement("div");
      item.className = `conv-item${conv.id === state.activeSessionId ? " active" : ""}`;
      item.setAttribute("role", "listitem");

      const titleSpan = document.createElement("span");
      titleSpan.className = "conv-title";
      titleSpan.textContent = conv.title;
      titleSpan.onclick = () => selectConversation(conv.id);

      const actions = document.createElement("div");
      actions.className = "conv-actions";

      const renameBtn = document.createElement("button");
      renameBtn.type = "button";
      renameBtn.className = "conv-action-btn";
      renameBtn.title = "Rename conversation";
      renameBtn.innerHTML = '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M13.5 3.5l3 3L7 16H4v-3l9.5-9.5Z"/></svg>';
      renameBtn.onclick = async (ev) => {
        ev.stopPropagation();
        const res = await openModal({
          title: "Rename conversation",
          body: "Enter a new title for this conversation:",
          inputValue: conv.title,
          confirmLabel: "Rename",
        });
        if (res.confirmed && res.value) {
          await apiJson(`/api/conversations/${encodeURIComponent(conv.id)}`, {
            method: "PATCH",
            body: JSON.stringify({ title: res.value }),
          });
          await loadConversations(el.searchInput.value.trim());
          updateChatTopbar();
        }
      };

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "conv-action-btn delete";
      delBtn.title = "Delete conversation";
      delBtn.innerHTML = '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M4.5 6h11M8 6V4h4v2M6.5 6l.7 10h5.6l.7-10"/></svg>';
      delBtn.onclick = async (ev) => {
        ev.stopPropagation();
        const res = await openModal({
          title: "Delete conversation?",
          body: `This will permanently remove "${conv.title}" and all its saved SQLite messages.`,
          confirmLabel: "Delete",
          danger: true,
        });
        if (res.confirmed) {
          await apiJson(`/api/conversations/${encodeURIComponent(conv.id)}`, { method: "DELETE" });
          if (state.activeSessionId === conv.id) {
            state.activeSessionId = null;
            state.messages = [];
          }
          await loadConversations(el.searchInput.value.trim());
          if (state.activeSessionId) {
            await selectConversation(state.activeSessionId);
          } else {
            await createNewConversation();
          }
        }
      };

      actions.appendChild(renameBtn);
      actions.appendChild(delBtn);
      item.appendChild(titleSpan);
      item.appendChild(actions);
      el.convList.appendChild(item);
    }
  }

  async function selectConversation(sessionId) {
    state.activeSessionId = sessionId;
    const data = await apiJson(`/api/conversations/${encodeURIComponent(sessionId)}`);
    state.messages = data.messages || [];
    renderConversationList();
    renderMessages();
    switchView("chat");
  }

  async function createNewConversation() {
    const data = await apiJson("/api/conversations", {
      method: "POST",
      body: JSON.stringify({ title: "New Conversation" }),
    });
    state.activeSessionId = data.conversation.id;
    state.messages = [];
    await loadConversations(el.searchInput.value.trim());
    renderMessages();
    switchView("chat");
    el.chatInput.focus();
  }

  /* ============================================================
     CHAT MESSAGES & STREAMING
     ============================================================ */

  function renderMessages() {
    const hasMessages = state.messages.length > 0;
    el.welcomeScreen.classList.toggle("hidden", hasMessages);
    el.messageThread.innerHTML = "";

    state.messages.forEach((msg, index) => {
      const isLastAssistant =
        msg.role === "assistant" && index === state.messages.length - 1;
      el.messageThread.appendChild(buildMessageElement(msg, isLastAssistant));
    });
    scrollToBottom();
  }

  function buildMessageElement(msg, isLastAssistant) {
    const row = document.createElement("div");
    row.className = `msg-row ${msg.role}`;

    const meta = document.createElement("div");
    meta.className = "msg-meta";
    const author = document.createElement("span");
    author.className = "msg-author";
    author.textContent = msg.role === "user" ? "You" : "Jarvis";
    const time = document.createElement("span");
    time.className = "msg-time";
    time.textContent = formatTimestamp(msg.created_at);
    meta.appendChild(author);
    if (time.textContent) meta.appendChild(time);
    row.appendChild(meta);

    if (msg.toolEvents && msg.toolEvents.length > 0) {
      row.appendChild(buildToolActivityList(msg.toolEvents));
    }

    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";
    if (msg.role === "user") {
      bubble.textContent = msg.content;
    } else if (msg.loading && !msg.content) {
      const hasRunningTool = (msg.toolEvents || []).some((t) => t.running);
      if (!hasRunningTool) {
        bubble.innerHTML = '<span class="loading-indicator"><span class="loading-spinner"></span>Thinking locally...</span>';
      }
    } else {
      bubble.innerHTML = renderMarkdown(msg.content);
    }
    if (bubble.innerHTML || msg.role === "user") {
      row.appendChild(bubble);
    }

    if (msg.confirmation) {
      row.appendChild(buildConfirmationCard(msg.confirmation));
    }

    if (msg.role === "assistant" && !msg.loading && msg.content) {
      const actions = document.createElement("div");
      actions.className = "msg-actions";

      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "msg-action-btn";
      copyBtn.textContent = "Copy";
      copyBtn.onclick = async () => {
        await navigator.clipboard.writeText(msg.content);
        copyBtn.textContent = "Copied";
        setTimeout(() => { copyBtn.textContent = "Copy"; }, 1400);
      };
      actions.appendChild(copyBtn);

      const speakBtn = document.createElement("button");
      speakBtn.type = "button";
      speakBtn.className = "msg-action-btn";
      speakBtn.textContent = "Speak";
      speakBtn.onclick = () => speakTextViaPiper(msg.content);
      actions.appendChild(speakBtn);

      if (isLastAssistant && !state.generating) {
        const regenBtn = document.createElement("button");
        regenBtn.type = "button";
        regenBtn.className = "msg-action-btn";
        regenBtn.textContent = "Regenerate";
        regenBtn.onclick = () => regenerateLastResponse();
        actions.appendChild(regenBtn);
      }

      row.appendChild(actions);
    }

    return row;
  }

  function buildToolActivityList(toolEvents) {
    const list = document.createElement("div");
    list.className = "tool-activity-list";

    for (const ev of toolEvents) {
      const isRunning = Boolean(ev.running);
      const isPending = Boolean(ev.pending);
      const isError = !isRunning && !isPending && ev.success === false;
      const statusClass = isRunning ? "running" : isPending ? "pending" : isError ? "error" : "done";

      const card = document.createElement("div");
      card.className = `tool-activity-card ${statusClass}` + (ev._expanded ? " expanded" : "");

      const header = document.createElement("button");
      header.type = "button";
      header.className = "tool-activity-header";

      const left = document.createElement("span");
      left.className = "tool-activity-left";

      const icon = document.createElement("span");
      icon.className = `tool-status-icon ${statusClass}`;
      if (!isRunning) {
        if (isError) {
          icon.innerHTML = '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="8" cy="8" r="6"/><path d="M8 5v3.5M8 11h.01"/></svg>';
        } else if (isPending) {
          icon.innerHTML = '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="8" cy="8" r="6"/><path d="M8 4.8V8l2.2 1.4"/></svg>';
        } else {
          icon.innerHTML = '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"><path d="M3.5 8.5l3 3 6-6.5"/></svg>';
        }
      }

      const label = document.createElement("span");
      label.className = "tool-activity-label";
      label.textContent = ev.label || `Using ${String(ev.tool || "tool").replace(/_/g, " ")}`;

      left.appendChild(icon);
      left.appendChild(label);

      const right = document.createElement("span");
      right.className = "tool-activity-right";

      const metaText = document.createElement("span");
      if (isRunning) {
        metaText.textContent = "Running...";
      } else if (isPending) {
        metaText.textContent = "Confirm";
      } else if (isError) {
        metaText.textContent = "Failed";
      } else if (ev.duration_ms !== undefined && ev.duration_ms !== null) {
        metaText.textContent = `${Math.round(Number(ev.duration_ms))} ms`;
      } else {
        metaText.textContent = "Done";
      }

      const chev = document.createElement("span");
      chev.className = "tool-activity-chevron";
      chev.innerHTML = '<svg viewBox="0 0 12 12" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M3 4.5L6 7.5L9 4.5"/></svg>';

      right.appendChild(metaText);
      right.appendChild(chev);

      header.appendChild(left);
      header.appendChild(right);

      const details = document.createElement("div");
      details.className = "tool-activity-details";

      const toolLine = document.createElement("div");
      toolLine.className = "tool-detail-line";
      toolLine.innerHTML = `<span class="tool-detail-key">Tool</span>${escapeHtml(ev.tool || "")}`;
      details.appendChild(toolLine);

      if (ev.arguments && typeof ev.arguments === "object" && Object.keys(ev.arguments).length > 0) {
        const argParts = Object.entries(ev.arguments)
          .filter(([, v]) => v !== "" && v !== null && v !== undefined)
          .map(([k, v]) => `${k}: ${String(v).slice(0, 80)}`);
        if (argParts.length > 0) {
          const argsLine = document.createElement("div");
          argsLine.className = "tool-detail-line";
          argsLine.innerHTML = `<span class="tool-detail-key">Action</span>${escapeHtml(argParts.join(" · "))}`;
          details.appendChild(argsLine);
        }
      }

      if (ev.summary) {
        const sumLine = document.createElement("div");
        sumLine.className = "tool-detail-line";
        sumLine.innerHTML = `<span class="tool-detail-key">Result</span>${escapeHtml(ev.summary)}`;
        details.appendChild(sumLine);
      }

      header.onclick = () => {
        ev._expanded = !ev._expanded;
        card.classList.toggle("expanded", ev._expanded);
      };

      card.appendChild(header);
      card.appendChild(details);
      list.appendChild(card);
    }

    return list;
  }

  function buildConfirmationCard(conf) {
    const risk = String(conf.risk_level || "medium").toLowerCase();
    const card = document.createElement("div");
    card.className = `confirmation-card risk-${risk}`;

    const headerRow = document.createElement("div");
    headerRow.className = "confirmation-header-row";

    const title = document.createElement("div");
    title.className = "confirmation-title";
    title.textContent = `Confirmation required: ${conf.tool_name}`;

    const badge = document.createElement("span");
    badge.className = `risk-tag ${risk}`;
    badge.textContent = `${risk} risk`;

    headerRow.appendChild(title);
    headerRow.appendChild(badge);
    card.appendChild(headerRow);

    if (conf.scope_label) {
      const scopeEl = document.createElement("div");
      scopeEl.className = "confirmation-scope";
      scopeEl.textContent = `Scope: ${conf.scope_label} · Action ID: ${conf.id}`;
      card.appendChild(scopeEl);
    }

    const summary = document.createElement("div");
    summary.className = "confirmation-summary";
    summary.textContent = conf.summary;
    card.appendChild(summary);

    if (conf.warning) {
      const warn = document.createElement("div");
      warn.className = "confirmation-warning";
      warn.textContent = conf.warning;
      card.appendChild(warn);
    }

    let rememberCheckbox = null;
    if (conf.can_remember && risk !== "high") {
      const remLabel = document.createElement("label");
      remLabel.className = "confirmation-remember-row";
      rememberCheckbox = document.createElement("input");
      rememberCheckbox.type = "checkbox";
      rememberCheckbox.checked = risk === "low";
      const remText = document.createElement("span");
      remText.textContent =
        risk === "low"
          ? `Remember permission for "${conf.scope_label || conf.tool_name}" (revocable in Settings)`
          : `Remember narrowly scoped permission for 24 hours`;
      remLabel.appendChild(rememberCheckbox);
      remLabel.appendChild(remText);
      card.appendChild(remLabel);
    }

    const btnRow = document.createElement("div");
    btnRow.className = "confirmation-actions";

    const approveBtn = document.createElement("button");
    approveBtn.type = "button";
    approveBtn.className = risk === "high" ? "btn-danger-sm" : "btn-primary";
    approveBtn.textContent = risk === "high" ? "Confirm High-Risk Action" : "Approve & execute";

    const rejectBtn = document.createElement("button");
    rejectBtn.type = "button";
    rejectBtn.className = "btn-ghost";
    rejectBtn.textContent = "Cancel";

    const resolveChoice = async (approved) => {
      // Display clear modal dialog for medium- and high-risk approvals
      if (approved && (risk === "medium" || risk === "high")) {
        const dialog = await openModal({
          title: risk === "high" ? "Confirm High-Risk Operation" : "Confirm Medium-Risk Operation",
          body: `${conf.summary}${conf.warning ? `\n\n${conf.warning}` : ""}\n\nScope: ${conf.scope_label || conf.tool_name}`,
          confirmLabel: risk === "high" ? "Execute High-Risk Action" : "Confirm & Execute",
          danger: risk === "high",
        });
        if (!dialog.confirmed) return;
      }

      approveBtn.disabled = true;
      rejectBtn.disabled = true;
      const remember = rememberCheckbox ? Boolean(rememberCheckbox.checked) : false;
      try {
        const data = await apiJson(`/api/confirmations/${encodeURIComponent(conf.id)}`, {
          method: "POST",
          body: JSON.stringify({ approved, remember }),
        });
        // Detach confirmation from its message so re-renders never resurrect an executed prompt
        state.messages.forEach((m) => {
          if (m.confirmation && m.confirmation.id === conf.id) {
            m.confirmation = null;
          }
        });
        card.remove();
        state.messages.push({
          role: "assistant",
          content: data.response,
          created_at: new Date().toISOString(),
          confirmation: data.confirmation || null,
        });
        renderMessages();
      } catch (err) {
        approveBtn.disabled = false;
        rejectBtn.disabled = false;
        state.messages.push({
          role: "assistant",
          content: `Error resolving confirmation: ${err.message}`,
          created_at: new Date().toISOString(),
        });
        renderMessages();
      }
    };

    approveBtn.onclick = () => resolveChoice(true);
    rejectBtn.onclick = () => resolveChoice(false);

    btnRow.appendChild(approveBtn);
    btnRow.appendChild(rejectBtn);
    card.appendChild(btnRow);
    return card;
  }

  function scrollToBottom() {
    el.chatScroll.scrollTop = el.chatScroll.scrollHeight;
  }

  function setAssistantState(mode, customLabel = null) {
    if (!el.assistantStateBadge) return;
    if (state.assistantStateTimer) {
      clearTimeout(state.assistantStateTimer);
      state.assistantStateTimer = null;
    }
    const labels = {
      idle: "Idle",
      listening: "Listening",
      paused: "Paused",
      transcribing: "Transcribing",
      thinking: "Thinking",
      running_tool: "Running Tool",
      speaking: "Speaking",
      completed: "Completed",
    };
    const key = mode || "idle";
    if (key === "idle") {
      el.assistantStateBadge.className = "assistant-state-badge hidden";
      el.assistantStateBadge.textContent = "Idle";
      return;
    }
    el.assistantStateBadge.className = `assistant-state-badge ${key}`;
    el.assistantStateBadge.textContent = customLabel || labels[key] || key;
    if (key === "completed") {
      state.assistantStateTimer = setTimeout(() => {
        if (!state.generating && !state.ttsPlaying && state.voiceState === "idle") {
          setAssistantState("idle");
        }
      }, 2500);
    }
  }

  function setGeneratingUI(active) {
    state.generating = active;
    el.btnSend.disabled = active;
    el.btnStopGen.classList.toggle("hidden", !active);
    if (active) {
      setAssistantState("thinking");
    }
  }

  function isAutoSpeakEnabled() {
    if (state.rtActive) {
      return Boolean(state.settings?.voice?.enabled && state.settings?.voice?.tts_enabled);
    }
    return Boolean(
      state.settings?.voice?.enabled &&
      state.settings?.voice?.tts_enabled &&
      state.settings?.voice?.auto_speak_responses
    );
  }

  /* ============================================================
     SENTENCE-LEVEL STREAMING TTS BUFFER & ORDERED AUDIO PLAYER
     ============================================================ */

  const TTS_ABBREVS = new Set([
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc",
    "e.g", "i.e", "no", "fig", "vol", "inc", "ltd", "corp", "approx",
  ]);

  const TTS_BARE_LANG_RE = /^(?:(?:json|yaml|yml|bash|sh|powershell|python|py|javascript|js|typescript|ts|html|css|xml|sql|code)\b[\s,.:;]*)+$/i;

  function cleanTextForBrowserSpeech(text) {
    let cleaned = String(text || "");
    // Strip <tool_call> blocks (closed or partial)
    cleaned = cleaned.replace(/<tool_call\b[\s\S]*?(?:<\/tool_call>|$)/gi, " ");
    // Strip closed and unclosed fenced code blocks (prevents speaking 'json' aloud)
    cleaned = cleaned.replace(/```[a-zA-Z0-9_+-]*[\s\S]*?```/g, " ");
    cleaned = cleaned.replace(/```[a-zA-Z0-9_+-]*[\s\S]*$/g, " ");
    // Strip raw JSON arrays/objects and key-value fragments
    cleaned = cleaned.replace(/\[\s*\{[\s\S]*?\}\s*\]/g, " ");
    cleaned = cleaned.replace(/\{[\s\S]*?"[\w-]+"\s*:[\s\S]*?\}/g, " ");
    cleaned = cleaned.replace(/(?:^|\s)"(?:tool|arguments|action|query|url|uri|output_file|speaker_id|length_scale|status|error|ok|result|detail)"\s*:\s*[^\n,;]+/gi, " ");
    cleaned = cleaned.replace(/<\/?[a-zA-Z_][a-zA-Z0-9_:-]*(?:\s+[^>]*)?>/g, " ");
    // Replace markdown links with display text and strip raw URLs / Spotify URIs / Windows paths
    cleaned = cleaned.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, "$1");
    cleaned = cleaned.replace(/(?:https?:\/\/\S+|spotify:\S+|www\.\S+)/gi, " ");
    cleaned = cleaned.replace(/\b[A-Za-z]:\\(?:[^\s,;"'()]+)/g, " ");
    // Strip technical parenthetical metadata not meant to be spoken aloud
    cleaned = cleaned.replace(
      /\s*\((?:verified playing|Remembered permission[^)]*|Local Windows fallback[^)]*|live local telemetry|live nvidia-smi telemetry|retrieved online[^)]*)\)/gi,
      ""
    );
    cleaned = cleaned.replace(/`([^`]+)`/g, "$1");
    cleaned = cleaned.replace(/[-=_*~#]{3,}/g, " ");
    // Strip emojis & non-speech dingbats that cause Piper audio noise glitches
    cleaned = cleaned.replace(/[\u2600-\u27BF\u2300-\u23FF\u2500-\u25FF\u2B00-\u2BFF]/g, " ");
    cleaned = cleaned.replace(/[\uD800-\uDBFF][\uDC00-\uDFFF]/g, " ");
    cleaned = cleaned.replace(/[{}\[\]\\|^~<>`*_#>]+/g, " ");
    cleaned = cleaned.replace(/\bjson(?:\s*[,.:;/-]?\s*json)+\b/gi, " ");
    cleaned = cleaned.replace(/\s*\n+\s*/g, ". ");
    cleaned = cleaned.replace(/\.{2,}/g, ".");
    cleaned = cleaned.replace(/\s+([.,!?;:])/g, "$1");
    cleaned = cleaned.replace(/\s+/g, " ").replace(/^[\s.,;:-]+|[\s,;:-]+$/g, "");
    if (!cleaned || !/[A-Za-z0-9]/.test(cleaned)) return "";
    if (TTS_BARE_LANG_RE.test(cleaned)) return "";
    return cleaned;
  }

  class SentenceStreamBuffer {
    constructor(minChars = 10, maxChars = 260) {
      this.minChars = minChars;
      this.maxChars = maxChars;
      this.buf = "";
      this.inCodeFence = false;
      this.inToolCall = false;
    }

    feed(delta) {
      if (!delta) return [];
      this.buf += delta;
      return this._drain(false);
    }

    flush() {
      if (this.inCodeFence || this.inToolCall) {
        this.buf = "";
        this.inCodeFence = false;
        this.inToolCall = false;
        return [];
      }
      const emitted = this._drain(true);
      const tail = cleanTextForBrowserSpeech(this.buf);
      this.buf = "";
      if (tail && /[A-Za-z0-9]/.test(tail)) {
        emitted.push(tail);
      }
      return emitted;
    }

    _drain(force) {
      const out = [];

      // Suppress <tool_call>...</tool_call> blocks completely
      while (true) {
        if (this.inToolCall) {
          const endIdx = this.buf.indexOf("</tool_call>");
          if (endIdx === -1) {
            if (this.buf.length > 12) this.buf = this.buf.slice(-12);
            return out;
          }
          this.buf = this.buf.slice(endIdx + "</tool_call>".length);
          this.inToolCall = false;
          continue;
        }
        const startTc = this.buf.indexOf("<tool_call");
        if (startTc !== -1) {
          const before = this.buf.slice(0, startTc);
          this.buf = this.buf.slice(startTc);
          this.inToolCall = true;
          const cleaned = cleanTextForBrowserSpeech(before);
          if (cleaned && /[A-Za-z0-9]/.test(cleaned)) out.push(cleaned);
          continue;
        }
        break;
      }

      // Skip fenced code blocks cleanly while streaming (never speak 'json' or code)
      while (this.buf.includes("```")) {
        const idx = this.buf.indexOf("```");
        if (!this.inCodeFence) {
          const before = this.buf.slice(0, idx);
          this.buf = this.buf.slice(idx + 3);
          this.inCodeFence = true;
          const cleaned = cleanTextForBrowserSpeech(before);
          if (cleaned && /[A-Za-z0-9]/.test(cleaned)) out.push(cleaned);
        } else {
          this.buf = this.buf.slice(idx + 3);
          this.inCodeFence = false;
        }
      }
      if (this.inCodeFence) {
        if (this.buf.length > 4) this.buf = this.buf.slice(-4);
        return out;
      }

      // Hold back trailing partial fence (` or ``) or partial <tool_call prefix
      if (!force && (this.buf.endsWith("`") || /<[a-z_]{0,9}$/i.test(this.buf))) {
        return out;
      }

      while (this.buf.length > 0) {
        const splitIdx = this._findBoundary(this.buf);
        if (splitIdx === -1) {
          if (this.buf.length >= this.maxChars) {
            let cut = this.buf.lastIndexOf(" ", this.maxChars);
            if (cut < this.minChars) cut = this.maxChars;
            const part = cleanTextForBrowserSpeech(this.buf.slice(0, cut));
            this.buf = this.buf.slice(cut).trimStart();
            if (part && /[A-Za-z0-9]/.test(part)) out.push(part);
            continue;
          }
          break;
        }
        const candidate = cleanTextForBrowserSpeech(this.buf.slice(0, splitIdx));
        this.buf = this.buf.slice(splitIdx).trimStart();
        if (candidate && /[A-Za-z0-9]/.test(candidate)) {
          out.push(candidate);
        }
      }
      if (force) {
        const tail = cleanTextForBrowserSpeech(this.buf);
        this.buf = "";
        if (tail && /[A-Za-z0-9]/.test(tail)) out.push(tail);
      }
      return out;
    }

    _findBoundary(text) {
      const n = text.length;
      for (let i = 0; i < n; i++) {
        const ch = text[i];
        if (ch === "\n" && i + 1 < n && text[i + 1] === "\n") {
          if (i >= this.minChars) return i + 2;
        }
        if (ch === "." || ch === "!" || ch === "?") {
          let end = i + 1;
          while (end < n && ".!?\"')]}".includes(text[end])) end++;
          const nextCh = end < n ? text[end] : "";
          if (!nextCh || !/\s/.test(nextCh)) continue;
          if (ch === ".") {
            if (i > 0 && /\d/.test(text[i - 1]) && i + 1 < n && /\d/.test(text[i + 1])) continue;
            const tokenMatch = text.slice(0, i).match(/([A-Za-z.]+)$/);
            if (tokenMatch && TTS_ABBREVS.has(tokenMatch[1].toLowerCase())) continue;
          }
          if (end >= this.minChars) return end;
        }
      }
      return -1;
    }
  }

  function createStreamingTtsController(onPlaybackFinished = null) {
    stopBrowserAudio();
    const runId = state.ttsRunId;
    const sentenceBuf = new SentenceStreamBuffer();
    const slots = [];
    let nextSeqToPlay = 0;
    let inFlightFetches = 0;
    const MAX_PREFETCH = 2;
    let streamFinished = false;
    let playbackRunning = false;
    let finishedCallbackFired = false;

    const notifyDone = () => {
      if (finishedCallbackFired) return;
      finishedCallbackFired = true;
      if (typeof onPlaybackFinished === "function") {
        onPlaybackFinished();
      }
    };

    const pumpFetches = () => {
      if (runId !== state.ttsRunId) return;
      for (const slot of slots) {
        if (inFlightFetches >= MAX_PREFETCH) break;
        if (slot.status !== "queued") continue;
        slot.status = "fetching";
        inFlightFetches += 1;
        const controller = new AbortController();
        slot.controller = controller;
        state.ttsActiveControllers.push(controller);

        fetch("/api/voice/speak", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text: slot.text, play_locally: false }),
          signal: controller.signal,
        })
          .then(async (resp) => {
            if (runId !== state.ttsRunId) return;
            if (!resp.ok) {
              const err = await resp.json().catch(() => ({}));
              slot.status = "error";
              slot.error = err.error || "Piper TTS unavailable";
              return;
            }
            const blob = await resp.blob();
            if (runId !== state.ttsRunId) return;
            slot.blobUrl = URL.createObjectURL(blob);
            slot.status = "ready";
          })
          .catch((err) => {
            if (err.name === "AbortError" || runId !== state.ttsRunId) {
              slot.status = "aborted";
            } else {
              slot.status = "error";
              slot.error = err.message;
            }
          })
          .finally(() => {
            inFlightFetches = Math.max(0, inFlightFetches - 1);
            state.ttsActiveControllers = state.ttsActiveControllers.filter((c) => c !== controller);
            if (runId === state.ttsRunId) {
              pumpFetches();
              pumpPlayback();
            }
          });
      }
    };

    const pumpPlayback = () => {
      if (runId !== state.ttsRunId || playbackRunning) return;
      const slot = slots[nextSeqToPlay];
      if (!slot) {
        if (streamFinished) {
          state.ttsPlaying = false;
          state.ttsPending = false;
          el.btnInterruptSpeech.classList.add("hidden");
          if (state.rtActive) {
            state.rtCooldownUntil = Date.now() + 550;
            setRealtimePhase("listening");
          } else if (!state.generating && state.voiceState === "idle") {
            setAssistantState("completed");
          }
          notifyDone();
        }
        return;
      }
      if (slot.status === "queued" || slot.status === "fetching") {
        return; // Wait for strict chronological order
      }
      if (slot.status === "error" || slot.status === "aborted") {
        if (slot.error) {
          el.composerVoiceStatus.textContent = slot.error;
        }
        nextSeqToPlay += 1;
        pumpPlayback();
        return;
      }

      playbackRunning = true;
      state.ttsPlaying = true;
      el.btnInterruptSpeech.classList.remove("hidden");
      setAssistantState("speaking");
      if (state.rtActive) {
        setRealtimePhase("speaking");
      }

      const audio = new Audio(slot.blobUrl);
      state.currentAudio = audio;
      state.currentAudioUrl = slot.blobUrl;

      const finishSlot = () => {
        if (slot.blobUrl) {
          URL.revokeObjectURL(slot.blobUrl);
          slot.blobUrl = null;
        }
        if (state.currentAudio === audio) {
          state.currentAudio = null;
          state.currentAudioUrl = null;
        }
        playbackRunning = false;
        if (runId !== state.ttsRunId) return;
        nextSeqToPlay += 1;
        pumpFetches();
        pumpPlayback();
      };

      audio.onended = finishSlot;
      audio.onerror = finishSlot;
      audio.play().catch(finishSlot);
    };

    const enqueueSentence = (sentence) => {
      if (runId !== state.ttsRunId || !sentence) return;
      state.ttsPending = true;
      slots.push({
        seq: slots.length,
        text: sentence,
        status: "queued",
        blobUrl: null,
        controller: null,
        error: null,
      });
      pumpFetches();
    };

    return {
      feedDelta(delta) {
        if (runId !== state.ttsRunId || !delta) return;
        const sentences = sentenceBuf.feed(delta);
        for (const s of sentences) enqueueSentence(s);
      },
      finish(fallbackFullText = "") {
        if (runId !== state.ttsRunId) return;
        const remaining = sentenceBuf.flush();
        for (const s of remaining) enqueueSentence(s);
        if (slots.length === 0 && fallbackFullText) {
          const allSentences = sentenceBuf.feed(fallbackFullText).concat(sentenceBuf.flush());
          for (const s of allSentences) enqueueSentence(s);
        }
        streamFinished = true;
        pumpFetches();
        pumpPlayback();
      },
    };
  }

  async function consumeSseStream(url, payload, assistantMsg) {
    state.abortController = new AbortController();
    setGeneratingUI(true);
    if (state.rtActive) {
      setRealtimePhase("thinking");
    }

    const streamingTts = isAutoSpeakEnabled()
      ? createStreamingTtsController(() => {
          if (state.rtActive && !state.generating) {
            setRealtimePhase("listening");
          }
        })
      : null;
    let receivedAnyToken = false;

    try {
      const resp = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        signal: state.abortController.signal,
      });

      if (!resp.ok || !resp.body) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.error || `Server error (${resp.status})`);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        const lines = buffer.split("\n\n");
        buffer = lines.pop() || "";

        for (const chunk of lines) {
          const dataLine = chunk.split("\n").find((l) => l.startsWith("data: "));
          if (!dataLine) continue;
          const evt = JSON.parse(dataLine.slice(6));

          if (evt.type === "meta" && evt.session_id) {
            state.activeSessionId = evt.session_id;
          } else if (evt.type === "status") {
            if (evt.state === "running_tool") {
              setAssistantState("running_tool", evt.detail || "Running Tool");
              if (state.rtActive) setRealtimePhase("thinking", evt.detail || "Using tool...");
            } else if (evt.state === "thinking") {
              setAssistantState("thinking");
              if (state.rtActive) setRealtimePhase("thinking");
            }
          } else if (evt.type === "tool_start") {
            setAssistantState("running_tool", evt.label || `Using ${evt.tool}`);
            if (state.rtActive) setRealtimePhase("thinking", evt.label || `Using ${evt.tool}...`);
            assistantMsg.toolEvents = assistantMsg.toolEvents || [];
            assistantMsg.toolEvents.push({
              id: evt.id,
              tool: evt.tool,
              label: evt.label,
              arguments: evt.arguments,
              running: true,
              success: true,
            });
            renderMessages();
          } else if (evt.type === "tool") {
            assistantMsg.toolEvents = assistantMsg.toolEvents || [];
            const matchIdx = assistantMsg.toolEvents.findIndex(
              (t) => (evt.id && t.id === evt.id) || (t.running && t.tool === evt.tool)
            );
            const completedEntry = {
              id: evt.id,
              tool: evt.tool,
              label: evt.label || (matchIdx >= 0 ? assistantMsg.toolEvents[matchIdx].label : undefined),
              arguments: evt.arguments,
              running: false,
              pending: Boolean(evt.pending),
              success: evt.success !== false,
              duration_ms: evt.duration_ms,
              summary: evt.summary,
              _expanded: matchIdx >= 0 ? assistantMsg.toolEvents[matchIdx]._expanded : false,
            };
            if (matchIdx >= 0) {
              assistantMsg.toolEvents[matchIdx] = completedEntry;
            } else {
              assistantMsg.toolEvents.push(completedEntry);
            }
            renderMessages();
          } else if (evt.type === "confirmation") {
            assistantMsg.confirmation = evt.confirmation;
            renderMessages();
          } else if (evt.type === "token") {
            receivedAnyToken = true;
            assistantMsg.loading = false;
            const delta = evt.delta || "";
            assistantMsg.content += delta;
            renderMessages();
            // Stream into sentence-level Piper TTS immediately before generation ends
            if (streamingTts && delta) {
              streamingTts.feedDelta(delta);
            }
          } else if (evt.type === "error") {
            assistantMsg.loading = false;
            assistantMsg.content = `Error: ${evt.message}`;
            renderMessages();
          } else if (evt.type === "done") {
            assistantMsg.loading = false;
            if (!assistantMsg.content && evt.content) {
              assistantMsg.content = evt.content;
            }
            renderMessages();
          }
        }
      }
    } catch (err) {
      if (err.name !== "AbortError") {
        assistantMsg.loading = false;
        assistantMsg.content = assistantMsg.content || `Error: ${err.message}`;
        renderMessages();
      } else {
        stopBrowserAudio();
      }
    } finally {
      assistantMsg.loading = false;
      setGeneratingUI(false);
      state.abortController = null;
      renderMessages();
      await loadConversations(el.searchInput.value.trim());
      updateChatTopbar();

      if (streamingTts && assistantMsg.content) {
        streamingTts.finish(receivedAnyToken ? "" : assistantMsg.content);
      } else if (state.rtActive) {
        setRealtimePhase("listening");
      } else if (!state.ttsPlaying && state.voiceState === "idle") {
        setAssistantState("completed");
      }
    }
  }

  async function sendMessage(overrideText = null) {
    if (state.generating) return;
    const text = (overrideText !== null ? overrideText : el.chatInput.value).trim();
    if (!text) return;

    stopBrowserAudio();
    if (overrideText === null) {
      el.chatInput.value = "";
      autoResizeTextarea();
    }

    if (!state.activeSessionId) {
      await createNewConversation();
    }

    // Clear previously shown inline confirmation cards if user typed a reply so stale cards don't linger
    state.messages.forEach((m) => {
      if (m.confirmation) m.confirmation = null;
    });

    state.messages.push({
      role: "user",
      content: text,
      created_at: new Date().toISOString(),
    });
    const assistantMsg = {
      role: "assistant",
      content: "",
      created_at: new Date().toISOString(),
      loading: true,
      toolEvents: [],
      confirmation: null,
    };
    state.messages.push(assistantMsg);
    renderMessages();

    await consumeSseStream(
      "/api/chat/stream",
      { message: text, session_id: state.activeSessionId },
      assistantMsg
    );
  }

  async function regenerateLastResponse() {
    if (state.generating || !state.activeSessionId) return;
    stopBrowserAudio();
    if (state.messages.length > 0 && state.messages[state.messages.length - 1].role === "assistant") {
      state.messages.pop();
    }
    const assistantMsg = {
      role: "assistant",
      content: "",
      created_at: new Date().toISOString(),
      loading: true,
      toolEvents: [],
      confirmation: null,
    };
    state.messages.push(assistantMsg);
    renderMessages();

    await consumeSseStream(
      "/api/chat/regenerate",
      { session_id: state.activeSessionId },
      assistantMsg
    );
  }

  async function stopGeneration() {
    stopBrowserAudio();
    if (state.abortController) {
      state.abortController.abort();
    }
    await fetch("/api/chat/stop", { method: "POST" }).catch(() => {});
    setGeneratingUI(false);
    setAssistantState("idle");
  }

  /* ============================================================
     LOCAL VOICE: CONTINUOUS MULTI-SEGMENT RECORDING & PIPER TTS
     ============================================================ */

  function stopBrowserAudio() {
    state.ttsRunId += 1;
    state.ttsPlaying = false;
    state.ttsPending = false;
    for (const ctrl of state.ttsActiveControllers) {
      try { ctrl.abort(); } catch (_) {}
    }
    state.ttsActiveControllers = [];

    if (state.currentAudio) {
      try {
        state.currentAudio.pause();
        state.currentAudio.currentTime = 0;
      } catch (_) {}
      state.currentAudio = null;
    }
    if (state.currentAudioUrl) {
      URL.revokeObjectURL(state.currentAudioUrl);
      state.currentAudioUrl = null;
    }
    el.btnInterruptSpeech.classList.add("hidden");
    if (!state.generating && state.voiceState === "idle") {
      setAssistantState("idle");
    }
    fetch("/api/voice/stop", { method: "POST" }).catch(() => {});
  }

  async function speakTextViaPiper(text) {
    if (!text) return;
    const player = createStreamingTtsController();
    player.finish(text);
  }

  function triggerTtsWarmupIfReady() {
    if (state.ttsWarmupTriggered) return;
    if (state.settings?.voice?.enabled && state.settings?.voice?.tts_enabled) {
      state.ttsWarmupTriggered = true;
      fetch("/api/voice/warmup", { method: "POST" }).catch(() => {});
    }
  }

  function encodePcmToWav(float32Chunks, inputSampleRate) {
    const targetRate = 16000;
    const totalLen = float32Chunks.reduce((acc, a) => acc + a.length, 0);
    const merged = new Float32Array(totalLen);
    let offset = 0;
    for (const chunk of float32Chunks) {
      merged.set(chunk, offset);
      offset += chunk.length;
    }

    // Remove DC offset and gently normalize quiet laptop microphones for accurate Whisper.cpp pickup
    let mean = 0;
    for (let i = 0; i < merged.length; i++) mean += merged[i];
    mean /= Math.max(1, merged.length);

    let peak = 0;
    for (let i = 0; i < merged.length; i++) {
      const v = merged[i] - mean;
      merged[i] = v;
      const av = Math.abs(v);
      if (av > peak) peak = av;
    }
    const gain = peak > 0.003 ? Math.min(12.0, 0.75 / peak) : 1.0;

    const ratio = inputSampleRate / targetRate;
    const newLen = Math.max(1, Math.floor(merged.length / ratio));
    const samples = new Int16Array(newLen);
    for (let i = 0; i < newLen; i++) {
      const srcPos = i * ratio;
      const idx = Math.floor(srcPos);
      const frac = srcPos - idx;
      const s0 = merged[idx] || 0;
      const s1 = merged[Math.min(merged.length - 1, idx + 1)] || s0;
      const interp = (s0 + (s1 - s0) * frac) * gain;
      const clamped = Math.max(-1, Math.min(1, interp));
      samples[i] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
    }

    const buf = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buf);
    const writeStr = (pos, str) => {
      for (let i = 0; i < str.length; i++) view.setUint8(pos + i, str.charCodeAt(i));
    };
    writeStr(0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, targetRate, true);
    view.setUint32(28, targetRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeStr(36, "data");
    view.setUint32(40, samples.length * 2, true);
    for (let i = 0; i < samples.length; i++) {
      view.setInt16(44 + i * 2, samples[i], true);
    }
    return new Blob([buf], { type: "audio/wav" });
  }

  function formatDurationClock(ms) {
    const totalSec = Math.max(0, Math.floor(ms / 1000));
    const mins = Math.floor(totalSec / 60);
    const secs = totalSec % 60;
    return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }

  function updateVoiceTimerDisplay() {
    let totalMs = state.voiceElapsedMs;
    if (state.voiceState === "recording" && state.voiceRunStartTs > 0) {
      totalMs += Date.now() - state.voiceRunStartTs;
    }
    if (el.voiceTimer) {
      el.voiceTimer.textContent = formatDurationClock(totalMs);
    }
  }

  function updateVoiceUI() {
    const mode = state.voiceState;
    el.btnMic.classList.toggle("recording", mode === "recording");
    el.btnMic.classList.toggle("paused", mode === "paused");

    if (mode === "idle") {
      el.voiceBanner.classList.add("hidden");
      el.voiceBanner.classList.remove("paused");
      el.voicePartialPreview.classList.add("hidden");
      el.voicePartialPreview.textContent = "";
      if (el.voiceVadFill) el.voiceVadFill.style.width = "0%";
      el.btnVoicePause.disabled = false;
      el.btnVoiceFinish.disabled = false;
      el.btnVoiceCancel.disabled = false;
      return;
    }

    el.voiceBanner.classList.remove("hidden");
    el.voiceBanner.classList.toggle("paused", mode === "paused");
    el.voiceDot.className = "voice-dot" + (mode === "paused" ? " paused" : mode === "finalizing" ? " transcribing" : "");

    if (mode === "recording") {
      el.voiceBannerText.textContent = "Listening — pause anytime, click Finish & Send when ready";
      el.btnVoicePause.textContent = "Pause";
      el.btnVoicePause.disabled = false;
      el.btnVoiceFinish.disabled = false;
      el.btnVoiceCancel.disabled = false;
      setAssistantState("listening");
    } else if (mode === "paused") {
      el.voiceBannerText.textContent = "Paused — captured speech preserved. Resume or Finish & Send";
      el.btnVoicePause.textContent = "Resume";
      el.btnVoicePause.disabled = false;
      el.btnVoiceFinish.disabled = false;
      el.btnVoiceCancel.disabled = false;
      if (el.voiceVadFill) el.voiceVadFill.style.width = "0%";
      setAssistantState("paused");
    } else if (mode === "finalizing") {
      el.voiceBannerText.textContent = "Transcribing & combining recorded segments...";
      el.btnVoicePause.disabled = true;
      el.btnVoiceFinish.disabled = true;
      el.btnVoiceCancel.disabled = true;
      if (el.voiceVadFill) el.voiceVadFill.style.width = "0%";
      setAssistantState("transcribing");
    }

    const segCount = state.voiceUploadedSegments;
    el.voiceSegmentCount.textContent = `${segCount} ${segCount === 1 ? "segment" : "segments"}`;
    if (state.voicePartialTranscript) {
      el.voicePartialPreview.textContent = state.voicePartialTranscript;
      el.voicePartialPreview.classList.remove("hidden");
    }
    updateVoiceTimerDisplay();
  }

  async function releaseMicrophoneResources() {
    if (state.voiceTimerInterval) {
      clearInterval(state.voiceTimerInterval);
      state.voiceTimerInterval = null;
    }
    try {
      if (state.audioProcessor) {
        state.audioProcessor.onaudioprocess = null;
        state.audioProcessor.disconnect();
      }
      if (state.audioSource) {
        state.audioSource.disconnect();
      }
    } catch (_) {}
    state.audioProcessor = null;
    state.audioSource = null;

    if (state.audioCtx) {
      await state.audioCtx.close().catch(() => {});
      state.audioCtx = null;
    }
    if (state.mediaStream) {
      state.mediaStream.getTracks().forEach((t) => {
        t.onended = null;
        t.stop();
      });
      state.mediaStream = null;
    }
  }

  async function acquireMicrophonePipeline() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error("Browser microphone access is unavailable.");
    }
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
    const AudioContextCtor = window.AudioContext || window.webkitAudioContext;
    const ctx = new AudioContextCtor();
    if (ctx.state === "suspended") {
      await ctx.resume().catch(() => {});
    }
    const src = ctx.createMediaStreamSource(stream);
    const proc = ctx.createScriptProcessor(4096, 1, 1);
    const zeroGain = ctx.createGain();
    zeroGain.gain.value = 0;

    // Handle unexpected microphone disconnect gracefully without discarding prior segments
    stream.getAudioTracks().forEach((track) => {
      track.onended = () => {
        if (state.voiceState === "recording") {
          el.composerVoiceStatus.textContent = "Microphone disconnected — recording paused with captured segments preserved.";
          pauseVoiceSession();
        }
      };
    });

    const VAD_RMS_THRESHOLD = 0.010;
    const SILENCE_SPLIT_MS = 1150;
    const MAX_CHUNK_MS = 15000;

    proc.onaudioprocess = (ev) => {
      if (state.voiceState !== "recording") return;
      const ch = ev.inputBuffer.getChannelData(0);
      const copy = new Float32Array(ch);
      state.pcmChunks.push(copy);

      const frameMs = (copy.length / ctx.sampleRate) * 1000;
      state.voiceBufferDurationMs += frameMs;

      // Compute RMS for live VAD energy meter and speech boundary segmentation
      let sumSq = 0;
      for (let i = 0; i < copy.length; i++) {
        sumSq += copy[i] * copy[i];
      }
      const rms = Math.sqrt(sumSq / Math.max(1, copy.length));
      const meterPct = Math.min(100, Math.round(rms * 420));
      if (el.voiceVadFill) el.voiceVadFill.style.width = `${meterPct}%`;

      if (rms >= VAD_RMS_THRESHOLD) {
        state.voiceHasSpeechInBuffer = true;
        state.voiceSilenceMs = 0;
      } else {
        state.voiceSilenceMs += frameMs;
      }

      // Flush incremental segment on natural silence pause or max segment length — NEVER auto-submit!
      if (
        (state.voiceHasSpeechInBuffer && state.voiceSilenceMs >= SILENCE_SPLIT_MS && state.voiceBufferDurationMs >= 350) ||
        state.voiceBufferDurationMs >= MAX_CHUNK_MS
      ) {
        flushBufferedAudioSegment(false);
      }
    };

    src.connect(proc);
    proc.connect(zeroGain);
    zeroGain.connect(ctx.destination);

    state.mediaStream = stream;
    state.audioCtx = ctx;
    state.audioSource = src;
    state.audioProcessor = proc;
  }

  function flushBufferedAudioSegment(includeEvenIfQuiet = false) {
    if (!state.voiceSessionId || state.pcmChunks.length === 0) return;
    if (!includeEvenIfQuiet && !state.voiceHasSpeechInBuffer && state.voiceBufferDurationMs < 250) {
      state.pcmChunks = [];
      state.voiceBufferDurationMs = 0;
      state.voiceSilenceMs = 0;
      return;
    }

    const chunksToSend = state.pcmChunks;
    const sampleRate = state.audioCtx ? state.audioCtx.sampleRate : 16000;
    state.pcmChunks = [];
    state.voiceHasSpeechInBuffer = false;
    state.voiceSilenceMs = 0;
    state.voiceBufferDurationMs = 0;

    const wavBlob = encodePcmToWav(chunksToSend, sampleRate);
    const segIdx = state.voiceSegmentIndex;
    state.voiceSegmentIndex += 1;
    const sessionId = state.voiceSessionId;

    // Chain uploads sequentially so segment chronological order is strictly preserved
    state.voiceUploadChain = state.voiceUploadChain
      .then(async () => {
        if (state.voiceSessionId !== sessionId) return;
        const resp = await fetch(`/api/voice/session/${encodeURIComponent(sessionId)}/segment`, {
          method: "POST",
          headers: {
            "Content-Type": "audio/wav",
            "X-Segment-Index": String(segIdx),
          },
          body: wavBlob,
        });
        const data = await resp.json().catch(() => ({}));
        if (resp.ok && data.ok && state.voiceSessionId === sessionId) {
          state.voiceUploadedSegments = data.segment_count ?? state.voiceUploadedSegments + 1;
          if (data.partial_transcript) {
            state.voicePartialTranscript = data.partial_transcript;
          }
          updateVoiceUI();
        }
      })
      .catch((err) => {
        el.composerVoiceStatus.textContent = `Segment upload warning: ${err.message}`;
      });
  }

  async function startVoiceSession() {
    if (state.voiceState !== "idle" || state.voiceFinalizing) return;
    stopBrowserAudio();

    try {
      const startRes = await apiJson("/api/voice/session/start", { method: "POST" });
      if (!startRes.ok || !startRes.session_id) {
        throw new Error(startRes.error || "Could not start voice recording session.");
      }

      state.voiceSessionId = startRes.session_id;
      state.voiceSegmentIndex = 0;
      state.voiceUploadedSegments = 0;
      state.voiceUploadChain = Promise.resolve();
      state.voicePartialTranscript = "";
      state.voiceElapsedMs = 0;
      state.voiceRunStartTs = Date.now();
      state.pcmChunks = [];
      state.voiceHasSpeechInBuffer = false;
      state.voiceSilenceMs = 0;
      state.voiceBufferDurationMs = 0;

      await acquireMicrophonePipeline();
      state.voiceState = "recording";
      state.voiceTimerInterval = window.setInterval(updateVoiceTimerDisplay, 250);
      updateVoiceUI();
    } catch (err) {
      await releaseMicrophoneResources();
      if (state.voiceSessionId) {
        fetch(`/api/voice/session/${encodeURIComponent(state.voiceSessionId)}/cancel`, { method: "POST" }).catch(() => {});
      }
      state.voiceSessionId = null;
      state.voiceState = "idle";
      updateVoiceUI();
      setAssistantState("idle");
      el.composerVoiceStatus.textContent = `Microphone error: ${err.message}`;
    }
  }

  async function pauseVoiceSession() {
    if (state.voiceState !== "recording" || !state.voiceSessionId) return;
    if (state.voiceRunStartTs > 0) {
      state.voiceElapsedMs += Date.now() - state.voiceRunStartTs;
      state.voiceRunStartTs = 0;
    }
    state.voiceState = "paused";
    // Flush speech captured so far chronologically — NEVER submits on pause!
    flushBufferedAudioSegment(true);
    updateVoiceUI();

    fetch(`/api/voice/session/${encodeURIComponent(state.voiceSessionId)}/pause`, {
      method: "POST",
    }).catch(() => {});
  }

  async function resumeVoiceSession() {
    if (state.voiceState !== "paused" || !state.voiceSessionId) return;
    stopBrowserAudio();

    try {
      // Re-acquire mic if track ended while paused
      const hasLiveTrack =
        state.mediaStream &&
        state.mediaStream.getAudioTracks().some((t) => t.readyState === "live");
      if (!hasLiveTrack || !state.audioCtx) {
        await releaseMicrophoneResources();
        await acquireMicrophonePipeline();
      } else if (state.audioCtx.state === "suspended") {
        await state.audioCtx.resume();
      }

      await fetch(`/api/voice/session/${encodeURIComponent(state.voiceSessionId)}/resume`, {
        method: "POST",
      });

      state.voiceRunStartTs = Date.now();
      state.voiceState = "recording";
      if (!state.voiceTimerInterval) {
        state.voiceTimerInterval = window.setInterval(updateVoiceTimerDisplay, 250);
      }
      updateVoiceUI();
    } catch (err) {
      el.composerVoiceStatus.textContent = `Could not resume microphone: ${err.message}`;
    }
  }

  async function finishVoiceSession() {
    if (state.voiceFinalizing || !state.voiceSessionId) return;
    if (state.voiceState !== "recording" && state.voiceState !== "paused") return;

    state.voiceFinalizing = true;
    const sessionId = state.voiceSessionId;
    if (state.voiceState === "recording" && state.voiceRunStartTs > 0) {
      state.voiceElapsedMs += Date.now() - state.voiceRunStartTs;
      state.voiceRunStartTs = 0;
    }

    // Flush any remaining audio captured since the last segment boundary
    flushBufferedAudioSegment(true);
    state.voiceState = "finalizing";
    updateVoiceUI();

    await releaseMicrophoneResources();

    try {
      // Wait for all chronologically queued segment uploads to finish before finalizing
      await state.voiceUploadChain;

      const resp = await fetch(`/api/voice/session/${encodeURIComponent(sessionId)}/finalize`, {
        method: "POST",
      });
      const data = await resp.json().catch(() => ({}));

      state.voiceSessionId = null;
      state.voiceState = "idle";
      state.voiceFinalizing = false;
      updateVoiceUI();

      if (!resp.ok || !data.ok) {
        setAssistantState("idle");
        el.composerVoiceStatus.textContent = data.error || "Could not transcribe voice recording.";
        return;
      }

      const finalTranscript = String(data.text || data.final_transcript || "").trim();
      if (!finalTranscript) {
        setAssistantState("idle");
        el.composerVoiceStatus.textContent = "No speech detected in recording.";
        return;
      }

      el.composerVoiceStatus.textContent = `Recognized locally (${data.segment_count || 1} segment${data.segment_count === 1 ? "" : "s"})`;
      // Submit the single complete merged transcript once
      await sendMessage(finalTranscript);
    } catch (err) {
      state.voiceSessionId = null;
      state.voiceState = "idle";
      state.voiceFinalizing = false;
      updateVoiceUI();
      setAssistantState("idle");
      el.composerVoiceStatus.textContent = `Transcription failed: ${err.message}`;
    }
  }

  async function cancelVoiceSession() {
    const sessionId = state.voiceSessionId;
    state.voiceSessionId = null;
    state.voiceState = "idle";
    state.voiceFinalizing = false;
    state.pcmChunks = [];
    state.voicePartialTranscript = "";
    state.voiceUploadedSegments = 0;
    await releaseMicrophoneResources();
    updateVoiceUI();
    setAssistantState("idle");

    if (sessionId) {
      fetch(`/api/voice/session/${encodeURIComponent(sessionId)}/cancel`, {
        method: "POST",
      }).catch(() => {});
    }
  }

  async function togglePushToTalk() {
    if (state.rtActive) {
      await stopRealtimeVoice();
    }
    if (state.voiceState === "idle") {
      await startVoiceSession();
    } else if (state.voiceState === "recording") {
      await pauseVoiceSession();
    } else if (state.voiceState === "paused") {
      await resumeVoiceSession();
    }
  }

  /* ============================================================
     REAL-TIME CONVERSATIONAL VOICE MODE (HANDS-FREE + BARGE-IN)
     ============================================================ */

  function setRealtimePhase(phase, customLabel = null) {
    state.rtPhase = phase;
    updateRealtimeVoiceUI(customLabel);
  }

  function updateRealtimeVoiceBars(rms) {
    if (!el.rtVoiceOrb || !state.rtActive) return;
    if (state.rtPhase === "speaking") return; // CSS waveform animates while Jarvis speaks
    const bars = el.rtVoiceOrb.querySelectorAll(".rt-bar");
    const level = Math.min(1, Math.max(0, rms * 14));
    const weights = [0.65, 1.0, 0.85, 0.55];
    bars.forEach((bar, idx) => {
      const h = state.rtMuted ? 4 : Math.round(5 + level * 15 * weights[idx % weights.length]);
      bar.style.height = `${h}px`;
    });
  }

  function updateRealtimeVoiceUI(customLabel = null) {
    if (!el.rtVoiceBar) return;
    if (el.btnLiveVoice) {
      el.btnLiveVoice.classList.toggle("active", state.rtActive);
    }
    if (!state.rtActive) {
      el.rtVoiceBar.classList.add("hidden");
      el.rtVoiceBar.classList.remove("speaking", "hearing", "muted");
      return;
    }

    el.rtVoiceBar.classList.remove("hidden");
    el.rtVoiceBar.classList.toggle("speaking", state.rtPhase === "speaking");
    el.rtVoiceBar.classList.toggle("hearing", state.rtPhase === "hearing");
    el.rtVoiceBar.classList.toggle("muted", state.rtMuted);

    const labels = {
      listening: "Listening...",
      hearing: "Hearing you...",
      transcribing: "Understanding...",
      thinking: "Thinking...",
      speaking: "Speaking...",
    };
    const stateText = state.rtMuted ? "Microphone muted" : (customLabel || labels[state.rtPhase] || "Listening...");
    if (el.rtVoiceState) el.rtVoiceState.textContent = stateText;
    if (el.btnRtMute) el.btnRtMute.textContent = state.rtMuted ? "Unmute" : "Mute";
    if (el.btnRtSend) {
      const canSendNow = state.rtPhase === "hearing" && state.rtSpeechChunks.length > 0 && !state.rtTranscribing;
      el.btnRtSend.classList.toggle("hidden", !canSendNow);
    }

    if (el.rtVoiceCaption) {
      if (state.rtCaption) {
        el.rtVoiceCaption.textContent = state.rtCaption;
        el.rtVoiceCaption.classList.remove("hidden");
      } else {
        el.rtVoiceCaption.classList.add("hidden");
      }
    }

    if (state.rtPhase === "listening" || state.rtPhase === "hearing") {
      setAssistantState("listening", state.rtMuted ? "Muted" : "Live Voice");
    } else if (state.rtPhase === "transcribing") {
      setAssistantState("transcribing");
    } else if (state.rtPhase === "speaking") {
      setAssistantState("speaking");
    }
  }

  async function releaseRealtimeAudio() {
    try {
      if (state.rtProcessor) {
        state.rtProcessor.onaudioprocess = null;
        state.rtProcessor.disconnect();
      }
      if (state.rtZeroGain) {
        state.rtZeroGain.disconnect();
      }
      if (state.rtSource) {
        state.rtSource.disconnect();
      }
    } catch (_) {}
    state.rtProcessor = null;
    state.rtZeroGain = null;
    state.rtSource = null;

    if (state.rtAudioCtx) {
      await state.rtAudioCtx.close().catch(() => {});
      state.rtAudioCtx = null;
    }
    if (state.rtStream) {
      state.rtStream.getTracks().forEach((t) => {
        t.onended = null;
        t.stop();
      });
      state.rtStream = null;
    }
  }

  function flushRealtimeUtteranceNow() {
    if (!state.rtActive || state.rtTranscribing || state.rtSpeechChunks.length === 0) return;
    const sampleRate = state.rtAudioCtx ? state.rtAudioCtx.sampleRate : 16000;
    const captured = state.rtSpeechChunks;
    state.rtSpeechChunks = [];
    state.rtSpeakingDetected = false;
    state.rtVoicedMs = 0;
    state.rtSilenceMs = 0;
    state.rtUtteranceMs = 0;
    state.rtUtterancePeakRms = 0;
    dispatchRealtimeUtterance(captured, sampleRate);
  }

  async function dispatchRealtimeUtterance(chunks, sampleRate) {
    if (!state.rtActive || state.rtTranscribing || chunks.length === 0) return;
    state.rtTranscribing = true;
    setRealtimePhase("transcribing");

    try {
      const wavBlob = encodePcmToWav(chunks, sampleRate);
      const resp = await fetch("/api/voice/transcribe", {
        method: "POST",
        headers: { "Content-Type": "audio/wav" },
        body: wavBlob,
      });
      const data = await resp.json().catch(() => ({}));
      if (!state.rtActive) return;

      if (!resp.ok || !data.ok) {
        const errMsg = data.error || "Local speech recognition (Whisper.cpp) is not ready.";
        el.composerVoiceStatus.textContent = errMsg;
        state.rtCaption = `STT issue: ${errMsg}`;
        setRealtimePhase("listening");
        return;
      }

      const transcript = String(data.text || "").trim();
      if (!transcript || transcript.length < 2) {
        state.rtCaption = "Didn't catch clear speech — try speaking a bit closer or check your mic.";
        setRealtimePhase("listening");
        return;
      }

      state.rtCaption = `You: "${transcript}"`;
      updateRealtimeVoiceUI();
      await sendMessage(transcript);
    } catch (err) {
      el.composerVoiceStatus.textContent = `Voice turn error: ${err.message}`;
      state.rtCaption = `Voice error: ${err.message}`;
      if (state.rtActive) setRealtimePhase("listening");
    } finally {
      state.rtTranscribing = false;
      if (state.rtActive && !state.generating && !state.ttsPlaying && !state.ttsPending) {
        setRealtimePhase("listening");
      }
    }
  }

  async function startRealtimeVoice() {
    if (state.rtActive) return;
    if (state.voiceState !== "idle") {
      await cancelVoiceSession();
    }
    stopBrowserAudio();
    triggerTtsWarmupIfReady();

    // Pre-flight check so users immediately know if Whisper STT is disabled or missing a model
    let sttWarning = "";
    try {
      const snap = state.status || (await apiJson("/api/status"));
      const sttComp = (snap?.voice?.components || []).find((c) => c.name === "speech_to_text");
      if (sttComp && !sttComp.ready) {
        sttWarning = `Speech recognition is not ready (${sttComp.detail}). Enable Voice & STT or pick an installed Whisper model in Settings.`;
      }
    } catch (_) {}

    try {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        throw new Error("Browser microphone access is unavailable.");
      }
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
        },
      });
      const AudioContextCtor = window.AudioContext || window.webkitAudioContext;
      const ctx = new AudioContextCtor();
      if (ctx.state === "suspended") {
        await ctx.resume().catch(() => {});
      }
      const src = ctx.createMediaStreamSource(stream);
      const proc = ctx.createScriptProcessor(2048, 1, 1);
      // Silent sink keeps ScriptProcessorNode clocking without routing mic audio to speakers
      const zeroGain = ctx.createGain();
      zeroGain.gain.value = 0;

      state.rtActive = true;
      state.rtMuted = false;
      state.rtNoiseFloor = 0.0035;
      state.rtPreRoll = [];
      state.rtSpeechChunks = [];
      state.rtSpeakingDetected = false;
      state.rtVoicedMs = 0;
      state.rtSilenceMs = 0;
      state.rtUtteranceMs = 0;
      state.rtUtterancePeakRms = 0;
      state.rtBargeInMs = 0;
      state.rtTranscribing = false;
      state.rtCaption = sttWarning;
      state.rtCooldownUntil = Date.now() + 250;

      const PRE_ROLL_MAX_CHUNKS = Math.max(4, Math.ceil((ctx.sampleRate * 0.5) / 2048));
      const SPEECH_ONSET_MS = 85;
      const ENDPOINT_SILENCE_MS = 850;
      const MIN_VOICED_MS = 120;
      const MAX_UTTERANCE_MS = 15000;
      const BARGE_IN_HOLD_MS = 320;

      stream.getAudioTracks().forEach((track) => {
        track.onended = () => {
          if (state.rtActive) {
            el.composerVoiceStatus.textContent = "Microphone disconnected — live voice ended.";
            stopRealtimeVoice();
          }
        };
      });

      proc.onaudioprocess = (ev) => {
        if (!state.rtActive) return;
        const ch = ev.inputBuffer.getChannelData(0);
        const copy = new Float32Array(ch);
        const frameMs = (copy.length / ctx.sampleRate) * 1000;

        if (state.rtMuted) {
          updateRealtimeVoiceBars(0);
          return;
        }

        let sumSq = 0;
        for (let i = 0; i < copy.length; i++) sumSq += copy[i] * copy[i];
        const rms = Math.sqrt(sumSq / Math.max(1, copy.length));
        updateRealtimeVoiceBars(rms);

        // Hold off while transcribing, generating, or waiting for first TTS audio; allow barge-in only while Jarvis is speaking
        if (state.rtTranscribing || state.generating || state.ttsPending || state.ttsPlaying) {
          if (!state.ttsPlaying) {
            state.rtBargeInMs = 0;
            return;
          }
          const bargeThreshold = Math.max(0.065, state.rtNoiseFloor * 5.0);
          if (rms >= bargeThreshold) {
            state.rtBargeInMs += frameMs;
            if (state.rtBargeInMs >= BARGE_IN_HOLD_MS) {
              state.rtBargeInMs = 0;
              stopBrowserAudio();
              if (state.abortController) {
                state.abortController.abort();
              }
              state.rtSpeechChunks = state.rtPreRoll.slice();
              state.rtSpeechChunks.push(copy);
              state.rtSpeakingDetected = true;
              state.rtVoicedMs = BARGE_IN_HOLD_MS;
              state.rtSilenceMs = 0;
              state.rtUtteranceMs = frameMs;
              state.rtUtterancePeakRms = rms;
              setRealtimePhase("hearing");
            }
          } else {
            state.rtBargeInMs = 0;
            state.rtPreRoll.push(copy);
            if (state.rtPreRoll.length > PRE_ROLL_MAX_CHUNKS) state.rtPreRoll.shift();
          }
          return;
        }

        if (Date.now() < state.rtCooldownUntil) {
          state.rtPreRoll.push(copy);
          if (state.rtPreRoll.length > PRE_ROLL_MAX_CHUNKS) state.rtPreRoll.shift();
          return;
        }

        const speechThreshold = Math.max(0.007, state.rtNoiseFloor * 2.1);
        const continueThreshold = Math.max(0.005, state.rtNoiseFloor * 1.6);

        if (!state.rtSpeakingDetected) {
          state.rtPreRoll.push(copy);
          if (state.rtPreRoll.length > PRE_ROLL_MAX_CHUNKS) state.rtPreRoll.shift();

          if (rms >= speechThreshold) {
            state.rtVoicedMs += frameMs;
            if (state.rtVoicedMs >= SPEECH_ONSET_MS) {
              state.rtSpeakingDetected = true;
              state.rtSpeechChunks = state.rtPreRoll.slice();
              state.rtPreRoll = [];
              state.rtSilenceMs = 0;
              state.rtUtteranceMs = state.rtSpeechChunks.length * frameMs;
              state.rtUtterancePeakRms = rms;
              setRealtimePhase("hearing");
            }
          } else {
            state.rtVoicedMs = Math.max(0, state.rtVoicedMs - frameMs);
            // Adapt noise floor only on true background frames so quiet speech never inflates the threshold
            if (rms < speechThreshold * 0.7) {
              state.rtNoiseFloor = Math.min(0.015, Math.max(0.0015, state.rtNoiseFloor * 0.96 + rms * 0.04));
            }
          }
        } else {
          state.rtSpeechChunks.push(copy);
          state.rtUtteranceMs += frameMs;
          if (rms > state.rtUtterancePeakRms) {
            state.rtUtterancePeakRms = rms;
          }
          // Count relative drop below 22% of utterance peak as silence too, so steady fan noise doesn't block endpointing
          const dynamicContinueThreshold = Math.max(continueThreshold, state.rtUtterancePeakRms * 0.22);
          if (rms >= dynamicContinueThreshold) {
            state.rtVoicedMs += frameMs;
            state.rtSilenceMs = 0;
          } else {
            state.rtSilenceMs += frameMs;
          }

          if (state.rtSilenceMs >= ENDPOINT_SILENCE_MS && state.rtVoicedMs < MIN_VOICED_MS) {
            // Brief click/noise burst — reset back to listening instead of getting stuck for 15s
            state.rtSpeechChunks = [];
            state.rtSpeakingDetected = false;
            state.rtVoicedMs = 0;
            state.rtSilenceMs = 0;
            state.rtUtteranceMs = 0;
            state.rtUtterancePeakRms = 0;
            setRealtimePhase("listening");
            return;
          }

          if (
            (state.rtSilenceMs >= ENDPOINT_SILENCE_MS && state.rtVoicedMs >= MIN_VOICED_MS) ||
            state.rtUtteranceMs >= MAX_UTTERANCE_MS
          ) {
            flushRealtimeUtteranceNow();
          }
        }
      };

      src.connect(proc);
      proc.connect(zeroGain);
      zeroGain.connect(ctx.destination);

      state.rtStream = stream;
      state.rtAudioCtx = ctx;
      state.rtSource = src;
      state.rtProcessor = proc;
      state.rtZeroGain = zeroGain;

      if (sttWarning) {
        el.composerVoiceStatus.textContent = sttWarning;
      }
      setRealtimePhase("listening");
    } catch (err) {
      state.rtActive = false;
      await releaseRealtimeAudio();
      updateRealtimeVoiceUI();
      el.composerVoiceStatus.textContent = `Live voice error: ${err.message}`;
    }
  }

  async function stopRealtimeVoice() {
    state.rtActive = false;
    state.rtPhase = "idle";
    state.rtMuted = false;
    state.rtSpeakingDetected = false;
    state.rtSpeechChunks = [];
    state.rtPreRoll = [];
    state.rtUtterancePeakRms = 0;
    state.rtCaption = "";
    stopBrowserAudio();
    await releaseRealtimeAudio();
    updateRealtimeVoiceUI();
    if (!state.generating) setAssistantState("idle");
  }

  function toggleRealtimeMute() {
    if (!state.rtActive) return;
    state.rtMuted = !state.rtMuted;
    if (state.rtMuted) {
      state.rtSpeakingDetected = false;
      state.rtSpeechChunks = [];
      state.rtVoicedMs = 0;
      state.rtSilenceMs = 0;
      state.rtUtterancePeakRms = 0;
    }
    updateRealtimeVoiceUI();
  }

  async function toggleRealtimeVoice() {
    if (state.rtActive) {
      await stopRealtimeVoice();
    } else {
      await startRealtimeVoice();
    }
  }

  /* ============================================================
     SYSTEM STATUS & PROCESS MONITOR
     ============================================================ */

  async function refreshSystemStatus() {
    try {
      const snap = await apiJson("/api/status");
      state.status = snap;
      updateChatTopbar();
      updateComposerVoiceStatus(snap.voice);
      renderStatusView(snap);
    } catch (err) {
      el.topbarMeta.textContent = `Backend connection error: ${err.message}`;
    }
  }

  function updateComposerVoiceStatus(voice) {
    if (!voice) return;
    if (!voice.enabled) {
      el.composerVoiceStatus.textContent = "Voice disabled (text mode active)";
      return;
    }
    const stt = (voice.components || []).find((c) => c.name === "speech_to_text");
    const tts = (voice.components || []).find((c) => c.name === "text_to_speech");
    const parts = [];
    parts.push(`STT: ${stt?.ready ? "Ready" : "Not configured"}`);
    parts.push(`TTS: ${tts?.ready ? "Ready" : "Not configured"}`);
    if (voice.continuous_listening) parts.push(`Wake: Listening ("${voice.wake_phrase}")`);
    el.composerVoiceStatus.textContent = parts.join(" · ");
  }

  function renderStatusView(snap) {
    const sys = snap.system || {};
    const mem = sys.memory || {};
    const gpu = sys.gpu || {};

    const cards = [
      {
        label: "Ollama Service",
        value: snap.ollama?.connected ? "Connected" : "Offline",
        sub: snap.model?.active
          ? `${snap.model.active} (${snap.model.size_gb} GB)`
          : (snap.ollama?.error || "No model selected"),
      },
      {
        label: "CPU Usage",
        value: sys.cpu_percent !== null && sys.cpu_percent !== undefined ? `${sys.cpu_percent}%` : "Unavailable",
        sub: `${sys.cpu_count || "?"} logical cores · ${sys.os || ""} ${sys.os_release || ""}`,
      },
      {
        label: "System RAM",
        value: mem.percent !== null && mem.percent !== undefined ? `${mem.percent}%` : "Unavailable",
        sub: mem.total_gb ? `${mem.used_gb} / ${mem.total_gb} GB (${mem.available_gb} GB free)` : "Not detected",
      },
      {
        label: "GPU / VRAM",
        value: gpu.available ? `${gpu.utilization_percent ?? "?"}%` : "Unavailable",
        sub: gpu.available
          ? `${gpu.name} · ${gpu.vram_used_mb}/${gpu.vram_total_mb} MB`
          : (gpu.detail || "nvidia-smi not detected"),
      },
    ];

    el.metricsGrid.innerHTML = cards
      .map(
        (c) =>
          `<div class="metric-card">` +
          `<div class="metric-label">${escapeHtml(c.label)}</div>` +
          `<div class="metric-value">${escapeHtml(c.value)}</div>` +
          `<div class="metric-sub">${escapeHtml(c.sub)}</div>` +
          `</div>`
      )
      .join("");

    const voiceComps = (snap.voice?.components || [])
      .map((c) => `${c.engine}: ${c.ready ? "Ready" : c.enabled ? "Missing setup" : "Disabled"}`)
      .join(" · ");

    const subsystems = [
      {
        name: "Voice Subsystem",
        detail: `${snap.voice?.summary || "Disabled"} — ${voiceComps}`,
      },
      {
        name: "MCP Tool Registry",
        detail: `${snap.mcp?.registered_tool_count || 0} registered tools (${snap.mcp?.read_only_count || 0} read-only, ${snap.mcp?.confirmation_count || 0} confirmation-guarded)`,
      },
      {
        name: "Conversational Memory",
        detail: `SQLite FTS5 ${snap.memory?.fts5_enabled ? "enabled" : "fallback"} · ${snap.memory?.session_count || 0} conversations · ${snap.memory?.fact_count || 0} remembered facts`,
      },
      {
        name: "Disk Storage",
        detail: sys.disk?.total_gb
          ? `${sys.disk.path} — ${sys.disk.used_gb} / ${sys.disk.total_gb} GB (${sys.disk.percent}% used)`
          : "Disk telemetry unavailable",
      },
    ];

    el.subsystemsGrid.innerHTML = subsystems
      .map(
        (s) =>
          `<div class="subsystem-item">` +
          `<div class="subsystem-name">${escapeHtml(s.name)}</div>` +
          `<div class="subsystem-detail">${escapeHtml(s.detail)}</div>` +
          `</div>`
      )
      .join("");
  }

  async function refreshProcesses() {
    try {
      const data = await apiJson(`/api/processes?sort=${encodeURIComponent(state.processSort)}&limit=10`);
      const procs = data.processes || [];
      if (procs.length === 0) {
        el.processTableBody.innerHTML = '<tr><td colspan="7" class="empty-cell">No process data available.</td></tr>';
        return;
      }

      el.processTableBody.innerHTML = "";
      for (const p of procs) {
        const tr = document.createElement("tr");
        const cpuText = p.cpu_percent !== null && p.cpu_percent !== undefined ? `${p.cpu_percent}%` : "—";
        const gpuText = p.gpu_vram_mb ? `${p.gpu_vram_mb} MB` : "—";
        const infoText = p.publisher
          ? `${p.publisher} — ${p.verified_description}`
          : p.verified_description;

        tr.innerHTML =
          `<td><strong>${escapeHtml(p.name)}</strong></td>` +
          `<td class="num">${escapeHtml(p.pid)}</td>` +
          `<td class="num">${escapeHtml(p.ram_mb)} MB</td>` +
          `<td class="num">${escapeHtml(cpuText)}</td>` +
          `<td class="num">${escapeHtml(gpuText)}</td>` +
          `<td>${escapeHtml(infoText)}</td>` +
          `<td class="num"></td>`;

        const actionCell = tr.lastElementChild;
        if (p.is_critical) {
          actionCell.textContent = "Protected OS";
          actionCell.style.color = "var(--text-muted)";
        } else {
          const stopBtn = document.createElement("button");
          stopBtn.type = "button";
          stopBtn.className = "btn-ghost-sm";
          stopBtn.textContent = "Stop";
          stopBtn.onclick = async () => {
            const res = await apiJson("/api/tools/request-stop-process", {
              method: "POST",
              body: JSON.stringify({
                pid: p.pid,
                process_name: p.name,
                session_id: state.activeSessionId,
              }),
            });
            state.messages.push({
              role: "assistant",
              content: `Confirmation requested before closing **${p.name}** (PID \`${p.pid}\`).`,
              created_at: new Date().toISOString(),
              confirmation: res.confirmation,
            });
            renderMessages();
            switchView("chat");
          };
          actionCell.appendChild(stopBtn);
        }

        el.processTableBody.appendChild(tr);
      }
    } catch (err) {
      el.processTableBody.innerHTML = `<tr><td colspan="7" class="empty-cell">Error: ${escapeHtml(err.message)}</td></tr>`;
    }
  }

  /* ============================================================
     SETTINGS & MEMORY MANAGEMENT
     ============================================================ */

  async function loadSettingsView() {
    const [settingsData, statusData, memoryData, permData, spotifyData] = await Promise.all([
      apiJson("/api/settings"),
      apiJson("/api/status"),
      apiJson("/api/memory"),
      apiJson("/api/permissions"),
      apiJson("/api/spotify/status").catch(() => null),
    ]);
    state.settings = settingsData.settings;
    state.status = statusData;

    // Populate model dropdown
    const models = statusData.model?.available || [];
    el.setActiveModel.innerHTML = "";
    if (models.length === 0) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No installed Ollama models detected";
      el.setActiveModel.appendChild(opt);
    } else {
      for (const m of models) {
        const opt = document.createElement("option");
        opt.value = m.name;
        opt.textContent = `${m.name}${m.size_gb ? ` (${m.size_gb} GB)` : ""}`;
        if (m.name === settingsData.active_model) opt.selected = true;
        el.setActiveModel.appendChild(opt);
      }
    }

    const s = state.settings;
    el.setTemperature.value = s.model?.temperature ?? 0.7;
    el.valTemperature.textContent = Number(el.setTemperature.value).toFixed(2);
    el.setResponsePref.value = s.model?.response_preference || "balanced";

    el.setVoiceEnabled.checked = Boolean(s.voice?.enabled);
    el.setSttEnabled.checked = Boolean(s.voice?.stt_enabled);
    el.setTtsEnabled.checked = Boolean(s.voice?.tts_enabled);
    el.setAutoSpeak.checked = Boolean(s.voice?.auto_speak_responses);
    el.setWakeWord.checked = Boolean(s.voice?.wake_word_enabled);
    el.setContinuousListening.checked = Boolean(s.voice?.continuous_listening);
    const activeSttPath = s.voice?.stt_model_path || statusData.voice?.stt_model_path || "data/models/whisper/ggml-base.en.bin";
    const prevSttPath = s.voice?.stt_previous_model_path || statusData.voice?.stt_previous_model_path || "data/models/whisper/ggml-tiny.en.bin";
    if (el.setSttModelPath) el.setSttModelPath.value = activeSttPath;
    populateSttModelSelect(statusData.voice?.available_stt_models || [], activeSttPath, prevSttPath);
    el.setTtsVoicePath.value = s.voice?.tts_voice_path || "";
    el.setSpeechSpeed.value = s.voice?.speech_speed ?? 1.0;
    el.valSpeechSpeed.textContent = `${Number(el.setSpeechSpeed.value).toFixed(2)}x`;

    // Populate audio devices
    populateDeviceSelect(el.setMicDevice, statusData.voice?.audio?.available_inputs || [], s.voice?.input_device_index);
    populateDeviceSelect(el.setSpeakerDevice, statusData.voice?.audio?.available_outputs || [], s.voice?.output_device_index);

    el.setMaxCtx.value = s.memory?.max_context_messages ?? 16;
    el.valMaxCtx.textContent = String(el.setMaxCtx.value);
    el.setCrossSession.checked = Boolean(s.memory?.allow_cross_session_recall ?? true);
    el.setInternetSearch.checked = Boolean(s.tools?.internet_search_enabled ?? true);
    el.setOpenBrowser.checked = Boolean(s.startup?.open_browser_on_launch ?? true);

    renderMemoryFacts(memoryData.facts || []);
    renderSpotifyIntegration(spotifyData || statusData.spotify || null);
    renderPermissionsManager(permData);
  }

  function renderSpotifyIntegration(sp) {
    if (!el.spotifyStatusSummary) return;
    if (!sp) {
      el.spotifyStatusSummary.textContent = "Spotify status unavailable.";
      el.spotifyDevicesList.innerHTML = "";
      return;
    }
    if (el.spotifyRedirectUri && sp.redirect_uri) {
      el.spotifyRedirectUri.textContent = sp.redirect_uri;
    }

    const connected = Boolean(sp.connected);
    const readyToConnect = Boolean(sp.spotipy_installed && sp.credentials_configured);

    el.btnSpotifyConnect.textContent = connected ? "Reconnect Spotify" : "Connect Spotify";
    el.btnSpotifyConnect.disabled = !readyToConnect;
    el.btnSpotifyDisconnect.classList.toggle("hidden", !connected);
    el.btnSpotifyRefreshDevices.disabled = !connected;

    const statusLine = sp.detail || (connected ? "Connected to Spotify Web API." : "Not connected.");
    el.spotifyStatusSummary.textContent = statusLine;

    const devices = Array.isArray(sp.devices) ? sp.devices : [];
    if (!connected) {
      el.spotifyDevicesList.innerHTML =
        `<div class="policy-item">` +
        `<div class="policy-item-top"><span>Connection Status</span><span class="risk-tag low">Offline</span></div>` +
        `<div class="policy-item-desc">${escapeHtml(statusLine)} Local Windows media fallback remains available automatically.</div>` +
        `</div>`;
      return;
    }

    if (devices.length === 0) {
      el.spotifyDevicesList.innerHTML =
        `<div class="policy-item">` +
        `<div class="policy-item-top"><span>Spotify Connect Devices</span><span class="risk-tag medium">None Active</span></div>` +
        `<div class="policy-item-desc">Open Spotify on your PC, phone, or speaker and click Refresh Devices.</div>` +
        `</div>`;
      return;
    }

    el.spotifyDevicesList.innerHTML = devices
      .map((d) => {
        const activeTag = d.is_active
          ? '<span class="risk-tag low">Active</span>'
          : '<span class="risk-tag medium">Idle</span>';
        const volStr = d.volume_percent !== null && d.volume_percent !== undefined ? ` · Volume ${d.volume_percent}%` : "";
        return (
          `<div class="policy-item">` +
          `<div class="policy-item-top"><span>${escapeHtml(d.name || "Unknown Device")} (${escapeHtml(d.type || "Device")})</span>${activeTag}</div>` +
          `<div class="policy-item-desc mono">${escapeHtml(d.id || "")}${escapeHtml(volStr)}</div>` +
          `</div>`
        );
      })
      .join("");
  }

  async function refreshSpotifyStatus() {
    try {
      const sp = await apiJson("/api/spotify/status");
      renderSpotifyIntegration(sp);
    } catch (err) {
      showSettingsNotice(`Could not refresh Spotify status: ${err.message}`);
    }
  }

  async function connectSpotify() {
    try {
      const data = await apiJson("/api/spotify/auth-url");
      if (!data.ok || !data.url) {
        showSettingsNotice(data.error || "Spotify OAuth is not configured yet.");
        return;
      }
      const popup = window.open(data.url, "jarvis_spotify_oauth", "width=520,height=720");
      if (!popup) {
        showSettingsNotice("Popup was blocked by the browser. Allow popups for 127.0.0.1 and try again.");
      }
    } catch (err) {
      showSettingsNotice(`Spotify sign-in could not start: ${err.message}`);
    }
  }

  async function disconnectSpotify() {
    const res = await openModal({
      title: "Disconnect Spotify?",
      body: "This removes JARVIS's local Spotify OAuth token cache. Local Windows media controls will still work as fallback.",
      confirmLabel: "Disconnect",
      danger: true,
    });
    if (!res.confirmed) return;
    try {
      const out = await apiJson("/api/spotify/disconnect", { method: "POST" });
      renderSpotifyIntegration(out.status);
      showSettingsNotice("Disconnected from Spotify and removed local token cache.");
      await refreshSystemStatus();
    } catch (err) {
      showSettingsNotice(`Failed to disconnect Spotify: ${err.message}`);
    }
  }

  function formatDateShort(iso) {
    if (!iso) return "Persistent";
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return iso;
    return dt.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  }

  function renderPermissionsManager(permData) {
    const perms = permData?.permissions || [];
    const policies = permData?.high_risk_policies || [];

    el.permissionsTableBody.innerHTML = "";
    if (perms.length === 0) {
      el.permissionsTableBody.innerHTML =
        '<tr><td colspan="6" class="empty-cell">No remembered permissions are currently active.</td></tr>';
    } else {
      for (const p of perms) {
        const tr = document.createElement("tr");
        const risk = String(p.risk_level || "low").toLowerCase();
        tr.innerHTML =
          `<td><strong>${escapeHtml(p.scope_label)}</strong><div class="topbar-meta mono">${escapeHtml(p.scope_key)}</div></td>` +
          `<td class="mono">${escapeHtml(p.tool_name)}</td>` +
          `<td><span class="risk-tag ${escapeHtml(risk)}">${escapeHtml(risk)}</span></td>` +
          `<td class="mono">${escapeHtml(formatDateShort(p.created_at))}</td>` +
          `<td class="mono">${escapeHtml(formatDateShort(p.expires_at))}</td>` +
          `<td class="num"></td>`;

        const revokeBtn = document.createElement("button");
        revokeBtn.type = "button";
        revokeBtn.className = "btn-ghost-sm";
        revokeBtn.textContent = "Revoke";
        revokeBtn.onclick = async () => {
          await apiJson(`/api/permissions/${p.id}`, { method: "DELETE" });
          showSettingsNotice(`Revoked permission: ${p.scope_label}`);
          await loadSettingsView();
        };
        tr.lastElementChild.appendChild(revokeBtn);
        el.permissionsTableBody.appendChild(tr);
      }
    }

    el.highRiskPoliciesList.innerHTML = policies
      .map(
        (pol) =>
          `<div class="policy-item">` +
          `<div class="policy-item-top"><span>${escapeHtml(pol.action)}</span>` +
          `<span class="risk-tag ${escapeHtml(pol.category)}">${escapeHtml(pol.category)}</span></div>` +
          `<div class="policy-item-desc">${escapeHtml(pol.policy)}</div>` +
          `</div>`
      )
      .join("");
  }

  function populateSttModelSelect(models, activePath, prevPath) {
    if (!el.setSttModelSelect) return;
    el.setSttModelSelect.innerHTML = "";
    const list = Array.isArray(models) && models.length > 0
      ? models
      : [
          { path: "data/models/whisper/ggml-base.en.bin", filename: "ggml-base.en.bin", label: "ggml-base.en.bin (~142 MB)", installed: false },
          { path: "data/models/whisper/ggml-tiny.en.bin", filename: "ggml-tiny.en.bin", label: "ggml-tiny.en.bin (~75 MB)", installed: false },
        ];
    let matched = false;
    for (const m of list) {
      const opt = document.createElement("option");
      opt.value = m.path;
      const statusTag = m.installed ? (m.size_mb ? ` [Installed · ${m.size_mb} MB]` : " [Installed]") : " [Not found]";
      opt.textContent = `${m.label || m.filename}${statusTag}`;
      if (m.path === activePath) {
        opt.selected = true;
        matched = true;
      }
      el.setSttModelSelect.appendChild(opt);
    }
    if (!matched && activePath) {
      const custom = document.createElement("option");
      custom.value = activePath;
      custom.textContent = `${activePath} [Custom]`;
      custom.selected = true;
      el.setSttModelSelect.appendChild(custom);
    }
    if (el.btnToggleSttModel) {
      const prevName = (prevPath || "ggml-tiny.en.bin").split(/[\\/]/).pop();
      el.btnToggleSttModel.textContent = `Switch to ${prevName}`;
      el.btnToggleSttModel.dataset.prevPath = prevPath || "data/models/whisper/ggml-tiny.en.bin";
    }
  }

  function populateDeviceSelect(selectEl, devices, selectedIdx) {
    selectEl.innerHTML = '<option value="">System default</option>';
    for (const dev of devices) {
      const opt = document.createElement("option");
      opt.value = String(dev.index);
      opt.textContent = `[${dev.index}] ${dev.name}`;
      if (selectedIdx !== null && selectedIdx !== undefined && Number(selectedIdx) === dev.index) {
        opt.selected = true;
      }
      selectEl.appendChild(opt);
    }
  }

  function renderMemoryFacts(facts) {
    el.memoryFactsList.innerHTML = "";
    if (facts.length === 0) {
      const empty = document.createElement("div");
      empty.className = "topbar-meta";
      empty.textContent = "No user facts or preferences saved yet.";
      el.memoryFactsList.appendChild(empty);
      return;
    }

    for (const f of facts) {
      const row = document.createElement("div");
      row.className = "fact-row";
      const left = document.createElement("div");
      left.innerHTML = `<div class="fact-key">${escapeHtml(f.key)}</div><div>${escapeHtml(f.value)}</div>`;
      const del = document.createElement("button");
      del.type = "button";
      del.className = "btn-ghost-sm";
      del.textContent = "Delete";
      del.onclick = async () => {
        await apiJson(`/api/memory/facts/${f.id}`, { method: "DELETE" });
        await loadSettingsView();
      };
      row.appendChild(left);
      row.appendChild(del);
      el.memoryFactsList.appendChild(row);
    }
  }

  async function saveSettings() {
    const payload = {
      model: {
        active_model: el.setActiveModel.value || undefined,
        temperature: parseFloat(el.setTemperature.value),
        response_preference: el.setResponsePref.value,
      },
      voice: {
        enabled: el.setVoiceEnabled.checked,
        stt_enabled: el.setSttEnabled.checked,
        tts_enabled: el.setTtsEnabled.checked,
        auto_speak_responses: el.setAutoSpeak.checked,
        wake_word_enabled: el.setWakeWord.checked,
        continuous_listening: el.setContinuousListening.checked,
        input_device_index: el.setMicDevice.value === "" ? null : parseInt(el.setMicDevice.value, 10),
        output_device_index: el.setSpeakerDevice.value === "" ? null : parseInt(el.setSpeakerDevice.value, 10),
        stt_model_path: (el.setSttModelPath?.value || el.setSttModelSelect?.value || "").trim(),
        stt_previous_model_path: (() => {
          const prevSaved = state.settings?.voice?.stt_model_path || "";
          const nextPath = (el.setSttModelPath?.value || el.setSttModelSelect?.value || "").trim();
          if (prevSaved && nextPath && prevSaved !== nextPath) return prevSaved;
          return state.settings?.voice?.stt_previous_model_path || "data/models/whisper/ggml-tiny.en.bin";
        })(),
        tts_voice_path: el.setTtsVoicePath.value.trim(),
        speech_speed: parseFloat(el.setSpeechSpeed.value),
      },
      memory: {
        max_context_messages: parseInt(el.setMaxCtx.value, 10),
        allow_cross_session_recall: el.setCrossSession.checked,
      },
      tools: {
        internet_search_enabled: el.setInternetSearch.checked,
      },
      startup: {
        open_browser_on_launch: el.setOpenBrowser.checked,
      },
    };

    try {
      const saved = await apiJson("/api/settings", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      state.settings = saved.settings;

      // Sync continuous listening state cleanly
      if (payload.voice.continuous_listening && payload.voice.enabled && payload.voice.wake_word_enabled) {
        const res = await fetch("/api/voice/listening", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled: true }),
        });
        const ldata = await res.json().catch(() => ({}));
        showSettingsNotice(ldata.ok ? `Settings saved. ${ldata.message}` : `Settings saved. Continuous listening notice: ${ldata.message}`);
      } else {
        await fetch("/api/voice/listening", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled: false }),
        }).catch(() => {});
        showSettingsNotice("Settings saved locally.");
      }

      state.ttsWarmupTriggered = false;
      triggerTtsWarmupIfReady();
      await refreshSystemStatus();
    } catch (err) {
      showSettingsNotice(`Failed to save settings: ${err.message}`);
    }
  }

  function showSettingsNotice(text) {
    el.settingsNotice.textContent = text;
    el.settingsNotice.classList.remove("hidden");
    setTimeout(() => el.settingsNotice.classList.add("hidden"), 4500);
  }

  /* ============================================================
     TEXTAREA & EVENT WIRING
     ============================================================ */

  function autoResizeTextarea() {
    el.chatInput.style.height = "auto";
    el.chatInput.style.height = `${Math.min(el.chatInput.scrollHeight, 180)}px`;
  }

  function wireEvents() {
    el.btnOpenSidebar.onclick = () => el.sidebar.classList.add("open");
    el.btnCloseSidebar.onclick = () => el.sidebar.classList.remove("open");
    el.btnNewChat.onclick = () => createNewConversation();

    el.navBtns.forEach((btn) => {
      btn.onclick = () => switchView(btn.dataset.view);
    });

    el.searchInput.oninput = () => {
      loadConversations(el.searchInput.value.trim());
    };

    el.btnClearChat.onclick = async () => {
      if (!state.activeSessionId) return;
      const res = await openModal({
        title: "Clear conversation messages?",
        body: "This removes all messages in the current conversation while keeping the session entry.",
        confirmLabel: "Clear",
        danger: true,
      });
      if (res.confirmed) {
        await apiJson(`/api/conversations/${encodeURIComponent(state.activeSessionId)}/clear`, {
          method: "POST",
        });
        state.messages = [];
        renderMessages();
      }
    };

    document.querySelectorAll(".starter-card").forEach((card) => {
      card.onclick = () => sendMessage(card.dataset.prompt);
    });

    el.chatInput.addEventListener("input", autoResizeTextarea);
    el.chatInput.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && !ev.shiftKey) {
        ev.preventDefault();
        sendMessage();
      }
    });

    el.btnSend.onclick = () => sendMessage();
    el.btnStopGen.onclick = () => stopGeneration();
    if (el.btnLiveVoice) el.btnLiveVoice.onclick = () => toggleRealtimeVoice();
    if (el.btnRtSend) el.btnRtSend.onclick = () => flushRealtimeUtteranceNow();
    if (el.btnRtMute) el.btnRtMute.onclick = () => toggleRealtimeMute();
    if (el.btnRtStop) el.btnRtStop.onclick = () => stopRealtimeVoice();
    el.btnMic.onclick = () => togglePushToTalk();
    el.btnVoicePause.onclick = () => {
      if (state.voiceState === "recording") pauseVoiceSession();
      else if (state.voiceState === "paused") resumeVoiceSession();
    };
    el.btnVoiceFinish.onclick = () => finishVoiceSession();
    el.btnVoiceCancel.onclick = () => cancelVoiceSession();
    el.btnInterruptSpeech.onclick = () => stopBrowserAudio();

    // Code block copy button delegation
    el.messageThread.addEventListener("click", async (ev) => {
      const btn = ev.target.closest("[data-copy-code]");
      if (!btn) return;
      const code = decodeURIComponent(btn.getAttribute("data-copy-code") || "");
      await navigator.clipboard.writeText(code);
      btn.textContent = "Copied";
      setTimeout(() => { btn.textContent = "Copy"; }, 1400);
    });

    // Status panel controls
    el.btnRefreshStatus.onclick = () => {
      refreshSystemStatus();
      refreshProcesses();
    };
    el.processSortControls.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.onclick = () => {
        el.processSortControls.querySelectorAll(".seg-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.processSort = btn.dataset.sort;
        refreshProcesses();
      };
    });

    // Settings controls
    el.setTemperature.oninput = () => {
      el.valTemperature.textContent = Number(el.setTemperature.value).toFixed(2);
    };
    el.setSpeechSpeed.oninput = () => {
      el.valSpeechSpeed.textContent = `${Number(el.setSpeechSpeed.value).toFixed(2)}x`;
    };
    el.setMaxCtx.oninput = () => {
      el.valMaxCtx.textContent = String(el.setMaxCtx.value);
    };
    el.btnSaveSettings.onclick = () => saveSettings();
    if (el.setSttModelSelect && el.setSttModelPath) {
      el.setSttModelSelect.onchange = () => {
        el.setSttModelPath.value = el.setSttModelSelect.value;
      };
    }
    if (el.btnToggleSttModel) {
      el.btnToggleSttModel.onclick = async () => {
        const currentPath = (el.setSttModelPath?.value || state.settings?.voice?.stt_model_path || "").trim();
        let targetPath = (el.btnToggleSttModel.dataset.prevPath || state.settings?.voice?.stt_previous_model_path || "").trim();
        if (!targetPath || targetPath === currentPath) {
          targetPath = currentPath.includes("base.en")
            ? "data/models/whisper/ggml-tiny.en.bin"
            : "data/models/whisper/ggml-base.en.bin";
        }
        if (el.setSttModelPath) el.setSttModelPath.value = targetPath;
        if (el.setSttModelSelect) el.setSttModelSelect.value = targetPath;
        await saveSettings();
        await loadSettingsView();
        const swappedName = targetPath.split(/[\\/]/).pop();
        showSettingsNotice(`Switched Whisper STT model to ${swappedName}.`);
      };
    }
    el.btnRefreshModels.onclick = async () => {
      await apiJson("/api/models/refresh", { method: "POST" });
      await loadSettingsView();
      showSettingsNotice("Refreshed locally installed Ollama models.");
    };
    if (el.btnSpotifyConnect) {
      el.btnSpotifyConnect.onclick = () => connectSpotify();
    }
    if (el.btnSpotifyDisconnect) {
      el.btnSpotifyDisconnect.onclick = () => disconnectSpotify();
    }
    if (el.btnSpotifyRefreshDevices) {
      el.btnSpotifyRefreshDevices.onclick = async () => {
        await refreshSpotifyStatus();
        showSettingsNotice("Refreshed Spotify Connect devices.");
      };
    }

    // Receive Spotify OAuth callback completion from popup (strictly same localhost origin)
    window.addEventListener("message", async (ev) => {
      if (ev.origin !== window.location.origin) return;
      if (!ev.data || ev.data.type !== "SPOTIFY_OAUTH_RESULT") return;
      showSettingsNotice(ev.data.message || (ev.data.ok ? "Spotify connected." : "Spotify connection failed."));
      await refreshSpotifyStatus();
      await refreshSystemStatus();
    });

    el.btnClearPermissions.onclick = async () => {
      const res = await openModal({
        title: "Clear all remembered permissions?",
        body: "Jarvis will ask for your confirmation again the next time you launch apps, control media, or run guarded actions.",
        confirmLabel: "Clear all",
        danger: true,
      });
      if (res.confirmed) {
        const out = await apiJson("/api/permissions", { method: "DELETE" });
        showSettingsNotice(`Cleared ${out.cleared || 0} remembered permission(s).`);
        await loadSettingsView();
      }
    };
  }

  /* ============================================================
     BOOTSTRAP
     ============================================================ */

  async function init() {
    wireEvents();
    try {
      const [settingsRes] = await Promise.all([
        apiJson("/api/settings"),
        refreshSystemStatus(),
        loadConversations(),
      ]);
      state.settings = settingsRes.settings;
      triggerTtsWarmupIfReady();

      if (state.activeSessionId) {
        await selectConversation(state.activeSessionId);
      } else {
        await createNewConversation();
      }

      // Lightweight periodic refresh only when System Status tab is active
      state.statusPollTimer = window.setInterval(() => {
        if (state.view === "status") {
          refreshSystemStatus();
          refreshProcesses();
        }
      }, 6000);
    } catch (err) {
      el.topbarMeta.textContent = `Startup error: ${err.message}`;
    }
  }

  init();
})();
