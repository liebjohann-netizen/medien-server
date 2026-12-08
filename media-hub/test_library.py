"""Selbsttest Bibliothek ↔ Handy: python3 test_library.py (im Ordner media-hub)."""
import importlib, os, pathlib, sys, tempfile

d = pathlib.Path(tempfile.mkdtemp())
os.environ["MEDIA_ROOT"] = str(d)
(d / "Bibliothek/SF/Genetik").mkdir(parents=True)
(d / "YouTube").mkdir()
for n in ("01 - A.mp4", "01 - A.jpg", "02 - B.mp4"):
    (d / "Bibliothek/SF/Genetik" / n).write_bytes(b"x" * 10)
sys.path.insert(0, str(pathlib.Path(__file__).parent))
m = importlib.import_module("app.main")

assert m._library_state_sync()[0]["phone_videos"] == 0
assert m._library_set_phone_sync("SF", "Genetik", True)["changed"] == 2
t = m._library_state_sync()[0]
assert t["phone_videos"] == 2 and t["videos"] == 2, t
(d / "YouTube/SF/Genetik/foreign.mp4").write_bytes(b"y")
m._library_set_phone_sync("SF", "Genetik", False)
assert [p.name for p in (d / "YouTube/SF/Genetik").iterdir()] == ["foreign.mp4"]  # fremde Datei bleibt
assert len(list((d / "Bibliothek/SF/Genetik").iterdir())) == 3  # Original bleibt
try:
    m._library_set_phone_sync("..", "x", True)
    raise SystemExit("Pfad-Trick nicht abgefangen")
except m.HTTPException:
    pass
print("ok")
