(() => {
  const host = window.location.hostname || "localhost";
  const isTailscaleHttps = window.location.protocol === "https:" && host.endsWith(".ts.net");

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

  function toast(msg, type = "ok") {
    const wrap = document.getElementById("toastWrap");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    wrap.appendChild(el);
    setTimeout(() => el.remove(), 3800);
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

  function buildTile(svc, folderMap, audioStatus) {
    const a = document.createElement("a");
    a.className = "app-tile";
    a.href = tileUrl(svc);
    a.target = "_blank";
    a.rel = "noopener";
    a.style.setProperty("--tile-accent", svc.accent);

    let metaLeft = `Port :${svc.port}`;
    const f = folderMap[svc.folder];
    if (svc.id === "audio-swipe" && audioStatus) {
      metaLeft = `${audioStatus.tracked_count || 0} Serien · ${audioStatus.local_episodes_count || 0} Folgen`;
    } else if (svc.id === "book-swipe") {
      const b = folderMap["Buecher"];
      metaLeft = `${b?.files || 0} Bücher bereit`;
    } else if (svc.id === "syncthing") {
      metaLeft = "Ordner: ~/Medien";
    } else if (f) {
      metaLeft = `${f.files} Dateien · ${fmtBytes(f.bytes)}`;
    }

    a.innerHTML = `
      <div class="tile-top">
        <div class="tile-icon">${svc.icon}</div>
        <span class="status-pill ${svc.online ? "online" : ""}">
          <span class="status-dot"></span>
          ${svc.online ? "Online" : "Offline"}
        </span>
      </div>
      <div>
        <div class="tile-name">${svc.name}</div>
        <div class="tile-sub">${svc.subtitle}</div>
      </div>
      <div class="tile-foot">
        <span>${metaLeft}</span>
        <span class="tile-open">Öffnen ↗</span>
      </div>
    `;
    return a;
  }

  async function loadOverview() {
    try {
      const data = await api("/api/overview");
      const services = data.services || [];
      const storage = data.storage || {};
      const folders = storage.folders || [];
      const folderMap = Object.fromEntries(folders.map((f) => [f.id, f]));
      const audio = data.audio_swipe;
      const yt = data.youtube || {};

      // Summary line
      const onlineCount = services.filter((s) => s.online).length;
      document.getElementById("summaryLine").textContent =
        `${onlineCount}/${services.length} Apps online · ${fmtBytes(storage.total_media_bytes)} Medien · ${fmtBytes(storage.disk_free_bytes)} frei`;

      // Render tiles
      const grid = document.getElementById("appTiles");
      grid.innerHTML = "";
      for (const svc of services) {
        grid.appendChild(buildTile(svc, folderMap, audio));
      }

      // AudioSwipe controls
      if (audio && audio.settings) {
        document.getElementById("audioAutoNext").checked = !!audio.settings.default_auto_next;
        document.getElementById("audioKeepAhead").value = audio.settings.default_keep_ahead;
        const activeTxt = audio.active_downloads > 0 ? ` · ⏳ ${audio.active_downloads} lädt` : "";
        document.getElementById("audioStatusLine").textContent =
          `${audio.tracked_count || 0} Serie(n) · ${audio.local_episodes_count || 0} Folge(n) lokal${activeTxt}`;
      } else {
        document.getElementById("audioStatusLine").textContent = "AudioSwipe momentan nicht erreichbar.";
      }

      // YouTube controls
      document.getElementById("ytRetentionDays").value = yt.youtube_retention_days ?? 0;
      document.getElementById("ytTrashDays").value = yt.youtube_trash_days ?? 7;
      const trash = storage.youtube_trash || { files: 0, bytes: 0 };
      document.getElementById("ytTrashLine").textContent =
        trash.files > 0
          ? `Papierkorb: ${trash.files} Datei(en) (${fmtBytes(trash.bytes)})`
          : "Papierkorb ist leer.";

      // Storage bar
      document.getElementById("mediaTotalLabel").textContent = fmtBytes(storage.total_media_bytes);
      document.getElementById("diskLine").textContent =
        `Freier Festplattenplatz: ${fmtBytes(storage.disk_free_bytes)} von ${fmtBytes(storage.disk_total_bytes)}`;

      const bar = document.getElementById("storageBar");
      const legend = document.getElementById("storageLegend");
      bar.innerHTML = "";
      legend.innerHTML = "";
      const total = storage.total_media_bytes || 0;
      for (const f of folders) {
        if (total > 0 && f.bytes > 0) {
          const seg = document.createElement("div");
          seg.className = "storage-seg";
          seg.style.width = `${Math.max(1.5, (f.bytes / total) * 100)}%`;
          seg.style.background = f.color;
          seg.title = `${f.label}: ${fmtBytes(f.bytes)}`;
          bar.appendChild(seg);
        }
        const item = document.createElement("span");
        item.className = "legend-item";
        item.innerHTML = `<span class="swatch" style="background:${f.color}"></span><strong>${f.label}:</strong> ${fmtBytes(f.bytes)} (${f.files})`;
        legend.appendChild(item);
      }
    } catch (err) {
      toast(`Laden fehlgeschlagen: ${err.message}`, "err");
    }
  }

  document.getElementById("btnRefresh").addEventListener("click", loadOverview);

  document.getElementById("audioSettingsForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/audio-settings", {
        method: "PATCH",
        body: JSON.stringify({
          default_auto_next: document.getElementById("audioAutoNext").checked,
          default_keep_ahead: parseInt(document.getElementById("audioKeepAhead").value, 10),
        }),
      });
      toast("AudioSwipe Auto-Next-Regeln gespeichert!");
      loadOverview();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("btnRunAudioWorker").addEventListener("click", async () => {
    try {
      const res = await api("/api/audio-worker/run", { method: "POST" });
      toast(`AudioSwipe geprüft: ${res.downloaded || 0} neu gestartet, ${res.deleted || 0} erledigte erkannt.`);
      loadOverview();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("ytSettingsForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/youtube-settings", {
        method: "PATCH",
        body: JSON.stringify({
          youtube_retention_days: parseInt(document.getElementById("ytRetentionDays").value, 10) || 0,
          youtube_trash_days: parseInt(document.getElementById("ytTrashDays").value, 10) || 0,
        }),
      });
      toast("YouTube-Aufräumregeln gespeichert!");
      loadOverview();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("btnRunYtCleanup").addEventListener("click", async () => {
    try {
      const res = await api("/api/youtube/cleanup", { method: "POST" });
      toast(`YouTube geprüft: ${res.moved_to_trash} in Papierkorb, ${res.purged_from_trash} endgültig gelöscht.`);
      loadOverview();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("btnEmptyTrash").addEventListener("click", async () => {
    try {
      const res = await api("/api/youtube/empty-trash", { method: "POST" });
      toast(`Papierkorb geleert: ${res.removed} Eintrag/Einträge (${fmtBytes(res.freed_bytes)} frei).`);
      loadOverview();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  loadOverview();

  // ---- Drag & drop upload ----
  function uploadFile(file) {
    const row = document.createElement("div");
    row.className = "drop-item";
    row.innerHTML = `<span></span><span class="muted">0%</span><progress max="1" value="0"></progress>`;
    row.firstChild.textContent = file.name;
    const pct = row.children[1], bar = row.children[2];
    document.getElementById("dropList").prepend(row);
    return new Promise((done) => {
      const xhr = new XMLHttpRequest();
      xhr.open("PUT", `/api/upload?name=${encodeURIComponent(file.name)}`);
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) { bar.value = e.loaded / e.total; pct.textContent = `${Math.round(100 * e.loaded / e.total)}%`; } };
      xhr.onload = () => {
        let d = {}; try { d = JSON.parse(xhr.responseText); } catch {}
        if (xhr.status < 300) { bar.value = 1; pct.textContent = `→ ${d.folder}`; }
        else { pct.textContent = d.detail || `Fehler ${xhr.status}`; pct.className = "err"; }
        done();
      };
      xhr.onerror = () => { pct.textContent = "Verbindung weg"; pct.className = "err"; done(); };
      xhr.send(file);
    });
  }
  async function uploadAll(files) {
    for (const f of files) await uploadFile(f);
    loadOverview();
  }
  let dragDepth = 0;
  window.addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; document.body.classList.add("dragging"); });
  window.addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; document.body.classList.remove("dragging"); } });
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => {
    e.preventDefault(); dragDepth = 0; document.body.classList.remove("dragging");
    if (e.dataTransfer.files.length) uploadAll([...e.dataTransfer.files]);
  });
  document.getElementById("dropInput").addEventListener("change", (e) => { uploadAll([...e.target.files]); e.target.value = ""; });
})();
