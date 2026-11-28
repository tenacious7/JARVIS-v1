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
    // Audio / Push-to-Talk state
    recording: false,
    mediaStream: null,
    audioCtx: null,
    audioProcessor: null,
    pcmChunks: [],
    currentAudio: null,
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
    btnMic: document.getElementById("btn-mic"),
    btnInterruptSpeech: document.getElementById("btn-interrupt-speech"),
    composerVoiceStatus: document.getElementById("composer-voice-status"),
    voiceBanner: document.getElementById("voice-banner"),
    voiceBannerText: document.getElementById("voice-banner-text"),
    btnStopVoiceBanner: document.getElementById("btn-stop-voice-banner"),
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
    setTtsVoicePath: document.getElementById("set-tts-voice-path"),
    setSpeechSpeed: document.getElementById("set-speech-speed"),
    valSpeechSpeed: document.getElementById("val-speech-speed"),
    setMaxCtx: document.getElementById("set-max-ctx"),
    valMaxCtx: document.getElementById("val-max-ctx"),
    setCrossSession: document.getElementById("set-cross-session"),
    setInternetSearch: document.getElementById("set-internet-search"),
    setOpenBrowser: document.getElementById("set-open-browser"),
    memoryFactsList: document.getElementById("memory-facts-list"),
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
      const toolNote = document.createElement("div");
      toolNote.className = "tool-note";
      toolNote.textContent = msg.toolEvents
        .map((t) => `Tool: ${t.tool} (${t.success ? `${t.duration_ms} ms` : "error"})`)
        .join(" · ");
      row.appendChild(toolNote);
    }

    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";
    if (msg.role === "user") {
      bubble.textContent = msg.content;
    } else if (msg.loading && !msg.content) {
      bubble.innerHTML = '<span class="loading-indicator"><span class="loading-spinner"></span>Thinking locally...</span>';
    } else {
      bubble.innerHTML = renderMarkdown(msg.content);
    }
    row.appendChild(bubble);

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

  function setGeneratingUI(active) {
    state.generating = active;
    el.btnSend.disabled = active;
    el.btnStopGen.classList.toggle("hidden", !active);
  }

  async function consumeSseStream(url, payload, assistantMsg) {
    state.abortController = new AbortController();
    setGeneratingUI(true);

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
          } else if (evt.type === "tool") {
            assistantMsg.toolEvents = assistantMsg.toolEvents || [];
            assistantMsg.toolEvents.push(evt);
            renderMessages();
          } else if (evt.type === "confirmation") {
            assistantMsg.confirmation = evt.confirmation;
            renderMessages();
          } else if (evt.type === "token") {
            assistantMsg.loading = false;
            assistantMsg.content += evt.delta || "";
            renderMessages();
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
      }
    } finally {
      assistantMsg.loading = false;
      setGeneratingUI(false);
      state.abortController = null;
      renderMessages();
      await loadConversations(el.searchInput.value.trim());
      updateChatTopbar();

      // Optional auto-speak via Piper when explicitly enabled
      if (
        assistantMsg.content &&
        state.settings?.voice?.enabled &&
        state.settings?.voice?.tts_enabled &&
        state.settings?.voice?.auto_speak_responses
      ) {
        speakTextViaPiper(assistantMsg.content);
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
    if (state.abortController) {
      state.abortController.abort();
    }
    await fetch("/api/chat/stop", { method: "POST" }).catch(() => {});
    setGeneratingUI(false);
  }

  /* ============================================================
     LOCAL VOICE: PUSH-TO-TALK (16kHz PCM WAV) & PIPER TTS
     ============================================================ */

  function stopBrowserAudio() {
    if (state.currentAudio) {
      state.currentAudio.pause();
      state.currentAudio.currentTime = 0;
      state.currentAudio = null;
    }
    el.btnInterruptSpeech.classList.add("hidden");
    fetch("/api/voice/stop", { method: "POST" }).catch(() => {});
  }

  async function speakTextViaPiper(text) {
    stopBrowserAudio();
    try {
      const resp = await fetch("/api/voice/speak", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, play_locally: false }),
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        el.composerVoiceStatus.textContent = err.error || "Piper TTS not configured";
        return;
      }
      const blob = await resp.blob();
      const audioUrl = URL.createObjectURL(blob);
      const audio = new Audio(audioUrl);
      state.currentAudio = audio;
      el.btnInterruptSpeech.classList.remove("hidden");
      audio.onended = () => {
        URL.revokeObjectURL(audioUrl);
        state.currentAudio = null;
        el.btnInterruptSpeech.classList.add("hidden");
      };
      await audio.play();
    } catch (err) {
      el.composerVoiceStatus.textContent = `TTS error: ${err.message}`;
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
    // Downsample linearly to 16 kHz mono for Whisper.cpp
    const ratio = inputSampleRate / targetRate;
    const newLen = Math.max(1, Math.floor(merged.length / ratio));
    const samples = new Int16Array(newLen);
    for (let i = 0; i < newLen; i++) {
      const s = Math.max(-1, Math.min(1, merged[Math.floor(i * ratio)] || 0));
      samples[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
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

  async function togglePushToTalk() {
    // Interrupt Jarvis immediately if speaking
    stopBrowserAudio();

    if (state.recording) {
      await stopRecordingAndTranscribe();
      return;
    }

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      el.composerVoiceStatus.textContent = "Browser microphone access is unavailable.";
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const AudioContextCtor = window.AudioContext || window.webkitAudioContext;
      const ctx = new AudioContextCtor();
      const src = ctx.createMediaStreamSource(stream);
      const proc = ctx.createScriptProcessor(4096, 1, 1);

      state.pcmChunks = [];
      proc.onaudioprocess = (ev) => {
        if (!state.recording) return;
        const ch = ev.inputBuffer.getChannelData(0);
        state.pcmChunks.push(new Float32Array(ch));
      };
      src.connect(proc);
      proc.connect(ctx.destination);

      state.mediaStream = stream;
      state.audioCtx = ctx;
      state.audioProcessor = proc;
      state.recording = true;

      el.btnMic.classList.add("recording");
      el.voiceBanner.classList.remove("hidden");
      el.voiceBannerText.textContent = "Listening (Push-to-Talk)... Click Stop or Microphone when finished.";
    } catch (err) {
      el.composerVoiceStatus.textContent = `Microphone error: ${err.message}`;
    }
  }

  async function stopRecordingAndTranscribe() {
    state.recording = false;
    el.btnMic.classList.remove("recording");
    el.voiceBannerText.textContent = "Transcribing locally with Whisper.cpp...";

    const sampleRate = state.audioCtx ? state.audioCtx.sampleRate : 16000;
    if (state.audioProcessor) state.audioProcessor.disconnect();
    if (state.audioCtx) await state.audioCtx.close().catch(() => {});
    if (state.mediaStream) state.mediaStream.getTracks().forEach((t) => t.stop());

    const wavBlob = encodePcmToWav(state.pcmChunks, sampleRate);
    state.pcmChunks = [];

    try {
      const resp = await fetch("/api/voice/transcribe", {
        method: "POST",
        headers: { "Content-Type": "audio/wav" },
        body: wavBlob,
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || !data.ok) {
        el.composerVoiceStatus.textContent = data.error || "Whisper.cpp STT is not configured.";
      } else if (data.text) {
        el.chatInput.value = data.text;
        autoResizeTextarea();
        el.chatInput.focus();
        el.composerVoiceStatus.textContent = "Recognized locally via Whisper.cpp";
      } else {
        el.composerVoiceStatus.textContent = "No speech detected in recording.";
      }
    } catch (err) {
      el.composerVoiceStatus.textContent = `Transcription failed: ${err.message}`;
    } finally {
      el.voiceBanner.classList.add("hidden");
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
    const [settingsData, statusData, memoryData, permData] = await Promise.all([
      apiJson("/api/settings"),
      apiJson("/api/status"),
      apiJson("/api/memory"),
      apiJson("/api/permissions"),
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
    renderPermissionsManager(permData);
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
    el.btnMic.onclick = () => togglePushToTalk();
    el.btnStopVoiceBanner.onclick = () => togglePushToTalk();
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
    el.btnRefreshModels.onclick = async () => {
      await apiJson("/api/models/refresh", { method: "POST" });
      await loadSettingsView();
      showSettingsNotice("Refreshed locally installed Ollama models.");
    };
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
