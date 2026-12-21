"""
EIL Webmap — Quick Setup window.

    python quick_setup_gui.py        (or double-click "Quick Setup.bat")

Fill in the study area name and title, pick the hazard and runout rasters
(any projection), then:
  Apply              converts the rasters into rasters/ and updates config.js
  Preview in browser opens the map from this folder on your own computer
  Commit && push     sends the change to GitHub, which updates the live site

Uses only the Python standard library plus GDAL's gdalwarp (see prepare_raster.py).
"""

import http.server
import os
import queue
import re
import subprocess
import sys
import threading
import urllib.request
import webbrowser
from functools import partial
from pathlib import Path

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import prepare_raster  # noqa: E402

CONFIG_JS = HERE / "config.js"
RASTER_DIR = HERE / "rasters"
TITLE_PREFIX = "EIL Webmap — "
PREVIEW_PORT = 8765

FIELDS = ["title", "name", "project", "description",
          "hazardRaster", "hazardClasses", "runoutRaster", "hillshadeRaster",
          "provinceBoundary", "municipalBoundary"]
LINE_RE = re.compile(r'^(\s*)(%s)(:\s*)"((?:[^"\\]|\\.)*)"' % "|".join(FIELDS), re.M)

RASTERS = [
    # key in config.js, label, output suffix, default NoData
    ("hazardRaster", "Hazard raster", "EIL_Hazard_WGS84", "15"),
    ("runoutRaster", "Runout raster", "Runout_WGS84", "0"),
    ("hillshadeRaster", "Hillshade raster", "Hillshade_WGS84", ""),
]

BOUNDARIES = [
    # key in config.js, label, output suffix
    ("provinceBoundary", "Provincial boundary", "ProvincialBoundary_WGS84"),
    ("municipalBoundary", "Municipal boundaries", "MunicipalBoundaries_WGS84"),
]
LAYER_DIR = HERE / "layers"


# ── config.js QUICK SETUP block ───────────────────────────────────────────────

def js_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def js_unescape(s: str) -> str:
    return re.sub(r"\\(.)", r"\1", s)


def _split_block(text: str):
    """Split config.js into (before, STUDY_AREA block, after)."""
    start = text.find("const STUDY_AREA")
    end = text.find("\n};", start)
    if start < 0 or end < 0:
        raise RuntimeError("config.js has no STUDY_AREA block — is this the webmap folder?")
    return text[:start], text[start:end], text[end:]


def read_quick_setup(text: str) -> dict:
    _, block, _ = _split_block(text)
    return {m.group(2): js_unescape(m.group(4)) for m in LINE_RE.finditer(block)}


def read_hazard_schemes(text: str) -> list:
    start = text.find("const HAZARD_CLASSES")
    end = text.find("\n};", start)
    if start < 0 or end < 0:
        return []
    return re.findall(r'^  "((?:[^"\\]|\\.)*)":\s*\{', text[start:end], re.M)


def short(path: str) -> str:
    if re.match(r"https?://", path or "", re.I):
        return "…/" + path.rstrip("/").rsplit("/", 1)[-1]
    return path


def write_quick_setup(text: str, values: dict) -> str:
    before, head, tail = _split_block(text)
    sep = ""
    found = set()

    def sub(m):
        key = m.group(2)
        found.add(key)
        if key not in values:
            return m.group(0)
        return f'{m.group(1)}{key}{m.group(3)}"{js_escape(values[key])}"'

    head = LINE_RE.sub(sub, head)
    missing = [k for k in values if k not in found]
    if missing:
        raise RuntimeError("config.js QUICK SETUP block is missing: " + ", ".join(missing))
    return before + head + sep + tail


