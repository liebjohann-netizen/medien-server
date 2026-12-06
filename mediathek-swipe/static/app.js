const state = {
  channel: "all",
  topic: "all",
  duration: "all",
  query: "",
  deck: [],
  loading: false,
  swiping: false,
  downloads: [],
};

const $ = (sel) => document.querySelector(sel);

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatDuration(sec) {
  const s = Number(sec || 0);
  if (!s) return "";
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h > 0 ? `${h} Std. ${m} Min.` : `${m} Min.`;
}

function formatBytes(b) {
  const n = Number(b || 0);
  if (!n) return "";
  if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(2)} GB`;
  return `${(n / 1024 ** 2).toFixed(0)} MB`;
}

function formatDate(ts) {
  if (!ts) return "";
  try {
    return new Date(ts * 1000).toLocaleDateString("de-DE", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
    });
  } catch {
    return "";
  }
}

function toast(msg) {
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  $("#toastContainer").appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

async function api(url, opts = {}) {
  const r = await fetch(url, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || `HTTP ${r.status}`);
  return data;
}

async function refreshStatus() {
  try {
    const s = await api("/api/status");
    const active = s.active_downloads > 0 ? ` · ${s.active_downloads} lädt…` : "";
    $("#libraryPillText").textContent = `${s.mediathek_count} Videos im Ordner${active}`;
    $("#downloadsBadge").textContent = String(s.downloaded_count + s.active_downloads);
  } catch {}
}

async function loadDeck() {
  if (state.loading) return;
  state.loading = true;
  $("#deckArea").innerHTML = '<div class="card-skeleton">Durchsuche ARD, ZDF, ARTE, 3sat, funk &amp; Phoenix…</div>';
  try {
    const params = new URLSearchParams({
      channel: state.channel,
      topic: state.topic,
      duration: state.duration,
      q: state.query,
      limit: "24",
    });
    const data = await api(`/api/discover?${params.toString()}`);
    state.deck = data.items || [];
    renderTopCard();
  } catch (err) {
    $("#deckArea").innerHTML = `<div class="card-skeleton">Fehler beim Laden: ${escapeHtml(err.message)}</div>`;
  } finally {
    state.loading = false;
  }
}

async function hydrateThumb(item, cardEl) {
  if (!item.website_url || item.thumb_url) return;
  try {
    const data = await api(`/api/thumb?url=${encodeURIComponent(item.website_url)}`);
    if (data.thumb_url) {
      item.thumb_url = data.thumb_url;
      const poster = cardEl.querySelector(".card-poster");
      if (poster && !poster.querySelector("img")) {
        const img = document.createElement("img");
        img.src = data.thumb_url;
        img.alt = item.title;
        img.onerror = () => img.remove();
        poster.prepend(img);
        const fb = poster.querySelector(".card-poster-fallback");
        if (fb) fb.style.display = "none";
      }
    }
  } catch {}
}

function renderTopCard() {
  const area = $("#deckArea");
  const item = state.deck[0];
  if (!item) {
    area.innerHTML =
      '<div class="card-skeleton">Keine weiteren Treffer für diesen Filter.<br><br>Wähle ein anderes Thema/einen anderen Sender oder setze Verworfene zurück.</div>';
    return;
  }

  const chLabel = (item.channel || "ÖRR").replace(".DE", "");
  const dur = formatDuration(item.duration);
  const dateStr = formatDate(item.timestamp);
  const metaParts = [dateStr, item.quality, item.size_estimate ? formatBytes(item.size_estimate) : ""]
    .filter(Boolean)
    .join(" · ");

  area.innerHTML = `
    <article class="media-card" id="activeCard">
      <div class="card-poster">
        ${item.thumb_url ? `<img src="${escapeHtml(item.thumb_url)}" alt="${escapeHtml(item.title)}" />` : ""}
        <div class="card-poster-fallback" ${item.thumb_url ? 'style="display:none"' : ""}>
          <div class="big-ch">${escapeHtml(chLabel)}</div>
          <div>${escapeHtml(item.topic || "Öffentlich-Rechtliche Mediathek")}</div>
        </div>
        <div class="poster-badges">
          <span class="ch-badge">${escapeHtml(chLabel)}</span>
          ${dur ? `<span class="dur-badge">${escapeHtml(dur)}</span>` : ""}
        </div>
      </div>
      <div class="card-body">
        ${item.topic ? `<div class="card-topic">${escapeHtml(item.topic)}</div>` : ""}
        <h2 class="card-title">${escapeHtml(item.title)}</h2>
        ${metaParts ? `<div class="card-meta">${escapeHtml(metaParts)}</div>` : ""}
        <p class="card-desc">${escapeHtml(item.description || "Keine Beschreibung vorhanden.")}</p>
        <div class="card-links">
          <span class="muted">${state.deck.length} weitere in der Warteschlange</span>
          ${item.website_url ? `<a href="${escapeHtml(item.website_url)}" target="_blank" rel="noopener">In der Mediathek ansehen ↗</a>` : ""}
        </div>
      </div>
    </article>
  `;

  const card = $("#activeCard");
  hydrateThumb(item, card);
  // Prefetch next card thumbnail
  if (state.deck[1] && state.deck[1].website_url && !state.deck[1].thumb_url) {
    api(`/api/thumb?url=${encodeURIComponent(state.deck[1].website_url)}`)
      .then((d) => { if (d.thumb_url) state.deck[1].thumb_url = d.thumb_url; })
      .catch(() => {});
  }
}

async function doSwipe(action) {
  if (state.swiping || !state.deck.length) return;
  const item = state.deck[0];
  state.swiping = true;

  const card = $("#activeCard");
  if (card) card.classList.add(action === "right" ? "fly-right" : "fly-left");

  try {
    await api("/api/swipe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        item_id: item.item_id,
        action,
        title: item.title,
        channel: item.channel,
        topic: item.topic,
        duration: item.duration,
        website_url: item.website_url,
        video_url: item.video_url,
        thumb_url: item.thumb_url || "",
      }),
    });
    if (action === "right") {
      toast(`Download gestartet: „${item.title.slice(0, 42)}“`);
    }
    state.deck.shift();
    setTimeout(() => {
      renderTopCard();
      state.swiping = false;
      if (state.deck.length <= 2) loadDeck();
      refreshStatus();
    }, 180);
  } catch (err) {
    if (card) card.classList.remove("fly-right", "fly-left");
    state.swiping = false;
    toast(`Fehler: ${err.message}`);
  }
}

async function doUndo() {
  try {
    const res = await api("/api/swipe/undo", { method: "POST" });
    toast(`Zurückgeholt: „${(res.restored?.title || "").slice(0, 42)}“`);
    await loadDeck();
  } catch (err) {
    toast(err.message);
  }
}

async function loadDownloads() {
  try {
    const data = await api("/api/downloads");
    state.downloads = data.downloads || [];
    renderDownloads();
  } catch (err) {
    $("#downloadsList").innerHTML = `<p class="muted">Fehler: ${escapeHtml(err.message)}</p>`;
  }
}

function renderDownloads() {
  const list = $("#downloadsList");
  if (!state.downloads.length) {
    list.innerHTML = '<p class="muted">Noch keine Videos über MediathekSwipe geladen. Swipe einfach bei einer spannenden Doku nach rechts!</p>';
    return;
  }
  const statusLabel = {
    queued: "In Warteschlange…",
    downloading: "Lädt herunter…",
    done: "Fertig · OfflineMedia",
    failed: "Fehlgeschlagen",
  };
  list.innerHTML = state.downloads
    .map((d) => {
      const ch = (d.channel || "ÖRR").replace(".DE", "");
      const meta = [ch, formatDuration(d.duration), formatBytes(d.size_bytes)].filter(Boolean).join(" · ");
      return `
        <div class="dl-row">
          ${d.thumb_url ? `<img class="dl-thumb" src="${escapeHtml(d.thumb_url)}" alt="" />` : '<div class="dl-thumb"></div>'}
          <div class="dl-info">
            <div class="dl-title">${escapeHtml(d.title)}</div>
            <div class="dl-meta">${escapeHtml(meta)} ${d.error ? `· ${escapeHtml(d.error)}` : ""}</div>
          </div>
          <span class="dl-status ${escapeHtml(d.status)}">${escapeHtml(statusLabel[d.status] || d.status)}</span>
          <button class="btn danger" data-del="${escapeHtml(d.item_id)}">Löschen</button>
        </div>
      `;
    })
    .join("");

  list.querySelectorAll("[data-del]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.getAttribute("data-del");
      if (!confirm("Video von Laptop & Handy löschen?")) return;
      try {
        await api(`/api/downloads/${encodeURIComponent(id)}`, { method: "DELETE" });
        toast("Gelöscht.");
        await loadDownloads();
        await refreshStatus();
      } catch (err) {
        toast(err.message);
      }
    });
  });
}

function bindChipGroup(sel, key) {
  document.querySelectorAll(`${sel} .chip`).forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(`${sel} .chip`).forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state[key] = btn.dataset.val;
      loadDeck();
    });
  });
}

document.querySelectorAll(".nav-tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".nav-tab").forEach((t) => t.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    tab.classList.add("active");
    $(`#tab-${tab.dataset.tab}`).classList.add("active");
    if (tab.dataset.tab === "downloads") loadDownloads();
  });
});

bindChipGroup("#channelFilters", "channel");
bindChipGroup("#topicFilters", "topic");
bindChipGroup("#durationFilters", "duration");

$("#searchForm").addEventListener("submit", (e) => {
  e.preventDefault();
  state.query = $("#searchInput").value.trim();
  loadDeck();
});

$("#btnResetLeft").addEventListener("click", async () => {
  const res = await api("/api/swipes/reset-left", { method: "POST" });
  toast(`${res.cleared} verworfene Einträge zurückgesetzt.`);
  loadDeck();
});

$("#btnLeft").addEventListener("click", () => doSwipe("left"));
$("#btnRight").addEventListener("click", () => doSwipe("right"));
$("#btnUndo").addEventListener("click", () => doUndo());

document.addEventListener("keydown", (e) => {
  if (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA") return;
  if (!$("#tab-swipe").classList.contains("active")) return;
  if (e.key === "ArrowLeft") doSwipe("left");
  else if (e.key === "ArrowRight") doSwipe("right");
  else if (e.key.toLowerCase() === "z") doUndo();
});

setInterval(() => {
  refreshStatus();
  if ($("#tab-downloads").classList.contains("active")) loadDownloads();
}, 4000);

refreshStatus();
loadDeck();
