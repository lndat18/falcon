// Bảng lệnh (Ctrl/Cmd+K, "/"), bảng phím tắt ("?") và phím tắt duyệt email (j/k/u/Esc).
(() => {
  const palette = document.getElementById("palette");
  const shortcuts = document.getElementById("shortcuts");
  const input = document.getElementById("palette-input");
  const list = document.getElementById("palette-list");
  if (!palette || !shortcuts || !input || !list) return;

  const isDetail = document.body.classList.contains("fill");
  let openModal = null;
  let lastFocus = null;
  let items = [];
  let active = 0;
  let codes = null; // null: chưa tải; [] sau khi tải
  let codesState = "idle"; // idle | loading | error

  const isTyping = (el) =>
    !!el && (el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName));

  // ---- Modal dùng chung: focus trap + trả focus ----
  function show(modal, focusEl) {
    lastFocus = document.activeElement;
    openModal = modal;
    modal.hidden = false;
    focusEl.focus();
  }
  function close() {
    if (!openModal) return;
    openModal.hidden = true;
    openModal = null;
    if (lastFocus && lastFocus.isConnected) lastFocus.focus();
  }
  function trapTab(e) {
    const focusable = [...openModal.querySelectorAll("input, button, [tabindex='0']")]
      .filter((el) => !el.disabled);
    if (!focusable.length) { e.preventDefault(); return; }
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    const cur = document.activeElement;
    if (!openModal.contains(cur) || (e.shiftKey && cur === first) || (!e.shiftKey && cur === last)) {
      e.preventDefault();
      (e.shiftKey ? last : first).focus();
    }
  }
  for (const overlay of [palette, shortcuts]) {
    overlay.addEventListener("mousedown", (e) => { if (e.target === overlay) close(); });
  }
  shortcuts.querySelector("[data-close]").addEventListener("click", close);

  // ---- Tìm mờ: chuỗi con xếp trên, rồi dãy con rải rác; null nếu không khớp ----
  function fuzzy(query, text) {
    const q = query.toLowerCase();
    const t = text.toLowerCase();
    if (!q) return { score: 0, spans: [] };
    const at = t.indexOf(q);
    if (at >= 0) return { score: 1000 - at - t.length / 100, spans: [[at, at + q.length]] };
    const spans = [];
    let pos = 0;
    let gaps = 0;
    for (const ch of q) {
      const found = t.indexOf(ch, pos);
      if (found < 0) return null;
      if (found > pos) gaps += found - pos;
      const prev = spans[spans.length - 1];
      if (prev && prev[1] === found) prev[1] = found + 1;
      else spans.push([found, found + 1]);
      pos = found + 1;
    }
    return { score: 500 - gaps - spans.length * 5, spans };
  }
  function highlight(el, text, spans) {
    let cursor = 0;
    for (const [a, b] of spans) {
      el.append(text.slice(cursor, a));
      const mark = document.createElement("mark");
      mark.textContent = text.slice(a, b);
      el.append(mark);
      cursor = b;
    }
    el.append(text.slice(cursor));
  }

  // ---- Mục của bảng lệnh ----
  function pageActions() {
    const out = [{ label: "Tất cả shipment", hint: "Danh sách lô", run: () => { location.href = "/"; } }];
    if (!isDetail) return out;
    const markAll = document.getElementById("mark-all");
    if (markAll && !markAll.hidden) {
      out.push({ label: "Đánh dấu tất cả đã đọc", hint: "Lô này", run: () => markAll.requestSubmit() });
    }
    for (const btn of document.querySelectorAll(".channel-btn")) {
      if (btn.disabled) continue;
      const label = `Nhóm: ${btn.textContent.replace(/\s+/g, " ").trim()}`;
      out.push({
        label,
        hint: "Lọc email",
        run: () => { if (!btn.classList.contains("active")) btn.click(); },
      });
    }
    return out;
  }
  function codeItems() {
    if (codesState === "loading") return [{ label: "Đang tải danh sách lô…", disabled: true }];
    if (codesState === "error") return [{ label: "Không tải được danh sách lô", disabled: true }];
    return (codes ?? []).map((c) => ({
      label: c.code,
      hint: c.unread_count ? `${c.unread_count} chưa đọc · ${c.email_count} email` : `${c.email_count} email`,
      run: () => { location.href = `/shipments/${encodeURIComponent(c.code)}`; },
    }));
  }
  async function loadCodes() {
    if (codesState !== "idle") return;
    codesState = "loading";
    try {
      const res = await fetch("/api/shipment-codes", { headers: { Accept: "application/json" } });
      if (!res.ok) throw new Error(res.status);
      codes = await res.json();
      codesState = "ready";
    } catch {
      codesState = "error"; // mở lại bảng lệnh sẽ thử tải lại
    }
    if (openModal === palette) render();
  }

  function render() {
    const query = input.value.trim();
    const scored = [];
    for (const item of [...pageActions(), ...codeItems()]) {
      const m = fuzzy(query, item.label);
      if (m) scored.push({ ...item, ...m });
    }
    if (query) scored.sort((a, b) => b.score - a.score);
    items = scored.slice(0, 50);
    active = Math.min(active, Math.max(items.length - 1, 0));
    list.replaceChildren();
    items.forEach((item, i) => {
      const li = document.createElement("li");
      li.id = `palette-opt-${i}`;
      li.className = "kb-item";
      li.setAttribute("role", "option");
      li.setAttribute("aria-selected", String(i === active));
      if (item.disabled) li.setAttribute("aria-disabled", "true");
      const name = document.createElement("span");
      highlight(name, item.label, item.spans ?? []);
      li.append(name);
      if (item.hint) {
        const hint = document.createElement("span");
        hint.className = "kb-hint";
        hint.textContent = item.hint;
        li.append(hint);
      }
      li.addEventListener("mousemove", () => setActive(i));
      li.addEventListener("click", () => choose(i));
      list.append(li);
    });
    if (!items.length) {
      const li = document.createElement("li");
      li.className = "kb-item";
      li.setAttribute("aria-disabled", "true");
      li.textContent = "Không có kết quả";
      list.append(li);
    }
    input.setAttribute("aria-activedescendant", items.length ? `palette-opt-${active}` : "");
  }
  function setActive(i) {
    if (!items.length) return;
    active = (i + items.length) % items.length;
    for (const [n, li] of [...list.children].entries()) li.setAttribute("aria-selected", String(n === active));
    input.setAttribute("aria-activedescendant", `palette-opt-${active}`);
    list.children[active]?.scrollIntoView({ block: "nearest" });
  }
  function choose(i) {
    const item = items[i];
    if (!item || item.disabled) return;
    close();
    item.run();
  }
  function openPalette() {
    if (openModal === palette) return;
    close();
    if (codesState === "error") codesState = "idle";
    input.value = "";
    active = 0;
    show(palette, input);
    render();
    loadCodes();
  }
  input.addEventListener("input", () => { active = 0; render(); });

  // ---- Duyệt email ở trang chi tiết ----
  function visibleRows() {
    return [...document.querySelectorAll("#by-day:not([hidden]) a.row, .by-tab:not([hidden]) a.row")]
      .filter((r) => r.closest("details")?.open);
  }
  function step(delta) {
    const rows = visibleRows();
    if (!rows.length) return;
    const cur = rows.findIndex((r) => r.classList.contains("selected"));
    const next = cur < 0 ? (delta > 0 ? 0 : rows.length - 1) : Math.min(Math.max(cur + delta, 0), rows.length - 1);
    // Đổi hash để dùng đúng cơ chế chọn/đánh dấu đã đọc/cuộn của trang.
    if (next !== cur) location.hash = `#email-${rows[next].dataset.emailId}`;
  }

  function onKey(e) {
    if (e.key === "k" && (e.ctrlKey || e.metaKey) && !e.altKey) {
      e.preventDefault();
      if (openModal === palette) close(); else openPalette();
      return;
    }
    if (openModal) {
      if (e.key === "Escape") { e.preventDefault(); close(); }
      else if (e.key === "Tab") trapTab(e);
      else if (openModal === palette) {
        if (e.key === "ArrowDown") { e.preventDefault(); setActive(active + 1); }
        else if (e.key === "ArrowUp") { e.preventDefault(); setActive(active - 1); }
        else if (e.key === "Enter") { e.preventDefault(); choose(active); }
      }
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
    const target = e.target;
    if (isTyping(target)) return;
    if (e.key === "/") { e.preventDefault(); openPalette(); }
    else if (e.key === "?") { e.preventDefault(); show(shortcuts, shortcuts.querySelector(".kb-dialog")); }
    else if (isDetail && !e.shiftKey) {
      const plain = target === document.body || target === document.documentElement
        || target.matches?.("a.row");
      if (e.key === "j" || (e.key === "ArrowDown" && plain)) { e.preventDefault(); step(1); }
      else if (e.key === "k" || (e.key === "ArrowUp" && plain)) { e.preventDefault(); step(-1); }
      else if (e.key === "u" || e.key === "Escape") { location.href = "/"; }
    }
  }
  document.addEventListener("keydown", onKey);

  // Thân mail nằm trong iframe cùng origin: chuyển phím vào để phím tắt không "chết" khi focus ở đó.
  function hookFrame(frame) {
    try {
      frame.contentDocument?.addEventListener("keydown", onKey);
    } catch { /* khác origin: bỏ qua */ }
  }
  for (const frame of document.querySelectorAll("iframe.body-html")) {
    frame.addEventListener("load", () => hookFrame(frame));
  }

  for (const btn of document.querySelectorAll("[data-open-shortcuts]")) {
    btn.addEventListener("click", () => show(shortcuts, shortcuts.querySelector(".kb-dialog")));
  }
  for (const btn of document.querySelectorAll("[data-open-palette]")) {
    btn.addEventListener("click", openPalette);
  }
})();
