#!/usr/bin/env bash
# Wandelt YouTube-WebM (AV1/VP9) nacheinander in H.264/AAC-MP4 um, damit WLAN-Streaming
# auf iPad/Laptop/TV flüssig läuft. Nutzt die GPU (VAAPI), skaliert nie größer als
# MAX_W×MAX_H (Xiaomi 15: 2670×1200), vergrößert nie.
# Überspringt bereits geschaute Videos (.offlinemedia-events.json), damit sie nicht als „neu“
# zurückkommen. Die alte Datei wird erst gelöscht, wenn die neue fertig und geprüft ist.
# Umgewandelte Videos (samt .jpg/.nfo) bekommen „() “ vor den Namen – so sieht man in der App, was fertig ist.
# Reihenfolge: erst Warteschlange ($PRIO), danach kürzeste & kleinste Videos zuerst (Dauer × Dateigröße).
# Aufruf: scripts/webm-to-mp4.sh [Ordner]   (Standard: ~/Medien/YouTube)
set -uo pipefail

ROOT="${1:-$HOME/Medien/YouTube}"
MAX_W=2670 MAX_H=1200
WORK="$HOME/.cache/webm-to-mp4"   # außerhalb des Syncthing-Ordners, gleiches Dateisystem
PRIO="$WORK/priority.txt"         # optionale Warteschlange (relative Pfade unter $ROOT, eine pro Zeile)
mkdir -p "$WORK"

if command -v ffmpeg >/dev/null; then FF=(ffmpeg); FP=(ffprobe)
else
  RT=org.gnome.Platform//50
  FF=(flatpak run --filesystem=home --device=dri --command=ffmpeg "$RT")
  FP=(flatpak run --filesystem=home --command=ffprobe "$RT")
fi

watched_ids() {
  python3 - "$ROOT/.offlinemedia-events.json" <<'EOF'
import json, sys
try: d = json.load(open(sys.argv[1]))
except Exception: sys.exit(0)
for k, v in (d.get("events", d) or {}).items():
    if isinstance(v, dict) and v.get("watched"): print(k)
EOF
}

duration() { "${FP[@]}" -v error -show_entries format=duration -of csv=p=0 "$1" 2>/dev/null | cut -d. -f1; }

sorted_webms() {
  python3 - "$ROOT" <<'EOF'
import math, os, re, signal, struct, sys

signal.signal(signal.SIGPIPE, signal.SIG_DFL)
root = sys.argv[1]

def webm_duration(path):
    try:
        with open(path, "rb") as f:
            def vint(keep=False):
                b = f.read(1)
                if not b or b[0] == 0: return None
                v, n, m = b[0], 1, 0x80
                while n <= 8 and not (v & m): m >>= 1; n += 1
                if n > 8: return None
                rest = f.read(n - 1)
                if len(rest) != n - 1: return None
                val = v if keep else (v & (m - 1))
                for x in rest: val = (val << 8) | x
                return val
            fsize = os.fstat(f.fileno()).st_size
            while f.tell() < fsize:
                eid = vint(True)
                if eid is None: break
                sz = vint(False)
                if sz is None: break
                if eid == 0x18538067: continue
                if eid == 0x1549A966:
                    end = min(fsize, f.tell() + sz)
                    scale, dur = 1000000, None
                    while f.tell() < end:
                        ce = vint(True)
                        if ce is None: break
                        cs = vint(False)
                        if cs is None or f.tell() + cs > end: break
                        if ce == 0x2AD7B1: scale = int.from_bytes(f.read(cs), "big")
                        elif ce == 0x4489 and cs in (4, 8):
                            dur = struct.unpack(">f" if cs == 4 else ">d", f.read(cs))[0]
                        else: f.seek(cs, 1)
                    if dur is not None and math.isfinite(dur) and dur > 0:
                        return dur * scale / 1e9
                    break
                if eid == 0x1F43B675 or f.tell() + sz > fsize: break
                f.seek(sz, 1)
    except OSError:
        pass
    try:
        m = re.search(r"<durationinseconds>(\d+)</durationinseconds>", open(path[:-5] + ".nfo", errors="ignore").read())
        if m: return float(m.group(1))
    except OSError:
        pass
    return None

items = []
for d, ds, fs in os.walk(root):
    ds[:] = [x for x in ds if not x.startswith(".st")]
    for fn in fs:
        if fn.endswith(".webm"):
            p = os.path.join(d, fn)
            try: sz = os.path.getsize(p)
            except OSError: continue
            dur = webm_duration(p)
            key = (0, dur * sz, dur, sz, p) if dur is not None else (1, sz, 0.0, sz, p)
            items.append((key, p))

items.sort(key=lambda x: x[0])
out = sys.stdout.buffer
for _, p in items:
    out.write(os.fsencode(p) + b"\0")
EOF
}

