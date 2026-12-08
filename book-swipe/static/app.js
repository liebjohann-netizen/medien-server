(() => {
  const state = {
    tab: "swipe",
    language: "all",
    genre: "all",
    query: "",
    books: [],
    currentIndex: 0,
    undoStack: [],
    previewCache: {},
    busy: false,
  };

  const deckArea = document.getElementById("deckArea");

  function toast(msg, type = "ok") {
    const c = document.getElementById("toastContainer");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    c.appendChild(el);
    setTimeout(() => el.remove(), 4000);
  }

  function escapeHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtSize(bytes) {
    if (!bytes) return "–";
    return bytes >= 1048576
      ? `${(bytes / 1048576).toFixed(1).replace(".", ",")} MB`
      : `${Math.round(bytes / 1024)} KB`;
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const text = await res.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = { detail: text }; }
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    return data;
  }

  // Tabs
  function setTab(name) {
    state.tab = name;
    document.body.classList.toggle("swipe-mode", name === "swipe");
    document.querySelectorAll(".nav-tab").forEach((b) =>
      b.classList.toggle("active", b.dataset.tab === name)
    );
    document.querySelectorAll(".tab-panel").forEach((p) =>
      p.classList.toggle("active", p.id === `tab-${name}`)
    );
    if (name !== "swipe") setFiltersOpen(false);
    if (name === "books") loadDownloadedBooks();
  }
  document.querySelectorAll(".nav-tab").forEach((b) =>
    b.addEventListener("click", () => setTab(b.dataset.tab))
  );

  async function refreshStatus() {
    try {
      const st = await api("/api/status");
      document.getElementById("booksBadge").textContent = st.downloaded_via_bookswipe;
      document.getElementById("libraryPillText").textContent = `${st.kavita_library_count} Bücher bereit`;
      document.getElementById("ownedHint").textContent =
        `✓ ${st.kavita_library_count} bereits vorhandene Bücher in ~/Medien/Buecher werden automatisch übersprungen.`;
    } catch {}
  }

  const filtersBar = document.getElementById("filtersBar");
  const toggleFiltersBtn = document.getElementById("toggleFiltersBtn");
  const filterSummaryEl = document.getElementById("filterSummary");
  const filterCaretEl = document.getElementById("filterCaret");

  function setFiltersOpen(open) {
    if (!filtersBar || !toggleFiltersBtn) return;
    filtersBar.classList.toggle("collapsed", !open);
    toggleFiltersBtn.setAttribute("aria-expanded", String(open));
    if (filterCaretEl) filterCaretEl.textContent = open ? "▴" : "▾";
  }

  function updateFilterSummary() {
    if (!filterSummaryEl) return;
    const activeText = (id) => document.querySelector(`#${id} .chip.active`)?.textContent?.trim() || "";
    const parts = [activeText("langFilters"), activeText("genreFilters")].filter(Boolean);
    if (state.query) parts.push(`„${state.query}“`);
    filterSummaryEl.textContent = parts.join(" · ");
  }

  if (toggleFiltersBtn) {
    toggleFiltersBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      setFiltersOpen(filtersBar.classList.contains("collapsed"));
    });
    document.addEventListener("click", (e) => {
      if (!filtersBar.classList.contains("collapsed") && !e.target.closest("#filtersBar, #toggleFiltersBtn")) {
        setFiltersOpen(false);
      }
    });
  }

  function bindChipGroup(id, key) {
    const g = document.getElementById(id);
    g.querySelectorAll(".chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        g.querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        state[key] = chip.dataset.val;
        updateFilterSummary();
        loadDeck();
      });
    });
  }
  bindChipGroup("langFilters", "language");
  bindChipGroup("genreFilters", "genre");
  updateFilterSummary();

  document.getElementById("searchForm").addEventListener("submit", (e) => {
    e.preventDefault();
    state.query = document.getElementById("searchInput").value.trim();
    updateFilterSummary();
    setFiltersOpen(false);
    loadDeck();
  });

  document.getElementById("btnResetLeft").addEventListener("click", async () => {
    try {
      const res = await api("/api/swipe/reset-left", { method: "POST" });
      toast(`${res.removed} verworfene Karte(n) wieder freigegeben.`);
      loadDeck();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  async function loadDeck() {
    deckArea.innerHTML = `<div class="card-skeleton">Suche freie EPUB-Bücher (überspringe bereits vorhandene)…</div>`;
    try {
      const qs = new URLSearchParams({
        language: state.language,
        genre: state.genre,
        q: state.query,
        limit: "24",
      });
      const res = await api(`/api/discover?${qs.toString()}`);
      state.books = res.books || [];
      state.currentIndex = 0;
      state.undoStack = [];
      renderDeck();
    } catch (err) {
      deckArea.innerHTML = `<div class="deck-empty">Fehler beim Laden: ${escapeHtml(err.message)}</div>`;
    }
  }

  const STACK_SIZE = 4;
  const STACK_SPECS = [
    { x: 0, y: 0, s: 1, r: 0, o: 1, b: 1 },
    { x: 11, y: 16, s: 0.955, r: 1.5, o: 0.9, b: 0.84 },
    { x: -10, y: 30, s: 0.91, r: -1.7, o: 0.72, b: 0.68 },
    { x: 7, y: 42, s: 0.865, r: 1.1, o: 0.45, b: 0.54 },
  ];

  function lerp(a, b, t) { return a + (b - a) * t; }

  function updateBehindCards(progress) {
    const p = Math.max(0, Math.min(1, progress));
    deckArea.querySelectorAll(".swipe-card.stack-bg").forEach((el) => {
      const d = parseInt(el.dataset.depth || "1", 10);
      const from = STACK_SPECS[Math.min(d, STACK_SPECS.length - 1)];
      const to = STACK_SPECS[Math.max(0, d - 1)];
      el.style.transition = "none";
      el.style.transform = `translate3d(${lerp(from.x, to.x, p).toFixed(1)}px, ${lerp(from.y, to.y, p).toFixed(1)}px, 0) scale(${lerp(from.s, to.s, p).toFixed(4)}) rotate(${lerp(from.r, to.r, p).toFixed(2)}deg)`;
      el.style.opacity = lerp(from.o, to.o, p).toFixed(3);
      el.style.filter = `brightness(${lerp(from.b, to.b, p).toFixed(3)})`;
    });
  }

  function resetBehindCards() {
    deckArea.querySelectorAll(".swipe-card.stack-bg").forEach((el) => {
      el.style.transition = "";
      el.style.transform = "";
      el.style.opacity = "";
      el.style.filter = "";
    });
  }

  function activateTopCard(el, book) {
    if (!el || el.dataset.boundTop === "1") return;
    el.dataset.boundTop = "1";
    attachDrag(el);
    loadPreview(book, el);
  }

  function buildCard(book, depth) {
    const el = document.createElement("div");
    el.className = `swipe-card depth-${depth}` + (depth > 0 ? " stack-bg" : "");
    el.dataset.depth = String(depth);
    const langClass = book.language === "de" ? "lang-de" : "lang-en";
    const coverHtml = book.artwork
      ? `<img src="${escapeHtml(book.artwork)}" alt="" loading="lazy" />`
      : `📖`;

    el.innerHTML = `
      <div class="stamp left">WEG</div>
      <div class="stamp right">LADEN</div>
      <div class="stamp down">SPÄTER</div>
      <div class="book-hero">
        <div class="book-cover-wrap">${coverHtml}</div>
        <div class="book-head-info">
          <h3 class="book-title">${escapeHtml(book.title)}</h3>
          <div class="book-author">${escapeHtml(book.author)}</div>
          <div class="book-badges">
            <span class="pill ${langClass}">${(book.language || "en").toUpperCase()}</span>
            <span class="pill ok">✓ Vollständiges EPUB</span>
            ${book.genre ? `<span class="pill">${escapeHtml(book.genre)}</span>` : ""}
          </div>
        </div>
      </div>
      <div class="card-body">
        <div class="meta-strip">
          <span data-role="lengthInfo">📖 Seitenumfang wird geprüft…</span>
          <a href="${escapeHtml(book.source_url)}" target="_blank" rel="noopener">🔗 Vollständiges Buch (Gutenberg) ↗</a>
        </div>
        <p class="book-summary">${escapeHtml(book.summary || "Gemeinfreies vollständiges E-Book (EPUB) über Project Gutenberg.")}</p>
        <div class="excerpt-box">
          <div class="excerpt-label">Leseprobe (Anfang des Buches)</div>
          <div class="excerpt-text" data-role="excerpt">Lade Leseprobe…</div>
        </div>
      </div>
    `;

    if (depth === 0) {
      activateTopCard(el, book);
    } else if (depth === 1) {
      loadPreview(book, el);
    }
    return el;
  }

  async function loadPreview(book, el) {
    let info = state.previewCache[book.book_id];
    if (!info) {
      try {
        const qs = new URLSearchParams({ book_id: book.book_id, text_url: book.text_url || "" });
        info = await api(`/api/preview?${qs.toString()}`);
        state.previewCache[book.book_id] = info;
      } catch {
        return;
      }
    }
    if (!el.isConnected) return;
    const lenEl = el.querySelector('[data-role="lengthInfo"]');
    const excEl = el.querySelector('[data-role="excerpt"]');
    if (lenEl) {
      if (info.est_pages) {
        lenEl.textContent = `📖 ~${info.est_pages} Seiten${info.read_time_text ? " · " + info.read_time_text : ""}`;
      } else {
        lenEl.textContent = `✓ Vollständiges EPUB (${book.download_count.toLocaleString("de-DE")} Downloads)`;
      }
    }
    if (excEl) {
      excEl.textContent = info.excerpt || "Keine Textvorschau verfügbar – klicke oben auf den Gutenberg-Link für die Vollansicht.";
    }
  }

  function attachDrag(el) {
    let startX = 0, startY = 0, dx = 0, dy = 0, dragging = false;
    const stampL = el.querySelector(".stamp.left");
    const stampR = el.querySelector(".stamp.right");
    const stampD = el.querySelector(".stamp.down");

    el.addEventListener("pointerdown", (e) => {
      if (e.target.closest("a, button, .excerpt-box")) return;
      dragging = true;
      startX = e.clientX;
      startY = e.clientY;
      dx = 0; dy = 0;
      el.classList.add("dragging");
      el.setPointerCapture(e.pointerId);
    });
    el.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      dx = e.clientX - startX;
      dy = Math.max(0, e.clientY - startY);
      const absX = Math.abs(dx);
      const isHoriz = absX > dy * 1.15;
      const isDown = dy > 30 && dy > absX * 1.1;
      const rot = isHoriz ? dx * 0.045 : dx * 0.015;
      el.style.transform = `translate3d(${dx}px, ${dy}px, 0) rotate(${rot}deg)`;
      stampR.style.opacity = isHoriz && dx > 25 ? Math.min(1, dx / 100) : 0;
      stampL.style.opacity = isHoriz && dx < -25 ? Math.min(1, -dx / 100) : 0;
      stampD.style.opacity = isDown ? Math.min(1, dy / 85) : 0;
      updateBehindCards(Math.hypot(dx, dy) / 140);
    });
    const endDrag = () => {
      if (!dragging) return;
      dragging = false;
      el.classList.remove("dragging");
      const absX = Math.abs(dx);
      if (dy > 75 && dy > absX * 1.15) performSkip();
      else if (dx > 95 && absX > dy * 1.2) performSwipe("right");
      else if (dx < -95 && absX > dy * 1.2) performSwipe("left");
      else {
        el.style.transform = "";
        stampL.style.opacity = 0;
        stampR.style.opacity = 0;
        stampD.style.opacity = 0;
        resetBehindCards();
      }
    };
    el.addEventListener("pointerup", endDrag);
    el.addEventListener("pointercancel", endDrag);
  }

  function renderEmptyDeck() {
    deckArea.innerHTML = `
      <div class="deck-empty">
        <div style="font-size:36px">📚</div>
        <strong>Keine weiteren neuen Bücher in diesem Filter!</strong>
        <p class="muted">Wähle ein anderes Genre oder nutze die Suche.</p>
        <button class="btn primary" id="reloadBtn" type="button">Neu laden</button>
      </div>
    `;
    document.getElementById("reloadBtn").addEventListener("click", loadDeck);
  }

  function renderDeck() {
    deckArea.innerHTML = "";
    const rem = state.books.slice(state.currentIndex);
    if (!rem.length) {
      renderEmptyDeck();
      return;
    }
    const visible = Math.min(STACK_SIZE, rem.length);
    for (let d = visible - 1; d >= 0; d--) {
      deckArea.appendChild(buildCard(rem[d], d));
    }
  }

  function advanceStack(topEl) {
    state.currentIndex += 1;
    const rem = state.books.slice(state.currentIndex);

    if (topEl) {
      setTimeout(() => topEl.remove(), 360);
    }

    if (!rem.length) {
      setTimeout(() => renderEmptyDeck(), 240);
      return;
    }

    const stacked = Array.from(deckArea.querySelectorAll(".swipe-card:not(.flying-out)"));
    stacked.forEach((el) => {
      const oldD = parseInt(el.dataset.depth || "1", 10);
      const newD = Math.max(0, oldD - 1);
      el.style.transition = "";
      el.style.transform = "";
      el.style.opacity = "";
      el.style.filter = "";
      el.classList.remove(`depth-${oldD}`);
      el.classList.add(`depth-${newD}`);
      el.dataset.depth = String(newD);
      if (newD === 0) {
        el.classList.remove("stack-bg");
        activateTopCard(el, rem[0]);
      } else if (newD === 1 && rem[1]) {
        loadPreview(rem[1], el);
      }
    });

    const backIdx = STACK_SIZE - 1;
    if (rem[backIdx]) {
      const fresh = buildCard(rem[backIdx], backIdx);
      fresh.classList.remove(`depth-${backIdx}`, "stack-bg");
      fresh.classList.add("entering-back");
      deckArea.prepend(fresh);
      requestAnimationFrame(() => {
        requestAnimationFrame(() => {
          fresh.classList.remove("entering-back");
          fresh.classList.add("stack-bg", `depth-${backIdx}`);
        });
      });
    }
  }

  async function performSwipe(action) {
    if (state.busy) return;
    const book = state.books[state.currentIndex];
    if (!book) return;
    state.busy = true;

    const topEl = deckArea.querySelector(".swipe-card.depth-0:not(.flying-out)");
    if (topEl) {
      topEl.classList.add("flying-out");
      const stamp = topEl.querySelector(action === "left" ? ".stamp.left" : ".stamp.right");
      if (stamp) stamp.style.opacity = "1";
      const tx = action === "left" ? -560 : 560;
      topEl.style.transform = `translate3d(${tx}px, 28px, 0) rotate(${tx * 0.045}deg)`;
      topEl.style.opacity = "0";
    }

    try {
      const res = await api("/api/swipe", {
        method: "POST",
        body: JSON.stringify({
          book_id: book.book_id,
          action,
          title: book.title,
          author: book.author,
          artwork: book.artwork,
          language: book.language,
          epub_url: book.epub_url,
          source_url: book.source_url,
        }),
      });
      if (action === "right") {
        toast(`Gespeichert in ~/Medien/Buecher: ${book.title} (${fmtSize(res.book?.size_bytes)})`);
      } else if (action === "left") {
        state.undoStack.push({ type: "left" });
      }
      advanceStack(topEl);
      refreshStatus();
      setTimeout(() => { state.busy = false; }, 180);
    } catch (err) {
      if (topEl) {
        topEl.classList.remove("flying-out");
        topEl.style.transform = "";
        topEl.style.opacity = "1";
        topEl.querySelectorAll(".stamp").forEach((s) => { s.style.opacity = "0"; });
      }
      resetBehindCards();
      toast(err.message, "err");
      state.busy = false;
    }
  }

  function performSkip() {
    if (state.busy) return;
    const book = state.books[state.currentIndex];
    if (!book) return;
    state.busy = true;
    state.undoStack.push({ type: "skip", book });
    state.books.push(book);

    const topEl = deckArea.querySelector(".swipe-card.depth-0:not(.flying-out)");
    if (topEl) {
      topEl.classList.add("flying-out");
      const stamp = topEl.querySelector(".stamp.down");
      if (stamp) stamp.style.opacity = "1";
      topEl.style.transform = "translate3d(0, 420px, 0) scale(0.92)";
      topEl.style.opacity = "0";
    }

    advanceStack(topEl);
    setTimeout(() => { state.busy = false; }, 180);
  }

  document.getElementById("btnLeft").addEventListener("click", () => performSwipe("left"));
  document.getElementById("btnSkip").addEventListener("click", () => performSkip());
  document.getElementById("btnRight").addEventListener("click", () => performSwipe("right"));
  document.getElementById("btnUndo").addEventListener("click", async () => {
    const last = state.undoStack.length ? state.undoStack[state.undoStack.length - 1] : null;
    if (last && last.type === "skip") {
      state.undoStack.pop();
      state.books.splice(state.currentIndex, 0, last.book);
      renderDeck();
      toast(`Zurückgeholt: ${last.book.title}`);
      return;
    }
    try {
      const res = await api("/api/swipe/undo", { method: "POST" });
      if (last && last.type === "left") state.undoStack.pop();
      toast(`Zurückgeholt: ${res.restored.title}`);
      loadDeck();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.addEventListener("keydown", (e) => {
    if (state.tab !== "swipe") return;
    if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
    if (e.key === "ArrowLeft") { e.preventDefault(); performSwipe("left"); }
    else if (e.key === "ArrowRight") { e.preventDefault(); performSwipe("right"); }
    else if (e.key === "ArrowDown" || e.key.toLowerCase() === "s") { e.preventDefault(); performSkip(); }
    else if (e.key.toLowerCase() === "z") document.getElementById("btnUndo").click();
  });

  async function loadDownloadedBooks() {
    const list = document.getElementById("booksList");
    try {
      const res = await api("/api/books");
      const books = res.books || [];
      if (!books.length) {
        list.innerHTML = `<div class="book-row">Noch keine Bücher über BookSwipe geladen. Swipe rechts auf ein Buch, um es direkt herunterzuladen!</div>`;
        return;
      }
      list.innerHTML = "";
      for (const b of books) {
        const row = document.createElement("div");
        row.className = "book-row";
        row.innerHTML = `
          <div class="book-row-thumb">${b.artwork ? `<img src="${escapeHtml(b.artwork)}" alt="" />` : "📖"}</div>
          <div class="book-row-info">
            <div class="book-row-title">${escapeHtml(b.title)}</div>
            <div class="book-row-sub">${escapeHtml(b.author)} · ${fmtSize(b.size_bytes)} · <code>${escapeHtml(b.file_rel)}</code></div>
          </div>
          <a class="btn ghost" href="${escapeHtml(b.source_url)}" target="_blank" rel="noopener">Gutenberg ↗</a>
          <button class="btn danger-ghost" type="button">🗑 Löschen</button>
        `;
        row.querySelector("button").addEventListener("click", async () => {
          try {
            await api(`/api/books/${encodeURIComponent(b.book_id)}?delete_file=true`, { method: "DELETE" });
            toast(`Gelöscht: ${b.title}`);
            loadDownloadedBooks();
            refreshStatus();
          } catch (err) {
            toast(err.message, "err");
          }
        });
        list.appendChild(row);
      }
    } catch (err) {
      list.innerHTML = `<div class="book-row">Fehler: ${escapeHtml(err.message)}</div>`;
    }
  }

  refreshStatus();
  loadDeck();
})();
