(() => {
  "use strict";

  // =========================================================================
  // IN-MEMORY SESSION STATE ONLY (API KEY IS NEVER PERSISTED TO STORAGE/DISK!)
  // =========================================================================
  let SESSION_API_KEY = ""; // Strictly RAM only — gone on reload or Clear!
  let bootstrapData = null;
  const resume = getLiveBinding();
  let currentPersona = resume?.persona || "";
  let historyKey = "";
  let sessionId = "";
  let turns = []; // What the open chat shows, saved so it can be drawn again.
  let prompts = [];
  let suggestion = "";
  let pinned = true;
  let activeTraceId = null;
  let wireLogs = [];
  let activeStream = null;
  let schema = resume ? { ...resume, kind: "live", label: "ClickHouse", questions: [], issue: "Đang kiểm tra kết nối ClickHouse…" } : null;
  const documents = createDocumentLibrary();
  let compactJsonLogs = true;

  // Database Explorer state
  let currentDbTier = "ai_core";
  let currentDbTable = null;
  let currentDbPayload = null;
  let dbRequest = null;

  const $ = (id) => document.getElementById(id);

  const shell = window.createShell({
    onNew() {
      startSession();
      openChat();
      $("chat-input").focus({ preventScroll: true });
    },
    onOpen: openThread,
    onDebug(on) {
      // Technical pages have no place in the plain chat.
      if (!on) {
        if ($("split-workspace").classList.contains("logs-zoomed")) $("btn-zoom-logs").click();
        const tab = document.querySelector(".tab-btn.active");
        if (tab.classList.contains("debugOnly") || $("split-workspace").hidden) openChat();
      }
      renderSource();
    },
  });

  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove("show"), 1800);
  }

  const { escapeHtml, formatSimpleMarkdown } = window.markdown;

  function copyText(text) {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); } catch (_) {}
    document.body.removeChild(ta);
    showToast("Đã sao chép vào clipboard!");
  }

  function prettyJson(val) {
    if (typeof val === "string") return val;
    try { return JSON.stringify(val ?? {}, null, 2); }
    catch (_) { return String(val); }
  }

  // =========================================================================
  // The explicit provider selection determines which host receives a submitted key.
  // =========================================================================
  function activeConfig() {
    const host = $("api-base-url").selectedOptions[0];
    return {
      provider: host.dataset.provider,
      model: $("api-model-input").value || host.dataset.defaultModel,
      api_key: SESSION_API_KEY,
      base_url: host.value,
      role: currentPersona,
    };
  }

  function updateApiKeyUi() {
    const badge = $("key-status-badge");
    badge.className = SESSION_API_KEY ? "key-badge active" : "key-badge idle";
    badge.textContent = SESSION_API_KEY ? "Đã nhận khóa · Chỉ RAM" : "Dùng cục bộ · Không cần khóa";
    $("btn-clear-key").hidden = !SESSION_API_KEY;
    $("model-name").textContent = SESSION_API_KEY ? $("api-model-input").value : "Cục bộ";
    renderPersonaBanner();
    $("api-key-input").placeholder = SESSION_API_KEY ? "Nhập khóa mới để thay" : "API key (tùy chọn)";
  }

  function resetKeyInput() {
    const input = $("api-key-input");
    input.value = "";
    input.type = "password";
    $("btn-toggle-key").setAttribute("aria-pressed", "false");
    updateApiKeyUi();
  }

  $("apikey-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const value = $("api-key-input").value.trim();
    if (!value) {
      $("api-key-input").focus();
      showToast("Nhập API key cho máy chủ đã chọn.");
      return;
    }
    SESSION_API_KEY = value;
    resetKeyInput();
    showToast("Đã nhận khóa cho tab này. Tải lại trang sẽ xóa khóa.");
    $("settings-dialog").close();
    if (!$("split-workspace").hidden) $("chat-input").focus();
  });
  $("api-model-input").addEventListener("change", updateApiKeyUi);

  $("btn-clear-key").addEventListener("click", () => {
    SESSION_API_KEY = "";
    resetKeyInput();
    showToast("Đã xóa khóa khỏi phiên.");
  });

  $("btn-toggle-key").addEventListener("click", (event) => {
    const input = $("api-key-input");
    input.type = input.type === "password" ? "text" : "password";
    event.currentTarget.setAttribute("aria-pressed", String(input.type === "text"));
  });

  $("api-base-url").addEventListener("change", () => {
    const host = $("api-base-url").selectedOptions[0];
    const models = $("api-model-input");
    for (const item of models.options) {
      item.disabled = host.dataset.provider === "anthropic" && item.value.startsWith("gpt-");
    }
    models.value = host.dataset.defaultModel;
    updateApiKeyUi();
    // Never forward credentials across endpoints on a provider change.
    if (SESSION_API_KEY || $("api-key-input").value) {
      SESSION_API_KEY = "";
      resetKeyInput();
      showToast("Đã đổi máy chủ. Hãy nhập khóa cho máy chủ vừa chọn.");
    }
  });

  // =========================================================================
  // LEFT PANE: LIVE WIRE LOGS (HEADERS, BODY SENT/RECEIVED & PROCESSING)
  // =========================================================================
  function clearLogs() {
    wireLogs = [];
    activeTraceId = null;
    $("logs-count-badge").textContent = "0 bước";
    $("logs-trace-info").textContent = "Đã xóa log — gửi câu hỏi mới để ghi lại từng bước.";
    $("btn-download-logs").disabled = true;
    $("logs-feed").innerHTML = `
      <div class="empty-state">
        <div class="empty-icon">🧾</div>
        <div class="empty-title">Nhật ký gói tin thời gian thực</div>
        <div class="empty-desc">Gửi 1 câu hỏi ở khung chat bên cạnh hoặc chạy 1 MCP Tool để xem đầy đủ Header, Body và xử lý từng bước.</div>
      </div>`;
  }

  function classifyLogCard(entry) {
    const st = String(entry.status || "").toUpperCase();
    const ep = String(entry.endpoint || "");
    if (st === "ERROR" || st === "BLOCKED") return "st-error";
    if (ep.includes("chat/completions")) return "st-llm";
    if (ep.includes("/mcp")) return "st-mcp";
    if (st === "OK") return "st-ok";
    return "";
  }

  function statusBadgeClass(status) {
    const st = String(status || "").toUpperCase();
    if (st === "OK") return "badge-green";
    if (st === "BLOCKED" || st === "ERROR") return "badge-red";
    if (st === "RECEIVED" || st === "SENT") return "badge-blue";
    return "badge-slate";
  }

  function formatBodyForDisplay(body) {
    if (!compactJsonLogs || !body || typeof body !== "object") return prettyJson(body ?? {});
    try {
      const cloned = JSON.parse(JSON.stringify(body));
      if (Array.isArray(cloned.tools)) {
        cloned.tools = `[${cloned.tools.length} MCP Tools: ${cloned.tools.map((t) => t?.function?.name || "?").join(", ")} — bấm "JSON Full" để xem nguyên schema]`;
      }
      if (Array.isArray(cloned.messages)) {
        cloned.messages = cloned.messages.map((m) => {
          if (m && m.role === "system" && typeof m.content === "string" && m.content.length > 300) {
            return {
              ...m,
              content: `[System Prompt Prefix cố định: ${m.content.length} ký tự — bấm "JSON Full" để xem nguyên văn]`,
            };
          }
          return m;
        });
      }
      return prettyJson(cloned);
    } catch (_) {
      return prettyJson(body ?? {});
    }
  }

  function renderWireLogCard(entry, seq) {
    const card = document.createElement("div");
    card.className = `log-card ${classifyLogCard(entry)}`;
    const reqHdrStr = prettyJson(entry.request_headers || {});
    const reqBodyStr = formatBodyForDisplay(entry.request_body ?? {});
    const reqBodyFullStr = prettyJson(entry.request_body ?? {});
    const resHdrStr = prettyJson(entry.response_headers || {});
    const resBodyStr = prettyJson(entry.response_body ?? {});
    const procList = Array.isArray(entry.processing) ? entry.processing : [];

    card.innerHTML = `
      <div class="log-card-head">
        <div class="log-head-left">
          <span class="log-seq">${seq}</span>
          <div class="log-title-col">
            <div class="log-stage">${escapeHtml(entry.stage || entry.direction || "Bước " + seq)}</div>
            <div class="log-endpoint">${escapeHtml(entry.protocol || "")} · ${escapeHtml(entry.endpoint || "")}</div>
          </div>
        </div>
        <div class="log-head-right">
          ${entry.http_status !== undefined && entry.http_status !== null ? `<span class="badge badge-slate">HTTP ${escapeHtml(entry.http_status)}</span>` : ""}
          <span class="badge ${statusBadgeClass(entry.status)}">${escapeHtml(entry.status || "OK")}</span>
          <span class="badge badge-slate">${escapeHtml(entry.duration_ms ?? 0)}ms</span>
        </div>
      </div>
      <div class="log-card-summary">${escapeHtml(entry.summary || entry.direction || "")}</div>
      <div class="log-card-body">
        ${procList.length ? `
          <div class="log-proc-box">
            <strong>⚙️ Xử lý bên trong bước này</strong>
            <ul>${procList.map((p) => `<li>${escapeHtml(p)}</li>`).join("")}</ul>
          </div>
        ` : ""}

        <div>
          <div class="io-tabs">
            <button type="button" class="io-tab-btn active" data-panel="req">📤 Gửi đi (Request)</button>
            <button type="button" class="io-tab-btn" data-panel="res">📥 Nhận về (Response)</button>
          </div>

          <div class="io-grid">
            <div class="io-panel" data-panel="req">
              <div class="code-box" style="margin-bottom:6px;">
                <div class="code-box-bar"><span>📤 REQUEST HEADERS</span><button type="button" class="copy-btn" data-copy="req-hdr">📋 Copy</button></div>
                <pre class="code-pre">${escapeHtml(reqHdrStr)}</pre>
              </div>
              <div class="code-box">
                <div class="code-box-bar"><span>📤 REQUEST BODY ${compactJsonLogs ? "(Gọn)" : "(Full)"}</span><button type="button" class="copy-btn" data-copy="req-body">📋 Copy Full</button></div>
                <pre class="code-pre">${escapeHtml(reqBodyStr)}</pre>
              </div>
            </div>

            <div class="io-panel" data-panel="res" style="display:none;">
              <div class="code-box" style="margin-bottom:6px;">
                <div class="code-box-bar"><span>📥 RESPONSE HEADERS</span><button type="button" class="copy-btn" data-copy="res-hdr">📋 Copy</button></div>
                <pre class="code-pre">${escapeHtml(resHdrStr)}</pre>
              </div>
              <div class="code-box">
                <div class="code-box-bar"><span>📥 RESPONSE BODY</span><button type="button" class="copy-btn" data-copy="res-body">📋 Copy</button></div>
                <pre class="code-pre">${escapeHtml(resBodyStr)}</pre>
              </div>
            </div>
          </div>
        </div>
      </div>
    `;

    card.querySelector(".log-card-head").addEventListener("click", () => {
      card.classList.toggle("collapsed");
    });

    card.querySelectorAll(".io-tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.panel;
        card.querySelectorAll(".io-tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
        card.querySelectorAll(".io-panel").forEach((p) => {
          p.style.display = p.dataset.panel === target ? "block" : "none";
        });
      });
    });

    const copyMap = { "req-hdr": reqHdrStr, "req-body": reqBodyFullStr, "res-hdr": resHdrStr, "res-body": resBodyStr };
    card.querySelectorAll(".copy-btn").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        copyText(copyMap[btn.dataset.copy] || "");
      });
    });
    return card;
  }

  function rerenderAllWireLogs() {
    const feed = $("logs-feed");
    if (!wireLogs.length) return;
    feed.innerHTML = "";
    wireLogs.forEach((item) => feed.appendChild(renderWireLogCard(item, item.seq)));
  }

  function appendWireLog(entry) {
    const feed = $("logs-feed");
    if (wireLogs.length === 0) {
      feed.innerHTML = "";
    }
    const seq = wireLogs.length + 1;
    const item = { seq, ...entry };
    wireLogs.push(item);
    $("logs-count-badge").textContent = `${wireLogs.length} bước`;
    $("btn-download-logs").disabled = false;

    feed.appendChild(renderWireLogCard(item, seq));
    feed.scrollTop = feed.scrollHeight;
  }

  $("btn-toggle-compact-json").addEventListener("click", (e) => {
    compactJsonLogs = !compactJsonLogs;
    e.target.textContent = compactJsonLogs ? "JSON Gọn" : "JSON Full";
    rerenderAllWireLogs();
  });

  $("btn-zoom-logs").addEventListener("click", (e) => {
    const ws = $("split-workspace");
    const zoomed = ws.classList.toggle("logs-zoomed");
    e.target.textContent = zoomed ? "Thu lại 2 cột" : "Phóng to";
  });

  // Draggable vertical splitter between Left Logs and Center Main pane
  (() => {
    const resizer = $("split-resizer");
    const ws = $("split-workspace");
    let dragging = false;
    resizer.addEventListener("mousedown", (e) => {
      dragging = true;
      resizer.classList.add("dragging");
      document.body.style.cursor = "col-resize";
      e.preventDefault();
    });
    window.addEventListener("mousemove", (e) => {
      if (!dragging) return;
      const rect = ws.getBoundingClientRect();
      const pct = Math.min(70, Math.max(24, ((rect.right - e.clientX) / rect.width) * 100));
      ws.style.setProperty("--logs-width", pct.toFixed(1) + "%");
    });
    window.addEventListener("mouseup", () => {
      if (!dragging) return;
      dragging = false;
      resizer.classList.remove("dragging");
      document.body.style.cursor = "";
    });
  })();

  $("btn-expand-logs").addEventListener("click", () => {
    document.querySelectorAll(".log-card").forEach((c) => c.classList.remove("collapsed"));
  });
  $("btn-collapse-logs").addEventListener("click", () => {
    document.querySelectorAll(".log-card").forEach((c) => c.classList.add("collapsed"));
  });
  $("btn-clear-logs").addEventListener("click", clearLogs);
  $("btn-download-logs").addEventListener("click", () => {
    const blob = new Blob([JSON.stringify({ trace_id: activeTraceId, steps: wireLogs }, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `wire_logs_${activeTraceId || "session"}.json`;
    a.click();
    URL.revokeObjectURL(url);
  });

  // =========================================================================
  // The outer navigation preserves the live chat DOM, active stream and schema state.
  // =========================================================================
  const simulationLinks = [...document.querySelectorAll(".simulation-nav a")];
  const liveTabs = [...document.querySelectorAll(".main-tabbar .tab-btn")];
  const permissions = window.createPermissionsPanel({ $, el: shell.el, icon: shell.icon });
  const schoolSource = () => !schema || (schema.kind === "school" && !!schema.schema_id && !schema.issue);
  function syncPermissions(section) {
    const active = schoolSource() && shell.debug && !$("split-workspace").hidden
      && $("tab-permissions").classList.contains("active");
    $("db-permission-link").hidden = !schoolSource() || currentDbTier !== "ai_core";
    $("db-source-link").hidden = !schoolSource();
    permissions.show(active, currentPersona, schema?.schema_id, section);
  }
  window.addEventListener("pagehide", () => permissions.show(false));
  window.addEventListener("pageshow", () => syncPermissions());
  function selectLiveTab(target, permissionSection) {
    if (schema?.kind === "live" || (target === "permissions" && !schoolSource())) target = "chat";
    if (target === "permissions" && $("split-workspace").classList.contains("logs-zoomed")) $("btn-zoom-logs").click();
    liveTabs.forEach((button) => {
      const active = button.dataset.tab === target;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
      $("tab-" + button.dataset.tab).classList.toggle("active", active);
    });
    documents.show(target === "documents" && !$("split-workspace").hidden);
    syncPermissions(permissionSection);
    if (target === "database" && !currentDbTable) loadDbTier(currentDbTier);
    if (target === "reviews") feedback.load();
    updateView();
  }
  function openTab(target, permissionSection) {
    if (location.hash) history.replaceState(null, "", location.pathname + location.search);
    showWorkspace();
    selectLiveTab(target, permissionSection);
  }
  function openChat() { openTab("chat"); }
  liveTabs.forEach((button) => button.addEventListener("click", () => openTab(button.dataset.tab)));

  // The background moves only behind an empty chat, and one menu row is marked at a time.
  function updateView() {
    const chat = !$("split-workspace").hidden;
    const empty = !document.querySelector("#chat-messages .exchange");
    $("chat-editor").classList.toggle("welcome", empty);
    if (empty) {
      pinned = true;
      $("to-bottom").hidden = true;
    }
    document.querySelector(".main-tabbar").classList.toggle("elsewhere", !chat);
    shell.setCalm(!(chat && empty && $("tab-chat").classList.contains("active")));
  }

  function showWorkspace() {
    const example = simulationLinks.find((link) => link.hash === location.hash);
    const mode = example ? "simulation" : location.hash === "#schema" ? "schema" : "chat";
    if (mode === "schema" && !documents.canLeave()) {
      history.replaceState(null, "", "#chat");
      showWorkspace();
      selectLiveTab("documents");
      return;
    }
    // A direct link to a technical page turns the technical view on for this visit.
    const permissionsLink = location.hash === "#permissions" && schoolSource();
    if ((mode !== "chat" || permissionsLink) && !shell.debug) shell.setDebug(true, false);
    document.querySelectorAll(".workspace-nav a").forEach((link) => {
      if (link.dataset.workspace === mode) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
    $("split-workspace").hidden = mode !== "chat";
    $("live-schema-panel").hidden = mode !== "schema";
    $("simulation-panel").hidden = !example;
    documents.show(mode === "chat" && $("tab-documents").classList.contains("active"));
    if (example) {
      simulationLinks.forEach((link) => {
        if (link === example) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
      });
      const frame = $("simulation-frame");
      frame.title = "Mô phỏng · " + example.textContent;
      // Only local paths declared by the application are allowed. No key or query string.
      if (frame.getAttribute("src") !== example.dataset.src) frame.src = example.dataset.src;
      $("open-simulation").href = example.dataset.src;
    } else if (mode === "schema") {
      document.dispatchEvent(new CustomEvent("mcp-schema-open"));
    } else if (permissionsLink) {
      selectLiveTab("permissions");
    } else if (location.hash === "#chat") {
      selectLiveTab("chat");
    }
    syncPermissions();
    updateView();
  }
  window.addEventListener("hashchange", showWorkspace);
  document.addEventListener("DOMContentLoaded", showWorkspace, { once: true });
  document.addEventListener("mcp-chat-open", () => {
    if ($("split-workspace").classList.contains("logs-zoomed")) $("btn-zoom-logs").click();
    selectLiveTab("chat");
    location.hash = "chat";
  });
  // =========================================================================
  // PERSONAS & QUICK PROMPTS
  // =========================================================================
  const QUICK_PROMPTS = [
      { label: "📘 Phạm vi phân quyền", text: "Tôi có quyền xem dữ liệu của những trường, lớp và môn nào?" },
      { label: "📊 Tiến độ nhập điểm", text: "Kiểm tra tiến độ nhập điểm và các lớp còn thiếu cột điểm thường xuyên" },
      { label: "📖 Tra quy chế học vụ", text: "Tra quy chế ngưỡng điểm đạt và cảnh báo học vụ áp dụng cho phạm vi của tôi" },
      { label: "🚫 Hỏi Điểm danh (Ngoài phạm vi)", text: "Lớp tôi tuần này ai đi học muộn nhiều nhất?" },
  ];

  function renderPersonaBanner() {
    if (!bootstrapData) return;
    if ($("tab-reviews").classList.contains("active")) feedback.load();
    const p = bootstrapData.personas.find((x) => x.username === currentPersona) || bootstrapData.personas[0];
    if (!p) return;
    $("profile-name").textContent = p.full_name;
    $("profile-role").textContent = p.role_label;
    // Titles and notes in brackets are not part of the name.
    const words = p.full_name.replace(/\(.*\)/, "").trim().split(/\s+/);
    $("profile-avatar").textContent = words.at(-1)[0];
    const reviews = document.querySelector('[data-tab="reviews"]');
    reviews.hidden = schema?.kind === "live" || !(shell.debug || ["GROUP_DIRECTOR", "PRINCIPAL"].includes(p.role_code));
    if (reviews.hidden && reviews.classList.contains("active")) selectLiveTab("chat");
    const showSchool = !schema || schema.kind === "school";
    $("engine-status-text").textContent = showSchool
      ? `ClickHouse · ${bootstrapData.mcp_tools_spec.length} công cụ MCP · ${bootstrapData.engine?.host || "máy cục bộ"}`
      : schema.issue ? "Cần kết nối lại schema" : schema.label;
    $("persona-summary").innerHTML = `<b>${escapeHtml(p.full_name)}</b> (${escapeHtml(p.role_label)})` +
      (showSchool ? ` · ${escapeHtml(p.school_year_label)}` : "");

    prompts = [];
    if (!schema?.issue) {
      if (showSchool) {
        prompts.push(
          { label: "Thời hạn phúc khảo", text: "Thời hạn nộp đơn phúc khảo là bao lâu?" },
          { label: "Số học sinh", text: "Có bao nhiêu học sinh?" },
          { label: "Số học sinh và hạn phúc khảo", text: "Có bao nhiêu học sinh và thời hạn nộp đơn phúc khảo là bao lâu?" },
        );
        if (!schema && SESSION_API_KEY) prompts.push(...QUICK_PROMPTS);
      }
      if (schema) {
        const questions = [...schema.questions];
        if (schema.kind === "live") questions.sort((a, b) => Number(/ theo /i.test(b)) - Number(/ theo /i.test(a)));
        prompts.push(...questions.map(text => ({ label: text, text })));
      }
    }
    // Questions meant to be refused are for checking permissions, not for everyday use.
    if (!shell.debug) prompts = prompts.filter((item) => !item.label.startsWith("🚫"));
    prompts = prompts.map((item) => ({ ...item, label: item.label.replace(/^[^\p{L}\p{N}]+/u, (mark) => mark.includes("🚫") ? "Thử chặn · " : "") }));
    function buttons(list, pick) {
      return list.map((item) => {
        const button = shell.el("button", "", item);
        button.addEventListener("click", () => pick(item));
        return button;
      });
    }
    function fill(text) {
      $("samples-dialog").close();
      $("chat-input").value = text;
      $("chat-input").focus();
      updateComposer();
    }
    $("quick-prompts").replaceChildren(...buttons(prompts.slice(0, 3).map((item) => item.text), fill));
    $("samples-list").replaceChildren(...buttons(prompts.map((item) => item.text), fill));
    if (shell.debug) $("samples-list").querySelectorAll("button").forEach((button, i) => {
      if (prompts[i].label !== prompts[i].text) button.append(shell.el("small", "", prompts[i].label));
    });
    const intro = document.querySelector(".introText");
    if (intro) intro.textContent = introText();
    updateComposer();
  }

  function introText() {
    if (schema) return schema.label;
    const p = bootstrapData?.personas.find((x) => x.username === currentPersona);
    return p ? `${p.full_name}, ${p.role_label} · ${p.school_year_label}` : "";
  }
  function welcomeHtml() {
    const hint = !schema ? "" : schema.issue ? 'Mở <a href="#schema">Schema</a> để kiểm tra kết nối ClickHouse.'
      : schema.kind === "live" ? "Câu hỏi chạy theo quyền của tài khoản ClickHouse."
      : schema.connected ? "Hỏi về bảng, số liệu hoặc tài liệu của cơ sở dữ liệu ClickHouse đang chọn."
      : "DDL chỉ mô tả cấu trúc ClickHouse. Không có bản ghi hoặc tài liệu đi kèm.";
    return `<div class="intro">
      <h1><span class="introTitle">${schema ? "Dữ liệu" : "Học vụ"}</span><span class="introAsk">Bạn muốn biết gì?</span></h1>
      <p class="introText">${escapeHtml(introText())}</p>
      ${hint ? `<p>${hint}</p>` : ""}
    </div>`;
  }

  function updateComposer() {
    const blocked = !!schema?.issue || !currentPersona;
    const input = $("chat-input");
    const busy = !!activeStream;
    suggestion = blocked || busy ? "" : prompts.find((item) => !turns.some((turn) => turn.question === item.text))?.text || "";
    input.disabled = blocked;
    $("btn-send").hidden = busy;
    $("btn-stop").hidden = !busy;
    $("btn-send").disabled = blocked || busy || !input.value.trim();
    $("btn-fill").hidden = !suggestion || !!input.value;
    $("btn-samples").disabled = blocked || busy || !prompts.length;
    input.placeholder = blocked ? "Hãy kết nối lại schema" : busy ? "Đang trả lời…" : suggestion
      || (schema?.kind === "metadata" ? "Hỏi về bảng, cột hoặc liên kết…" : "Nhập câu hỏi của bạn…");
  }

  function renderSource() {
    const live = schema?.kind === "live";
    const label = live ? `${schema.label} · ${schema.table_count} bảng`
      : schema ? `${schema.label} · ${schema.connected ? "Có dữ liệu" : "Chỉ cấu trúc"}` : "Học vụ · ClickHouse";
    // The other tabs operate on the school demo or its document library.
    for (const button of liveTabs) if (button.dataset.tab !== "reviews") button.hidden = live && button.dataset.tab !== "chat";
    document.querySelector('[data-tab="permissions"]').hidden = !schoolSource();
    if ((live && !$("tab-chat").classList.contains("active")) || (!schoolSource() && $("tab-permissions").classList.contains("active"))) selectLiveTab("chat");
    syncPermissions();
    $("chat-source-bar").classList.toggle("blocked", !!schema?.issue);
    $("chat-source-bar").classList.toggle("debugOnly", !schema);
    const unsaved = "Cuộc trò chuyện theo schema đã chọn không được lưu.";
    if (schema) shell.warn(unsaved);
    else if (shell.notice === unsaved) shell.warn("");
    $("chat-source").textContent = `Nguồn · ${schema?.issue || label}`;
    $("chat-schema-link").textContent = live && schema.schema_id ? "Xem schema" : schema?.issue ? "Kết nối lại" : "Chọn schema";
    $("chat-disconnect").hidden = !live || !schema.schema_id;
    $("chat-school").hidden = !schema || (live && !!schema.schema_id);
    documents.setContext(currentPersona, schema);
    renderPersonaBanner();
    updateComposer();
  }

  function startSession() {
    activeStream?.abort();
    activeStream = null;
    shell.setBusy(false);
    sessionId = "v1_sess_" + currentPersona + "_" + Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, "0")).join("");
    turns = [];
    shell.setActive("");
    $("chat-input").value = "";
    $("chat-messages").innerHTML = welcomeHtml();
    clearLogs();
    renderSource();
    updateView();
  }

  // Saved chats always belong to the school data.
  async function openThread(thread) {
    if (!await verifyHistory(thread.owner)) return;
    if (schema && !documents.canLeave()) return;
    schema = null;
    startSession();
    openChat();
    sessionId = thread.id;
    turns = thread.turns.slice();
    $("chat-messages").replaceChildren();
    for (const turn of turns) {
      const answer = createAnswer(turn.question, { local: turn.local });
      for (const [type, data] of turn.events) answer.apply(type, data);
      answer.finish();
    }
    shell.setActive(thread.id);
    updateComposer();
    updateView();
    $("chat-messages").scrollTop = $("chat-messages").scrollHeight;
    $("chat-input").focus({ preventScroll: true });
  }

  function saveTurn(turn, session, persona) {
    if (!historyKey || persona !== currentPersona) return;
    const before = shell.find(session);
    shell.save({
      id: session, owner: historyKey, updated: Date.now(),
      title: before?.title || turn.question.replace(/\s+/g, " ").slice(0, 120),
      turns: [...(before?.turns || []), turn],
    });
  }

  let historyRequest = 0;
  async function verifyHistory(expected = "") {
    const ticket = ++historyRequest;
    const persona = currentPersona;
    let key = "";
    try {
      const response = await fetch(`/api/school-session?persona=${encodeURIComponent(persona)}`, {cache: "no-store"});
      if (response.ok) {
        const current = await response.json();
        if (ticket !== historyRequest || persona !== currentPersona) return false;
        if (current.username === persona) {
          key = current.history_key;
          Object.assign(bootstrapData.personas.find(p => p.username === persona), current);
          renderPersonaBanner();
        }
      }
    } catch { /* No verified history while the server is unreachable. */ }
    if (ticket !== historyRequest || persona !== currentPersona) return false;
    if (historyKey && historyKey !== key && !schema) startSession();
    historyKey = key;
    const last = await shell.setOwner(key);
    if (ticket !== historyRequest || persona !== currentPersona) return false;
    if (!expected && last && last.owner === key && !schema && !turns.length && !activeStream && !$("chat-input").value
        && !$("tab-permissions").classList.contains("active") && location.hash !== "#permissions") openThread(last);
    return !!key && (!expected || key === expected);
  }

  function loadHistory() {
    historyKey = "";
    shell.setOwner("");
    if (!schema) verifyHistory();
  }
  window.addEventListener("focus", () => {
    if (currentPersona && !schema && !activeStream) verifyHistory(historyKey);
  });

  // A stale binding stays blocked until the user explicitly reconnects or chooses school data.
  function invalidateSchema(issue) {
    if (schema?.kind === "live") schema = { kind: "live", label: "Chưa kết nối ClickHouse", questions: [], issue };
    else if (schema) schema = { label: schema.label, questions: [], issue };
  }
  document.addEventListener("mcp-schema-invalid", () => {
    if (!schema?.schema_id) return;
    invalidateSchema("Schema đã thay đổi. Hãy kết nối lại MCP.");
    startSession();
  });
  function selectedSchema(detail) {
    return {
      schema_id: detail.schema_id,
      kind: detail.kind,
      connected: detail.connected === true,
      label: (!detail.connected && detail.sourceName) || detail.source_label || "ClickHouse",
      questions: stringList(detail.questions),
      table_count: detail.table_count,
    };
  }
  document.addEventListener("mcp-schema-active", ({ detail }) => {
    if ($("live-schema-panel").hidden || detail.persona !== currentPersona || !detail.schema_id) return;
    schema = selectedSchema(detail);
    startSession();
  });
  function matchesLive(detail) {
    return schema?.kind === "live" && detail.persona === currentPersona && detail.schema_id === schema.schema_id;
  }
  document.addEventListener("mcp-live-update", ({ detail }) => {
    if (!matchesLive(detail)) return;
    if (detail.issue) {
      schema = { ...schema, issue: detail.issue, questions: [] };
      startSession();
      return;
    }
    const replaceWelcome = !!schema.issue;
    schema = selectedSchema(detail);
    if (replaceWelcome) $("chat-messages").innerHTML = welcomeHtml();
    renderSource();
    updateView();
  });
  document.addEventListener("mcp-live-closed", ({ detail }) => {
    if (!matchesLive(detail)) return;
    schema = { kind: "live", label: "Chưa kết nối ClickHouse", issue: detail.issue || "Đã ngắt kết nối ClickHouse. Hãy kết nối lại hoặc về Học vụ.", questions: [] };
    startSession();
  });
  $("chat-school").addEventListener("click", () => {
    if (!documents.canLeave()) return;
    schema = null;
    startSession();
  });

  $("persona-select").addEventListener("change", (e) => {
    if (currentPersona === e.target.value) return;
    if (!documents.canLeave()) {
      e.target.value = currentPersona;
      return;
    }
    currentPersona = e.target.value;
    invalidateSchema("Vai trò đã thay đổi. Hãy kết nối lại MCP.");
    document.dispatchEvent(new CustomEvent("mcp-persona-ready"));
    $("rls-result").hidden = true;
    $("lab-tool-output").textContent = "Chạy lại công cụ với vai trò vừa chọn.";
    startSession();
    loadHistory();
    if (currentDbTier === "ai_mcp") loadDbTier("ai_mcp");
  });

  startSession();

  // =========================================================================
  // CHAT STREAMING (SSE: thinking_step, wire_log, table_ready, answer_delta, done)
  // =========================================================================
  const FRIENDLY_COL_LABELS = window.COLUMN_LABELS;

  const TECHNICAL_FLAG_COLS = new Set([
    "is_numeric",
    "is_missing_tx",
    "is_missing_gk",
    "is_missing_ck",
    "is_missing_eval",
    "has_final_feedback",
    "feedback_final_hash",
    "is_moving_class",
  ]);

  function formatCellValue(col, val) {
    if (val === null || val === undefined || val === "") return "—";
    if (col === "term_id" && (val === 1 || val === "1")) return "HK1";
    if (col === "term_id" && (val === 2 || val === "2")) return "HK2";
    if (col.startsWith("is_missing_")) return Number(val) === 1 ? "Thiếu" : "Đủ";
    if (col.startsWith("is_locked_")) return Number(val) === 1 ? "Đã khóa" : "Đang mở";
    if (col === "has_final_feedback" || col === "need_attention") return Number(val) === 1 ? "Có" : "Không";
    if (typeof val === "object") return JSON.stringify(val);
    return String(val);
  }

  function schoolColumns(allCols, aiLabels, rows) {
    const colSet = new Set(allCols);
    // Hide raw technical ID columns if their human-readable name column is already present
    const hiddenIfNamed = [
      ["classroom_id", "classroom_name"],
      ["subject_id", "subject_name"],
      ["school_id", "school_name"],
      ["student_id", "student_name"],
      ["program_id", "program_name"],
      ["school_year_id", "school_year_label"],
    ];
    const hiddenSet = new Set();
    for (const [idCol, nameCol] of hiddenIfNamed) {
      if (colSet.has(idCol) && colSet.has(nameCol)) hiddenSet.add(idCol);
    }

    // Hide internal technical flags unless AI explicitly labeled them for the user
    for (const c of allCols) {
      if (TECHNICAL_FLAG_COLS.has(c) && !aiLabels[c]) {
        hiddenSet.add(c);
      }
    }

    // Automatically hide columns whose values are 100% empty/null across all rows (e.g. TT27 cols on numeric subjects)
    for (const c of allCols) {
      if (hiddenSet.has(c)) continue;
      const allEmpty = rows.every((r) => r[c] === null || r[c] === undefined || r[c] === "");
      if (allEmpty) hiddenSet.add(c);
    }

    const visible = allCols.filter((c) => !hiddenSet.has(c));
    return visible.length ? visible : allCols;
  }

  // Averages and exam marks out of ten also get a bar.
  const SCORE_COLS = new Set(["tx_avg", "gk", "ck", "term_avg", "dtb_gk", "dtb_ck", "avg_ck", "ck_min", "min_ck", "ck_max"]);

  function buildTable(pt, { generic, open }) {
    const allCols = pt.columns && pt.columns.length ? pt.columns : Object.keys(pt.rows[0]);
    const aiLabels = pt.column_labels && typeof pt.column_labels === "object" ? pt.column_labels : {};
    const cols = generic ? allCols : schoolColumns(allCols, aiLabels, pt.rows);
    const isNumber = (value) => value !== "" && typeof value !== "boolean" && Number.isFinite(Number(value));
    const columns = cols.map((c) => {
      const values = pt.rows.map((r) => r[c]).filter((v) => v !== null && v !== undefined && v !== "");
      return {
        name: (Object.hasOwn(aiLabels, c) && aiLabels[c]) || (generic ? c : FRIENDLY_COL_LABELS[c]) || c.replace(/_/g, " ").replace(/^\w/, (ch) => ch.toUpperCase()),
        numeric: c !== "term_id" && !/^(is|has)_|_id$/.test(c) && values.length > 0 && values.every(isNumber),
        score: !generic && SCORE_COLS.has(c),
      };
    });
    const rows = pt.rows.map((r) => cols.map((c, i) => {
      const value = r[c];
      const cell = { text: formatCellValue(generic ? "" : c, value) };
      if (columns[i].numeric) cell.text = cell.text.replace(".", ",");
      const score = Number(value);
      if (columns[i].score && columns[i].numeric && value !== null && value !== undefined && value !== "" && score >= 0 && score <= 10) {
        cell.percent = score * 10;
        cell.low = score < 5;
      }
      return cell;
    }));
    const engine = pt.engine_mode || "ClickHouse";
    return window.createChatTable({
      title: pt.explanation || "Kết quả truy vấn", columns, rows, engine, open, count: pt.row_count ?? pt.rows.length,
    }, shell);
  }

  // Follow new text unless the reader has scrolled away.
  $("chat-messages").addEventListener("scroll", () => {
    const log = $("chat-messages");
    pinned = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
    $("to-bottom").hidden = pinned;
  });
  $("to-bottom").addEventListener("click", () => { $("chat-messages").scrollTop = $("chat-messages").scrollHeight; });
  function follow(row) {
    if (!pinned) return;
    const log = $("chat-messages");
    // A long answer is read from its first line, so never scroll past that.
    const top = row.getBoundingClientRect().top - log.getBoundingClientRect().top + log.scrollTop - 12;
    log.scrollTop = Math.min(log.scrollHeight, top);
  }

  const waitingLabel = "Đang chờ phản hồi";
  let drawerId = 0;
  function createExchange(question) {
    const feed = $("chat-messages");
    feed.querySelector(".intro")?.remove();
    const row = shell.el("div", "exchange");
    row.innerHTML = `
      <div class="question"></div>
      <div class="reply">
        <strong>LMS AI</strong>
        <div class="thinkLine" role="status" aria-atomic="true">${waitingLabel}</div>
        <div class="thoughts live" hidden>
          <button type="button" aria-expanded="true"><span class="thoughtsTitle">Các bước xử lý</span></button>
          <div class="stepDrawer"><ol class="stepList" aria-label="Các bước xử lý"></ol></div>
        </div>
        <div class="answerText msg-answer"></div>
        <div class="msg-table-slot"></div>
        <div class="msg-extra"></div>
        <div class="msg-sources"></div>
        <div class="msg-meta debugOnly" hidden></div>
        <div class="answerActions" hidden></div>
      </div>`;
    row.querySelector(".question").textContent = question;
    const thoughts = row.querySelector(".thoughts");
    const toggle = thoughts.querySelector("button");
    const drawer = thoughts.querySelector(".stepDrawer");
    drawer.id = `steps-${++drawerId}`;
    toggle.setAttribute("aria-controls", drawer.id);
    toggle.append(shell.icon("chevron-down"));
    toggle.addEventListener("click", () => openThoughts(thoughts, !thoughts.classList.contains("open")));
    openThoughts(thoughts, true);
    feed.append(row);
    updateView();
    return row;
  }

  function openThoughts(box, open) {
    box.classList.toggle("open", open);
    box.querySelector("button").setAttribute("aria-expanded", String(open));
    box.querySelector(".stepDrawer").inert = !open;
  }

  function usageLabel(u) {
    if (!u) return '';
    const reads = Number(u.cached_tokens) || 0;
    const writes = Number(u.cache_write_tokens) || 0;
    const fresh = Math.max(0, Number(u.prompt_tokens || 0) - reads - writes);
    const lines = [ (u.estimated ? '≈ ' : '') + fresh + ' đầu vào mới', reads + ' từ cache', Number(u.completion_tokens || 0) + ' đầu ra'];
    if (u.model_calls !== undefined) lines.unshift(Number(u.model_calls) + ' lượt AI');
    if (writes) lines.splice(-1, 0, writes + ' ghi cache');
    let price = '';
    if (u.response_cache_hit) price = 'Cache ứng dụng · 0 ₫';
    else if (Number.isFinite(u.cost_vnd)) {
      const value = u.cost_vnd > 0 && u.cost_vnd < 0.01 ? '&lt; 0,01' :
        u.cost_vnd.toLocaleString('vi-VN', {maximumFractionDigits: 2});
      price = `Giá hãng ≈ ${value} ₫`;
    } else if (u.model_calls) price = 'Chưa đủ dữ liệu tính phí';
    const tip = u.usd_vnd ? `Giá API tiêu chuẩn · Vietcombank ${u.rate_date} · ${Number(u.usd_vnd).toLocaleString('vi-VN')} ₫/USD` : '';
    return '<span class="badge badge-slate">' + lines.join(' · ') + '</span>' +
      (price ? `<span class="badge badge-blue" title="${escapeHtml(tip)}">${price}</span>` : '');
  }

  function thinkingLabel(step, previous = "") {
    // A status update can finish an existing step without supplying its label again.
    if (previous && ["done", "error", "blocked"].includes(step.status)) return previous;
    const label = typeof step.label === "string" ? step.label.trim().replace(/\s+/g, " ") : "";
    // Older chats can contain raw tool arguments, names and permission counts.
    if (step.step_id === "ingress" && step.ms != null) return "";
    if (label.length > 140 || !/\p{L}/u.test(label) || /[{}[\]<>`_\d]|\b(?:select|from|sql|json|https?)\b/i.test(label)) return "";
    return label;
  }

  function upsertThinkingStep(row, step) {
    const box = row.querySelector(".thoughts");
    const id = step.step_id;
    if (!id || step.public === false || !box.classList.contains("live")) return;
    const list = box.querySelector(".stepList");
    let item = [...list.children].find((el) => el.dataset.step === id);
    const label = thinkingLabel(step, item?.querySelector(".stepText")?.textContent);
    if (!label) return;
    const line = row.querySelector(".thinkLine");
    // A preview can be repeated verbatim when the complete tool call arrives.
    if (step.status === "running" || (!item && step.status === "done")) {
      if (line.textContent !== label) line.textContent = label;
      box.querySelector(".thoughtsTitle").textContent = id === "model" ? label : "Các bước xử lý";
    } else if (line.textContent === label) {
      line.textContent = waitingLabel;
    }
    if (id === "model") return;
    box.hidden = false;
    if (!item) {
      item = shell.el("li");
      item.dataset.step = id;
      list.append(item);
    }
    const stopped = ["error", "blocked"].includes(step.status);
    item.className = step.status === "running" ? "run" : stopped ? "stop" : "";
    const duration = parseFloat(step.ms);
    const time = !Number.isFinite(duration) ? "" : duration >= 1000 ? (duration / 1000).toFixed(1) + " s" : Math.round(duration) + " ms";
    const mark = shell.el("span", "stepIcon");
    const icon = id === "finish" ? "pen-line" : id === "ingress" ? "shield-check" : /^mcp_/.test(id) ? "database" : "text-search";
    mark.append(shell.icon(stopped ? "ban" : icon));
    const text = shell.el("div");
    text.append(shell.el("span", "stepText", label));
    if (stopped) text.append(shell.el("small", "stepStatus", step.status === "blocked" ? "Bị chặn" : "Gặp lỗi"));
    if (step.detail) text.append(shell.el("small", "debugOnly", step.detail));
    item.replaceChildren(mark, text, shell.el("span", "stepTime debugOnly", time));
  }

  function endActivity(row, total, failed = false) {
    const box = row.querySelector(".thoughts");
    if (!box.classList.contains("live")) return;
    box.classList.remove("live");
    row.querySelector(".thinkLine").hidden = true;
    box.querySelectorAll(".run").forEach((item) => { item.className = failed ? "stop" : ""; });
    let title = failed ? "Đã dừng" : "Đã xử lý";
    const ms = parseFloat(total);
    if (Number.isFinite(ms) && ms > 0) {
      const duration = ms < 100 ? `${Math.ceil(ms)} ms` : `${(ms / 1000).toLocaleString("vi-VN", { maximumFractionDigits: 1 })} giây`;
      title += (failed ? " sau " : " trong ") + duration;
    }
    box.querySelector(".thoughtsTitle").textContent = title;
    openThoughts(box, false);
  }

  function stringList(values) {
    return Array.isArray(values) ? values.filter(value => typeof value === "string" && value.trim()) : [];
  }

  function renderEvidence(row, { sources, tools_used }) {
    const slot = row.querySelector(".msg-sources");
    const names = new Set();
    for (const entry of Array.isArray(sources) ? sources : []) {
      const name = typeof entry === "string" ? entry : entry?.source;
      if (typeof name !== "string" || !name.trim()) continue;
      const version = entry?.version;
      names.add(version ? `${name} · ${version}` : name);
    }
    slot.replaceChildren();
    for (const [label, values] of [["Nguồn", names], ["Công cụ", new Set(stringList(tools_used))]]) {
      if (!values.size) continue;
      const line = document.createElement("div");
      if (label === "Công cụ") line.className = "debugOnly";
      const heading = document.createElement("strong");
      heading.textContent = label;
      line.append(heading, document.createTextNode(" · " + [...values].join(", ")));
      slot.append(line);
    }
  }

  function copyButton(read) {
    const button = shell.el("button", "", "Sao chép");
    button.prepend(shell.icon("copy"));
    button.addEventListener("click", () => copyText(read()));
    return button;
  }

  // Draws one answer from its events, either as they arrive or from a saved chat.
  function createAnswer(question, { local, binding, cfg }) {
    const row = createExchange(question);
    const answerEl = row.querySelector(".msg-answer");
    const tableSlot = row.querySelector(".msg-table-slot");
    const metaEl = row.querySelector(".msg-meta");
    const evidence = {};
    let text = "";
    let usage;

    function apply(type, data) {
      if ((data.sources || data.tools_used) && ["answer", "answer_delta", "done"].includes(type)) {
        if (Array.isArray(data.sources)) evidence.sources = data.sources;
        if (Array.isArray(data.tools_used)) evidence.tools_used = data.tools_used;
        renderEvidence(row, evidence);
      }
      if (!local && (type === "usage" || data.usage)) {
        usage = data.usage || data;
        metaEl.hidden = false;
        metaEl.innerHTML = usageLabel(usage);
      }
      if (type === "thinking_step") upsertThinkingStep(row, data);
      else if (type === "thinking_done") endActivity(row, data.total_ms, !!data.failed);
      else if (type === "table_ready" && !data.suppress_ui_table) {
        const list = (Array.isArray(data.tables) && data.tables.length ? data.tables : [data.primary_table])
          .filter((table) => table && Array.isArray(table.rows) && table.rows.length);
        tableSlot.replaceChildren(...list.map((table) => buildTable(table, {
          open: list.length === 1, generic: binding && binding.kind !== "school",
        })));
      } else if (type === "answer" || type === "answer_delta") {
        text = type === "answer" ? data.answer || data.text || text : data.append ? text + (data.delta || "") : data.delta || "";
        answerEl.innerHTML = formatSimpleMarkdown(text);
        if (text) row.querySelector(".thinkLine").hidden = true;
      } else if (type === "error") {
        fail(data.message);
      } else if (type === "done") {
        if (data.answer?.trim()) text = data.answer;
        // Keep the document name once in the verified source list for a single local citation.
        if (local && evidence.sources?.length === 1 && evidence.sources[0]?.source) {
          const citation = `Theo ${evidence.sources[0].source}`;
          text = text.split("\n\n").filter((part) => part !== citation).join("\n\n");
        }
        answerEl.innerHTML = formatSimpleMarkdown(text);
        feedback.show(row, data);
        const actions = row.querySelector(".answerActions");
        if (text) actions.prepend(copyButton(() => text.replaceAll("**", "")));
        actions.hidden = !actions.children.length;
        if (local && text) trimTitles();
        endActivity(row, data.total_duration_ms);
        const model = local ? "Cục bộ" : [data.llm_provider || cfg?.provider, data.llm_model || cfg?.model].filter(Boolean).join(" · ");
        const badges = [[model, "blue"], [data.total_duration_ms != null ? `${data.total_duration_ms} ms` : "", "slate"]];
        metaEl.hidden = false;
        metaEl.innerHTML = badges.filter(([label]) => label).map(([label, color]) => `<span class="badge badge-${color}">${escapeHtml(label)}</span>`).join("") +
          (local ? "" : usageLabel(usage)) +
          (data.trace_id ? `<span class="badge badge-slate">Trace ${escapeHtml(data.trace_id)}</span>` : "");
        return { model, text };
      }
    }

    // Local tables arrive before the answer. Keep their scope and drop only a repeated note.
    function trimTitles() {
      tableSlot.querySelectorAll(".tableTitle").forEach((title) => {
        const full = title.textContent;
        if (text.includes(full)) {
          title.textContent = "Kết quả truy vấn";
          return;
        }
        for (const separator of full.matchAll(/[.!?]\s+/g)) {
          const note = full.slice(separator.index + separator[0].length);
          if (note && text.includes(note)) {
            title.textContent = full.slice(0, separator.index + 1);
            break;
          }
        }
      });
    }

    function fail(message) {
      answerEl.textContent = message || "Không nhận được phản hồi từ máy chủ.";
      answerEl.setAttribute("role", "alert");
      row.querySelector(".reply").classList.add("failed");
      endActivity(row, 0, true);
    }

    return { row, apply, fail, finish: () => endActivity(row, 0, true) };
  }

  async function sendChatMessage(message, local) {
    if (activeStream || !currentPersona || !message.trim() || schema?.issue) return;
    const controller = new AbortController();
    activeStream = controller;
    const binding = schema;
    const session = sessionId;
    const persona = currentPersona;
    pinned = true;
    shell.setBusy(true);
    updateComposer();

    clearLogs();
    const cfg = activeConfig();
    $("logs-trace-info").textContent = local ? `Cục bộ · ${cfg.role}` : `Đang chạy · ${cfg.role} · ${cfg.provider} · ${cfg.model}`;

    const view = createAnswer(message, { local, binding, cfg });
    follow(view.row);
    const turn = { question: message, local, answer: "", events: [] };

    const reqPayload = {
      persona,
      ...(binding && { schema_id: binding.schema_id }),
      session_id: session,
      message,
      ...(!local && {
        llm_provider: cfg.provider,
        llm_api_key: cfg.api_key,
        llm_model: cfg.model,
        llm_base_url: cfg.base_url,
      }),
      debug_inspector: shell.debug,
    };

    // Also protect the inspector, saved chats and JSON export if an upstream error echoes credentials.
    const redact = (value) => typeof value === "string" && cfg.api_key
      ? value.replaceAll(cfg.api_key, "••••") : value;
    function safeValue(field, value) {
      if (/^(authorization|x-api-key|(?:llm_)?api_key)$/i.test(field)) return "••••";
      return redact(value);
    }
    function keep(type, data) {
      if (type === "thinking_step") {
        if (!data.step_id || data.step_id === "model" || data.public === false) return;
        // Preserve first appearance order and the sentence if only the status changes.
        const saved = turn.events.find(([t, d]) => t === type && d.step_id === data.step_id);
        const label = thinkingLabel(data, saved?.[1].label);
        if (!label) return;
        data = { ...data, label };
        if (saved) {
          saved[1] = data;
          return;
        }
      } else if (type === "usage") {
        turn.events = turn.events.filter(([t]) => t !== type);
      } else if (!["table_ready", "thinking_done", "done", "error"].includes(type)) return;
      turn.events.push([type, data]);
    }
    function showChatError(status, text, invalidSession = false) {
      const error = { message: redact(text || "Không nhận được phản hồi từ máy chủ.") };
      if (!binding && [403, 404, 409, 503].includes(status)) {
        historyKey = "";
        shell.setOwner("");
        turns = [];
        $("chat-messages").replaceChildren(view.row);
      }
      view.apply("error", error);
      keep("error", error);
      finished = true;
      $("logs-trace-info").textContent = `Đã dừng · ${status || ""}`;
      if (binding && invalidSession && binding.kind !== "live") {
        invalidateSchema("Phiên schema không còn hợp lệ. Hãy kết nối lại MCP.");
        renderSource();
      }
    }
    let finished = false;
    try {
      const resp = await fetch("/api/chat/stream", {
        method: "POST", mode: "same-origin", credentials: "same-origin", cache: "no-store", redirect: "error",
        signal: controller.signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(reqPayload),
      });

      if (!resp.ok || !resp.body) {
        const raw = await resp.text();
        if (controller.signal.aborted) return;
        let detail = raw;
        try {
          const body = JSON.parse(raw, safeValue);
          detail = typeof body.detail === "string" ? body.detail : body.message || "Yêu cầu không hợp lệ.";
        } catch (_) { /* plain text HTTP error */ }
        showChatError(resp.status, `Lỗi HTTP ${resp.status} · ${detail}`, [403, 404, 409, 410].includes(resp.status));
        return;
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (controller.signal.aborted) return;
        if (done) throw new Error("Kết nối kết thúc trước khi có kết quả đầy đủ.");
        buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, "\n");

        let idx;
        while ((idx = buffer.indexOf("\n\n")) !== -1) {
          const rawEvent = buffer.slice(0, idx);
          buffer = buffer.slice(idx + 2);

          let evType = "message";
          let evDataStr = "";
          for (const line of rawEvent.split("\n")) {
            if (line.startsWith("event:")) evType = line.slice(6).trim();
            else if (line.startsWith("data:")) evDataStr += line.slice(5).trim();
          }
          if (!evDataStr) continue;

          let evData;
          try { evData = JSON.parse(evDataStr, safeValue); }
          catch (_) { continue; }

          if (evType === "wire_log") {
            appendWireLog(evData);
            continue;
          }
          if (evType === "error") {
            showChatError(evData.status, evData.message, evData.invalid_schema === true);
            follow(view.row);
            return;
          }
          const result = view.apply(evType, evData);
          keep(evType, evData);
          follow(view.row);
          if (evType === "done") {
            finished = true;
            if (!binding && evData.history_key && evData.history_key !== historyKey) {
              historyKey = evData.history_key;
              turns = [];
              $("chat-messages").replaceChildren(view.row);
              shell.setOwner(historyKey);
            }
            turn.answer = result.text;
            activeTraceId = evData.trace_id || activeTraceId;
            const duration = evData.total_duration_ms != null ? `${evData.total_duration_ms} ms` : "";
            $("logs-trace-info").textContent = [activeTraceId, result.model, duration].filter(Boolean).join(" · ");
            return;
          }
        }
      }
    } catch (err) {
      if (!controller.signal.aborted) showChatError(null, `Lỗi kết nối · ${err.message}`);
    } finally {
      controller.abort();
      if (finished && activeStream === controller) {
        turns.push(turn);
        if (!binding) {
          saveTurn(turn, session, persona);
          shell.setActive(session);
        }
      }
      if (activeStream === controller) {
        activeStream = null;
        shell.setBusy(false);
        updateComposer();
        if (binding?.kind === "live") document.dispatchEvent(new CustomEvent("mcp-live-check"));
        if (!$("split-workspace").hidden && $("tab-chat").classList.contains("active")) $("chat-input").focus({ preventScroll: true });
      }
    }
  }

  // Stopping gives the question back, so it can be changed and sent again.
  $("btn-stop").addEventListener("click", () => {
    if (!activeStream) return;
    activeStream.abort();
    activeStream = null;
    shell.setBusy(false);
    const row = $("chat-messages").querySelector(".exchange:last-child");
    if (!$("chat-input").value) $("chat-input").value = row.querySelector(".question").textContent;
    row.remove();
    if (!turns.length) $("chat-messages").innerHTML = welcomeHtml();
    $("logs-trace-info").textContent = "Đã dừng theo yêu cầu.";
    updateComposer();
    updateView();
    $("chat-input").focus();
  });

  const feedback = window.createFeedback({
    $, toast: showToast, getPersona: () => currentPersona,
    send(text) {
      if (activeStream) return;
      $("chat-input").value = text;
      submitQuestion();
    },
  });

  function submitQuestion() {
    if (activeStream || schema?.issue) return;
    const inp = $("chat-input");
    const msg = inp.value.trim();
    if (!msg) {
      inp.focus();
      showToast("Nhập câu hỏi hoặc chọn một gợi ý.");
      return;
    }
    const pendingKey = $("api-key-input").value.trim();
    const local = !SESSION_API_KEY;
    if (!local && pendingKey) {
      showToast("Bấm Dùng khóa để đổi khóa hoặc xóa nội dung khóa đang nhập.");
      shell.openSettings();
      $("api-key-input").focus();
      return;
    }
    if ([SESSION_API_KEY, pendingKey].some(key => key.length >= 8 && msg.includes(key))) {
      showToast("Hãy bỏ API key khỏi nội dung câu hỏi trước khi gửi.");
      return;
    }
    inp.value = "";
    sendChatMessage(msg, local);
  }
  $("chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    submitQuestion();
  });
  $("chat-input").addEventListener("input", updateComposer);
  $("chat-input").addEventListener("keydown", (e) => {
    // Vietnamese input methods use Enter to finish a word.
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      submitQuestion();
    } else if (e.key === "Tab" && !e.shiftKey && !e.target.value && suggestion) {
      e.preventDefault();
      fillSuggestion();
    }
  });
  function fillSuggestion() {
    $("chat-input").value = suggestion;
    $("chat-input").focus();
    updateComposer();
  }
  $("btn-fill").addEventListener("click", fillSuggestion);
  $("btn-samples").addEventListener("click", () => $("samples-dialog").showModal());

  // =========================================================================
  // TAB 2: DATABASE EXPLORER (ClickHouse ai_core / ai_mcp)
  // =========================================================================
  // The generic explorer must not fetch raw permissions, even if the catalog lists them.
  $("db-permission-link").addEventListener("click", () => openTab("permissions", "grants"));
  $("db-source-link").addEventListener("click", () => openTab("permissions", "source"));
  const permissionTable = (name) => /^(?:ai_core\.)?permission$/i.test(name);
  function beginDbRequest() {
    dbRequest?.abort();
    dbRequest = new AbortController();
    currentDbPayload = null;
    return dbRequest.signal;
  }
  async function readExplorer(url, signal) {
    const response = await fetch(url, { signal, cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  }
  async function loadDbTier(tier, refresh = false) {
    if (tier !== "ai_core" && tier !== "ai_mcp") return;
    const selected = refresh ? currentDbTable : null;
    const signal = beginDbRequest();
    currentDbTier = tier;
    currentDbTable = null;
    $("db-cur-title").textContent = "Chọn bảng";
    $("db-cur-meta").textContent = "ClickHouse";
    $("db-table-container").replaceChildren();
    $("db-permission-link").hidden = !schoolSource() || tier !== "ai_core";
    document.querySelectorAll(".db-tier-pills .pill-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tier === tier);
    });
    const listEl = $("db-table-list");
    listEl.innerHTML = `<div class="muted-note">Đang tải danh sách bảng (${escapeHtml(tier)})...</div>`;

    try {
      let items = [];
      if (tier === "ai_core") {
        const data = await readExplorer("/api/explorer/ai-core/tables", signal);
        items = (data.tables || []).filter((t) => !permissionTable(t.name))
          .map((t) => ({ name: t.name, count: t.row_count, note: t.note }));
      } else {
        const catalog = refresh || !bootstrapData ? await readExplorer("/api/bootstrap", signal) : bootstrapData;
        if (signal.aborted) return;
        const views = catalog.ai_mcp_views || [];
        if (refresh && bootstrapData) bootstrapData.ai_mcp_views = views;
        items = views.map((v) => ({ name: v, count: "view", note: `Xem theo quyền ${currentPersona}` }));
      }

      if (signal.aborted) return;
      listEl.innerHTML = items
        .map(
          (t) => `
          <button type="button" class="db-tbl-item" data-name="${escapeHtml(t.name)}" title="${escapeHtml(t.note || t.name)}">
            <span class="db-tbl-name">${escapeHtml(t.name)}</span>
            <span class="badge badge-slate">${escapeHtml(t.count)}</span>
          </button>`
        )
        .join("");

      listEl.querySelectorAll(".db-tbl-item").forEach((btn) => {
        btn.addEventListener("click", () => loadDbTable(btn.dataset.name));
      });
      if (items.length) {
        loadDbTable(items.find((item) => item.name === selected)?.name || items[0].name);
      } else {
        listEl.textContent = "Không có bảng hoặc view nào trong danh mục ClickHouse.";
      }
    } catch (err) {
      if (signal.aborted) return;
      listEl.innerHTML = `<div class="muted-note" style="color:var(--red);">Lỗi tải bảng: ${escapeHtml(err.message)}</div>`;
    }
  }

  function renderCurrentDbTable(filterKw = "") {
    const box = $("db-table-container");
    if (!currentDbPayload) return;
    const cols = currentDbPayload.columns || [];
    const allRows = currentDbPayload.rows || [];
    const kw = filterKw.trim().toLowerCase();
    const rows = kw
      ? allRows.filter((r) => JSON.stringify(r).toLowerCase().includes(kw))
      : allRows;

    if (!rows.length) {
      box.innerHTML = `<div class="muted-note" style="padding:18px;">0 dòng phù hợp (${currentDbTier === "ai_mcp" ? `vai trò ${escapeHtml(currentPersona)} không có dòng nào trong view này` : "bảng trống hoặc không khớp bộ lọc"}).</div>`;
      return;
    }

    const head = cols.map((c) => `<th>${escapeHtml(c)}</th>`).join("");
    const body = rows
      .map((r) => `<tr>${cols.map((c) => `<td>${escapeHtml(typeof r[c] === "object" && r[c] !== null ? JSON.stringify(r[c]) : r[c] ?? "")}</td>`).join("")}</tr>`)
      .join("");
    box.innerHTML = `<table class="data-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
  }

  async function loadDbTable(name) {
    if (currentDbTier === "ai_core" && permissionTable(name)) return openTab("permissions");
    const signal = beginDbRequest();
    currentDbTable = name;
    document.querySelectorAll(".db-tbl-item").forEach((b) => {
      b.classList.toggle("active", b.dataset.name === name);
    });
    $("db-cur-title").textContent = `${currentDbTier}.${name}`;
    $("db-cur-meta").textContent = "Đang truy vấn ClickHouse…";
    $("db-table-container").innerHTML = `<div class="muted-note" style="padding:18px;">Đang tải...</div>`;

    try {
      const url = currentDbTier === "ai_core"
        ? `/api/explorer/ai-core/${encodeURIComponent(name)}?limit=100`
        : `/api/explorer/ai-mcp/${encodeURIComponent(name)}?persona=${encodeURIComponent(currentPersona)}&limit=100`;
      const data = await readExplorer(url, signal);
      if (signal.aborted) return;
      currentDbPayload = data;
      $("db-cur-meta").textContent =
        `ClickHouse · ${(data.rows || []).length} / ${data.total_rows ?? (data.rows || []).length} dòng · ${(data.columns || []).length} cột · ${data.duration_ms ?? 0}ms` +
        (currentDbTier === "ai_mcp" ? ` · Vai trò: ${currentPersona}` : "");
      renderCurrentDbTable($("db-filter-input").value);
    } catch (err) {
      if (signal.aborted) return;
      $("db-cur-meta").textContent = "Không đọc được dữ liệu ClickHouse.";
      $("db-table-container").innerHTML = `<div class="muted-note" style="padding:18px;color:var(--red);">Lỗi: ${escapeHtml(err.message)}</div>`;
    }
  }

  document.querySelectorAll(".db-tier-pills .pill-btn").forEach((btn) => {
    btn.addEventListener("click", () => loadDbTier(btn.dataset.tier));
  });
  $("db-filter-input").addEventListener("input", (e) => renderCurrentDbTable(e.target.value));

  $("db-refresh").addEventListener("click", () => loadDbTier(currentDbTier, true));

  // =========================================================================
  // TAB 3: MCP TOOLS RUNNER & BUSINESS DEFINITIONS
  // =========================================================================
  const LAB_PRESETS = {
    describe_data: {},
    get_my_scope: {},
    find_entities: { queries: ["Văn An"], entity_type: "student" },
    query_data: {
      sql: "SELECT classroom_name, subject_name, student_name, gk, ck, term_avg FROM subject_scores WHERE term_id = 1 AND is_numeric = 1 ORDER BY ck DESC LIMIT 15",
      explanation: "Kiểm tra danh sách điểm cuối kỳ 1 theo phạm vi quyền hiện tại",
    },
    search_documents: { query: "thời hạn nộp đơn phúc khảo" },
    search_knowledge_rag: { query: "quy chế ngưỡng điểm đạt học lại", target_edu_level: "DH" },
  };

  $("lab-tool-select").addEventListener("change", (e) => {
    $("lab-tool-args").value = JSON.stringify(LAB_PRESETS[e.target.value] || {}, null, 2);
  });

  $("rls-example").addEventListener("click", () => {
    $("lab-tool-select").value = "query_data";
    $("lab-tool-args").value = JSON.stringify({
      sql: "SELECT subject_name, count() AS so_dong FROM subject_scores WHERE classroom_name = '10A2' AND term_id = 1 GROUP BY subject_name ORDER BY subject_name"
    }, null, 2);
    $("btn-run-lab-tool").click();
  });

  $("btn-run-lab-tool").addEventListener("click", async () => {
    const runPersona = currentPersona;
    $("rls-result").hidden = true;
    const toolName = $("lab-tool-select").value;
    let args = {};
    try {
      args = JSON.parse($("lab-tool-args").value || "{}");
    } catch (_) {
      showToast("JSON tham số không hợp lệ!");
      return;
    }

    $("lab-tool-output").textContent = "⏳ Đang gửi POST /mcp...";
    try {
      const res = await fetch("/api/lab/mcp-call", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          persona: currentPersona,
          tool_name: toolName,
          arguments: args,
          debug_inspector: true,
        }),
      }).then((r) => r.json());

      if (runPersona !== currentPersona || schema?.kind === "live") return;
      const summary = $("rls-result");
      const data = res.structured;
      if (res.is_error || data?.rows?.length && data.columns?.join() === "subject_name,so_dong") {
        summary.hidden = false;
        summary.dataset.error = String(Boolean(res.is_error));
        summary.textContent = res.is_error ? `HTTP ${res.http_status} · ${res.error_message}` :
          `ai_core.permission · ${data.cache_hit ? "Bộ nhớ đệm theo quyền" : "ClickHouse"} · ` +
          data.rows.map(r => `${r.subject_name} (${r.so_dong})`).join(" · ");
      }
      $("lab-tool-output").textContent = prettyJson(res.error_message || data || res);
      clearLogs();
      $("logs-trace-info").textContent = `Direct MCP Tool Test · ${toolName} · Vai trò: ${currentPersona}`;
      appendWireLog({
        stage: `Direct MCP Tool · ${toolName}`,
        direction: "Tool Tester → POST /mcp",
        protocol: "HTTP POST JSON-RPC 2.0",
        endpoint: "POST /mcp",
        status: res.is_error ? "BLOCKED" : "OK",
        http_status: res.http_status || 200,
        duration_ms: res.duration_ms || 0,
        summary: res.is_error ? `🛑 ${res.error_message}` : `✅ ${toolName} hoàn tất (${res.duration_ms}ms)`,
        request_headers: { "Content-Type": "application/json", "MCP-Protocol-Version": "2025-03-26", persona: currentPersona },
        request_body: { jsonrpc: "2.0", method: "tools/call", params: { name: toolName, arguments: args } },
        processing: [
          `Thực thi trực tiếp công cụ \`${toolName}\` bằng tài khoản \`${currentPersona}\`.`,
          res.is_error ? `Bị chặn ở ${res.blocked_stage}: ${res.error_message}` : "Máy chủ MCP đã trả kết quả.",
        ],
        response_headers: { "Content-Type": "application/json" },
        response_body: res.structured || { error: res.error_message, trace: res.middleware_trace },
      });
    } catch (err) {
      $("lab-tool-output").textContent = "Lỗi: " + err.message;
    }
  });

  function renderToolsAndBizDefs() {
    if (!bootstrapData) return;
    renderBusinessGuide(bootstrapData.business_definitions || {}, escapeHtml);
    renderMcpGuide(bootstrapData.mcp_tools_spec || [], escapeHtml);
  }

  // =========================================================================
  // BOOTSTRAP APP
  // =========================================================================
  async function init() {
    updateApiKeyUi();
    try {
      const response = await fetch("/api/bootstrap");
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      bootstrapData = await response.json();
      const sel = $("persona-select");
      sel.innerHTML = (bootstrapData.personas || [])
        .map((p) => `<option value="${escapeHtml(p.username)}">${escapeHtml(p.full_name)} — ${escapeHtml(p.role_label)}</option>`)
        .join("");
      if (!bootstrapData.personas.length) throw new Error("Chưa có tài khoản hoạt động.");
      if (!bootstrapData.personas.some(p => p.username === currentPersona)) {
        currentPersona = bootstrapData.personas[0].username;
        invalidateSchema("Vai trò đã thay đổi. Hãy kết nối lại MCP.");
        startSession();
      }
      sel.value = currentPersona;
      document.dispatchEvent(new CustomEvent("mcp-persona-ready"));
      renderPersonaBanner();
      renderToolsAndBizDefs();
      loadHistory();
      if (location.hash === "#rls" && schema?.kind !== "live") {
        if (!shell.debug) shell.setDebug(true, false);
        document.querySelector('[data-tab="tools"]').click();
        $("rls-example").click();
      }
    } catch (err) {
      $("engine-status-text").textContent = "Không tải được dữ liệu MCP · " + err.message;
      $("profile-name").textContent = "Chưa kết nối";
      const failure = "Không kết nối được máy chủ dữ liệu. Tải lại trang để thử lại.";
      shell.warn(failure);
      if (!currentPersona) permissions.unavailable(failure);
      const intro = document.querySelector(".introText");
      if (intro) intro.textContent = failure;
      $("persona-summary").textContent = "Vui lòng kiểm tra kết nối máy chủ ClickHouse rồi tải lại trang.";
    }
  }

  init();
})();
