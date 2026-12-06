#!/usr/bin/env python3
"""Live-Seite zur WebM→MP4-Umwandlung (scripts/webm-to-mp4.sh) → http://localhost:8086
Fortschritt der aktuellen Datei = Leseposition von ffmpeg in der WebM (/proc/<pid>/fdinfo).
Fertig = Dateien mit „() “-Präfix, offen = restliche .webm.
/sync = Syncthing-Stand Laptop → Handy (für die Anzeige oben in OfflineMedia)."""
import json, math, os, re, struct, threading, time, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.expanduser(os.environ.get("ROOT", "~/Medien/YouTube"))
PRIO_FILE = os.path.expanduser("~/.cache/webm-to-mp4/priority.txt")
ID = re.compile(r"\s*\[[\w-]{11}\]$")
ST_CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "syncthing", "config.xml")
PHONE = os.environ.get("PHONE_NAME", "Xiaomi 15")
_meta_cache = {}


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


def webm_duration(path):
    """Dauer in Sekunden aus dem WebM/EBML-Header (Fallback: .nfo)."""
    try:
        with open(path, "rb") as f:
            def vint(keep=False):
                b = f.read(1)
                if not b or b[0] == 0:
                    return None
                v, n, m = b[0], 1, 0x80
                while n <= 8 and not (v & m):
                    m >>= 1
                    n += 1
                if n > 8:
                    return None
                rest = f.read(n - 1)
                if len(rest) != n - 1:
                    return None
                val = v if keep else (v & (m - 1))
                for x in rest:
                    val = (val << 8) | x
                return val

            fsize = os.fstat(f.fileno()).st_size
            while f.tell() < fsize:
                eid = vint(True)
                if eid is None:
                    break
                sz = vint(False)
                if sz is None:
                    break
                if eid == 0x18538067:
                    continue
                if eid == 0x1549A966:
                    end = min(fsize, f.tell() + sz)
                    scale, dur = 1000000, None
                    while f.tell() < end:
                        ce = vint(True)
                        if ce is None:
                            break
                        cs = vint(False)
                        if cs is None or f.tell() + cs > end:
                            break
                        if ce == 0x2AD7B1:
                            scale = int.from_bytes(f.read(cs), "big")
                        elif ce == 0x4489 and cs in (4, 8):
                            dur = struct.unpack(">f" if cs == 4 else ">d", f.read(cs))[0]
                        else:
                            f.seek(cs, 1)
                    if dur is not None and math.isfinite(dur) and dur > 0:
                        return dur * scale / 1e9
                    break
                if eid == 0x1F43B675 or f.tell() + sz > fsize:
                    break
                f.seek(sz, 1)
    except OSError:
        pass
    try:
        m = re.search(r"<durationinseconds>(\d+)</durationinseconds>", open(path[:-5] + ".nfo", errors="ignore").read())
        if m:
            return float(m.group(1))
    except OSError:
        pass
    return None


def file_meta(path):
    try:
        st = os.stat(path)
    except OSError:
        return None, None
    hit = _meta_cache.get(path)
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2], st.st_size
    dur = webm_duration(path)
    _meta_cache[path] = (st.st_mtime_ns, st.st_size, dur)
    return dur, st.st_size


def smart_key(dur, size, rel):
    sz = size if size is not None else 0
    if dur is not None:
        return (0, dur * sz, dur, sz, rel)
    return (1, sz, 0.0, sz, rel)


