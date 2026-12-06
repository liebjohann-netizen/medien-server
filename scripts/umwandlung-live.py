#!/usr/bin/env python3
"""Live-Seite zur WebM→MP4-Umwandlung (scripts/webm-to-mp4.sh) → http://localhost:8086
Fortschritt der aktuellen Datei = Leseposition von ffmpeg in der WebM (/proc/<pid>/fdinfo).
Fertig = Dateien mit „() “-Präfix, offen = restliche .webm.
/sync = Syncthing-Stand Laptop → Handy (für die Anzeige oben in OfflineMedia)."""
import json, os, re, threading, time, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.expanduser(os.environ.get("ROOT", "~/Medien/YouTube"))
PRIO_FILE = os.path.expanduser("~/.cache/webm-to-mp4/priority.txt")
ID = re.compile(r"\s*\[[\w-]{11}\]$")
ST_CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "syncthing", "config.xml")
PHONE = os.environ.get("PHONE_NAME", "Xiaomi 15")


def get(path, timeout=5):
    key = re.search(r"<apikey>([^<]+)", open(ST_CONFIG).read())[1]
    return json.load(urllib.request.urlopen(
        urllib.request.Request("http://127.0.0.1:8384/rest/" + path, headers={"X-API-Key": key}), timeout=timeout))


# Was das Handy gerade lädt: {folder: {datei: fertige Blöcke}} aus Syncthings RemoteDownloadProgress-Events
downloads, num_blocks = {}, {}


def watch_downloads():
    since = 0
    while True:
        try:
            for ev in get(f"events?events=RemoteDownloadProgress&since={since}&timeout=60", timeout=70):
                since = ev["id"]
                if ev["data"]["device"].startswith(phone_id()[:7]):
                    downloads[ev["data"]["folder"]] = (time.time(), ev["data"]["state"])
        except Exception:
            time.sleep(5)


def phone_id():
    return next(d["deviceID"] for d in get("config/devices") if d["name"] == PHONE)


def current_files():
    files = []
    for folder, (t, state) in list(downloads.items()):
        if time.time() - t > 30:  # Syncthing meldet alle paar Sekunden; älter = fertig/abgebrochen
            continue
        for name, blocks in state.items():
            if (folder, name) not in num_blocks:
                q = urllib.parse.urlencode({"folder": folder, "file": name})
                num_blocks[(folder, name)] = get(f"db/file?{q}")["global"]["numBlocks"] or 1
            files.append({"name": ID.sub("", os.path.splitext(os.path.basename(name))[0]).removeprefix("() "),
                          "frac": round(min(1, blocks / num_blocks[(folder, name)]), 3)})
    return sorted(files, key=lambda f: -f["frac"])


def sync():
    """Ist das Handy mit Syncthing verbunden, und wie viel fehlt ihm noch?"""
    dev = next(d["deviceID"] for d in get("config/devices") if d["name"] == PHONE)
    need_items = need_bytes = global_bytes = 0
    for f in get("config/folders"):
        if any(d["deviceID"] == dev for d in f["devices"]):
            c = get(f"db/completion?folder={f['id']}&device={dev}")
            need_items += c["needItems"]; need_bytes += c["needBytes"]; global_bytes += c["globalBytes"]
    return {
        "connected": get("system/connections")["connections"].get(dev, {}).get("connected", False),
        "needItems": need_items,
        "needBytes": need_bytes,
        "completion": round(100 * (1 - need_bytes / global_bytes), 1) if global_bytes else 100.0,
        "lastSeen": get("stats/device").get(dev, {}).get("lastSeen"),
        "files": current_files(),
    }


def current():
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if not open(f"/proc/{pid}/comm").read().startswith("ffmpeg"):
                continue
            for fd in os.listdir(f"/proc/{pid}/fd"):
                path = os.readlink(f"/proc/{pid}/fd/{fd}")
                if path.endswith(".webm"):
                    pos = int(re.search(r"pos:\s*(\d+)", open(f"/proc/{pid}/fdinfo/{fd}").read())[1])
                    return path, pos / max(1, os.path.getsize(path))
        except (OSError, TypeError):
            continue
    return None, 0.0


