"use strict";
/* The full-page chat on its own port. It has the look of the console without the technical tools. */
(() => {
  const $ = (id) => document.getElementById(id);
  const API = "/api/assistant/chat";
  const SAMPLES = [
    "Có bao nhiêu học sinh?",
    "Lớp nào có điểm cuối kỳ thấp nhất?",
    "Thời hạn nộp đơn phúc khảo?",
    "Điểm trung bình cuối kỳ của từng lớp?",
    "Môn nào có nhiều điểm cuối kỳ dưới 5 nhất?",
  ];
  let drawers = 0;
  let user, session, turns = [], running = null, pinned = true, suggestion = "", filled = "", guessing = null;
  const log = $("chat-messages");
  const input = $("chat-input");
  const shell = window.createShell({ onNew: start, onOpen: open, onDebug() {}, chatUrl: API + "/" });
  const { el, icon } = shell;

  function updateView() {
    const empty = !log.querySelector(".exchange");
    $("chat-editor").classList.toggle("welcome", empty);
    if (empty) {
      pinned = true;
      $("to-bottom").hidden = true;
    }
    shell.setCalm(!empty);
  }
  function updateComposer() {
    const busy = !!running;
    // The AI guesses the next message. The samples stand in before the first answer and when there is no AI.
    const next = turns.at(-1)?.next;
    suggestion = busy ? "" : next ?? (guessing === turns.at(-1) && guessing ? ""
      : SAMPLES.find((text) => !turns.some((turn) => turn.question === text)) || "");
    input.disabled = !user;
    input.placeholder = busy ? "Đang trả lời…" : suggestion || (turns.length ? "Hỏi tiếp…" : "Nhập câu hỏi của bạn…");
    $("btn-send").hidden = busy;
    $("btn-stop").hidden = !busy;
    $("btn-send").disabled = !user || !input.value.trim();
    $("btn-fill").hidden = !suggestion || !!input.value;
    $("btn-samples").disabled = busy;
  }
  function welcome() {
    const box = el("div", "intro");
    const title = el("h1");
    title.append(el("span", "introTitle", "Học vụ"), el("span", "introAsk", "Bạn muốn biết gì?"));
    box.append(title, el("p", "introText", user ? `${user.name}, ${user.role}` : ""));
    log.replaceChildren(box);
  }

  // Leaving an answer unfinished drops it.
  function cancel() {
    running?.abort();
    running = null;
    shell.setBusy(false);
  }
  function start() {
    cancel();
    session = "web_" + Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, "0")).join("");
    turns = [];
    input.value = "";
    welcome();
    shell.setActive("");
    updateView();
    updateComposer();
    if (user) input.focus({ preventScroll: true });
  }
  function open(thread) {
    start();
    session = thread.id;
    turns = thread.turns.slice();
    for (const turn of turns) {
      const view = exchange(turn.question);
      turn.steps?.forEach(view.step);
      view.settle(turn.ms);
      view.answer(turn.answer);
      // Older saved answers may still hold the model's own check totals.
      const lists = turn.tables.filter((table) => table.rows.length > 1);
      (lists.length ? lists : turn.tables).forEach(view.table);
      view.finish(turn === turns.at(-1) ? turn.choices : []);
    }
    shell.setActive(thread.id);
    updateView();
    updateComposer();
    log.scrollTop = log.scrollHeight;
  }

  function resultTable({ columns, rows, scores = [] }, alone) {
    const numeric = columns.map((_, i) => rows.some((row) => /\d/.test(row[i])) && rows.every((row) => /^(—|-?\d+(,\d+)?%?)$/.test(row[i])));
    return window.createChatTable({
      title: "Kết quả truy vấn", engine: "", open: alone, count: rows.length,
      columns: columns.map((name, i) => ({ name, numeric: numeric[i] })),
      rows: rows.map((row) => row.map((text, i) => {
        const score = Number(text.replace(",", "."));
        return scores.includes(i) && numeric[i] && score >= 0 && score <= 10
          ? { text, percent: score * 10, low: score < 5 } : { text };
      })),
    }, shell);
  }

  // The steps behind an answer, folded once it is done. Same look as the console.
  function thoughts() {
    const box = el("div", "thoughts live");
    const toggle = el("button");
    const title = el("span", "thoughtsTitle", "Các bước xử lý");
    const drawer = el("div", "stepDrawer");
    const list = el("ol", "stepList");
    const items = new Map();
    box.hidden = true;
    toggle.type = "button";
    list.setAttribute("aria-label", "Các bước xử lý");
    drawer.id = `steps-${++drawers}`;
    toggle.setAttribute("aria-controls", drawer.id);
    toggle.append(title, icon("chevron-down"));
    drawer.append(list);
    box.append(toggle, drawer);
    const show = (on) => {
      box.classList.toggle("open", on);
      toggle.setAttribute("aria-expanded", String(on));
      drawer.inert = !on;
    };
    toggle.addEventListener("click", () => show(!box.classList.contains("open")));
    show(true);
    return {
      box,
      step({ id, state, text }) {
        // "model" only announces what comes next. The step itself follows under its own id.
        if (id === "model") return;
        let item = items.get(id);
        if (!item) {
          item = el("li");
          items.set(id, item);
          list.append(item);
        }
        const stopped = state === "error";
        item.className = state === "running" ? "run" : stopped ? "stop" : "";
        const mark = el("span", "stepIcon");
        mark.append(icon(stopped ? "ban" : id === "finish" ? "pen-line" : id === "ingress" ? "shield-check"
          : id.startsWith("mcp_") ? "database" : "text-search"));
        const words = el("div");
        words.append(el("span", "stepText", text));
        if (stopped) words.append(el("small", "stepStatus", "Gặp lỗi"));
        item.replaceChildren(mark, words);
        box.hidden = false;
      },
      settle(ms, failed) {
        if (!box.classList.contains("live")) return;
        box.classList.remove("live");
        list.querySelectorAll(".run").forEach((item) => { item.className = failed ? "stop" : ""; });
        title.textContent = failed ? "Đã dừng" : "Đã xử lý";
        if (ms > 0) title.textContent += `${failed ? " sau" : " trong"} ${(ms / 1000).toLocaleString("vi-VN", { maximumFractionDigits: 1 })} giây`;
        show(false);
      },
    };
  }

  function exchange(question) {
    log.querySelector(".intro")?.remove();
    log.querySelectorAll(".answer-choices").forEach((box) => box.remove());
    const row = el("div", "exchange");
    const reply = el("div", "reply");
    const wait = el("div", "thinkLine", "Đang xem câu hỏi");
    wait.setAttribute("role", "status");
    const text = el("div", "answerText msg-answer");
    const tables = el("div", "msg-table-slot");
    const steps = thoughts();
    reply.append(el("strong", "", "LMS AI"), wait, steps.box, text, tables);
    row.append(el("div", "question", question), reply);
    log.append(row);
    updateView();
    let source = "";
    return {
      row,
      status(label) { if (label) wait.textContent = label; },
      step: steps.step,
      settle: steps.settle,
      answer(more) {
        source += more;
        text.innerHTML = window.markdown.formatSimpleMarkdown(source);
        wait.hidden = !!source;
      },
      table(data) {
        tables.append(resultTable(data, !tables.children.length));
      },
      finish(choices) {
        wait.remove();
        if (choices.length) {
          const box = el("div", "answer-choices");
          for (const choice of choices) {
            const button = el("button", "q-chip", choice);
            button.addEventListener("click", () => ask(choice, true));
            box.append(button);
          }
          reply.append(box);
        }
        // Browsers offer the clipboard on secure pages only.
        if (!source || !navigator.clipboard) return;
        const copy = el("button");
        const label = (name, words) => copy.replaceChildren(icon(name), words);
        label("copy", "Sao chép");
        copy.addEventListener("click", async () => {
          try {
            await navigator.clipboard.writeText(source.replaceAll("**", ""));
            label("check", "Đã sao chép");
          } catch { label("copy", "Không sao chép được"); }
          setTimeout(() => label("copy", "Sao chép"), 1500);
        });
        const actions = el("div", "answerActions");
        actions.append(copy);
        reply.append(actions);
      },
      fail(message, ms) {
        wait.remove();
        steps.settle(ms, true);
        text.textContent = message;
        text.setAttribute("role", "alert");
        reply.classList.add("failed");
      },
    };
  }

  function follow(row) {
    if (!pinned) return;
    // A long answer is read from its first line, so never scroll past that.
    const top = row.getBoundingClientRect().top - log.getBoundingClientRect().top + log.scrollTop - 12;
    log.scrollTop = Math.min(log.scrollHeight, top);
  }

  async function* events(response) {
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return;
      buffer += value;
      let end;
      while ((end = buffer.indexOf("\n\n")) >= 0) {
        const [kind, data] = buffer.slice(0, end).split("\n");
        buffer = buffer.slice(end + 2);
        yield [kind.slice(7), JSON.parse(data.slice(6))];
      }
    }
  }

  // Runs after the answer is on screen, so nobody waits for it.
  async function guess(id, turn) {
    guessing = turn;
    updateComposer();
    try {
      const response = await fetch("/api/assistant/next", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: id, picked: turns.filter((t) => t.picked).map((t) => t.question).slice(-40) }),
      });
      turn.next = response.ok ? (await response.json()).text : "";
    } catch { turn.next = ""; }
    if (guessing === turn) guessing = null;
    const thread = shell.find(id);
    if (thread) shell.save(thread);
    updateComposer();
  }

  async function ask(question, picked = question === filled) {
    question = question.trim();
    if (running || !user || !question) return;
    const controller = running = new AbortController();
    const id = session;
    const turn = { question, picked, answer: "", tables: [], choices: [], steps: [] };
    const began = performance.now();
    filled = "";
    // A question that failed is not part of the chat.
    log.querySelectorAll(".exchange:has(.failed)").forEach((row) => row.remove());
    pinned = true;
    input.value = "";
    shell.setBusy(true);
    updateComposer();
    const view = exchange(question);
    follow(view.row);
    let problem = "Chưa kết nối được với máy chủ. Bạn thử gửi lại nhé.";
    let finished = false;
    try {
      const response = await fetch(API, {
        method: "POST",
        signal: controller.signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: id, message: question, stream: true }),
      });
      if ([401, 403].includes(response.status)) problem = "Bạn cần đăng nhập lại hoặc kiểm tra quyền.";
      if (response.status === 429) problem = (await response.json()).detail;
      if (!response.ok) throw new Error();
      for await (const [kind, data] of events(response)) {
        if (controller.signal.aborted) return;
        if (kind === "status") view.status(data.text);
        else if (kind === "step") {
          view.step(data);
          const saved = turn.steps.find((step) => step.id === data.id);
          if (saved) Object.assign(saved, data);
          else if (data.id !== "model") turn.steps.push(data);
        } else if (kind === "delta") view.answer(data.text), turn.answer += data.text;
        else if (kind === "table") view.table(data), turn.tables.push(data);
        else if (kind === "choices") turn.choices = data.items;
        else if (kind === "error") { problem = data.message; break; }
        else if (kind === "done") { finished = true; showUsage(data.usage); break; }
        follow(view.row);
      }
      if (!finished) throw new Error();
      turn.ms = performance.now() - began;
      view.settle(turn.ms);
      view.finish(turn.choices);
      turns.push(turn);
      shell.save({
        id, owner: "chat:" + user.context, updated: Date.now(), turns: turns.slice(),
        title: shell.find(id)?.title || question.replace(/\s+/g, " ").slice(0, 120),
      });
      shell.setActive(id);
      guess(id, turn);
    } catch {
      if (controller.signal.aborted) return;
      view.fail(problem, performance.now() - began);
      input.value ||= question;
    } finally {
      controller.abort();
      if (running === controller) {
        cancel();
        updateComposer();
        follow(view.row);
        input.focus({ preventScroll: true });
      }
    }
  }

  // Stopping gives the question back, so it can be changed and sent again.
  $("btn-stop").addEventListener("click", () => {
    if (!running) return;
    const row = log.querySelector(".exchange:last-child");
    input.value ||= row.querySelector(".question").textContent;
    cancel();
    row.remove();
    if (!turns.length) welcome();
    updateView();
    updateComposer();
    input.focus();
  });
  function fill(text) {
    $("samples-dialog").close();
    input.value = filled = text;
    input.focus();
    updateComposer();
  }
  function samples(list) {
    return list.map((text) => {
      const button = el("button", "", text);
      button.addEventListener("click", () => fill(text));
      return button;
    });
  }
  $("quick-prompts").append(...samples(SAMPLES.slice(0, 3)));
  $("samples-list").append(...samples(SAMPLES));
  $("btn-samples").addEventListener("click", () => $("samples-dialog").showModal());
  $("btn-fill").addEventListener("click", () => fill(suggestion));
  $("chat-form").addEventListener("submit", (event) => { event.preventDefault(); ask(input.value); });
  input.addEventListener("input", updateComposer);
  input.addEventListener("keydown", (event) => {
    // Vietnamese input methods use Enter to finish a word.
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      ask(input.value);
    } else if (event.key === "Tab" && !event.shiftKey && !input.value && suggestion) {
      event.preventDefault();
      fill(suggestion);
    }
  });
  log.addEventListener("scroll", () => {
    pinned = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
    $("to-bottom").hidden = pinned;
  });
  $("to-bottom").addEventListener("click", () => { log.scrollTop = log.scrollHeight; });

  // ---------------------------------------------------------------- accounts
  const initials = (name) => name.replace(/\(.*\)/, "").trim().split(/\s+/).slice(-2).map((word) => word[0]).join("").toUpperCase();
  const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const CHECKS = [
    "Đang xác minh thông tin người dùng", "Đang đối chiếu phiên người dùng", "Đang đọc bảng phân quyền",
    "Đang khoanh vùng dữ liệu được xem", "Đang cài đặt môi trường cho bạn", "Chờ một chút",
  ];

  function showUsage(usage) {
    const share = usage ? Math.round((usage.left / usage.limit) * 100) : 100;
    const ring = $("usage-ring");
    ring.style.strokeDasharray = `${share} 100`;
    ring.style.visibility = share ? "" : "hidden";
    $("btn-usage").classList.toggle("low", share <= 20);
    const short = usage ? `Lượt hỏi hôm nay · còn ${share}%` : "Không giới hạn lượt hỏi";
    $("btn-usage").setAttribute("aria-label", short);
    $("usage-tip").textContent = short;
    const row = (name, value) => {
      const line = el("p");
      line.append(el("span", "", name), el("span", "", value));
      return line;
    };
    $("usage-box").replaceChildren(el("h4", "", "Lượt hỏi"), ...(usage
      ? [row("Hôm nay", `Còn ${share}%`), row("Số câu", `${usage.left}/${usage.limit}`), row("Làm mới", "0 giờ")]
      : [row("Hôm nay", "Không giới hạn")]));
  }
  function openUsage(open) {
    $("usage-box").hidden = !open;
    $("btn-usage").setAttribute("aria-expanded", String(open));
  }
  $("btn-usage").addEventListener("click", () => openUsage($("usage-box").hidden));
  document.addEventListener("pointerdown", (event) => { if (!event.target.closest(".usage")) openUsage(false); });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || $("usage-box").hidden) return;
    event.stopPropagation(); // On a phone Escape would also close the sidebar.
    openUsage(false);
    $("btn-usage").focus();
  });

  // Uneven on purpose. Equal steps look like a slideshow.
  const PACE = [1100, 950, 1050, 950, 1150, 900];

  async function enter(person) {
    user = person;
    showUsage(person.usage);
    $("profile-name").textContent = person.name;
    $("profile-role").textContent = $("profile-role").title = person.role;
    $("profile-avatar").textContent = initials(person.name);
    $("btn-account").disabled = !person.can_switch;
    start();
    const last = await shell.setOwner("chat:" + person.context);
    if (last && !running && !turns.length) open(last);
  }

  // The server checks the token, the permission table and the row policies while the lines run.
  async function switchTo(person) {
    $("account-dialog").close();
    if (person.context === user?.context) return;
    cancel();
    const screen = $("switching"), words = $("switch-text");
    words.replaceChildren();
    screen.className = "switching";
    screen.hidden = false;
    document.querySelectorAll("#rail, #chat-pane").forEach((part) => { part.inert = true; });
    // One line at a time: the old one fades before the next one shows.
    const show = (text) => {
      for (const old of words.children) {
        old.className = "off";
        setTimeout(() => old.remove(), 350);
      }
      words.append(el("span", "", text));
      $("switch-line").textContent = text;
    };
    let result, problem = "Chưa chuyển được tài khoản. Bạn thử lại nhé.";
    const work = fetch("/api/assistant/account", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ username: person.context }),
      signal: AbortSignal.timeout(30000),
    }).then(async (response) => {
      const data = await response.json();
      if (response.ok) result = data;
      else if (typeof data.detail === "string") problem = data.detail;
    }).catch(() => {});
    for (const [at, text] of CHECKS.entries()) {
      show(text);
      await pause(PACE[at]);
    }
    await work;
    screen.classList.add(result ? "ready" : "failed");
    show(result ? `Sẵn sàng. Bạn đang xem ${result.reach}` : problem);
    if (result) await enter(result);
    await pause(result ? 1300 : 2400);
    screen.classList.add("leave");
    await pause(600);
    screen.hidden = true;
    document.querySelectorAll("#rail, #chat-pane").forEach((part) => { part.inert = false; });
    updateComposer();
    // Other tabs would keep showing the previous account.
    if (result) try { localStorage.setItem("lms.account", String(Date.now())); } catch { /* Not shared. */ }
  }
  window.addEventListener("storage", (event) => { if (event.key === "lms.account") location.reload(); });

  async function pickAccount() {
    let data;
    try {
      const response = await fetch("/api/assistant/accounts");
      if (!response.ok) throw new Error();
      data = await response.json();
    } catch { shell.warn("Chưa tải được danh sách tài khoản."); return; }
    $("account-list").replaceChildren(...data.items.map((person) => {
      const button = el("button", "accountRow");
      const words = el("span", "profileDetails");
      words.append(el("strong", "", person.name), el("span", "", person.role));
      button.append(el("span", "profileAvatar", initials(person.name)), words);
      if (person.context === data.current) {
        button.setAttribute("aria-current", "true");
        button.append(icon("check"));
      }
      button.addEventListener("click", () => switchTo(person));
      return button;
    }));
    if (!$("account-dialog").open) $("account-dialog").showModal();
  }
  $("btn-account").addEventListener("click", pickAccount);

  start();
  fetch("/api/assistant/me").then(async (response) => {
    if (response.status === 401) {  // The chosen account expired or was closed.
      $("profile-name").textContent = "Chọn tài khoản";
      $("btn-account").disabled = false;
      await pickAccount();
      return;
    }
    if (!response.ok) throw new Error();
    await enter(await response.json());
  }).catch(() => {
    $("profile-name").textContent = "Chưa kết nối được";
    shell.warn("Chưa mở được trợ lý. Bạn thử tải lại trang nhé.");
  });
})();
