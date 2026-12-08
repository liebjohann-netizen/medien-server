(() => {
  const host = window.location.hostname || "localhost";
  const isTailscaleHttps = window.location.protocol === "https:" && host.endsWith(".ts.net");

  const ICONS = {
    youtube: `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><rect x="2.5" y="5" width="19" height="14" rx="3"/><polygon points="10 9.2 15.5 12 10 14.8 10 9.2" fill="currentColor" stroke="none"/></svg>`,
    tv: `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><rect x="2.5" y="6" width="19" height="13" rx="2.5"/><polyline points="8.5 2.5 12 6 15.5 2.5"/></svg>`,
    headphones: `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M4 15v-3a8 8 0 0 1 16 0v3"/><rect x="2.5" y="14" width="4" height="6" rx="1.5"/><rect x="17.5" y="14" width="4" height="6" rx="1.5"/></svg>`,
    book: `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v16.5H6.5A2.5 2.5 0 0 0 4 21V5.5z"/><path d="M4 18.5A2.5 2.5 0 0 1 6.5 16H20"/></svg>`,
    download: `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12"/><polyline points="7 11 12 16 17 11"/><path d="M4 19h16"/></svg>`,
    sync: `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/></svg>`,
    arrow: `<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="7" y1="17" x2="17" y2="7"/><polyline points="8 7 17 7 17 16"/></svg>`,
  };

  // Muted, clearly distinguishable shades for the dark storage bar & legend
  const STORAGE_SHADES = {
    YouTube: "#E4E4E8",
    Podcasts: "#6B9BD2",
    Hoerbuecher: "#D9A45B",
    Buecher: "#6BBF8E",
  };

  // Diagramm-Farben: validiert (dataviz validate_palette.js, dark, Fläche #131316) – feste Reihenfolge
  const STAT_COLORS = { YouTube: "#338ced", Mediathek: "#e76624", Audio: "#00a888", Bibliothek: "#d28e05" };

  function fmtClock(ts) {
    if (!ts) return "–";
    const d = new Date(ts * 1000);
    const hm = d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
    const dayDiff = Math.round((new Date(d).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 86400000);
    return dayDiff === 0 ? hm : dayDiff === 1 ? `morgen ${hm}` : `${d.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit" })} ${hm}`;
  }

  function fmtMins(sec) {
    const m = Math.max(0, Math.round(sec / 60));
    return m >= 60 ? `${Math.floor(m / 60)} Std. ${m % 60} Min.` : `${m} Min.`;
  }

  function renderStats(stats) {
    if (!stats) return;
    const set = (id, v) => (document.getElementById(id).textContent = v);
    const days = stats.days || [];
    const sum = (r) => stats.sources.reduce((a, s) => a + (r[s] || 0), 0);
    set("statYtToday", String(days.length ? days[days.length - 1].YouTube : 0));
    set("statYtAvg", String(stats.youtube_avg7).replace(".", ","));
    set("statYtCap", `heute ${stats.capacity_per_day} geplant`);
    set("statAllToday", String(stats.today));
    set("statAllSub", `gestern ${stats.yesterday} · Ø ${String(stats.avg7).replace(".", ",")}/Tag`);
    set("statBlocks", String(stats.blocks7));
    set("statTotal", String(stats.sources.reduce((a, s) => a + (stats.total[s] || 0), 0)));
    set("statTotalSub", stats.sources.map((s) => `${s} ${stats.total[s] || 0}`).join(" · "));
    document.getElementById("statTotalSub").title = document.getElementById("statTotalSub").textContent;

    // Zeitplan: Gesamtüberblick + pro Tag aufklappbar (alle Videos der Warteschlange & gesperrte)
    const hm = (ts) => new Date(ts * 1000).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
    const when = (ts) => {
      const d = new Date(ts * 1000);
      const today = d.toDateString() === new Date().toDateString();
      return (today ? "heute" : d.toLocaleDateString("de-DE", { weekday: "short", day: "2-digit", month: "2-digit" })) + " " + hm(ts);
    };
    const ps = stats.plan_summary || {};
    const pd = stats.plan_days || [];
    const parts = [];
    if (ps.waiting) {
      parts.push(`<b>${ps.waiting}</b> warten`);
      if (ps.next) parts.push(`nächster Start <b>${when(ps.next[0])}</b> (${ps.next[1]} Videos)`);
      parts.push(ps.end ? `alle da <b>${when(ps.end)}</b>` : "reicht über übermorgen hinaus");
    }
    const skipped = (ps.log || []).filter((e) => e.skipped).map((e) => `${hm(e.at)} ${escHtml(e.skipped)}`);
    if (skipped.length) parts.push(`ausgelassen: ${skipped.join(", ")}`);
    document.getElementById("statForecast").innerHTML = ps.waiting
      ? `<b>Zeitplan (YouTube):</b> ${parts.join(" · ")} <span class="stat-note">· feste Startzeiten, ca. alle 4 Std. 2–5 Videos, nachts nie</span>`
      : `<b>Zeitplan (YouTube):</b> nichts wartet${ps.next ? ` · nächster Start ${when(ps.next[0])}` : ""}`;
    document.getElementById("statClusters").innerHTML = pd
      .map((day) => {
        const d = new Date(day.date + "T12:00:00");
        const isToday = day.date === new Date().toLocaleDateString("sv-SE");
        const label = isToday ? "Heute" : d.toLocaleDateString("de-DE", { weekday: "short", day: "2-digit", month: "2-digit" });
        const folders = day.folders.map(([f, n]) => `${escHtml(f)} ${n}`).join(" · ");
        const rows = day.videos
          .map((v) => `<li><span class="cl-clock">${hm(v.at)}</span> ${v.audio ? "🎧 " : ""}${escHtml(v.title || "")}
            <span class="cl-age">· ${escHtml(v.folder || (v.audio ? "YouTube Audio" : "Unsortiert"))}${v.uploaded ? " · " + uploadedText(v.uploaded) : ""}</span></li>`)
          .join("");
        return `<li><details${isToday ? " open" : ""}><summary><span class="cl-time">${label}</span>
          <span class="cl-folder">${folders}</span><span class="cl-count">${day.count} ${day.count === 1 ? "Video" : "Videos"}</span></summary>
          <ul>${rows}</ul></details></li>`;
      })
      .join("");

    // Gestapelte Balken, 14 Tage, eine Achse
    const max = Math.max(1, ...days.map(sum));
    const chart = document.getElementById("statChart");
    chart.innerHTML = days
      .map((r) => {
        const total = sum(r);
        const d = new Date(r.date + "T12:00:00");
        const label = d.toLocaleDateString("de-DE", { weekday: "short", day: "2-digit" }).replace(".", "");
        const tip = [
          d.toLocaleDateString("de-DE", { weekday: "long", day: "2-digit", month: "2-digit" }),
          `${total} Downloads · ${fmtBytes(r.bytes)}`,
          ...stats.sources.filter((s) => r[s]).map((s) => `${s}: ${r[s]}`),
          r.blocks ? `429-Sperren: ${r.blocks}` : "",
        ].filter(Boolean).join("\n");
        const segs = stats.sources
          .filter((s) => r[s] > 0)
          .map((s) => `<span class="stat-seg" style="height:${(r[s] / max) * 100}%;background:${STAT_COLORS[s]}"></span>`)
          .join("");
        return `<div class="stat-col" title="${escHtml(tip)}">
            <span class="stat-val">${total || ""}</span>
            <div class="stat-stack">${segs}</div>
            <span class="stat-day">${escHtml(label)}</span>
          </div>`;
      })
      .join("");
    document.getElementById("statLegend").innerHTML = stats.sources
      .map((s) => `<span class="stat-key"><i style="background:${STAT_COLORS[s]}"></i>${escHtml(s)}</span>`)
      .join("");
    document.getElementById("statTable").innerHTML =
      `<tr><th>Tag</th>${stats.sources.map((s) => `<th>${escHtml(s)}</th>`).join("")}<th>429</th><th>Daten</th></tr>` +
      days
        .slice()
        .reverse()
        .map(
          (r) => `<tr><td>${escHtml(new Date(r.date + "T12:00:00").toLocaleDateString("de-DE", { weekday: "short", day: "2-digit", month: "2-digit" }))}</td>${stats.sources
            .map((s) => `<td>${r[s] || "–"}</td>`)
            .join("")}<td>${r.blocks || "–"}</td><td>${r.bytes ? escHtml(fmtBytes(r.bytes)) : "–"}</td></tr>`
        )
        .join("");
  }

  const SERVER_ONLY_SHADE = "#9D8CE0";

  function renderLibrary(lib) {
    const section = document.getElementById("librarySection");
    section.classList.toggle("hidden", lib.length === 0);
    const onPhone = lib.filter((t) => t.phone_videos > 0).length;
    document.getElementById("libraryHint").textContent = `${onPhone}/${lib.length} Themen auf dem Handy`;
    document.getElementById("libraryTopics").innerHTML = lib
      .map((t) => {
        const full = t.phone_videos >= t.videos;
        const none = t.phone_videos === 0;
        const state = none ? "nur Server" : full ? "auf dem Handy" : `${t.phone_videos}/${t.videos} auf dem Handy`;
        return `
        <div class="ondemand-row${none ? "" : " on"}">
          <div class="ondemand-copy">
            <span class="ondemand-name">${escHtml(t.topic)}</span>
            <span class="ondemand-meta">${escHtml(t.collection)} · ${t.videos} Videos · ${escHtml(fmtBytes(t.bytes))}</span>
          </div>
          <span class="ondemand-state">${escHtml(state)}</span>
          <button class="btn sm ${none || !full ? "primary" : "secondary"}" type="button"
            data-coll="${escHtml(t.collection)}" data-topic="${escHtml(t.topic)}" data-on="${full ? "0" : "1"}">
            ${full ? "Vom Handy nehmen" : none ? "Aufs Handy" : "Rest aufs Handy"}
          </button>
        </div>`;
      })
      .join("");
  }

  const VALID_SETTINGS_CATS = ["sort", "automation", "cleanup", "maintenance"];

  let latestData = null;
  let refreshTimer = null;
  let downloadsRunning = false;
  let quickAudioOnly = false;
  let activeSettingsCat = "sort";

  function tileUrl(svc) {
    if (isTailscaleHttps) {
      const tp = svc.ts_port || svc.port;
      return tp === 443 ? `https://${host}` : `https://${host}:${tp}`;
    }
    return `http://${host}:${svc.port}`;
  }

  function fmtBytes(bytes) {
    if (!bytes || bytes <= 0) return "0 MB";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    let val = bytes;
    while (val >= 1024 && i < units.length - 1) {
      val /= 1024;
      i++;
    }
    return `${val.toFixed(i >= 3 ? 2 : 1).replace(".", ",")} ${units[i]}`;
  }

  function escHtml(str) {
    return String(str ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function toast(msg, type = "ok") {
    const wrap = document.getElementById("toastWrap");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    wrap.appendChild(el);
    setTimeout(() => el.remove(), 3400);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const text = await res.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { detail: text };
    }
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    return data;
  }

  // ---- View & Settings Category Navigation ----
  function setSettingsCategory(cat, updateHash = true) {
    const nextCat = VALID_SETTINGS_CATS.includes(cat) ? cat : "sort";
    activeSettingsCat = nextCat;
    document.querySelectorAll(".settings-nav-btn").forEach((btn) => {
      const active = btn.dataset.cat === nextCat;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    document.querySelectorAll(".settings-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.dataset.panel === nextCat);
    });
    if (updateHash && document.getElementById("viewSettings").classList.contains("active")) {
      try {
        window.location.hash = `#settings/${nextCat}`;
      } catch {}
    }
  }

  function setView(name, settingsCat = null) {
    document.querySelectorAll(".seg-btn").forEach((btn) => {
      const active = btn.dataset.view === name;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    document.getElementById("viewOverview").classList.toggle("active", name === "overview");
    document.getElementById("viewSettings").classList.toggle("active", name === "settings");

    if (name === "settings") {
      setSettingsCategory(settingsCat || activeSettingsCat, false);
      try {
        window.location.hash = `#settings/${activeSettingsCat}`;
      } catch {}
    } else {
      try {
        window.location.hash = "";
      } catch {}
    }
  }

  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => setView(btn.dataset.view));
  });
  document.querySelectorAll(".settings-nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => setSettingsCategory(btn.dataset.cat, true));
  });

  function applyHashRoute() {
    const h = window.location.hash || "";
    if (h.startsWith("#settings")) {
      const parts = h.split("/");
      const cat = parts[1] && VALID_SETTINGS_CATS.includes(parts[1]) ? parts[1] : activeSettingsCat;
      setView("settings", cat);
    }
  }
  applyHashRoute();

  // ---- Helper: Render single-select chip group (preserves custom saved values) ----
  function renderChipGroup(containerId, options, currentVal, onSelect, customLabelFn = null) {
    const el = document.getElementById(containerId);
    if (!el) return;

    const list = [...options];
    if (
      currentVal !== undefined &&
      currentVal !== null &&
      !list.some((o) => o.value === currentVal)
    ) {
      const label = customLabelFn ? customLabelFn(currentVal) : String(currentVal);
      list.push({ value: currentVal, label });
      if (typeof currentVal === "number") {
        list.sort((a, b) => Number(a.value) - Number(b.value));
      }
    }

    el.innerHTML = "";
    for (const opt of list) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `chip${opt.value === currentVal ? " selected" : ""}`;
      btn.textContent = opt.label;
      btn.addEventListener("click", () => onSelect(opt.value));
      el.appendChild(btn);
    }
  }

  // ---- Helper: Save hub setting immediately ----
  async function saveHubSetting(patch, confirmMsg = "Gespeichert") {
    try {
      const res = await api("/api/settings", {
        method: "PATCH",
        body: JSON.stringify(patch),
      });
      if (latestData) {
        latestData.settings = res.settings;
        renderOverview(latestData);
        renderSettings(latestData);
        scheduleAutoRefresh(res.settings.auto_refresh_seconds);
      }
      toast(confirmMsg);
    } catch (err) {
      toast(err.message, "err");
      loadOverview(true);
    }
  }

  async function saveAudioSetting(patch, confirmMsg = "AudioSwipe gespeichert") {
    try {
      await api("/api/audio-settings", {
        method: "PATCH",
        body: JSON.stringify(patch),
      });
      toast(confirmMsg);
      loadOverview(true);
    } catch (err) {
      toast(err.message, "err");
      loadOverview(true);
    }
  }

  // ---- Friendly MeTube status label ----
  function friendlyDlStatus(item) {
    if (item.percent != null) return `Lädt ${Math.round(item.percent)}%`;
    const st = String(item.status || "").toLowerCase();
    if (st === "postprocessing") return "Pause / Vorbereitung";
    if (st === "queued" || st === "pending") return "Warteschlange";
    if (st === "downloading") return "Lädt…";
    return item.status || "Aktiv";
  }

  // Upload-Datum + Alter, z. B. "hochgeladen 04.06.2026 (vor 6 Mon.)"
  function uploadedText(iso) {
    if (!iso) return "";
    const d = new Date(iso + "T12:00:00");
    const days = Math.floor((Date.now() - d) / 86400000);
    const age = days < 1 ? "heute" : days < 31 ? `vor ${days} T.` : days < 365 ? `vor ${Math.floor(days / 30.4)} Mon.` : `vor ${(days / 365.25).toFixed(1).replace(".", ",")} J.`;
    return `hochgeladen ${d.toLocaleDateString("de-DE")} (${age})`;
  }

  function guardSummaryText(metube, stats) {
    const blocked = metube?.blocked_count || 0;
    if (blocked <= 0) return "";
    return `${blocked} Videos von YouTube gesperrt (429): kommen zurück in die Warteliste, der nächste Start fällt aus`;
  }

  // ---- Service Meta Helper ----
  function serviceMetaText(svc, data) {
    const storage = data.storage || {};
    const folderMap = Object.fromEntries((storage.folders || []).map((f) => [f.id, f]));
    const audio = data.audio_swipe;
    const book = data.book_swipe;
    const mediathek = data.mediathek_swipe;
    const metube = data.metube;

    if (svc.id === "companion") {
      const ps = data.stats?.plan_summary || {};
      const parts = [];
      if (metube?.queue_count) parts.push(`${metube.queue_count} lädt`);
      if (ps.waiting) parts.push(`${ps.waiting} warten`);
      if (ps.next) parts.push(`nächster Start ${fmtClock(ps.next[0])}`);
      return parts.join(" · ") || `${folderMap["YouTube"]?.items ?? 0} Videos`;
    }
    if (svc.id === "mediathek-swipe") {
      const mItems = storage.mediathek?.items ?? mediathek?.mediathek_count ?? 0;
      const dlTxt = mediathek && mediathek.active_downloads > 0 ? ` · ${mediathek.active_downloads} lädt` : "";
      return `${mItems} Beiträge${dlTxt}`;
    }
    if (svc.id === "audio-swipe") {
      if (audio) {
        const dlTxt = audio.active_downloads > 0 ? ` · ${audio.active_downloads} lädt` : "";
        return `${audio.tracked_count || 0} Serien · ${audio.local_episodes_count || 0} Folgen${dlTxt}`;
      }
      return "Dienst offline";
    }
    if (svc.id === "book-swipe") {
      const b = folderMap["Buecher"];
      const cnt = b ? b.items : book?.kavita_library_count || 0;
      return `${cnt} Bücher`;
    }
    if (svc.id === "syncthing") {
      const stv = storage.syncthing_versions;
      return "Geräte-Sync aktiv";
    }
    return `Port :${svc.port}`;
  }

  // ---- Build Primary App Card (4-col compact launcher) ----
  function buildAppCard(svc, data) {
    const a = document.createElement("a");
    a.className = "app-card";
    a.href = tileUrl(svc);
    a.target = "_blank";
    a.rel = "noopener";
    a.title = svc.subtitle || svc.name;

    const iconSvg = ICONS[svc.icon] || ICONS.download;
    const meta = serviceMetaText(svc, data);
    const dotClass = svc.online ? "online" : "offline";
    const statusLabel = svc.online ? "Online" : "Offline";
    const shortName = svc.name;

    a.innerHTML = `
      <div class="app-top">
        <div class="app-icon">${iconSvg}</div>
        <div class="app-right" title="${statusLabel}">
          <span class="status-dot ${dotClass}" aria-label="${statusLabel}"></span>
          ${ICONS.arrow}
        </div>
      </div>
      <div class="app-body">
        <div class="app-name">${escHtml(shortName)}</div>
        <div class="app-meta">${escHtml(meta)}</div>
      </div>
    `;
    return a;
  }

  // ---- Build Compact Secondary System Row ----
  function buildSystemRow(svc, data) {
    const a = document.createElement("a");
    a.className = "system-row";
    a.href = tileUrl(svc);
    a.target = "_blank";
    a.rel = "noopener";

    const iconSvg = ICONS[svc.icon] || ICONS.download;
    const meta = serviceMetaText(svc, data);
    const dotClass = svc.online ? "online" : "offline";
    const statusLabel = svc.online ? "Online" : "Offline";

    a.innerHTML = `
      <div class="system-icon">${iconSvg}</div>
      <div class="system-copy">
        <span class="system-name">${escHtml(svc.name)}</span>
        <span class="system-meta">${escHtml(meta)}</span>
      </div>
      <div class="system-right" title="${statusLabel}">
        <span class="status-dot ${dotClass}" aria-label="${statusLabel}"></span>
        ${ICONS.arrow}
      </div>
    `;
    return a;
  }

  // ---- Render Overview ----
  function renderOverview(data) {
    const services = data.services || [];
    const storage = data.storage || {};
    const folders = storage.folders || [];
    const om = data.offlinemedia || {};
    const audio = data.audio_swipe;
    const mediathek = data.mediathek_swipe;
    const metube = data.metube;
    const settings = data.settings || {};

    // Topbar calm summary
    const onlineCount = services.filter((s) => s.online).length;
    const allOnline = services.length > 0 && onlineCount === services.length;
    const summaryDot = document.getElementById("summaryDot");
    summaryDot.className = `status-dot ${allOnline ? "online" : "offline"}`;
    document.getElementById("summaryText").textContent =
      `${allOnline ? "Alle Dienste online" : `${services.length - onlineCount} Dienst(e) offline`} · ${fmtBytes(storage.disk_free_bytes)} frei`;

    const servicesHint = document.getElementById("servicesStatusHint");
    servicesHint.textContent = allOnline ? "" : `${onlineCount}/${services.length} online`;

    // Shared storage numbers
    const ytTrash = storage.youtube_trash || { bytes: 0, files: 0 };
    const stVers = storage.syncthing_versions || { bytes: 0, files: 0 };
    const trashTotalBytes = (ytTrash.bytes || 0) + (stVers.bytes || 0);
    const freeGb = (storage.disk_free_bytes || 0) / (1024 ** 3);
    const warnGb = settings.disk_warn_free_gb ?? 20;
    const isLowDisk = storage.disk_total_bytes > 0 && freeGb < warnGb;

    // Contextual Alerts: Active downloads (one progress bar per video) + Download-Wächter status
    // pct: 0–100 = Balken, null + running = laufender Streifen, null + !running = wartet
    const pctOf = (done, total) => (total > 0 ? Math.min(100, (done / total) * 100) : null);
    const activeItems = [];
    if (metube && Array.isArray(metube.active)) {
      metube.active.forEach((item) => {
        const st = String(item.status || "").toLowerCase();
        const pct = item.percent != null ? item.percent : null;
        let meta;
        let barPct = pct;
        if (pct != null) {
          const parts = [`${Math.round(pct)} %`];
          if (item.size) parts.push(`${fmtBytes((item.size * pct) / 100)} von ${fmtBytes(item.size)}`);
          if (item.speed) parts.push(`${fmtBytes(item.speed)}/s`);
          if (item.eta) parts.push(`noch ${fmtMins(item.eta)}`);
          meta = parts.join(" · ");
        } else if (item.started) {
          meta = "Download ist gestartet";
        } else {
          meta = st === "downloading" ? "Lädt…" : "Warteschlange";
        }
        if (item.uploaded) meta += ` · ${uploadedText(item.uploaded)}`;
        activeItems.push({
          source: item.folder || "YouTube",
          title: item.title,
          meta,
          pct: barPct,
          running: pct != null || st === "downloading",
        });
      });
    }
    for (const d of mediathek?.downloads || []) {
      const pct = pctOf(d.done, d.total);
      activeItems.push({
        source: "Mediathek",
        title: d.title,
        meta: d.status === "downloading" ? (pct != null ? `${Math.round(pct)} %` : "Lädt…") : "Warteschlange",
        pct,
        running: d.status === "downloading",
      });
    }
    for (const d of audio?.downloads || []) {
      const pct = pctOf(d.done, d.total);
      activeItems.push({
        source: d.feed_title || "Audio",
        title: d.title,
        meta: pct != null ? `${Math.round(pct)} % · ${fmtBytes(d.done)} / ${fmtBytes(d.total)}` : d.done ? fmtBytes(d.done) : "Startet…",
        pct,
        running: true,
      });
    }
    for (const d of storage.library_downloads || []) {
      activeItems.push({
        source: `${d.collection} · nur Server`,
        title: `${d.collection}-Bibliothek: ${d.current}`,
        meta: `${d.done} / ${d.total} Videos`,
        pct: pctOf(d.done, d.total),
        running: true,
      });
    }

    downloadsRunning = activeItems.some((it) => it.running);
    const guardNote = guardSummaryText(metube, data.stats);
    renderStats(data.stats);
    // YouTube-Downloads werden im Companion verwaltet: alle YouTube-Links im Cockpit führen dorthin
    const companion = services.find((s) => s.id === "companion");
    document.querySelectorAll(".yt-open").forEach((a) => {
      a.hidden = !companion;
      if (companion) a.href = tileUrl(companion);
    });
    const activeSection = document.getElementById("activeDownloadsSection");
    const activeList = document.getElementById("activeDownloadsList");
    if (activeItems.length > 0 || guardNote) {
      activeSection.classList.remove("hidden");
      document.getElementById("activeDownloadsHint").textContent =
        activeItems.length > 0 ? `${activeItems.length} aktiv` : "Wächter pausiert";
      const rowsHtml = activeItems
        .map(
          (it) => `
          <div class="dl-row${it.running ? "" : " waiting"}">
            <div class="dl-line">
              <span class="dl-title">${escHtml(it.title)}</span>
              <span class="dl-meta">${escHtml(it.source)} · ${escHtml(it.meta)}</span>
            </div>
            <div class="dl-bar${it.pct == null && it.running ? " indeterminate" : ""}">
              <span style="width:${it.pct != null ? it.pct.toFixed(1) : 0}%"></span>
            </div>
          </div>`
        )
        .join("");
      const guardHtml = guardNote ? `<div class="dl-guard-note">${escHtml(guardNote)}</div>` : "";
      activeList.innerHTML = rowsHtml + guardHtml;
    } else {
      activeSection.classList.add("hidden");
      activeList.innerHTML = "";
    }

    // Contextual Alerts: Unsorted files
    const unsorted = om.unsorted || { videos: 0, books: 0 };
    const unsortedTotal = (unsorted.videos || 0) + (unsorted.books || 0);
    const unsortedBanner = document.getElementById("unsortedBanner");
    if (unsortedTotal > 0) {
      unsortedBanner.classList.remove("hidden");
      const parts = [];
      if (unsorted.videos > 0) parts.push(`${unsorted.videos} Video(s)`);
      if (unsorted.books > 0) parts.push(`${unsorted.books} Buch/Bücher`);
      document.getElementById("unsortedTitle").textContent = `${unsortedTotal} unsortierte Datei(en) im Hauptordner`;
      document.getElementById("unsortedSub").textContent = `${parts.join(" und ")} warten auf Einordnung.`;
    } else {
      unsortedBanner.classList.add("hidden");
    }

    // Contextual Alerts: Low disk warning
    const diskWarnBanner = document.getElementById("diskWarnBanner");
    if (isLowDisk) {
      diskWarnBanner.classList.remove("hidden");
      document.getElementById("diskWarnSub").textContent =
        `Nur noch ${fmtBytes(storage.disk_free_bytes)} von ${fmtBytes(storage.disk_total_bytes)} frei (Schwelle: ${warnGb} GB).`;
    } else {
      diskWarnBanner.classList.add("hidden");
    }

    // Tier 1: Services
    const discoverGrid = document.getElementById("discoverTiles");
    const systemGrid = document.getElementById("systemTiles");
    discoverGrid.innerHTML = "";
    systemGrid.innerHTML = "";
    for (const svc of services) {
      if (svc.group === "system") {
        systemGrid.appendChild(buildSystemRow(svc, data));
      } else {
        discoverGrid.appendChild(buildAppCard(svc, data));
      }
    }

    // Tier 2 Left: Upload & Quick URL target selector (preserve selection)
    const targetSel = document.getElementById("uploadTargetSelect");
    const prevSel = targetSel.value || "auto";
    const vFolders = om.video_folders || [];
    targetSel.innerHTML = `<option value="auto">Automatisch</option>`;
    const optGroupAudio = document.createElement("optgroup");
    optGroupAudio.label = "Audio";
    optGroupAudio.innerHTML = `
      <option value="Hoerbuecher">Audio → Hörbücher</option>
      <option value="Podcasts">Audio → Podcasts</option>
    `;
    targetSel.appendChild(optGroupAudio);
    if (vFolders.length > 0) {
      const optGroupVid = document.createElement("optgroup");
      optGroupVid.label = "Video-Kategorie";
      for (const vf of vFolders) {
        const opt = document.createElement("option");
        opt.value = vf;
        opt.textContent = `Video → ${vf}`;
        optGroupVid.appendChild(opt);
      }
      targetSel.appendChild(optGroupVid);
    }
    if ([...targetSel.options].some((o) => o.value === prevSel)) {
      targetSel.value = prevSel;
    }

    // Tier 2 Right: Unified Library & Storage Card
    const lib = storage.library || [];
    const serverOnlyBytes = lib.reduce((a, t) => a + (t.bytes - t.phone_bytes), 0);
    const phoneBytes = storage.total_media_bytes || 0;
    document.getElementById("mediaTotalLabel").textContent = fmtBytes(phoneBytes + serverOnlyBytes);
    const phonePct = phoneBytes + serverOnlyBytes > 0 ? Math.round((phoneBytes / (phoneBytes + serverOnlyBytes)) * 100) : 100;
    const ph = storage.phone;
    const phState = !ph ? "" : ph.missing ? `${ph.missing} fehlen noch` : "alles da";
    const phSeen = !ph ? "" : ph.connected ? "verbunden" : ph.last_seen ? `zuletzt verbunden ${fmtClock(ph.last_seen)}` : "noch nie verbunden";
    document.getElementById("phoneSyncLine").innerHTML = ph
      ? `<span><b>Handy: ${ph.expected} Videos</b> · ${escHtml(phState)}</span><span>${escHtml(phSeen)}</span>`
      : "<span>Handy-Status unbekannt (Syncthing nicht erreichbar)</span>";
    document.getElementById("phoneSyncLine").classList.toggle("warn", !!ph?.missing);
    document.getElementById("phoneSplitLine").innerHTML =
      `<span><b>Auf dem Handy</b> ${escHtml(fmtBytes(phoneBytes))} · ${phonePct} %</span>` +
      `<span><b>Nur auf dem Server</b> ${escHtml(fmtBytes(serverOnlyBytes))}</span>`;
    renderLibrary(lib);
    const diskLine = document.getElementById("diskLine");
    diskLine.classList.toggle("warn", isLowDisk);
    diskLine.textContent = `${fmtBytes(storage.disk_free_bytes)} frei von ${fmtBytes(storage.disk_total_bytes)}`;

    const bar = document.getElementById("storageBar");
    bar.classList.toggle("disk-warn", isLowDisk);
    bar.innerHTML = "";
    // Bar = whole disk: media segments, then other used space, rest stays empty (= free)
    const total = storage.disk_total_bytes || 0;

    const rowsEl = document.getElementById("libraryRows");
    rowsEl.innerHTML = "";

    const spCount = om.southpark?.local_count || 0;
    const medCount = storage.mediathek?.items || 0;
    const ytAudioCount = storage.youtube_audio?.items || 0;
    const bk = om.books || {};

    for (const f of folders) {
      const shade = STORAGE_SHADES[f.id] || "#63636B";
      if (total > 0 && f.bytes > 0) {
        const seg = document.createElement("div");
        seg.className = "storage-seg";
        seg.style.width = `${Math.max(0.6, (f.bytes / total) * 100)}%`;
        seg.style.background = shade;
        seg.title = `${f.label}: ${fmtBytes(f.bytes)}`;
        bar.appendChild(seg);
      }

      const subParts = [`${f.items} ${f.unit || ""}`.trim()];
      if (f.id === "YouTube") {
        if (ytAudioCount > 0) subParts.push(`${ytAudioCount} YouTube Audio`);
        if (medCount > 0) subParts.push(`${medCount} Mediathek`);
        if (spCount > 0) subParts.push(`${spCount} South Park`);
      } else if (f.id === "Podcasts" && audio && audio.tracked_count > 0) {
        subParts.push(`${audio.tracked_count} Serien`);
      } else if (f.id === "Buecher") {
        if (bk.read_count > 0) {
          subParts.push(`${bk.read_count} gelesen`);
        } else if (bk.meta_indexed > 0) {
          subParts.push(`${bk.meta_indexed} indexiert`);
        }
      }

      const row = document.createElement("div");
      row.className = "lib-row";
      row.innerHTML = `
        <div class="lib-row-left">
          <span class="swatch" style="background:${shade}"></span>
          <span class="lib-name">${escHtml(f.label)}</span>
        </div>
        <span class="lib-count">${escHtml(subParts.join(" · "))}</span>
        <span class="lib-size${f.bytes > 0 ? "" : " empty"}">${escHtml(fmtBytes(f.bytes))}</span>
      `;
      rowsEl.appendChild(row);
    }

    if (serverOnlyBytes > 0) {
      const seg = document.createElement("div");
      seg.className = "storage-seg";
      seg.style.width = `${Math.max(0.6, (serverOnlyBytes / total) * 100)}%`;
      seg.style.background = SERVER_ONLY_SHADE;
      seg.title = `Bibliothek, nur Server: ${fmtBytes(serverOnlyBytes)}`;
      bar.appendChild(seg);
      const row = document.createElement("div");
      row.className = "lib-row";
      row.innerHTML = `
        <div class="lib-row-left">
          <span class="swatch" style="background:${SERVER_ONLY_SHADE}"></span>
          <span class="lib-name">Bibliothek</span>
        </div>
        <span class="lib-count">nur Server · ${lib.reduce((a, t) => a + t.videos - t.phone_videos, 0)} Videos</span>
        <span class="lib-size">${escHtml(fmtBytes(serverOnlyBytes))}</span>`;
      rowsEl.appendChild(row);
    }

    const otherUsed = total - (storage.disk_free_bytes || 0) - phoneBytes - serverOnlyBytes;
    if (total > 0 && otherUsed > 0) {
      const seg = document.createElement("div");
      seg.className = "storage-seg";
      seg.style.width = `${(otherUsed / total) * 100}%`;
      seg.style.background = "#4A4A52";
      seg.title = `Sonstiges (System, Programme): ${fmtBytes(otherUsed)}`;
      bar.appendChild(seg);
    }

    // Footer: Sync events + Trash jump link
    const ev = om.events || {};
    document.getElementById("syncSummaryLine").textContent =
      ev.total > 0
        ? `Rückkanal: ${ev.total} Events (${ev.likes || 0} Likes · ${ev.neutral || 0} Neutral · ${ev.dislikes || 0} Dislikes)`
        : "YouTube-Rückkanal bereit";

    const maintBtn = document.getElementById("btnOpenMaintenance");
    maintBtn.classList.toggle("warn", isLowDisk);
    document.getElementById("trashSummaryLine").textContent =
      trashTotalBytes > 0 ? `Papierkörbe: ${fmtBytes(trashTotalBytes)}` : "Wartung";
  }

  // ---- Render Settings ----
  function renderSettings(data) {
    const s = data.settings || {};
    const audio = data.audio_swipe;
    const book = data.book_swipe;
    const mediathek = data.mediathek_swipe;
    const metube = data.metube;
    const storage = data.storage || {};
    const om = data.offlinemedia || {};

    // Sidebar badges
    const uns = om.unsorted || { videos: 0, books: 0 };
    const unsTotal = (uns.videos || 0) + (uns.books || 0);
    const badgeSort = document.getElementById("badgeSort");
    if (unsTotal > 0) {
      badgeSort.textContent = String(unsTotal);
      badgeSort.classList.remove("hidden");
    } else {
      badgeSort.classList.add("hidden");
    }

    const ytTrash = storage.youtube_trash || { files: 0, bytes: 0 };
    const stv = storage.syncthing_versions || { files: 0, bytes: 0 };
    const orph = om.orphans || { count: 0, bytes: 0 };
    const maintBytes = (ytTrash.bytes || 0) + (stv.bytes || 0) + (orph.bytes || 0);
    const maintCount = (ytTrash.files || 0) + (stv.files || 0) + (orph.count || 0);
    const badgeMaint = document.getElementById("badgeMaintenance");
    if (maintBytes >= 100 * 1024 * 1024) {
      badgeMaint.textContent = fmtBytes(maintBytes);
      badgeMaint.classList.remove("hidden");
    } else if (maintCount > 0) {
      badgeMaint.textContent = String(maintCount);
      badgeMaint.classList.remove("hidden");
    } else {
      badgeMaint.classList.add("hidden");
    }

    // 1. Auto-Sort & Upload
    document.getElementById("sortStatusLine").textContent =
      unsTotal > 0
        ? `${uns.videos || 0} Video(s) und ${uns.books || 0} Buch/Bücher unsortiert`
        : "Alle Videos und Bücher sind einsortiert.";

    document.getElementById("setAutoSortEnabled").checked = s.auto_sort_enabled !== false;
    document.getElementById("setAutoSortOnUpload").checked = s.auto_sort_on_upload !== false;
    document.getElementById("setAutoSortVideos").checked = s.auto_sort_videos !== false;
    document.getElementById("setAutoSortBooks").checked = s.auto_sort_books !== false;

    renderChipGroup(
      "chipsAudioUploadTarget",
      [
        { value: "Hoerbuecher", label: "Hörbücher" },
        { value: "Podcasts", label: "Podcasts" },
      ],
      s.upload_audio_target || "Hoerbuecher",
      (val) => saveHubSetting({ upload_audio_target: val }, `Audio-Uploads → ${val === "Hoerbuecher" ? "Hörbücher" : "Podcasts"}`)
    );

    // 2. AudioSwipe & South Park
    const audioAutoEl = document.getElementById("setAudioAutoNext");
    if (audio && audio.settings) {
      audioAutoEl.disabled = false;
      audioAutoEl.checked = !!audio.settings.default_auto_next;
      const activeTxt = audio.active_downloads > 0 ? ` · ${audio.active_downloads} lädt` : "";
      document.getElementById("audioStatusLine").textContent =
        `${audio.tracked_count || 0} Serie(n) · ${audio.local_episodes_count || 0} Folge(n) lokal${activeTxt}`;

      renderChipGroup(
        "chipsAudioKeepAhead",
        [
          { value: 1, label: "1 Folge" },
          { value: 2, label: "2 Folgen" },
          { value: 3, label: "3 Folgen" },
          { value: 5, label: "5 Folgen" },
        ],
        audio.settings.default_keep_ahead,
        (val) => saveAudioSetting({ default_keep_ahead: val }, `Vorausladen: ${val} Folge(n)`),
        (v) => `${v} Folgen`
      );

      renderChipGroup(
        "chipsAudioInterval",
        [
          { value: 5, label: "5 Min" },
          { value: 10, label: "10 Min" },
          { value: 30, label: "30 Min" },
          { value: 60, label: "60 Min" },
        ],
        audio.settings.worker_interval_minutes ?? 10,
        (val) => saveAudioSetting({ worker_interval_minutes: val }, `Prüf-Intervall: ${val} Min`),
        (v) => `${v} Min`
      );
    } else {
      audioAutoEl.disabled = true;
      document.getElementById("audioStatusLine").textContent = "AudioSwipe momentan nicht erreichbar.";
      document.getElementById("chipsAudioKeepAhead").innerHTML = `<span class="muted">Dienst offline</span>`;
      document.getElementById("chipsAudioInterval").innerHTML = `<span class="muted">Dienst offline</span>`;
    }

    const sp = om.southpark || {};
    document.getElementById("southparkCard").hidden = !sp.available;
    const lastEp = sp.last_episode ? ` · zuletzt ausgeliefert: ${sp.last_episode}` : "";
    document.getElementById("southparkStatusLine").textContent =
      `${sp.local_count || 0} Folge(n) lokal${lastEp}`;
    document.getElementById("setSouthparkEnabled").checked = s.southpark_enabled !== false;
    renderChipGroup(
      "chipsSouthparkTarget",
      [
        { value: 2, label: "2 Folgen" },
        { value: 4, label: "4 Folgen" },
        { value: 6, label: "6 Folgen" },
        { value: 8, label: "8 Folgen" },
      ],
      s.southpark_target_count ?? 4,
      (val) => saveHubSetting({ southpark_target_count: val }, `South Park Puffer: ${val} Folgen`),
      (v) => `${v} Folgen`
    );

    // 3. Videos & Cleanup Rules
    const retDays = s.youtube_retention_days ?? 0;
    document.getElementById("ytCleanupStatusLine").textContent =
      retDays > 0
        ? `Verschiebt Videos nach ${retDays} Tagen in den Papierkorb`
        : "Alters-Bereinigung ist derzeit deaktiviert";

    renderChipGroup(
      "chipsYtRetention",
      [
        { value: 0, label: "Aus" },
        { value: 7, label: "7 Tage" },
        { value: 14, label: "14 Tage" },
        { value: 30, label: "30 Tage" },
        { value: 60, label: "60 Tage" },
        { value: 90, label: "90 Tage" },
      ],
      retDays,
      (val) => saveHubSetting({ youtube_retention_days: val }, val === 0 ? "Alters-Bereinigung aus" : `Videos nach ${val} Tagen in Papierkorb`),
      (v) => `${v} Tage`
    );

    renderChipGroup(
      "chipsYtTrash",
      [
        { value: 0, label: "Sofort" },
        { value: 3, label: "3 Tage" },
        { value: 7, label: "7 Tage" },
        { value: 14, label: "14 Tage" },
        { value: 30, label: "30 Tage" },
      ],
      s.youtube_trash_days ?? 7,
      (val) => saveHubSetting({ youtube_trash_days: val }, val === 0 ? "Papierkorb: sofort endgültig" : `Papierkorb: ${val} Tage`),
      (v) => `${v} Tage`
    );

    const protectedSet = new Set(s.youtube_protected_folders || []);
    const allFolders = Array.from(new Set([...(om.video_folders || []), ...protectedSet]));
    const protWrap = document.getElementById("chipsProtectedFolders");
    protWrap.innerHTML = "";
    if (allFolders.length === 0) {
      protWrap.innerHTML = `<span class="muted">Noch keine Video-Unterordner vorhanden.</span>`;
    } else {
      for (const fname of allFolders) {
        const btn = document.createElement("button");
        btn.type = "button";
        const isOn = protectedSet.has(fname);
        btn.className = `chip${isOn ? " selected" : ""}`;
        btn.textContent = fname;
        btn.addEventListener("click", () => {
          const next = new Set(s.youtube_protected_folders || []);
          if (next.has(fname)) next.delete(fname);
          else next.add(fname);
          saveHubSetting(
            { youtube_protected_folders: Array.from(next) },
            next.has(fname) ? `„${fname}“ geschützt` : `Schutz für „${fname}“ entfernt`
          );
        });
        protWrap.appendChild(btn);
      }
    }

    renderChipGroup(
      "chipsCleanupInterval",
      [
        { value: 1, label: "1 Std" },
        { value: 6, label: "6 Std" },
        { value: 12, label: "12 Std" },
        { value: 24, label: "24 Std" },
      ],
      s.cleanup_interval_hours ?? 6,
      (val) => saveHubSetting({ cleanup_interval_hours: val }, `Aufräum-Intervall: alle ${val} Std`),
      (v) => `${v} Std`
    );

    document.getElementById("setAutoOrphans").checked = s.auto_delete_orphan_sidecars !== false;

    // 4. Maintenance & Cockpit
    document.getElementById("ytTrashLine").textContent =
      ytTrash.files > 0
        ? `${ytTrash.files} Datei(en) (${fmtBytes(ytTrash.bytes)}) im Papierkorb.`
        : "Papierkorb ist leer.";
    document.getElementById("btnEmptyTrash").disabled = ytTrash.files === 0;

    document.getElementById("stversionsDesc").textContent =
      stv.files > 0
        ? `${stv.files} archivierte Datei(en) (${fmtBytes(stv.bytes)}) in den 4 Medien-Ordnern.`
        : "Keine alten Dateiversionen vorhanden.";
    document.getElementById("btnEmptyStVersions").disabled = stv.files === 0;

    document.getElementById("orphansDesc").textContent =
      orph.count > 0
        ? `${orph.count} verwaiste Datei(en) (${fmtBytes(orph.bytes)}) ohne zugehöriges Video.`
        : "Keine verwaisten Vorschaubilder gefunden.";
    document.getElementById("btnCleanOrphans").disabled = orph.count === 0;

    const doneCnt = metube ? metube.done_count : null;
    document.getElementById("metubeClearDesc").textContent =
      doneCnt !== null
        ? `${doneCnt} erledigte YouTube-Einträge (Dateien bleiben erhalten).`
        : "YouTube-Downloader momentan nicht erreichbar.";
    document.getElementById("btnClearMetube").disabled = !doneCnt;

    const btnResetAudio = document.getElementById("btnResetAudioSwipes");
    const btnResetBook = document.getElementById("btnResetBookSwipes");
    const btnResetMediathek = document.getElementById("btnResetMediathekSwipes");

    btnResetAudio.textContent = audio ? `AudioSwipe (${audio.swiped_left_count || 0})` : "AudioSwipe (offline)";
    btnResetAudio.disabled = !audio || !(audio.swiped_left_count > 0);

    btnResetBook.textContent = book ? `BookSwipe (${book.swiped_left_count || 0})` : "BookSwipe (offline)";
    btnResetBook.disabled = !book || !(book.swiped_left_count > 0);

    btnResetMediathek.textContent = mediathek
      ? `MediathekSwipe (${mediathek.swiped_left_count || 0})`
      : "MediathekSwipe (offline)";
    btnResetMediathek.disabled = !mediathek || !(mediathek.swiped_left_count > 0);

    renderChipGroup(
      "chipsDiskWarn",
      [
        { value: 10, label: "10 GB" },
        { value: 20, label: "20 GB" },
        { value: 50, label: "50 GB" },
        { value: 100, label: "100 GB" },
      ],
      s.disk_warn_free_gb ?? 20,
      (val) => saveHubSetting({ disk_warn_free_gb: val }, `Speicherwarnung unter ${val} GB`),
      (v) => `${v} GB`
    );

    renderChipGroup(
      "chipsAutoRefresh",
      [
        { value: 0, label: "Aus" },
        { value: 15, label: "15 Sek" },
        { value: 30, label: "30 Sek" },
        { value: 60, label: "60 Sek" },
      ],
      s.auto_refresh_seconds ?? 30,
      (val) => saveHubSetting({ auto_refresh_seconds: val }, val === 0 ? "Auto-Aktualisierung aus" : `Aktualisierung alle ${val} Sek`),
      (v) => `${v} Sek`
    );
  }

  // ---- Auto-refresh ----
  function scheduleAutoRefresh(seconds) {
    if (refreshTimer) {
      clearInterval(refreshTimer);
      refreshTimer = null;
    }
    const sec = Number(seconds) || 0;
    if (sec >= 5) {
      refreshTimer = setInterval(() => {
        if (!document.hidden) loadOverview(true);
      }, sec * 1000);
    }
  }

  // ---- Load Overview ----
  async function loadOverview(silent = false) {
    const btn = document.getElementById("btnRefresh");
    if (!silent) btn.classList.add("spinning");
    try {
      const data = await api("/api/overview");
      latestData = data;
      renderOverview(data);
      renderSettings(data);
      const sec = data.settings?.auto_refresh_seconds ?? 30;
      // Solange etwas lädt: alle 5 s, damit die Fortschrittsbalken live laufen (0 = aus bleibt aus)
      scheduleAutoRefresh(downloadsRunning && sec > 0 ? Math.min(sec, 5) : sec);
    } catch (err) {
      if (!silent) toast(`Laden fehlgeschlagen: ${err.message}`, "err");
    } finally {
      btn.classList.remove("spinning");
    }
  }

  // ---- Bind Static Event Listeners ----
  document.getElementById("btnRefresh").addEventListener("click", () => loadOverview(false));
  document.getElementById("libraryTopics").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-topic]");
    if (!btn) return;
    const onPhone = btn.dataset.on === "1";
    btn.disabled = true;
    try {
      const res = await api("/api/library/phone", {
        method: "POST",
        body: JSON.stringify({ collection: btn.dataset.coll, topic: btn.dataset.topic, on_phone: onPhone }),
      });
      toast(onPhone ? `${res.changed} Videos gehen per Sync aufs Handy` : `${res.changed} Videos vom Handy genommen, bleiben auf dem Server`);
      loadOverview(false);
    } catch (err) {
      toast(err.message, "err");
      btn.disabled = false;
    }
  });
  document.getElementById("btnOpenMaintenance").addEventListener("click", () => setView("settings", "maintenance"));
  document.getElementById("btnBannerMaintenance").addEventListener("click", () => setView("settings", "maintenance"));

  // Toggle switches
  document.getElementById("setAudioAutoNext").addEventListener("change", (e) => {
    saveAudioSetting({ default_auto_next: e.target.checked }, e.target.checked ? "Auto-Next aktiviert" : "Auto-Next deaktiviert");
  });
  document.getElementById("setAutoOrphans").addEventListener("change", (e) => {
    saveHubSetting({ auto_delete_orphan_sidecars: e.target.checked });
  });
  document.getElementById("setAutoSortEnabled").addEventListener("change", (e) => {
    saveHubSetting({ auto_sort_enabled: e.target.checked });
  });
  document.getElementById("setAutoSortOnUpload").addEventListener("change", (e) => {
    saveHubSetting({ auto_sort_on_upload: e.target.checked });
  });
  document.getElementById("setAutoSortVideos").addEventListener("change", (e) => {
    saveHubSetting({ auto_sort_videos: e.target.checked });
  });
  document.getElementById("setAutoSortBooks").addEventListener("change", (e) => {
    saveHubSetting({ auto_sort_books: e.target.checked });
  });
  document.getElementById("setSouthparkEnabled").addEventListener("change", (e) => {
    saveHubSetting(
      { southpark_enabled: e.target.checked },
      e.target.checked ? "South Park Auto-Refill aktiv" : "South Park Auto-Refill pausiert"
    );
  });

  // Action buttons
  document.getElementById("btnRunAudioWorker").addEventListener("click", async () => {
    try {
      const res = await api("/api/audio-worker/run", { method: "POST" });
      toast(`AudioSwipe geprüft: ${res.downloaded || 0} gestartet, ${res.deleted || 0} erledigt.`);
      loadOverview(true);
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("btnRunYtCleanup").addEventListener("click", async () => {
    try {
      const res = await api("/api/youtube/cleanup", { method: "POST" });
      toast(
        `Aufgeräumt: ${res.moved_to_trash || 0} in Papierkorb, ${res.purged_from_trash || 0} gelöscht, ${res.orphans_removed || 0} verwaist.`
      );
      loadOverview(true);
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("btnEmptyTrash").addEventListener("click", async () => {
    try {
      const res = await api("/api/youtube/empty-trash", { method: "POST" });
      toast(`YouTube-Papierkorb geleert: ${res.removed} Datei(en), ${fmtBytes(res.freed_bytes)} frei.`);
      loadOverview(true);
    } catch (err) {
      toast(err.message, "err");
    }
  });

  async function triggerSort() {
    try {
      const res = await api("/api/sort/run", { method: "POST" });
      const total = (res.books_sorted || 0) + (res.videos_sorted || 0);
      toast(
        total > 0
          ? `Sortiert: ${res.videos_sorted || 0} Video(s), ${res.books_sorted || 0} Buch/Bücher.`
          : "Nichts zu sortieren – alles bereits eingeordnet."
      );
      loadOverview(true);
    } catch (err) {
      toast(err.message, "err");
    }
  }

  document.getElementById("btnRunSort").addEventListener("click", triggerSort);
  document.getElementById("btnBannerSort").addEventListener("click", triggerSort);

  document.getElementById("btnEmptyStVersions").addEventListener("click", async () => {
    try {
      const res = await api("/api/syncthing/empty-versions", { method: "POST" });
      toast(`Syncthing-Papierkorb geleert: ${res.removed} Datei(en), ${fmtBytes(res.freed_bytes)} frei.`);
      loadOverview(true);
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("btnCleanOrphans").addEventListener("click", async () => {
    try {
      const res = await api("/api/orphans/clean", { method: "POST" });
      toast(`Bereinigt: ${res.removed} Datei(en), ${fmtBytes(res.freed_bytes)} frei.`);
      loadOverview(true);
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("btnClearMetube").addEventListener("click", async () => {
    try {
      await api("/api/metube/clear", { method: "POST" });
      toast("YouTube-Verlauf geleert.");
      loadOverview(true);
    } catch (err) {
      toast(err.message, "err");
    }
  });

  async function resetSwipes(serviceId, label) {
    try {
      const res = await api(`/api/swipe/reset/${serviceId}`, { method: "POST" });
      toast(`${label}: ${res.removed || 0} Links-Swipes zurückgesetzt.`);
      loadOverview(true);
    } catch (err) {
      toast(err.message, "err");
    }
  }

  document.getElementById("btnResetAudioSwipes").addEventListener("click", () => resetSwipes("audio-swipe", "AudioSwipe"));
  document.getElementById("btnResetBookSwipes").addEventListener("click", () => resetSwipes("book-swipe", "BookSwipe"));
  document.getElementById("btnResetMediathekSwipes").addEventListener("click", () => resetSwipes("mediathek-swipe", "MediathekSwipe"));

  // ---- Quick URL Download (MeTube) ----
  const quickAudioBtn = document.getElementById("quickAudioToggle");
  quickAudioBtn.addEventListener("click", () => {
    quickAudioOnly = !quickAudioOnly;
    quickAudioBtn.setAttribute("aria-pressed", quickAudioOnly ? "true" : "false");
  });

  document.getElementById("quickUrlForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = document.getElementById("quickUrlInput");
    const btn = document.getElementById("btnQuickUrl");
    const url = input.value.trim();
    if (!url) return;
    const sel = document.getElementById("uploadTargetSelect").value;
    const folder = sel !== "auto" && sel !== "Hoerbuecher" && sel !== "Podcasts" ? sel : "";
    btn.disabled = true;
    try {
      const res = await api("/api/metube/add", {
        method: "POST",
        body: JSON.stringify({ url, folder, audio_only: quickAudioOnly }),
      });
      input.value = "";
      const targetFolder = res?.folder || folder;
      toast(`Wartet auf den nächsten Start${targetFolder ? ` → ${targetFolder}` : ""} · sofort laden geht im YouTube Downloader`);
      loadOverview(true);
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  // ---- Drag & Drop Upload ----
  function uploadFile(file) {
    const row = document.createElement("div");
    row.className = "drop-item";
    row.innerHTML = `
      <span class="drop-item-name"></span>
      <span class="drop-item-status">0%</span>
      <div class="drop-bar-track"><div class="drop-bar-fill"></div></div>
    `;
    row.querySelector(".drop-item-name").textContent = file.name;
    const statusEl = row.querySelector(".drop-item-status");
    const fillEl = row.querySelector(".drop-bar-fill");
    document.getElementById("dropList").prepend(row);

    const target = document.getElementById("uploadTargetSelect").value || "auto";
    const qs = new URLSearchParams({ name: file.name });
    if (target && target !== "auto") qs.set("folder", target);

    return new Promise((done) => {
      const xhr = new XMLHttpRequest();
      xhr.open("PUT", `/api/upload?${qs.toString()}`);
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) {
          const pct = Math.round((100 * e.loaded) / e.total);
          fillEl.style.width = `${pct}%`;
          statusEl.textContent = `${pct}%`;
        }
      };
      xhr.onload = () => {
        let d = {};
        try {
          d = JSON.parse(xhr.responseText);
        } catch {}
        if (xhr.status < 300) {
          fillEl.style.width = "100%";
          fillEl.classList.add("done");
          statusEl.textContent = `→ ${d.folder}`;
        } else {
          statusEl.textContent = d.detail || `Fehler ${xhr.status}`;
          statusEl.classList.add("err");
        }
        done();
      };
      xhr.onerror = () => {
        statusEl.textContent = "Verbindung unterbrochen";
        statusEl.classList.add("err");
        done();
      };
      xhr.send(file);
    });
  }

  async function uploadAll(files) {
    for (const f of files) await uploadFile(f);
    loadOverview(true);
  }

  let dragDepth = 0;
  window.addEventListener("dragenter", (e) => {
    e.preventDefault();
    dragDepth++;
    document.body.classList.add("dragging");
  });
  window.addEventListener("dragleave", () => {
    if (--dragDepth <= 0) {
      dragDepth = 0;
      document.body.classList.remove("dragging");
    }
  });
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => {
    e.preventDefault();
    dragDepth = 0;
    document.body.classList.remove("dragging");
    if (e.dataTransfer.files.length) {
      setView("overview");
      uploadAll([...e.dataTransfer.files]);
    }
  });
  document.getElementById("dropInput").addEventListener("change", (e) => {
    if (e.target.files.length) uploadAll([...e.target.files]);
    e.target.value = "";
  });

  loadOverview(false);
})();