def default_prefix(name: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", name)
    if len(words) == 1:
        return words[0][:3].upper()
    return "".join(w[0] for w in words).upper() or "AREA"


# ── local preview server (supports HTTP range requests, which COGs need) ──────

class RangeHandler(http.server.SimpleHTTPRequestHandler):
    _remaining = None

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_head(self):
        rng = self.headers.get("Range")
        path = self.translate_path(self.path)
        m = re.match(r"bytes=(\d*)-(\d*)$", (rng or "").strip())
        if not m or not os.path.isfile(path):
            return super().send_head()
        size = os.path.getsize(path)
        if m.group(1):
            start = int(m.group(1))
            end = min(int(m.group(2)) if m.group(2) else size - 1, size - 1)
        else:
            start, end = max(0, size - int(m.group(2) or 0)), size - 1
        if start >= size or start > end:
            self.send_error(416)
            return None
        f = open(path, "rb")
        f.seek(start)
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        self._remaining = end - start + 1
        return f

    def copyfile(self, source, outputfile):
        if self._remaining is None:
            return super().copyfile(source, outputfile)
        left = self._remaining
        while left > 0:
            chunk = source.read(min(65536, left))
            if not chunk:
                break
            outputfile.write(chunk)
            left -= len(chunk)
        self._remaining = None

    def log_message(self, *args):
        pass


# ── window ────────────────────────────────────────────────────────────────────

class QuickSetup(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("EIL Webmap — Quick Setup")
        self.minsize(720, 640)
        self.log_q = queue.Queue()
        self.server = None
        self.busy = False

        try:
            current = read_quick_setup(CONFIG_JS.read_text(encoding="utf-8"))
        except FileNotFoundError:
            messagebox.showerror("Quick Setup", f"config.js not found next to this script:\n{CONFIG_JS}")
            self.destroy()
            return
        self.current = current

        pad = dict(padx=8, pady=4)
        root = ttk.Frame(self, padding=12)
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)

        # Study area
        sa = ttk.LabelFrame(root, text="Study area", padding=8)
        sa.grid(row=0, column=0, sticky="ew")
        sa.columnconfigure(1, weight=1)
        self.vars = {k: tk.StringVar(value=current.get(k, "")) for k in ("name", "title", "project", "description")}
        rows = [("name", "Study area name"), ("title", "Browser tab title"),
                ("project", "Subtitle"), ("description", "Description")]
        for i, (key, label) in enumerate(rows):
            ttk.Label(sa, text=label).grid(row=i, column=0, sticky="w", **pad)
            ttk.Entry(sa, textvariable=self.vars[key]).grid(row=i, column=1, sticky="ew", **pad)
        self._last_name = self.vars["name"].get()
        self.vars["name"].trace_add("write", self._name_changed)

        # Rasters
        rs = ttk.LabelFrame(root, text="Rasters: a file in any projection, or an https:// link to a WGS84 COG. "
                                       "Leave blank to keep the current one.", padding=8)
        rs.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        rs.columnconfigure(1, weight=1)
        ttk.Label(rs, text="File name prefix").grid(row=0, column=0, sticky="w", **pad)
        self.prefix = tk.StringVar(value=default_prefix(self.vars["name"].get()))
        self._auto_prefix = self.prefix.get()
        ttk.Entry(rs, textvariable=self.prefix, width=12).grid(row=0, column=1, sticky="w", **pad)

        self.src, self.nodata, self.hide = {}, {}, {}
        r = 1
        for key, label, _suffix, nd in RASTERS:
            ttk.Label(rs, text=label).grid(row=r, column=0, sticky="w", **pad)
            self.src[key] = tk.StringVar()
            ttk.Entry(rs, textvariable=self.src[key]).grid(row=r, column=1, sticky="ew", **pad)
            ttk.Button(rs, text="Browse…", command=partial(self._browse, key)).grid(row=r, column=2, **pad)
            r += 1
            sub = ttk.Frame(rs)
            sub.grid(row=r, column=1, columnspan=2, sticky="w", padx=8)
            cur = short(current.get(key, "")) or "(none, layer hidden)"
            ttk.Label(sub, text=f"Now: {cur}", foreground="#666").pack(side="left")
            ttk.Label(sub, text="   NoData").pack(side="left")
            self.nodata[key] = tk.StringVar(value=nd)
            ttk.Entry(sub, textvariable=self.nodata[key], width=6).pack(side="left", padx=4)
            self.hide[key] = tk.BooleanVar(value=False)
            ttk.Checkbutton(sub, text="Hide this layer", variable=self.hide[key]).pack(side="left", padx=8)
            r += 1
            if key == "hazardRaster":
                ttk.Label(rs, text="Hazard classes").grid(row=r, column=0, sticky="w", **pad)
                schemes = read_hazard_schemes(CONFIG_JS.read_text(encoding="utf-8"))
                self.scheme = tk.StringVar(value=current.get("hazardClasses") or (schemes[0] if schemes else ""))
                ttk.Combobox(rs, textvariable=self.scheme, values=schemes, state="readonly").grid(
                    row=r, column=1, columnspan=2, sticky="ew", **pad)
                r += 1

        self.remove_old = tk.BooleanVar(value=True)
        ttk.Checkbutton(rs, text="Delete replaced files from rasters/ and layers/",
                        variable=self.remove_old).grid(row=r, column=0, columnspan=3, sticky="w", **pad)

        # Boundaries
        bs = ttk.LabelFrame(root, text="Boundaries: an https:// link to a GeoJSON or zipped shapefile, "
                                       "or a local .shp/.gpkg/.geojson in any projection", padding=8)
        bs.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        bs.columnconfigure(1, weight=1)
        r = 0
        for key, label, _suffix in BOUNDARIES:
            ttk.Label(bs, text=label).grid(row=r, column=0, sticky="w", **pad)
            self.src[key] = tk.StringVar()
            ttk.Entry(bs, textvariable=self.src[key]).grid(row=r, column=1, sticky="ew", **pad)
            ttk.Button(bs, text="Browse…", command=partial(self._browse, key, True)).grid(row=r, column=2, **pad)
            r += 1
            sub = ttk.Frame(bs)
            sub.grid(row=r, column=1, columnspan=2, sticky="w", padx=8)
            cur = short(current.get(key, "")) or "(none, layer hidden)"
            ttk.Label(sub, text=f"Now: {cur}", foreground="#666").pack(side="left")
            self.hide[key] = tk.BooleanVar(value=False)
            ttk.Checkbutton(sub, text="Hide this layer", variable=self.hide[key]).pack(side="left", padx=8)
            r += 1

        # Buttons
        bar = ttk.Frame(root)
        bar.grid(row=3, column=0, sticky="ew", pady=10)
        self.buttons = [
            ttk.Button(bar, text="Apply", command=self.apply),
            ttk.Button(bar, text="Preview in browser", command=self.preview),
            ttk.Button(bar, text="Commit & push", command=self.push),
        ]
        for b in self.buttons:
            b.pack(side="left", padx=(0, 8))
        self.status = ttk.Label(bar, text="")
        self.status.pack(side="right")

        # Log
        root.rowconfigure(4, weight=1)
        self.log_box = tk.Text(root, height=8, wrap="word", state="disabled",
                               font=("Consolas", 9), background="#f6f6f6")
        self.log_box.grid(row=4, column=0, sticky="nsew")
        self.log(f"Webmap folder: {HERE}")
        self.after(100, self._drain_log)
        self.protocol("WM_DELETE_WINDOW", self._close)

    # helpers
    def log(self, msg):
        self.log_q.put(str(msg))

    def _drain_log(self):
        try:
            while True:
                msg = self.log_q.get_nowait()
                self.log_box.configure(state="normal")
                self.log_box.insert("end", msg + "\n")
                self.log_box.see("end")
                self.log_box.configure(state="disabled")
        except queue.Empty:
            pass
        self.after(100, self._drain_log)

    def _name_changed(self, *_):
        name = self.vars["name"].get()
        if self.vars["title"].get() in ("", TITLE_PREFIX + self._last_name):
            self.vars["title"].set(TITLE_PREFIX + name)
        if self.prefix.get() == self._auto_prefix:
            self._auto_prefix = default_prefix(name)
            self.prefix.set(self._auto_prefix)
        self._last_name = name

    def _browse(self, key, vector=False):
        if vector:
            path = filedialog.askopenfilename(
                title="Choose boundary file",
                filetypes=[("Vector files", "*.shp *.gpkg *.geojson *.json *.zip"), ("All files", "*.*")])
        else:
            path = filedialog.askopenfilename(
                title="Choose raster",
                filetypes=[("GeoTIFF", "*.tif *.tiff"), ("All rasters", "*.*")])
        if path:
            self.src[key].set(path)
            self.hide[key].set(False)

    def _run(self, label, fn):
        if self.busy:
            return
        self.busy = True
        for b in self.buttons:
            b.state(["disabled"])
        self.status.configure(text=label + "…")

        def work():
            try:
                fn()
            except Exception as e:  # report anything to the log, keep the window alive
                self.log(f"[ERROR] {e}")
                self.after(0, lambda: messagebox.showerror("Quick Setup", str(e)))
            finally:
                self.after(0, self._done)

        threading.Thread(target=work, daemon=True).start()

    def _done(self):
        self.busy = False
        for b in self.buttons:
            b.state(["!disabled"])
        self.status.configure(text="")

    def _git(self, *args, check=True):
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        p = subprocess.run(["git", *args], cwd=HERE, capture_output=True, text=True, creationflags=flags)
        out = (p.stdout + p.stderr).strip()
        if out:
            self.log(out)
        if check and p.returncode != 0:
            raise RuntimeError(f"git {args[0]} failed (see the log).")
        return p

    def check_link(self, url):
        """Links are not converted, so check the host can serve a COG to the map."""
        self.log("Link used as-is. It must already be a WGS84 GeoTIFF (ideally a COG).")
        req = urllib.request.Request(url, headers={"Range": "bytes=0-15", "Origin": "https://example.org"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                status, h = r.status, r.headers
                magic = r.read(4)
        except Exception as e:
            raise RuntimeError(f"Could not open the link ({e}). Check that it is public.")
        if magic[:2] not in (b"II", b"MM"):
            raise RuntimeError("The link does not return a GeoTIFF. For Google Drive or Dropbox "
                               "share links this is expected: download the file and use it instead.")
        self.log(f"  [OK] The link returns a GeoTIFF (HTTP {status}).")
        if status != 206:
            self.log("  [WARN] The host ignores range requests, so the map will download the whole file.")
        if not h.get("Access-Control-Allow-Origin"):
            self.log("  [WARN] No CORS header: the map on GitHub Pages may be blocked from loading it.")

    def check_vector_link(self, url):
        req = urllib.request.Request(url, headers={"Range": "bytes=0-63", "Origin": "https://example.org"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                h, head = r.headers, r.read(64)
        except Exception as e:
            raise RuntimeError(f"Could not open the link ({e}). Check that it is public.")
        if head.lstrip()[:1] == b"{":
            self.log("  [OK] The link returns GeoJSON. It must be in WGS84 (EPSG:4326).")
        elif head[:2] == b"PK":
            self.log("  [OK] The link returns a zip. It must hold a shapefile (.shp, .dbf, .shx and .prj).")
        else:
            raise RuntimeError("The link is neither GeoJSON nor a zipped shapefile.")
        if not h.get("Access-Control-Allow-Origin"):
            self.log("  [WARN] No CORS header: the map on GitHub Pages may be blocked from loading it.")

    # actions
    def apply(self):
        name = self.vars["name"].get().strip()
        prefix = re.sub(r"[^A-Za-z0-9_-]", "", self.prefix.get().strip())
        if not name:
            messagebox.showwarning("Quick Setup", "Enter the study area name.")
            return
        if not prefix:
            messagebox.showwarning("Quick Setup", "Enter a file name prefix, e.g. DDN.")
            return
        values = {k: self.vars[k].get().strip() for k in ("name", "title", "project", "description")}
        if self.scheme.get():
            values["hazardClasses"] = self.scheme.get()
        jobs = []
        for key, label, suffix, _nd in RASTERS:
            src = self.src[key].get().strip().strip('"')
            if self.hide[key].get():
                values[key] = ""
            elif re.match(r"https?://", src, re.I):
                values[key] = src   # hosted elsewhere: used as-is, not converted
                jobs.append((key, label, src, None, None))
            elif src:
                jobs.append((key, label, Path(src), RASTER_DIR / f"{prefix}_{suffix}.tif",
                             self.nodata[key].get().strip()))

        vjobs = []
        for key, label, suffix in BOUNDARIES:
            src = self.src[key].get().strip().strip('"')
            if self.hide[key].get():
                values[key] = ""
            elif re.match(r"https?://", src, re.I):
                values[key] = src
                vjobs.append((label, src, None))
            elif src:
                vjobs.append((label, Path(src), LAYER_DIR / f"{prefix}_{suffix}.geojson"))
                values[key] = "layers/" + f"{prefix}_{suffix}.geojson"

        def work():
            for label, src, dst in vjobs:
                self.log(f"\n{label}: {src}")
                if dst is None:
                    self.check_vector_link(src)
                else:
                    prepare_raster.convert_vector(src, dst, log=self.log)
            for key, label, src, dst, nd in jobs:
                self.log(f"\n{label}: {src}")
                if dst is None:
                    self.check_link(src)
                    continue
                prepare_raster.convert(src, dst, nd or None, log=self.log)
                values[key] = "rasters/" + dst.name

            text = CONFIG_JS.read_text(encoding="utf-8")
            CONFIG_JS.write_text(write_quick_setup(text, values), encoding="utf-8", newline="\n")
            self.log("\n[OK] config.js updated:")
            for k in FIELDS:
                if k in values:
                    self.log(f'    {k}: "{values[k]}"')

            if self.remove_old.get():
                for key, *_ in RASTERS + BOUNDARIES:
                    old = self.current.get(key, "")
                    if old and old != values.get(key, old) and not old.startswith("http"):
                        p = (HERE / old).resolve()
                        if p.is_file() and p.parent in (RASTER_DIR.resolve(), LAYER_DIR.resolve()):
                            p.unlink()
                            self.log(f"Deleted old file {old}")
            self.current = read_quick_setup(CONFIG_JS.read_text(encoding="utf-8"))
            self.log("Done. Click 'Preview in browser' to check it, then 'Commit & push'.")

        self._run("Applying", work)

    def preview(self):
        if self.server is None:
            handler = partial(RangeHandler, directory=str(HERE))
            try:  # fixed port, so it can be added to a bucket's CORS rule
                self.server = http.server.ThreadingHTTPServer(("127.0.0.1", PREVIEW_PORT), handler)
            except OSError:
                self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            threading.Thread(target=self.server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{self.server.server_address[1]}/"
        self.log(f"Preview running at {url} (stops when you close this window)")
        if any(re.match(r"https?://", v or "") for v in self.current.values()):
            self.log("  Some rasters are links. They load in the preview only if the bucket's CORS rule "
                     f"also allows {url.rstrip('/')} — otherwise check them on the live site after pushing.")
        webbrowser.open(url)

    def push(self):
        name = self.current.get("name", "study area")
        if not messagebox.askyesno(
                "Commit & push",
                f"Commit the changes in this folder and push them to GitHub?\n\n"
                f"The live webmap will switch to: {name}"):
            return

        def work():
            self.log("\n$ git add -A")
            self._git("add", "-A")
            if not self._git("status", "--porcelain").stdout.strip():
                self.log("Nothing to commit.")
            else:
                self._git("commit", "-m", f"Study area: {name}")
            self.log("$ git push")
            self._git("push", "-u", "origin", "HEAD")
            self.log("[OK] Pushed. GitHub Pages updates in a minute or two.")

        self._run("Pushing", work)

    def _close(self):
        if self.busy and not messagebox.askyesno("Quick Setup", "Still working. Close anyway?"):
            return
        if self.server:
            self.server.shutdown()
        self.destroy()


if __name__ == "__main__":
    QuickSetup().mainloop()
