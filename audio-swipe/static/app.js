(() => {
  const state = {
    tab: "swipe",
    language: "all",
    category: "all",
    genre: "all",
    query: "",
    cards: [],
    currentIndex: 0,
    undoStack: [],
    status: null,
    previewCache: {},
    playingUrl: null,
    busy: false,
  };

  const audioEl = document.getElementById("previewAudio");
  const deckArea = document.getElementById("deckArea");

  function toast(msg, type = "ok") {
    const c = document.getElementById("toastContainer");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    c.appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : {}; } catch { data = { detail: text }; }
    if (!res.ok) {
      throw new Error((data && data.detail) || `HTTP ${res.status}`);
    }
    return data;
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtSize(bytes) {
    if (!bytes) return "";
    return bytes >= 1048576
      ? `${(bytes / 1048576).toFixed(1).replace(".", ",")} MB`
      : `${Math.round(bytes / 1024)} KB`;
  }

  function formatRelativeTime(ts) {
    if (!ts) return "";
    const diff = Math.max(0, Math.floor(Date.now() / 1000 - ts));
    if (diff < 60) return "gerade eben";
    if (diff < 3600) return `vor ${Math.floor(diff / 60)} Min.`;
    if (diff < 86400) return `vor ${Math.floor(diff / 3600)} Std.`;
    return new Date(ts * 1000).toLocaleString("de-DE", {
      day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
    });
  }

  function stopPreview() {
    audioEl.pause();
    audioEl.removeAttribute("src");
    state.playingUrl = null;
    document.querySelectorAll(".preview-btn.playing").forEach((b) => {
      b.classList.remove("playing");
      b.textContent = "▶";
    });
  }

  // ---------- TABS ----------
  function setTab(name) {
    state.tab = name;
    document.body.classList.toggle("swipe-mode", name === "swipe");
    document.querySelectorAll(".nav-tab").forEach((b) =>
      b.classList.toggle("active", b.dataset.tab === name)
    );
    document.querySelectorAll(".tab-panel").forEach((p) =>
      p.classList.toggle("active", p.id === `tab-${name}`)
    );
    if (name !== "swipe") {
      stopPreview();
      setFiltersOpen(false);
    }
    if (name === "feeds") loadFeeds();
    if (name === "activity") loadActivity();
    if (name === "settings") refreshStatus();
  }

  document.querySelectorAll(".nav-tab").forEach((btn) =>
    btn.addEventListener("click", () => setTab(btn.dataset.tab))
  );

  // ---------- STATUS & SETTINGS ----------
  async function refreshStatus() {
    try {
      const st = await api("/api/status");
      state.status = st;

      document.getElementById("feedsBadge").textContent = st.tracked_count || 0;
      document.getElementById("leftCountLabel").textContent = st.swiped_left_count || 0;

      const pill = document.getElementById("folderStatusPill");
      const pillText = document.getElementById("folderStatusText");
      if (!st.ready) {
        pill.className = "abs-pill error";
        pillText.textContent = "Ordner nicht gemountet";
      } else if (st.active_downloads > 0) {
        pill.className = "abs-pill disconnected";
        pillText.textContent = `Lädt ${st.active_downloads} Folge(n)…`;
      } else {
        pill.className = "abs-pill connected";
        pillText.textContent = `Bereit · ${st.local_episodes_count || 0} Folge(n) lokal`;
      }

      const summary = document.getElementById("storageSummary");
      if (summary) {
        summary.textContent =
          `Aktiv: ${st.podcasts_count || 0} Podcast-/Hörspiel-Folge(n) in ~/Medien/Podcasts · ${st.audiobooks_count || 0} Hörbuch-Datei(en) in ~/Medien/Hoerbuecher.`;
      }

      if (st.settings) {
        document.getElementById("setAutoNext").checked = !!st.settings.default_auto_next;
        document.getElementById("setKeepAhead").value = st.settings.default_keep_ahead;
        document.getElementById("setInterval").value = st.settings.worker_interval_minutes;
      }
    } catch (err) {
      console.error(err);
    }
  }

  document.getElementById("settingsForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/settings", {
        method: "PATCH",
        body: JSON.stringify({
          default_auto_next: document.getElementById("setAutoNext").checked,
          default_keep_ahead: parseInt(document.getElementById("setKeepAhead").value, 10),
          worker_interval_minutes: parseInt(document.getElementById("setInterval").value, 10),
        }),
      });
      toast("Einstellungen gespeichert.");
      await refreshStatus();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("btnResetLeft").addEventListener("click", async () => {
    try {
      const res = await api("/api/swipe/reset-left", { method: "POST" });
      toast(`${res.removed} verworfene Karte(n) zurückgesetzt.`);
      await refreshStatus();
      await loadDeck();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // ---------- COLLAPSIBLE FILTERS & DISCOVERY ----------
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
    const parts = [activeText("langFilters"), activeText("catFilters"), activeText("genreFilters")].filter(Boolean);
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
  const quickRssBtn = document.getElementById("openRssModalBtnQuick");
  if (quickRssBtn) {
    quickRssBtn.addEventListener("click", () => {
      setFiltersOpen(false);
      document.getElementById("rssModal")?.classList.remove("hidden");
    });
  }

  function bindChipGroup(id, key) {
    const group = document.getElementById(id);
    group.querySelectorAll(".chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        group.querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        state[key] = chip.dataset.val;
        updateFilterSummary();
        loadDeck();
      });
    });
  }

  bindChipGroup("langFilters", "language");
  bindChipGroup("catFilters", "category");
  bindChipGroup("genreFilters", "genre");
  updateFilterSummary();

  document.getElementById("searchForm").addEventListener("submit", (e) => {
    e.preventDefault();
    state.query = document.getElementById("searchInput").value.trim();
    updateFilterSummary();
    setFiltersOpen(false);
    loadDeck();
  });

  async function loadDeck() {
    stopPreview();
    deckArea.innerHTML = `<div class="card-skeleton">Suche Hörspiele, Podcasts &amp; Hörbücher…</div>`;
    try {
      const qs = new URLSearchParams({
        language: state.language,
        category: state.category,
        genre: state.genre,
        q: state.query,
        limit: "40",
      });
      const res = await api(`/api/discover?${qs.toString()}`);
      state.cards = res.cards || [];
      state.currentIndex = 0;
      state.undoStack = [];
      renderDeck();
    } catch (err) {
      deckArea.innerHTML = `<div class="deck-empty">Fehler beim Laden: ${escapeHtml(err.message)}</div>`;
    }
  }

  function catLabel(cat) {
    if (cat === "hoerspiel") return "Hörspiel / Drama";
    if (cat === "hoerbuch") return "Hörbuch";
    return "Podcast";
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

  function activateTopCard(el, card) {
    if (!el || el.dataset.boundTop === "1") return;
    el.dataset.boundTop = "1";
    attachDrag(el);
    const playBtn = el.querySelector('[data-role="playBtn"]');
    if (playBtn) {
      playBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        togglePreview(card, el);
      });
    }
    prefetchPreview(card, el);
  }

  function buildCardEl(card, depth) {
    const el = document.createElement("div");
    el.className = `swipe-card depth-${depth}` + (depth > 0 ? " stack-bg" : "");
    el.dataset.depth = String(depth);

    const langClass = card.language === "de" ? "lang-de" : "lang-en";
    const coverHtml = card.artwork
      ? `<img src="${escapeHtml(card.artwork)}" alt="" loading="lazy" />`
      : `<div class="card-cover-fallback">${card.category === "hoerbuch" ? "📚" : "🎧"}</div>`;

    const epText = card.episode_count ? `${card.episode_count} Folgen` : "";
    const initialSourceUrl = card.source_url || card.feed_url || "";
    const initialDur = card.total_duration_text ? `Gesamt: ${card.total_duration_text}` : "Laufzeit & Folgen werden geprüft…";

    el.innerHTML = `
      <div class="stamp left">WEG</div>
      <div class="stamp right">SERIE (TEIL 1)</div>
      <div class="stamp up">NEUESTE FOLGE</div>
      <div class="stamp down">SPÄTER</div>
      <div class="card-cover">
        ${coverHtml}
        <div class="card-badges">
          <span class="pill ${langClass}">${(card.language || "de").toUpperCase()}</span>
          <span class="pill cat">${catLabel(card.category)}</span>
          ${card.genre ? `<span class="pill">${escapeHtml(card.genre)}</span>` : ""}
          ${epText ? `<span class="pill" data-role="epBadge">${epText}</span>` : `<span class="pill hidden" data-role="epBadge"></span>`}
          <span class="pill hidden" data-role="fullBadge"></span>
        </div>
      </div>
      <div class="card-body">
        <div>
          <h3 class="card-title">${escapeHtml(card.title)}</h3>
          <div class="card-author">${escapeHtml(card.author || card.source || "")}</div>
        </div>
        <div class="card-meta-strip">
          <span class="duration-badge" data-role="durBadge">⏱ ${escapeHtml(initialDur)}</span>
          <a class="source-link" data-role="sourceLink" href="${escapeHtml(initialSourceUrl)}" target="_blank" rel="noopener">🔗 Zum Original ↗</a>
        </div>
        <p class="card-desc" data-role="desc">${escapeHtml(card.description || "Lade Beschreibung & Folgenliste aus dem RSS-Feed…")}</p>
        <div class="sample-eps" data-role="sampleEps"></div>
        <div class="preview-box">
          <button type="button" class="preview-btn" data-role="playBtn" title="Reinhören (Leertaste)">▶</button>
          <div class="preview-meta">
            <div class="preview-ep-title" data-role="epTitle">Kurz reinhören (Folge 1)</div>
            <div class="preview-ep-sub" data-role="epSub">${escapeHtml(card.source || "RSS-Audio-Preview")}</div>
            <div class="preview-progress"><div class="preview-progress-fill" data-role="progFill"></div></div>
          </div>
        </div>
      </div>
    `;

    if (depth === 0) {
      activateTopCard(el, card);
    } else if (depth === 1) {
      prefetchPreview(card, el);
    }
    return el;
  }

  async function prefetchPreview(card, cardEl) {
    const key = card.feed_url;
    let info = state.previewCache[key];
    if (!info) {
      try {
        info = await api(`/api/preview?feed_url=${encodeURIComponent(key)}`);
        state.previewCache[key] = info;
      } catch {
        return;
      }
    }
    if (!cardEl.isConnected) return;
    if (info.description && !card.description) {
      card.description = info.description;
      const d = cardEl.querySelector('[data-role="desc"]');
      if (d) d.textContent = info.description;
    }
    if (info.artwork && !card.artwork) {
      card.artwork = info.artwork;
      const cover = cardEl.querySelector(".card-cover");
      if (cover && !cover.querySelector("img")) {
        const img = document.createElement("img");
        img.src = info.artwork;
        img.alt = "";
        cover.prepend(img);
        const fb = cover.querySelector(".card-cover-fallback");
        if (fb) fb.remove();
      }
    }

    const fullBadge = cardEl.querySelector('[data-role="fullBadge"]');
    const epBadge = cardEl.querySelector('[data-role="epBadge"]');
    const durBadge = cardEl.querySelector('[data-role="durBadge"]');
    const sourceLink = cardEl.querySelector('[data-role="sourceLink"]');
    const sampleEpsEl = cardEl.querySelector('[data-role="sampleEps"]');

    if (epBadge && info.episode_count) {
      epBadge.classList.remove("hidden");
      epBadge.textContent = info.full_episode_count && info.full_episode_count !== info.episode_count
        ? `${info.full_episode_count} volle Folgen`
        : `${info.episode_count} Folgen`;
    }
    if (fullBadge) {
      fullBadge.classList.remove("hidden", "full-ok", "trailer-warn");
      if (info.trailer_only) {
        fullBadge.classList.add("trailer-warn");
        fullBadge.textContent = "⚠️ Nur Trailer / kurz";
      } else if (info.full_episode_count > 0) {
        fullBadge.classList.add("full-ok");
        fullBadge.textContent = "✓ Volle Folgen";
      }
    }
    if (durBadge) {
      durBadge.classList.toggle("warn", !!info.trailer_only);
      const totalTxt = info.total_duration_text || card.total_duration_text;
      if (info.trailer_only) {
        durBadge.textContent = `⚠️ Nur kurze Clips (${totalTxt || "< 5 Min."})`;
      } else if (totalTxt) {
        durBadge.textContent = `⏱ Gesamt: ${totalTxt} (${info.full_episode_count || info.episode_count} Folgen)`;
      } else {
        durBadge.textContent = `✓ ${info.full_episode_count || info.episode_count} Folgen im Feed`;
      }
    }
    if (sourceLink) {
      const bestUrl = info.website_url || card.source_url || card.feed_url;
      if (bestUrl) sourceLink.href = bestUrl;
    }
    if (sampleEpsEl && Array.isArray(info.sample_episodes) && info.sample_episodes.length) {
      sampleEpsEl.innerHTML = info.sample_episodes
        .slice(0, 3)
        .map(
          (se) =>
            `<div class="sample-ep-row"><span>${se.is_trailer ? "🎬 " : "• "}${escapeHtml(se.title)}</span><span>${escapeHtml(se.duration || "")}</span></div>`
        )
        .join("");
    }

    const sampleEp = card.recommended_mode === "latest"
      ? (info.latest_episode || info.first_episode)
      : (info.first_episode || info.latest_episode);
    if (sampleEp) {
      const epTitle = cardEl.querySelector('[data-role="epTitle"]');
      const epSub = cardEl.querySelector('[data-role="epSub"]');
      if (epTitle) epTitle.textContent = sampleEp.title;
      if (epSub) epSub.textContent = `${sampleEp.duration ? "Länge: " + sampleEp.duration + " · " : ""}${info.episode_count || "?"} Folgen im Feed`;
    }
  }

  async function togglePreview(card, cardEl) {
    const playBtn = cardEl.querySelector('[data-role="playBtn"]');
    const progFill = cardEl.querySelector('[data-role="progFill"]');

    if (state.playingUrl && state.playingUrl === card.feed_url && !audioEl.paused) {
      audioEl.pause();
      playBtn.classList.remove("playing");
      playBtn.textContent = "▶";
      return;
    }

    playBtn.textContent = "…";
    let info = state.previewCache[card.feed_url];
    if (!info) {
      try {
        info = await api(`/api/preview?feed_url=${encodeURIComponent(card.feed_url)}`);
        state.previewCache[card.feed_url] = info;
      } catch (err) {
        playBtn.textContent = "▶";
        toast(`Preview fehlgeschlagen: ${err.message}`, "err");
        return;
      }
    }

    const ep = card.recommended_mode === "latest"
      ? (info.latest_episode || info.first_episode)
      : (info.first_episode || info.latest_episode);

    if (!ep || !ep.audio_url) {
      playBtn.textContent = "▶";
      toast("Kein abspielbares Audio im RSS-Feed gefunden.", "err");
      return;
    }

    audioEl.src = ep.audio_url;
    state.playingUrl = card.feed_url;
    audioEl.ontimeupdate = () => {
      if (audioEl.duration && progFill) {
        progFill.style.width = `${Math.min(100, (audioEl.currentTime / audioEl.duration) * 100)}%`;
      }
    };
    audioEl.onended = () => {
      playBtn.classList.remove("playing");
      playBtn.textContent = "▶";
    };
    try {
      await audioEl.play();
      playBtn.classList.add("playing");
      playBtn.textContent = "⏸";
    } catch {
      playBtn.textContent = "▶";
      toast("Browser hat Autoplay blockiert – nochmal klicken.", "err");
    }
  }

  function attachDrag(el) {
    let startX = 0, startY = 0, dx = 0, dy = 0, dragging = false;
    const stampL = el.querySelector(".stamp.left");
    const stampR = el.querySelector(".stamp.right");
    const stampU = el.querySelector(".stamp.up");
    const stampD = el.querySelector(".stamp.down");

    el.addEventListener("pointerdown", (e) => {
      if (e.target.closest("button, a, input")) return;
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
      dy = e.clientY - startY;
      const absX = Math.abs(dx);
      const absY = Math.abs(dy);
      const isHoriz = absX > absY * 1.15;
      const isDown = dy > 30 && dy > absX * 1.1;
      const isUp = dy < -45 && -dy > absX * 1.35;
      const rot = isHoriz ? dx * 0.05 : dx * 0.015;
      el.style.transform = `translate3d(${dx}px, ${dy}px, 0) rotate(${rot}deg)`;
      stampR.style.opacity = isHoriz && dx > 25 ? Math.min(1, dx / 100) : 0;
      stampL.style.opacity = isHoriz && dx < -25 ? Math.min(1, -dx / 100) : 0;
      stampU.style.opacity = isUp ? Math.min(1, -dy / 115) : 0;
      stampD.style.opacity = isDown ? Math.min(1, dy / 85) : 0;
      updateBehindCards(Math.hypot(dx, dy) / 140);
    });

    const endDrag = () => {
      if (!dragging) return;
      dragging = false;
      el.classList.remove("dragging");
      const absX = Math.abs(dx);
      const absY = Math.abs(dy);
      if (dy > 75 && dy > absX * 1.15) {
        performSkip();
      } else if (dx > 95 && absX > absY * 1.2) {
        performSwipe("right", "series");
      } else if (dx < -95 && absX > absY * 1.2) {
        performSwipe("left", "series");
      } else if (dy < -115 && -dy > absX * 1.5) {
        performSwipe("right", "latest");
      } else {
        el.style.transform = "";
        stampL.style.opacity = 0;
        stampR.style.opacity = 0;
        stampU.style.opacity = 0;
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
        <div style="font-size:36px">🎉</div>
        <strong>Alle Karten in diesem Filter durchgesehen!</strong>
        <p class="muted">Wechsle Genre/Sprache, starte eine Suche oder setze verworfene Karten zurück.</p>
        <button class="btn primary" id="reloadDeckBtn" type="button">Neu mischen / suchen</button>
      </div>
    `;
    document.getElementById("reloadDeckBtn").addEventListener("click", loadDeck);
  }

  function renderDeck() {
    deckArea.innerHTML = "";
    const remaining = state.cards.slice(state.currentIndex);
    if (!remaining.length) {
      renderEmptyDeck();
      return;
    }

    const visible = Math.min(STACK_SIZE, remaining.length);
    for (let d = visible - 1; d >= 0; d--) {
      deckArea.appendChild(buildCardEl(remaining[d], d));
    }
  }

  function advanceStack(topEl) {
    state.currentIndex += 1;
    const remaining = state.cards.slice(state.currentIndex);

    if (topEl) {
      setTimeout(() => topEl.remove(), 360);
    }

    if (!remaining.length) {
      setTimeout(() => renderEmptyDeck(), 240);
      return;
    }

    // Smoothly promote each stacked card one step forward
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
        activateTopCard(el, remaining[0]);
      } else if (newD === 1 && remaining[1]) {
        prefetchPreview(remaining[1], el);
      }
    });

    // Slide a fresh card smoothly into the back of the stack
    const backIdx = STACK_SIZE - 1;
    if (remaining[backIdx]) {
      const fresh = buildCardEl(remaining[backIdx], backIdx);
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

  async function performSwipe(action, mode = "series") {
    if (state.busy) return;
    const card = state.cards[state.currentIndex];
    if (!card) return;

    state.busy = true;
    stopPreview();

    const topEl = deckArea.querySelector(".swipe-card.depth-0:not(.flying-out)");
    if (topEl) {
      topEl.classList.add("flying-out");
      const stamp = topEl.querySelector(
        action === "left" ? ".stamp.left" : (mode === "latest" ? ".stamp.up" : ".stamp.right")
      );
      if (stamp) stamp.style.opacity = "1";
      const tx = action === "left" ? -560 : (mode === "latest" ? 0 : 560);
      const ty = mode === "latest" && action === "right" ? -460 : 35;
      topEl.style.transform = `translate3d(${tx}px, ${ty}px, 0) rotate(${tx * 0.045}deg)`;
      topEl.style.opacity = "0";
    }

    try {
      const res = await api("/api/swipe", {
        method: "POST",
        body: JSON.stringify({
          feed_url: card.feed_url,
          action,
          mode,
          title: card.title,
          author: card.author || "",
          artwork: card.artwork || "",
          language: card.language || "de",
          category: card.category || "hoerspiel",
          source: card.source || "",
        }),
      });
      if (action === "right") {
        const eps = (res.downloaded_episodes || []).join(", ");
        toast(
          eps
            ? `Lädt (${mode === "series" ? "Serie" : "Neueste"}): ${card.title} → ${eps}`
            : `Gespeichert: ${card.title}`,
          "ok"
        );
      }
      if (action === "left") {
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
    const card = state.cards[state.currentIndex];
    if (!card) return;

    state.busy = true;
    stopPreview();
    state.undoStack.push({ type: "skip", card });
    state.cards.push(card);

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

  document.getElementById("btnLeft").addEventListener("click", () => performSwipe("left", "series"));
  document.getElementById("btnSkip").addEventListener("click", () => performSkip());
  document.getElementById("btnRight").addEventListener("click", () => performSwipe("right", "series"));
  document.getElementById("btnUp").addEventListener("click", () => performSwipe("right", "latest"));

  document.getElementById("btnUndo").addEventListener("click", async () => {
    const last = state.undoStack.length ? state.undoStack[state.undoStack.length - 1] : null;
    if (last && last.type === "skip") {
      state.undoStack.pop();
      stopPreview();
      state.cards.splice(state.currentIndex, 0, last.card);
      renderDeck();
      toast(`Zurückgeholt: ${last.card.title || last.card.feed_url}`);
      return;
    }
    try {
      const res = await api("/api/swipe/undo", { method: "POST" });
      if (last && last.type === "left") state.undoStack.pop();
      toast(`Zurückgeholt: ${res.restored.title || res.restored.feed_url}`);
      state.cards.splice(state.currentIndex, 0, {
        feed_url: res.restored.feed_url,
        title: res.restored.title,
        author: res.restored.author,
        artwork: res.restored.artwork,
        language: res.restored.language || "de",
        category: res.restored.category || "hoerspiel",
        source: res.restored.source || "",
        description: "",
        recommended_mode: "series",
      });
      renderDeck();
      refreshStatus();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Keyboard shortcuts on swipe tab
  document.addEventListener("keydown", (e) => {
    if (state.tab !== "swipe") return;
    if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
    if (!document.getElementById("rssModal").classList.contains("hidden")) return;

    if (e.key === "ArrowLeft") { e.preventDefault(); performSwipe("left", "series"); }
    else if (e.key === "ArrowRight") { e.preventDefault(); performSwipe("right", "series"); }
    else if (e.key === "ArrowUp") { e.preventDefault(); performSwipe("right", "latest"); }
    else if (e.key === "ArrowDown" || e.key.toLowerCase() === "s") { e.preventDefault(); performSkip(); }
    else if (e.key === " ") {
      e.preventDefault();
      const topEl = deckArea.querySelector(".swipe-card.depth-0:not(.flying-out)");
      const card = state.cards[state.currentIndex];
      if (topEl && card) togglePreview(card, topEl);
    } else if (e.key.toLowerCase() === "z") {
      document.getElementById("btnUndo").click();
    }
  });

  // ---------- FEEDS / SERIEN TAB ----------
  async function loadFeeds() {
    const list = document.getElementById("feedsList");
    list.innerHTML = `<div class="muted">Lade Serien &amp; lokale Folgen…</div>`;
    try {
      const data = await api("/api/feeds");
      const feeds = data.feeds || [];
      if (!feeds.length) {
        list.innerHTML = `<div class="card-box">Noch keine Serien abonniert. Swipe rechts auf eine Karte oder füge oben einen RSS-Link hinzu!</div>`;
        return;
      }
      list.innerHTML = "";
      for (const f of feeds) {
        const card = document.createElement("div");
        card.className = "feed-card";
        const thumb = f.artwork
          ? `<img src="${escapeHtml(f.artwork)}" alt="" />`
          : `🎧`;

        const folderHint = f.folder_rel ? `~/Medien/${f.folder_rel.replace(/^podcasts\//, "Podcasts/").replace(/^audiobooks\//, "Hoerbuecher/")}` : "";
        const epsHtml = (f.live_episodes || []).length
          ? `<div class="ep-chips">${f.live_episodes
              .map((ep) => {
                if (ep.status === "downloading") {
                  return `<div class="ep-row"><span>${escapeHtml(ep.title)}</span><span class="ep-status warn">⏳ Lädt herunter…</span></div>`;
                }
                const sz = fmtSize(ep.size_bytes);
                return `<div class="ep-row">
                  <span>${escapeHtml(ep.title)}</span>
                  <div style="display:flex;align-items:center;gap:8px">
                    <span class="ep-status done">✓ Bereit${sz ? " · " + sz : ""}</span>
                    <button class="btn danger-ghost sm" data-del-file="${escapeHtml(ep.file_name)}" title="Datei löschen">🗑</button>
                  </div>
                </div>`;
              })
              .join("")}</div>`
          : `<div class="muted">Aktuell keine lokale Folge im Ordner – klicke „↓ Nächsten Teil ziehen“ oder warte auf Auto-Next.</div>`;

        card.innerHTML = `
          <div class="feed-top">
            <div class="feed-thumb">${thumb}</div>
            <div class="feed-info">
              <div class="feed-title">${escapeHtml(f.title)}</div>
              <div class="feed-sub">${escapeHtml(f.author || f.feed_url)}${folderHint ? ` · <code>${escapeHtml(folderHint)}</code>` : ""} · Erledigt: ${f.history_deleted_count}</div>
            </div>
            <div style="display:flex;gap:6px;flex-wrap:wrap">
              <button class="btn secondary sm" data-action="next">↓ Nächsten Teil ziehen</button>
              <button class="btn danger-ghost sm" data-action="remove">Entfernen</button>
            </div>
          </div>
          <div class="feed-controls">
            <label>Modus:
              <select data-field="mode">
                <option value="series" ${f.mode === "series" ? "selected" : ""}>Serie (Teil 1→2→3)</option>
                <option value="latest" ${f.mode === "latest" ? "selected" : ""}>Neueste zuerst</option>
                <option value="manual" ${f.mode === "manual" ? "selected" : ""}>Manuell</option>
              </select>
            </label>
            <label>
              <input type="checkbox" data-field="auto_next" ${f.auto_next ? "checked" : ""} />
              Auto-Next
            </label>
            <label>Vorausladen:
              <input type="number" data-field="keep_ahead" min="1" max="10" value="${f.keep_ahead || 1}" style="width:60px" />
            </label>
          </div>
          ${epsHtml}
        `;

        const patch = async (payload) => {
          try {
            await api(`/api/feeds/${f.id}`, { method: "PATCH", body: JSON.stringify(payload) });
            toast("Regel gespeichert.");
          } catch (err) {
            toast(err.message, "err");
          }
        };

        card.querySelector('[data-field="mode"]').addEventListener("change", (e) =>
          patch({ mode: e.target.value })
        );
        card.querySelector('[data-field="auto_next"]').addEventListener("change", (e) =>
          patch({ auto_next: e.target.checked })
        );
        card.querySelector('[data-field="keep_ahead"]').addEventListener("change", (e) =>
          patch({ keep_ahead: parseInt(e.target.value, 10) || 1 })
        );

        card.querySelectorAll("[data-del-file]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const fname = btn.dataset.delFile;
            try {
              await api(`/api/feeds/${f.id}/files/${encodeURIComponent(fname)}`, { method: "DELETE" });
              toast(`Gelöscht: ${fname}`);
              loadFeeds();
              refreshStatus();
            } catch (err) {
              toast(err.message, "err");
            }
          });
        });

        card.querySelector('[data-action="next"]').addEventListener("click", async () => {
          try {
            const res = await api(`/api/feeds/${f.id}/next`, { method: "POST" });
            toast(res.message);
            loadFeeds();
            refreshStatus();
          } catch (err) {
            toast(err.message, "err");
          }
        });

        card.querySelector('[data-action="remove"]').addEventListener("click", async () => {
          try {
            await api(`/api/feeds/${f.id}`, { method: "DELETE" });
            toast("Serie entfernt (bereits geladene Dateien bleiben erhalten).");
            loadFeeds();
            refreshStatus();
          } catch (err) {
            toast(err.message, "err");
          }
        });

        list.appendChild(card);
      }
    } catch (err) {
      list.innerHTML = `<div class="card-box">Fehler: ${escapeHtml(err.message)}</div>`;
    }
  }

  async function triggerWorkerNow() {
    try {
      const res = await api("/api/worker/run", { method: "POST" });
      toast(`Geprüft (${res.checked_feeds} Shows): ${res.downloaded || 0} neu gestartet, ${res.deleted || 0} erledigte erkannt.`);
      refreshStatus();
      if (state.tab === "feeds") loadFeeds();
      if (state.tab === "activity") loadActivity();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  document.getElementById("btnRunWorker").addEventListener("click", triggerWorkerNow);
  document.getElementById("btnRunWorker2").addEventListener("click", triggerWorkerNow);

  // ---------- ACTIVITY TAB ----------
  async function loadActivity() {
    const list = document.getElementById("activityList");
    try {
      const data = await api("/api/activity");
      const items = data.items || [];
      if (!items.length) {
        list.innerHTML = `<div class="card-box">Noch keine Einträge.</div>`;
        return;
      }
      list.innerHTML = items
        .map(
          (it) => `
          <div class="act-item ${it.level === "error" ? "error" : ""}">
            <div>
              ${it.feed_title ? `<strong>${escapeHtml(it.feed_title)}</strong> · ` : ""}
              <span>${escapeHtml(it.message)}</span>
            </div>
            <span class="act-time">${formatRelativeTime(it.created_at)}</span>
          </div>`
        )
        .join("");
    } catch (err) {
      list.innerHTML = `<div class="card-box">Fehler: ${escapeHtml(err.message)}</div>`;
    }
  }

  // ---------- RSS MODAL ----------
  const rssModal = document.getElementById("rssModal");
  const openModal = () => { rssModal.classList.remove("hidden"); document.getElementById("rssUrlInput").focus(); };
  const closeModal = () => rssModal.classList.add("hidden");

  document.getElementById("openRssModalBtn").addEventListener("click", openModal);
  document.getElementById("openRssModalBtn2").addEventListener("click", openModal);
  document.getElementById("closeRssModal").addEventListener("click", closeModal);
  document.getElementById("cancelRssModal").addEventListener("click", closeModal);

  document.getElementById("addRssForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const url = document.getElementById("rssUrlInput").value.trim();
    const category = document.getElementById("rssCategoryInput").value;
    const mode = document.getElementById("rssModeInput").value;
    try {
      const res = await api("/api/feeds/add-rss", {
        method: "POST",
        body: JSON.stringify({
          feed_url: url,
          category,
          mode,
          auto_next: mode !== "manual",
          keep_ahead: state.status?.settings?.default_keep_ahead || 2,
        }),
      });
      document.getElementById("rssUrlInput").value = "";
      closeModal();
      toast(`Hinzugefügt: ${res.tracked.title}`);
      refreshStatus();
      if (state.tab === "feeds") loadFeeds();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Boot
  refreshStatus();
  loadDeck();
})();