declare -A SEEN=()

next_file() {
  if [[ -s "$PRIO" ]]; then
    local line p
    while IFS= read -r line || [[ -n "$line" ]]; do
      [[ -z "$line" ]] && continue
      p="$line"; [[ "$p" != /* ]] && p="$ROOT/$p"
      [[ -f "$p" && -z "${SEEN[$p]+x}" ]] && { printf '%s' "$p"; return 0; }
    done < "$PRIO"
  fi
  local f
  while IFS= read -r -d '' f; do
    [[ -z "${SEEN[$f]+x}" ]] && { printf '%s' "$f"; return 0; }
  done < <(sorted_webms)
  return 1
}

ok=0 skip=0 fail=0
while src=$(next_file); do
  SEEN["$src"]=1
  stem="${src%.webm}"
  dir="${src%/*}" base="${stem##*/}"
  new="$dir/() $base"
  id=$(grep -oP '\[\K[A-Za-z0-9_-]{11}(?=\]$)' <<<"$(basename "$stem")" || true)
  if [[ -e "$new.mp4" ]] || { [[ -n "$id" ]] && watched_ids | grep -qxF "$id"; }; then
    skip=$((skip+1)); continue
  fi
  tmp="$WORK/current.mp4"
  echo "$(date +%H:%M) ▶ $(basename "$src")"
  if "${FF[@]}" -hide_banner -loglevel error -nostdin -y \
      -hwaccel vaapi -hwaccel_output_format vaapi -vaapi_device /dev/dri/renderD128 \
      -i "$src" -map 0:v:0 -map 0:a:0? \
      -vf "scale_vaapi=w='min(iw,$MAX_W)':h='min(ih,$MAX_H)':force_original_aspect_ratio=decrease:force_divisible_by=2:format=nv12" \
      -c:v h264_vaapi -rc_mode QVBR -global_quality 23 -b:v 4M -maxrate 6M \
      -c:a aac -b:a 160k -movflags +faststart "$tmp"; then
    d_src=$(duration "$src"); d_new=$(duration "$tmp")
    if [[ -n "$d_src" && -n "$d_new" ]] && (( d_new >= d_src - 2 )); then
      touch -r "$src" "$tmp"            # Sortierung „neu zuerst“ bleibt erhalten
      mv "$tmp" "$new.mp4" && rm -f "$src" || { fail=$((fail+1)); continue; }
      for f in "$stem".*; do [[ -e "$f" ]] && mv "$f" "$dir/() ${f##*/}"; done   # .jpg/.nfo mitnehmen
      ok=$((ok+1)); echo "   ✓ $(du -h "$new.mp4" | cut -f1)"
      continue
    fi
    echo "   ✗ Prüfung fehlgeschlagen (Dauer $d_src s → $d_new s), Original bleibt"
  else
    echo "   ✗ ffmpeg-Fehler, Original bleibt"
  fi
  rm -f "$tmp"; fail=$((fail+1))
done

echo "Fertig: $ok umgewandelt, $skip übersprungen, $fail fehlgeschlagen."
