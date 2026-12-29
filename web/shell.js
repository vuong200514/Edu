"use strict";
/* The frame around the chat: sidebar with saved chats, themes, settings and the debug switch. */
window.createShell = ({ onNew, onOpen, onDebug, chatUrl = "/api/chat/" }) => {
  const $ = (id) => document.getElementById(id);
  const root = document.body;
  const narrow = matchMedia("(max-width: 900px)");
  const scenes = [
    { id: "paper", name: "Tối giản", light: true },
    { id: "brutal", name: "Neubrutalism", light: true },
    { id: "day", name: "Ban ngày", light: true },
    { id: "night", name: "Ban đêm", light: false },
  ];

  // The page still works when the browser blocks storage.
  function remember(key, value, store = "localStorage") {
    try { window[store].setItem(key, value); } catch { /* Not remembered. */ }
  }
  function recall(key, store = "localStorage") {
    try { return window[store].getItem(key); } catch { return null; }
  }
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    if (tag === "button") node.type = "button";
    return node;
  }
  function icon(name) {
    const holder = document.createElement("template");
    holder.innerHTML = `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
    return holder.content.firstChild;
  }

  // ---------------------------------------------------------------- themes
  const paint = window.createBackdrop($("backdrop"));
  const view = { scene: scenes[0].id, calm: false };
  function setView(change) {
    Object.assign(view, change);
    paint({ ...view });
  }
  function setScene(id) {
    const scene = scenes.find((s) => s.id === id) || scenes[0];
    root.dataset.scene = scene.id;
    root.dataset.theme = scene.light ? "light" : "dark";
    document.querySelectorAll(".thumb").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.id === scene.id)));
    setView({ scene: scene.id });
  }
  for (const picker of document.querySelectorAll("[data-scene-picker]")) {
    for (const scene of scenes) {
      const button = el("button", "thumb " + scene.id);
      button.dataset.id = scene.id;
      button.title = scene.name;
      button.setAttribute("aria-label", "Giao diện " + scene.name.toLowerCase());
      button.append(el("span", "", scene.name));
      button.addEventListener("click", () => { remember("lms.scene", scene.id); setScene(scene.id); });
      picker.append(button);
    }
  }

  // ---------------------------------------------------------------- dialogs
  for (const button of document.querySelectorAll("[data-close-dialog]")) {
    button.addEventListener("click", () => button.closest("dialog").close());
  }
  for (const button of document.querySelectorAll("[data-open-settings]")) {
    button.addEventListener("click", openSettings);
  }
  for (const dialog of document.querySelectorAll("dialog")) {
    dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
  }
  function openSettings() {
    if (!$("settings-dialog").open) $("settings-dialog").showModal();
  }

  // ---------------------------------------------------------------- sidebar
  function setRail(open) {
    root.classList.toggle("withRail", open);
    $("chat-pane").inert = open && narrow.matches;
    if (open && narrow.matches) $("rail").focus();
  }
  const closeOnPhone = () => { if (narrow.matches) setRail(false); };
  $("rail-open").addEventListener("click", () => setRail(true));
  $("rail-close").addEventListener("click", () => { setRail(false); $("rail-open").focus(); });
  $("rail-shade").addEventListener("click", () => setRail(false));
  narrow.addEventListener("change", () => setRail(!narrow.matches));
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && narrow.matches && !document.querySelector("dialog[open]")) setRail(false);
  });
  $("rail").addEventListener("click", (event) => {
    if (event.target.closest(".tab-btn, .workspace-nav a")) closeOnPhone();
  });
  for (const id of ["btn-new-session", "btn-new-compact"]) {
    $(id).addEventListener("click", () => { closeOnPhone(); onNew(); });
  }

  // ---------------------------------------------------------------- debug
  let debug = !!$("btn-debug") && recall("lms.debug") === "1";
  function setDebug(on, keep = true) {
    debug = on;
    if (keep) remember("lms.debug", on ? "1" : "0");
    root.classList.toggle("debug", on);
    $("btn-debug").setAttribute("aria-pressed", String(on));
    onDebug(on);
  }
  $("btn-debug")?.addEventListener("click", () => setDebug(!debug));

  // ---------------------------------------------------------------- saved chats, only in this browser
  let connection;
  function database() {
    return (connection ??= new Promise((resolve, reject) => {
      const request = indexedDB.open("chat-mcp-history", 1);
      request.onupgradeneeded = () => request.result.createObjectStore("threads", { keyPath: "id" }).createIndex("owner", "owner");
      request.onerror = () => reject(request.error);
      request.onsuccess = () => resolve(request.result);
    }));
  }
  async function transact(mode, run) {
    const db = await database();
    return new Promise((resolve, reject) => {
      const tx = db.transaction("threads", mode);
      const request = run(tx.objectStore("threads"));
      tx.oncomplete = () => resolve(request.result);
      tx.onabort = tx.onerror = () => reject(tx.error);
    });
  }

  let owner = "", threads = [], active = "", busy = false, notice = "";
  function warn(text) {
    notice = text;
    $("rail-warning").textContent = text;
    $("rail-warning").hidden = !text;
  }
  function group(time) {
    const day = new Date();
    day.setHours(0, 0, 0, 0);
    if (time >= day.getTime()) return "Hôm nay";
    day.setDate(day.getDate() - 1);
    if (time >= day.getTime()) return "Hôm qua";
    day.setDate(day.getDate() - 6);
    return time >= day.getTime() ? "7 ngày qua" : "Trước đó";
  }
  function when(time) {
    const date = new Date(time);
    return ["Hôm nay", "Hôm qua"].includes(group(time))
      ? date.toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" })
      : date.toLocaleDateString("vi-VN", { day: "numeric", month: "numeric" });
  }

  function renderThreads() {
    const query = $("thread-search").value.trim().toLocaleLowerCase("vi");
    const shown = threads.filter((t) => !query || [t.title, ...t.turns.flatMap((turn) => [turn.question, turn.answer])]
      .some((text) => String(text || "").toLocaleLowerCase("vi").includes(query)));
    const nodes = [];
    let last = "";
    for (const thread of shown) {
      if (group(thread.updated) !== last) nodes.push(el("div", "threadGroup", last = group(thread.updated)));
      const row = el("div", "threadRow" + (thread.id === active ? " selected" : ""));
      const title = el("button", "threadTitle");
      title.title = thread.title;
      title.disabled = busy;
      if (thread.id === active) title.setAttribute("aria-current", "page");
      title.append(el("span", "", thread.title), el("time", "", when(thread.updated)));
      title.addEventListener("click", () => { closeOnPhone(); onOpen(thread); });
      const more = el("button", "threadMore");
      more.disabled = busy;
      more.setAttribute("aria-label", "Tùy chọn " + thread.title);
      more.append(icon("ellipsis"));
      more.addEventListener("click", () => manage(thread));
      row.append(title, more);
      nodes.push(row);
    }
    if (!nodes.length) nodes.push(el("div", "emptyThreads", query ? "Không tìm thấy cuộc trò chuyện." : "Các câu bạn hỏi sẽ được lưu ở đây, chỉ trên trình duyệt này."));
    $("thread-list").replaceChildren(...nodes);
    $("thread-heading").textContent = threads.find((t) => t.id === active)?.title || "";
  }
  $("thread-search").addEventListener("input", renderThreads);

  async function save(thread) {
    if (thread.owner === owner) {
      threads = [thread, ...threads.filter((t) => t.id !== thread.id)].sort((a, b) => b.updated - a.updated);
      renderThreads();
    }
    try { await transact("readwrite", (store) => store.put(thread)); }
    catch { warn("Không lưu được cuộc trò chuyện trên trình duyệt này."); }
  }
  async function remove(thread) {
    try { await transact("readwrite", (store) => store.delete(thread.id)); }
    catch { warn("Không xóa được cuộc trò chuyện."); return; }
    threads = threads.filter((t) => t.id !== thread.id);
    if (active === thread.id) onNew();
    renderThreads();
    // The server also keeps the words of this chat to answer follow-ups.
    fetch(chatUrl + encodeURIComponent(thread.id), { method: "DELETE" })
      .then((r) => { if (!r.ok) throw new Error(); })
      .catch(() => warn("Đã xóa trên trình duyệt, nhưng máy chủ chưa xóa được bản của nó."));
  }

  function manage(thread) {
    const dialog = $("thread-dialog");
    function frame(heading, ...content) {
      const head = el("div", "railHead", heading);
      const close = el("button");
      close.setAttribute("aria-label", "Đóng");
      close.append(icon("x"));
      close.addEventListener("click", () => dialog.close());
      head.append(close);
      dialog.replaceChildren(head, ...content);
    }
    function form(label, className, run, ...fields) {
      const box = el("form");
      const cancel = el("button", "", "Hủy");
      cancel.addEventListener("click", () => dialog.close());
      const submit = el("button", className, label);
      submit.type = "submit";
      const buttons = el("div", "dialogButtons");
      buttons.append(cancel, submit);
      box.append(...fields, buttons);
      box.addEventListener("submit", (event) => {
        event.preventDefault();
        if (run() !== false) dialog.close();
      });
      return box;
    }
    const edit = el("button", "", "Đổi tên");
    edit.prepend(icon("pencil"));
    edit.addEventListener("click", () => {
      const input = el("input");
      input.value = thread.title;
      input.maxLength = 120;
      input.setAttribute("aria-label", "Tên cuộc trò chuyện");
      frame("Đổi tên", form("Lưu", "confirm", () => {
        if (!input.value.trim()) return false;
        // Chats finished meanwhile must not be lost.
        const latest = threads.find((t) => t.id === thread.id) || thread;
        save({ ...latest, title: input.value.trim() });
      }, input));
      input.select();
    });
    const erase = el("button", "danger", "Xóa");
    erase.prepend(icon("trash-2"));
    erase.addEventListener("click", () => {
      frame("Xóa cuộc trò chuyện?", el("div", "dialogTitle", thread.title), form("Xóa vĩnh viễn", "danger", () => { remove(thread); }));
    });
    frame("Tùy chọn", el("div", "dialogTitle", thread.title), edit, erase);
    dialog.showModal();
  }

  // Each role sees only its own chats. Resolves to the chat that was open before a reload.
  async function setOwner(next) {
    if (next === owner) return null;
    owner = next;
    threads = [];
    renderThreads();
    if (!next) return null;
    let list = [];
    try { list = await transact("readonly", (store) => store.index("owner").getAll(next)); }
    catch { warn("Không đọc được lịch sử trên trình duyệt này."); }
    if (owner !== next) return null;
    const known = new Set(threads.map((t) => t.id));
    threads = [...threads, ...list.filter((t) => !known.has(t.id))].sort((a, b) => b.updated - a.updated);
    renderThreads();
    return threads.find((t) => t.id === recall("lms.open." + next, "sessionStorage")) || null;
  }
  function setActive(id) {
    active = id;
    if (owner) remember("lms.open." + owner, id, "sessionStorage");
    renderThreads();
  }

  setRail(!narrow.matches);
  root.classList.toggle("debug", debug);
  $("btn-debug")?.setAttribute("aria-pressed", String(debug));
  setScene(recall("lms.scene"));
  renderThreads();

  return {
    icon, el, warn, openSettings, setDebug, setOwner, setActive, save,
    get debug() { return debug; },
    get notice() { return notice; },
    find: (id) => threads.find((t) => t.id === id),
    setBusy(on) { busy = on; renderThreads(); },
    setCalm(calm) { setView({ calm }); },
  };
};