def status():
    done, todo, seen_paths = {}, {}, set()
    for d, ds, fs in os.walk(ROOT):
        ds[:] = [x for x in ds if not x.startswith(".st")]
        folder = os.path.relpath(d, ROOT)
        for f in fs:
            if f.startswith("() ") and f.endswith(".mp4"):
                done.setdefault(folder, []).append(ID.sub("", f[3:-4]))
            elif f.endswith(".webm"):
                full = os.path.join(d, f)
                seen_paths.add(full)
                dur, sz = file_meta(full)
                todo.setdefault(folder, []).append((ID.sub("", f[:-5]), full, os.path.relpath(full, ROOT), dur, sz))
    for stale in [k for k in _meta_cache if k not in seen_paths]:
        _meta_cache.pop(stale, None)

    cur, frac = current()
    cur_dur, cur_sz = file_meta(cur) if cur else (None, None)
    prio = read_prio(cur)
    prio_idx = {r: i + 1 for i, r in enumerate(prio)}

    all_open = []
    meta_by_rel = {}
    for folder, entries in todo.items():
        for t, p, r, dur, sz in entries:
            meta_by_rel[r] = (folder, dur, sz)
            if p != cur:
                all_open.append((r, dur, sz))
    all_open.sort(key=lambda x: (0, prio_idx[x[0]], x[0]) if x[0] in prio_idx else (1, smart_key(x[1], x[2], x[0]), x[0]))
    order_idx = {r: i + 1 for i, (r, _, _) in enumerate(all_open)}

    folders = []
    for folder in sorted(set(done) | set(todo)):
        items = [{"t": t, "s": "ok"} for t in sorted(done.get(folder, []))]
        open_entries = sorted(
            todo.get(folder, []),
            key=lambda e: (0 if e[1] == cur else 1, order_idx.get(e[2], 10**9), e[0]),
        )
        items += [
            {
                "t": t,
                "s": "cur" if p == cur else "open",
                "r": r,
                "f": folder,
                "q": prio_idx.get(r),
                "o": order_idx.get(r),
                "d": round(dur) if dur is not None else None,
                "b": sz,
            }
            for t, p, r, dur, sz in open_entries
        ]
        folders.append({"name": folder, "items": items})

    prio_items = []
    for r in prio:
        folder, dur, sz = meta_by_rel.get(r, (os.path.dirname(r) or ".", None, None))
        prio_items.append({
            "r": r,
            "t": ID.sub("", os.path.basename(r)[:-5]),
            "f": folder,
            "d": round(dur) if dur is not None else None,
            "b": sz,
        })

    return {
        "done": sum(map(len, done.values())),
        "total": sum(map(len, done.values())) + sum(map(len, todo.values())),
        "current": ID.sub("", os.path.basename(cur)[:-5]) if cur else None,
        "current_d": round(cur_dur) if cur_dur is not None else None,
        "current_b": cur_sz,
        "frac": round(frac, 4),
        "prio": prio_items,
        "folders": folders,
    }