def read_prio(cur=None):
    if not os.path.exists(PRIO_FILE):
        return []
    out, seen = [], set()
    for line in open(PRIO_FILE):
        rel = line.strip()
        if not rel or rel in seen:
            continue
        p = rel if os.path.isabs(rel) else os.path.join(ROOT, rel)
        if os.path.isfile(p) and p != cur:
            seen.add(rel)
            out.append(rel)
    return out


def update_prio(action, rel):
    cur, _ = current()
    prio = read_prio(cur)
    if action == "del":
        prio = [x for x in prio if x != rel]
    else:
        full = os.path.realpath(os.path.join(ROOT, rel))
        if not full.startswith(os.path.realpath(ROOT) + os.sep) or not os.path.isfile(full) or not full.endswith(".webm"):
            return prio
        if action == "top":
            prio = [rel] + [x for x in prio if x != rel]
        elif action == "add" and rel not in prio:
            prio.append(rel)
    os.makedirs(os.path.dirname(PRIO_FILE), exist_ok=True)
    tmp = PRIO_FILE + ".tmp"
    with open(tmp, "w") as f:
        f.write("\n".join(prio) + ("\n" if prio else ""))
    os.replace(tmp, PRIO_FILE)
    return prio


def status():
    done, todo = {}, {}
    for d, ds, fs in os.walk(ROOT):
        ds[:] = [x for x in ds if not x.startswith(".st")]
        folder = os.path.relpath(d, ROOT)
        for f in fs:
            if f.startswith("() ") and f.endswith(".mp4"):
                done.setdefault(folder, []).append(ID.sub("", f[3:-4]))
            elif f.endswith(".webm"):
                full = os.path.join(d, f)
                todo.setdefault(folder, []).append((ID.sub("", f[:-5]), full, os.path.relpath(full, ROOT)))
    cur, frac = current()
    prio = read_prio(cur)
    prio_idx = {r: i + 1 for i, r in enumerate(prio)}
    folders = []
    for folder in sorted(set(done) | set(todo)):
        items = [{"t": t, "s": "ok"} for t in sorted(done.get(folder, []))]
        items += [{"t": t, "s": "cur" if p == cur else "open", "r": r, "q": prio_idx.get(r)} for t, p, r in sorted(todo.get(folder, []))]
        folders.append({"name": folder, "items": items})
    return {
        "done": sum(map(len, done.values())),
        "total": sum(map(len, done.values())) + sum(map(len, todo.values())),
        "current": ID.sub("", os.path.basename(cur)[:-5]) if cur else None,
        "frac": round(frac, 4),
        "prio": [{"r": r, "t": ID.sub("", os.path.basename(r)[:-5])} for r in prio],
        "folders": folders,
    }


PAGE = """<!DOCTYPE html><html lang=de><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Umwandlung</title><style>
body{margin:0;padding:20px;background:#0a0a0c;color:#f2f2f4;font:15px system-ui,sans-serif;max-width:640px}
.big{font-size:30px;font-weight:600} .sub{color:#8a8a93;font-size:13px}
.bar{height:10px;border-radius:5px;background:#1b1b20;margin:10px 0 6px;overflow:hidden}
.bar div{height:100%;border-radius:5px;background:#3ecf6e;transition:width .8s}
.card{background:#131316;border-radius:14px;padding:16px;margin:18px 0}
.card .bar div{background:#f0a020} h3{margin:20px 0 6px;font-size:15px} h3 span{color:#8a8a93;font-weight:400}
ul{list-style:none;padding:0;margin:0} li{padding:3px 0;display:flex;align-items:center;gap:8px}
li span.t{flex:1;min-width:0} .ok{color:#3ecf6e} .open{color:#8a8a93} .cur{color:#f0a020;font-weight:600}
button.q{background:#1d1d24;color:#d0d0d8;border:1px solid #2c2c36;border-radius:6px;padding:1px 7px;font-size:12px;cursor:pointer;flex-shrink:0}
button.q:hover{background:#2a2a35;color:#fff} .badge{color:#3ecf6e;font-size:12px;font-weight:600;flex-shrink:0}
</style></head><body><div class=big id=head></div><div class=bar><div id=all></div></div><div class=sub>geschaute Videos werden übersprungen</div>
<div class=card id=card></div><div class=card id=queue style="display:none"></div><div id=list></div><script>
const esc=s=>s.replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));let last=null;
document.addEventListener('click',e=>{const b=e.target.closest('button[data-a]');if(b)prio(b.dataset.a,b.dataset.r)});
async function prio(action,rel){await fetch('prio',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,rel})});tick()}
async function tick(){const s=await (await fetch('status')).json();
head.textContent=`${s.done} von ${s.total} umgewandelt`;all.style.width=(100*s.done/Math.max(1,s.total))+'%';
let eta='';if(s.current&&last&&last.name===s.current&&s.frac>last.frac){const r=(s.frac-last.frac)/((Date.now()-last.t)/1000);
eta=` · noch ca. ${Math.ceil((1-s.frac)/r/60)} min`}
if(!last||last.name!==s.current||s.frac<last.frac)last={name:s.current,frac:s.frac,t:Date.now()};
card.innerHTML=s.current?`<div class=sub>Läuft gerade · ${Math.round(s.frac*100)} %${eta}</div><div style="margin-top:4px">${esc(s.current)}</div><div class=bar><div style="width:${s.frac*100}%"></div></div>`
:'<div class=sub>Umwandlung läuft gerade nicht</div>';
if(s.prio&&s.prio.length){queue.style.display='';queue.innerHTML='<div class=sub style="margin-bottom:8px">Als Nächstes (Warteschlange)</div><ul>'+
s.prio.map((p,i)=>`<li><span class=badge>#${i+1}</span><span class=t>${esc(p.t)}</span>`+
(i?`<button class=q title="Ganz nach oben" data-a="top" data-r="${esc(p.r)}">↑</button>`:'')+
`<button class=q title="Aus Warteschlange entfernen" data-a="del" data-r="${esc(p.r)}">×</button></li>`).join('')+'</ul>'}else{queue.style.display='none'}
list.innerHTML=s.folders.map(f=>`<h3>${esc(f.name)} <span>${f.items.filter(i=>i.s==='ok').length}/${f.items.length}</span></h3><ul>`+
f.items.map(i=>{const btn=i.s==='open'?(i.q?`<span class=badge>#${i.q}</span><button class=q title="Ganz nach oben" data-a="top" data-r="${esc(i.r)}">↑</button>`
:`<button class=q title="In Warteschlange" data-a="add" data-r="${esc(i.r)}">+ Queue</button>`):'';
return `<li class=${i.s}><span class=t>${{ok:'✓',cur:'⟳',open:'○'}[i.s]} ${esc(i.t)}</span>${btn}</li>`}).join('')+'</ul>').join('')}
tick();setInterval(tick,3000)</script></body></html>"""


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/sync"):
            body, ctype = json.dumps(sync()), "application/json"
        elif self.path.startswith("/status"):
            body, ctype = json.dumps(status()), "application/json"
        else:
            body, ctype = PAGE, "text/html"
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if not self.path.startswith("/prio"):
            self.send_error(404); return
        n = int(self.headers.get("Content-Length", 0))
        req = json.loads(self.rfile.read(n) or b"{}")
        prio = update_prio(req.get("action", "add"), req.get("rel", ""))
        data = json.dumps({"prio": prio}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    threading.Thread(target=watch_downloads, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("PORT", 8086))), H).serve_forever()