PAGE = """<!DOCTYPE html><html lang=de><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Umwandlung</title><style>
body{margin:0;padding:20px;background:#0a0a0c;color:#f2f2f4;font:15px system-ui,sans-serif;max-width:680px}
.big{font-size:30px;font-weight:600} .sub{color:#8a8a93;font-size:13px}
.bar{height:10px;border-radius:5px;background:#1b1b20;margin:10px 0 6px;overflow:hidden}
.bar div{height:100%;border-radius:5px;background:#3ecf6e;transition:width .8s}
.card{background:#131316;border-radius:14px;padding:16px;margin:18px 0}
.card .bar div{background:#f0a020} h3{margin:20px 0 6px;font-size:15px} h3 span{color:#8a8a93;font-weight:400}
ul{list-style:none;padding:0;margin:0} li{padding:5px 0;display:flex;align-items:center;gap:8px}
li span.t{flex:1;min-width:0} .meta{color:#6f6f78;font-size:12px;margin-top:1px}
.pos{color:#6f6f78;font-size:12px;min-width:24px;text-align:right;flex-shrink:0;font-variant-numeric:tabular-nums}
.ok{color:#3ecf6e} .open{color:#c4c4cc} .cur{color:#f0a020;font-weight:600}
button.q{background:#1d1d24;color:#d0d0d8;border:1px solid #2c2c36;border-radius:6px;padding:2px 8px;font-size:12px;cursor:pointer;flex-shrink:0}
button.q:hover{background:#2a2a35;color:#fff} .badge{color:#3ecf6e;font-size:12px;font-weight:600;flex-shrink:0}
.sortbar{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:18px 0 6px}
.sortbar .lbl{color:#8a8a93;font-size:13px;margin-right:2px}
button.s{background:#15151a;color:#a0a0aa;border:1px solid #262630;border-radius:8px;padding:4px 10px;font-size:13px;cursor:pointer}
button.s:hover{background:#1f1f28;color:#fff}
button.s.on{background:#252532;color:#fff;border-color:#3ecf6e}
details{margin-top:18px} summary{cursor:pointer;color:#8a8a93;font-size:14px;padding:6px 0}
summary:hover{color:#f2f2f4}
</style></head><body><div class=big id=head></div><div class=bar><div id=all></div></div>
<div class=sub>geschaute Videos werden übersprungen · Automatik: kurz &amp; klein zuerst</div>
<div class=card id=card></div><div class=card id=queue style="display:none"></div>
<div class=sortbar id=sortbar></div><div id=list></div><script>
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmtDur=s=>s==null?'':(s>=3600?`${Math.floor(s/3600)}h ${String(Math.floor((s%3600)/60)).padStart(2,'0')}m`:`${Math.floor(s/60)}:${String(s%60).padStart(2,'0')}`);
const fmtSize=b=>b==null?'':(b>=1073741824?`${(b/1073741824).toFixed(1).replace('.',',')} GB`:(b>=1048576?`${Math.round(b/1048576)} MB`:`${Math.max(1,Math.round(b/1024))} KB`));
const fmtMeta=(i,withFolder)=>[withFolder&&i.f&&i.f!=='.'?i.f:'',fmtDur(i.d),fmtSize(i.b)].filter(Boolean).join(' · ');
let last=null,lastStatus=null,showDone=false;
let sortMode='smart',sortDir=1;
try{sortMode=localStorage.getItem('umw_sort')||'smart';sortDir=Number(localStorage.getItem('umw_dir')||'1')||1}catch(e){}
if(!['smart','dur','size','folder'].includes(sortMode))sortMode='smart';
document.addEventListener('click',e=>{
  const b=e.target.closest('button[data-a]');if(b){prio(b.dataset.a,b.dataset.r);return}
  const sb=e.target.closest('button[data-sort]');if(sb){
    const m=sb.dataset.sort;
    if(m===sortMode&&(m==='dur'||m==='size')){sortDir=-sortDir}else{sortMode=m;sortDir=1}
    try{localStorage.setItem('umw_sort',sortMode);localStorage.setItem('umw_dir',String(sortDir))}catch(err){}
    if(lastStatus)renderList(lastStatus);
  }
});
async function prio(action,rel){await fetch('prio',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,rel})});tick()}
function renderSortBar(){
  const arr=m=>sortMode===m?(sortDir>0?' ↑':' ↓'):'';
  const btns=[['smart','Kurz & klein'],['dur','Länge'+arr('dur')],['size','Größe'+arr('size')],['folder','Ordner']];
  sortbar.innerHTML='<span class=lbl>Sortierung:</span>'+btns.map(([m,l])=>`<button class="s${sortMode===m?' on':''}" data-sort="${m}">${l}</button>`).join('');
}
function rowBtn(i,showBadge=true){
  if(i.s!=='open')return '';
  if(!i.q)return `<button class=q title="In Warteschlange" data-a="add" data-r="${esc(i.r)}">+ Queue</button>`;
  return (showBadge?`<span class=badge>#${i.q}</span>`:'')+
    (i.q>1?`<button class=q title="Ganz nach oben" data-a="top" data-r="${esc(i.r)}">↑</button>`:'')+
    `<button class=q title="Aus Warteschlange entfernen" data-a="del" data-r="${esc(i.r)}">×</button>`;
}
function renderList(s){
  renderSortBar();
  if(sortMode==='folder'){
    list.innerHTML=s.folders.map(f=>`<h3>${esc(f.name)} <span>${f.items.filter(i=>i.s==='ok').length}/${f.items.length}</span></h3><ul>`+
      f.items.map(i=>{const meta=i.s!=='ok'?fmtMeta(i,false):'';
        return `<li class=${i.s}><span class=t><div>${{ok:'✓',cur:'⟳',open:'○'}[i.s]} ${esc(i.t)}</div>${meta?`<div class=meta>${esc(meta)}</div>`:''}</span>${rowBtn(i)}</li>`}).join('')+'</ul>').join('');
    return;
  }
  const openItems=[],doneItems=[];
  for(const f of s.folders){
    for(const i of f.items){
      if(i.s==='open')openItems.push(i);
      else if(i.s==='ok')doneItems.push({t:i.t,f:f.name});
    }
  }
  const cmpNum=(a,b,dir)=>a==null&&b==null?0:a==null?1:b==null?-1:dir*(a-b);
  if(sortMode==='smart'){
    openItems.sort((a,b)=>(a.o??1e9)-(b.o??1e9));
  }else if(sortMode==='dur'){
    openItems.sort((a,b)=>cmpNum(a.d,b.d,sortDir)||cmpNum(a.b,b.b,1)||(a.o??1e9)-(b.o??1e9));
  }else if(sortMode==='size'){
    openItems.sort((a,b)=>cmpNum(a.b,b.b,sortDir)||cmpNum(a.d,b.d,1)||(a.o??1e9)-(b.o??1e9));
  }
  let html=`<h3>Noch umzuwandeln <span>${openItems.length}</span></h3><ul>`+openItems.map(i=>{
    const meta=fmtMeta(i,true);
    const lead=sortMode==='smart'?(i.q?`<span class="badge pos">#${i.q}</span>`:`<span class=pos>${i.o}.</span>`):`<span class=pos>○</span>`;
    return `<li class=open>${lead}<span class=t><div>${esc(i.t)}</div>${meta?`<div class=meta>${esc(meta)}</div>`:''}</span>${rowBtn(i,sortMode!=='smart')}</li>`;
  }).join('')+'</ul>';
  if(doneItems.length){
    html+=`<details id=doneBox${showDone?' open':''}><summary>Bereits umgewandelt (${doneItems.length})</summary><ul>`+
      doneItems.map(i=>`<li class=ok><span class=t>✓ ${esc(i.t)}${i.f&&i.f!=='.'?` <span class=meta>· ${esc(i.f)}</span>`:''}</span></li>`).join('')+'</ul></details>';
  }
  list.innerHTML=html;
  const db=document.getElementById('doneBox');
  if(db)db.addEventListener('toggle',()=>{showDone=db.open});
}
async function tick(){const s=await (await fetch('status')).json();lastStatus=s;
head.textContent=`${s.done} von ${s.total} umgewandelt`;all.style.width=(100*s.done/Math.max(1,s.total))+'%';
let eta='';if(s.current&&last&&last.name===s.current&&s.frac>last.frac){const r=(s.frac-last.frac)/((Date.now()-last.t)/1000);
eta=` · noch ca. ${Math.ceil((1-s.frac)/r/60)} min`}
if(!last||last.name!==s.current||s.frac<last.frac)last={name:s.current,frac:s.frac,t:Date.now()};
const curMeta=[fmtDur(s.current_d),fmtSize(s.current_b)].filter(Boolean).join(' · ');
card.innerHTML=s.current?`<div class=sub>Läuft gerade · ${Math.round(s.frac*100)} %${eta}</div><div style="margin-top:4px">${esc(s.current)}</div>${curMeta?`<div class=meta>${esc(curMeta)}</div>`:''}<div class=bar><div style="width:${s.frac*100}%"></div></div>`
:'<div class=sub>Umwandlung läuft gerade nicht</div>';
if(s.prio&&s.prio.length){queue.style.display='';queue.innerHTML='<div class=sub style="margin-bottom:8px">Als Nächstes (Warteschlange)</div><ul>'+
s.prio.map((p,i)=>{const m=fmtMeta(p,true);return `<li><span class=badge>#${i+1}</span><span class=t><div>${esc(p.t)}</div>${m?`<div class=meta>${esc(m)}</div>`:''}</span>`+
(i?`<button class=q title="Ganz nach oben" data-a="top" data-r="${esc(p.r)}">↑</button>`:'')+
`<button class=q title="Aus Warteschlange entfernen" data-a="del" data-r="${esc(p.r)}">×</button></li>`}).join('')+'</ul>'}else{queue.style.display='none'}
renderList(s)}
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
