"""
================================================================================
  EIL WEBMAP — DEPLOY PIPELINE
  deploy.py

  NOTE: For rasters kept in this repo's rasters/ folder you do not need this
  script. Use prepare_raster.py and the QUICK SETUP block in config.js (see
  README.md). This script is only for hosting rasters on Cloudflare R2, and it
  OVERWRITES config.js, removing the QUICK SETUP block.

  Usage:
      conda activate eil
      python deploy.py

  What it does:
    1. Reads deploy_config.yml for the new study area settings
    2. Reprojects input rasters to WGS84 and converts to Cloud-Optimised GeoTIFF
    3. Uploads COGs to Cloudflare R2
    4. Rewrites config.js with the new study area settings
    5. git add config.js → commit → push

  Requirements (conda activate eil):
      conda install -c conda-forge rasterio rio-cogeo boto3 pyyaml -y
================================================================================
"""

import os
import sys
import subprocess
import shutil
import tempfile
import textwrap
import json
from pathlib import Path

# ── dependency check ──────────────────────────────────────────────────────────
try:
    import rasterio
    from rasterio.warp import calculate_default_transform, reproject, Resampling
    from rio_cogeo.cogeo import cog_translate
    from rio_cogeo.profiles import cog_profiles
    import boto3
    from botocore.config import Config as BotoConfig
    import yaml
except ImportError as e:
    print(f"\n[ERROR] Missing library: {e}")
    print("  Run: conda install -c conda-forge rasterio rio-cogeo boto3 pyyaml -y")
    sys.exit(1)

# ── paths ─────────────────────────────────────────────────────────────────────
SCRIPT_DIR   = Path(__file__).parent
CONFIG_JS    = SCRIPT_DIR / "config.js"
DEPLOY_YML   = SCRIPT_DIR / "deploy_config.yml"

# =============================================================================
#  STEP 0 — Load deploy_config.yml
# =============================================================================

def load_deploy_config():
    if not DEPLOY_YML.exists():
        print(f"\n[ERROR] deploy_config.yml not found at {DEPLOY_YML}")
        print("  Copy deploy_config.template.yml to deploy_config.yml and fill it in.")
        sys.exit(1)
    with open(DEPLOY_YML, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    print(f"[OK] Loaded deploy_config.yml  →  study area: {cfg['study_area']['name']}")
    return cfg

# =============================================================================
#  STEP 1 — Reproject to WGS84 + convert to COG
# =============================================================================

def reproject_to_wgs84(src_path: Path, dst_path: Path):
    """Reproject any raster to EPSG:4326 (WGS84 geographic)."""
    WGS84 = "EPSG:4326"
    with rasterio.open(src_path) as src:
        if src.crs and src.crs.to_epsg() == 4326:
            print(f"    Already WGS84, skipping reproject: {src_path.name}")
            shutil.copy2(src_path, dst_path)
            return
        transform, width, height = calculate_default_transform(
            src.crs, WGS84, src.width, src.height, *src.bounds
        )
        kwargs = src.meta.copy()
        kwargs.update({
            "crs": WGS84,
            "transform": transform,
            "width": width,
            "height": height,
            "driver": "GTiff",
        })
        with rasterio.open(dst_path, "w", **kwargs) as dst:
            for i in range(1, src.count + 1):
                reproject(
                    source=rasterio.band(src, i),
                    destination=rasterio.band(dst, i),
                    src_transform=src.transform,
                    src_crs=src.crs,
                    dst_transform=transform,
                    dst_crs=WGS84,
                    resampling=Resampling.nearest,
                )
    print(f"    Reprojected → {dst_path.name}")


def convert_to_uint8(src_path: Path, dst_path: Path, nodata_values: list = None):
    """
    Convert raster to 8-bit unsigned integer (UInt8).

    Handles four cases:

    1-bit rasters (depositional zone: 1=zone, 0=nodata)
        Value 1 → 1 (kept, mapped by pixelMap in browser)
        Value 0 → 255 (nodata, rendered transparent)
        rasterio may report 1-bit as dtype uint8 with NBITS=1 in the profile;
        we detect this via the NBITS tag rather than dtype alone.

    Integer rasters (hazard class: 0=High, 1=Mod, 2=Low, 5=NoData)
        Values 0–254 preserved as-is.
        Values in nodata_values → 255 (transparent).

    Float rasters (hillshade, continuous output)
        Valid pixel range scaled linearly to 0–254.
        nodata pixels → 255.

    nodata_values: additional values to treat as nodata beyond what the
                   source raster declares in its metadata.
    """
    import numpy as np

    nodata_set = set(int(v) for v in (nodata_values or []))

    with rasterio.open(src_path) as src:
        data       = src.read(1)
        meta       = src.meta.copy()
        src_nodata = src.nodata

        if src_nodata is not None:
            try:
                nodata_set.add(int(src_nodata))
            except (ValueError, OverflowError):
                pass

        # Detect 1-bit raster via NBITS tag in the file profile
        nbits = src.profile.get("nbits", None)
        is_1bit = (nbits == 1) or (str(src.dtypes[0]) in ("bool",))

        is_float   = np.issubdtype(data.dtype, np.floating)

        # ── Build nodata mask ─────────────────────────────────────────────
        nodata_mask = np.zeros(data.shape, dtype=bool)
        for nd in nodata_set:
            if is_float:
                nodata_mask |= np.isclose(data.astype(float), float(nd))
            else:
                nodata_mask |= (data == nd)

        # ── Convert ───────────────────────────────────────────────────────
        if is_1bit:
            # 1-bit: only values are 0 and 1.
            # 0 is always nodata for depositional zone rasters.
            nodata_mask |= (data == 0)
            out = data.astype(np.uint8)          # 1 stays as 1
            print(f"    1-bit→UInt8 (1=zone, 0→nodata): {src_path.name}")

        elif is_float:
            valid = data[~nodata_mask]
            if valid.size == 0:
                out = np.zeros(data.shape, dtype=np.uint8)
            else:
                vmin, vmax = float(valid.min()), float(valid.max())
                rng = vmax - vmin if vmax != vmin else 1.0
                out = ((data.astype(float) - vmin) / rng * 254).clip(0, 254).astype(np.uint8)
            print(f"    Float→UInt8 (scaled 0–254): {src_path.name}")

        else:
            # Integer: clamp to 0–254, preserve pixel values
            out = np.clip(data, 0, 254).astype(np.uint8)
            print(f"    Int→UInt8 (values preserved): {src_path.name}")

        # Reserve 255 for nodata across all cases
        out[nodata_mask] = 255

        meta.update(dtype="uint8", nodata=255, count=1, driver="GTiff")
        # Remove NBITS from meta — no longer a 1-bit file
        meta.pop("nbits", None)

        with rasterio.open(dst_path, "w", **meta) as dst:
            dst.write(out, 1)

    print(f"    UInt8 written → {dst_path.name}")


def make_cog(src_path: Path, dst_path: Path):
    """Convert a GeoTIFF to Cloud-Optimised GeoTIFF."""
    cog_translate(
        str(src_path),
        str(dst_path),
        cog_profiles.get("deflate"),
        in_memory=True,
        quiet=True,
        use_cog_driver=True,
        overview_resampling="nearest",
    )
    print(f"    COG created  → {dst_path.name}")


def prepare_rasters(rasters_cfg: list, tmpdir: Path) -> dict:
    """
    For each raster entry with a local `input_path`:
      1. Reproject to WGS84
      2. Convert to UInt8
      3. Convert to COG
    Returns {raster_id: Path_to_cog_file}
    """
    cog_paths = {}
    for r in rasters_cfg:
        inp = r.get("input_path")
        if not inp:
            print(f"  [SKIP] {r['id']}: no input_path (will use existing url)")
            continue
        inp = Path(inp)
        if not inp.exists():
            print(f"  [WARN] {r['id']}: input file not found: {inp}")
            continue

        print(f"\n  Processing raster: {r['id']}")
        stem     = inp.stem
        reproj   = tmpdir / f"{stem}_WGS84.tif"
        uint8    = tmpdir / f"{stem}_WGS84_8bit.tif"
        cog_out  = tmpdir / f"{stem}_WGS84_8bit_COG.tif"

        reproject_to_wgs84(inp, reproj)
        convert_to_uint8(reproj, uint8, nodata_values=r.get("no_data_values", []))
        make_cog(uint8, cog_out)
        cog_paths[r["id"]] = cog_out

    return cog_paths

# =============================================================================
#  STEP 2 — Upload to Cloudflare R2
# =============================================================================

def get_r2_client(r2_cfg: dict):
    return boto3.client(
        "s3",
        endpoint_url=r2_cfg["endpoint_url"],
        aws_access_key_id=r2_cfg["access_key_id"],
        aws_secret_access_key=r2_cfg["secret_access_key"],
        config=BotoConfig(signature_version="s3v4"),
        region_name="auto",
    )


def upload_to_r2(cog_paths: dict, r2_cfg: dict) -> dict:
    """
    Upload COG files to R2. Returns {raster_id: public_url}
    """
    if not cog_paths:
        return {}

    client     = get_r2_client(r2_cfg)
    bucket     = r2_cfg["bucket"]
    public_url = r2_cfg["public_url"].rstrip("/")
    urls       = {}

    for rid, cog_path in cog_paths.items():
        key = cog_path.name
        size_mb = cog_path.stat().st_size / 1_048_576
        print(f"\n  Uploading {key}  ({size_mb:.1f} MB) …")
        client.upload_file(
            str(cog_path),
            bucket,
            key,
            ExtraArgs={"ContentType": "image/tiff"},
        )
        url = f"{public_url}/{key}"
        urls[rid] = url
        print(f"    → {url}")

    return urls

# =============================================================================
#  STEP 3 — Rewrite config.js
# =============================================================================

def js_string(val):
    """Render a Python value as a JS literal (string, number, bool, list, dict, None)."""
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, str):
        escaped = val.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, list):
        items = ", ".join(js_string(v) for v in val)
        return f"[{items}]"
    if isinstance(val, dict):
        pairs = ", ".join(f"{k}: {js_string(v)}" for k, v in val.items())
        return f"{{ {pairs} }}"
    return f'"{val}"'


def build_rasters_js(rasters_cfg: list, r2_urls: dict) -> str:
    lines = []
    for r in rasters_cfg:
        url = r2_urls.get(r["id"]) or r.get("url", "")
        pixel_map = r.get("pixel_map")    # e.g. {0: [214,40,40,220], 1: [...]}
        no_data   = r.get("no_data_values", [])
        legend    = r.get("legend", [])
        zindex    = r.get("z_index", 1)
        opacity   = r.get("opacity", 0.75)
        visible   = r.get("visible", True)
        resolution= r.get("resolution", 256)

        # pixel_map → JS object or null
        if pixel_map is None:
            pm_js = "null"
        elif pixel_map:
            entries = ",\n          ".join(
                f"{k}: {js_string(v)}" for k, v in pixel_map.items()
            )
            pm_js = f"{{\n          {entries},\n        }}"
        else:
            pm_js = "{}"

        # legend → JS array
        leg_js = "[\n" + "".join(
            f"          {{ label: {js_string(e['label'])}, color: {js_string(e['color'])} }},\n"
            for e in legend
        ) + "        ]" if legend else "[]"

        lines.append(textwrap.dedent(f"""
    {{
      id:          {js_string(r['id'])},
      label:       {js_string(r['label'])},
      url:         {js_string(url)},
      opacity:     {opacity},
      visible:     {js_string(visible)},
      zIndex:      {zindex},
      resolution:  {resolution},
      pixelMap:    {pm_js},
      noDataValues: {js_string(no_data)},
      legend:      {leg_js},
    }},"""))

    return "  rasters: [" + "".join(lines) + "\n  ],"


def build_layers_js(layers_cfg: list) -> str:
    if not layers_cfg:
        return "  layers: [],"
    lines = []
    for lyr in layers_cfg:
        style = lyr.get("style", {})
        popup = lyr.get("popup", [])
        source = lyr.get("source", {})
        geom   = lyr.get("geometry", "polygon")

        style_pairs = ",\n        ".join(
            f"{k}: {js_string(v)}" for k, v in style.items()
        )
        source_pairs = ",\n        ".join(
            f"{k}: {js_string(v)}" for k, v in source.items()
        )

        lines.append(textwrap.dedent(f"""
    {{
      id:       {js_string(lyr['id'])},
      label:    {js_string(lyr['label'])},
      geometry: {js_string(geom)},
      source:   {{ {source_pairs} }},
      style:    {{ {style_pairs} }},
      popup:    {js_string(popup)},
      visible:  {js_string(lyr.get('visible', False))},
    }},"""))
    return "  layers: [" + "".join(lines) + "\n  ],"


def rewrite_config_js(cfg: dict, r2_urls: dict):
    sa   = cfg["study_area"]
    mp   = cfg["map"]
    pins = cfg.get("pins", {})
    auth = cfg.get("auth", {})

    rasters_js = build_rasters_js(cfg.get("rasters", []), r2_urls)
    layers_js  = build_layers_js(cfg.get("layers", []))

    cats_js = ""
    for cat in pins.get("categories", []):
        cats_js += f'      {{ label: {js_string(cat["label"])}, color: {js_string(cat["color"])}, icon: {js_string(cat["icon"])} }},\n'

    config_content = textwrap.dedent(f"""\
// =============================================================================
//  EIL WEBMAP — CONFIGURATION FILE
//  Auto-generated by deploy.py — do not edit manually.
//  Edit deploy_config.yml and re-run deploy.py instead.
// =============================================================================

const CONFIG = {{

  // --------------------------------------------------------------------------
  //  STUDY AREA METADATA
  // --------------------------------------------------------------------------
  studyArea: {{
    name:        {js_string(sa['name'])},
    project:     {js_string(sa.get('project', 'SLIP Project — EIL Component'))},
    description: {js_string(sa.get('description', ''))},
    reviewer:    {js_string(sa.get('reviewer', ''))},
  }},

  // --------------------------------------------------------------------------
  //  MAP VIEW
  // --------------------------------------------------------------------------
  map: {{
    center:  {js_string(mp['center'])},
    zoom:    {mp.get('zoom', 10)},
    minZoom: {mp.get('min_zoom', 7)},
    maxZoom: {mp.get('max_zoom', 18)},
    basemapOpacity: {mp.get('basemap_opacity', 0.75)},
  }},

  // --------------------------------------------------------------------------
  //  RASTER LAYERS
  // --------------------------------------------------------------------------
{rasters_js}

  // --------------------------------------------------------------------------
  //  VECTOR LAYERS
  // --------------------------------------------------------------------------
{layers_js}

  // --------------------------------------------------------------------------
  //  PINS / COMMENTS
  // --------------------------------------------------------------------------
  pins: {{
    sheetId:   {js_string(pins.get('sheet_id', ''))},
    apiKey:    {js_string(pins.get('api_key', ''))},
    scriptUrl: {js_string(pins.get('script_url', ''))},
    categories: [
{cats_js}    ],
  }},

  // --------------------------------------------------------------------------
  //  REVIEWER ACCESS
  // --------------------------------------------------------------------------
  auth: {{
    requireName: {js_string(auth.get('require_name', True))},
    prompt:      {js_string(auth.get('prompt', 'Enter your name to begin reviewing:'))},
  }},

}};
""")

    with open(CONFIG_JS, "w", encoding="utf-8", newline="\n") as f:
        f.write(config_content)
    print(f"\n[OK] config.js rewritten  →  {CONFIG_JS}")

# =============================================================================
#  STEP 4 — Git commit + push
# =============================================================================

def git_push(study_area_name: str):
    def run(cmd):
        result = subprocess.run(
            cmd, cwd=SCRIPT_DIR, capture_output=True, text=True, shell=True
        )
        if result.returncode != 0:
            print(f"\n[GIT ERROR]\n{result.stderr.strip()}")
            sys.exit(1)
        return result.stdout.strip()

    print("\n  git add config.js …")
    run("git add config.js")

    msg = f"deploy: {study_area_name} — auto-updated via deploy.py"
    print(f"  git commit -m \"{msg}\" …")
    out = run(f'git commit -m "{msg}"')
    if "nothing to commit" in out:
        print("  (nothing changed, skipping push)")
        return

    print("  git push …")
    run("git push")
    print("[OK] Pushed to GitHub.")

# =============================================================================
#  MAIN
# =============================================================================

def main():
    print("\n" + "="*60)
    print("  EIL WEBMAP — Deploy Pipeline")
    print("="*60)

    cfg = load_deploy_config()

    # Step 1: Reproject + COG
    print("\n[1/4] Preparing rasters …")
    with tempfile.TemporaryDirectory(prefix="eil_deploy_") as tmpdir:
        tmpdir = Path(tmpdir)
        cog_paths = prepare_rasters(cfg.get("rasters", []), tmpdir)

        # Step 2: Upload to R2
        print("\n[2/4] Uploading to Cloudflare R2 …")
        r2_cfg = cfg.get("r2", {})
        if cog_paths and r2_cfg:
            r2_urls = upload_to_r2(cog_paths, r2_cfg)
        else:
            r2_urls = {}
            if not cog_paths:
                print("  No new rasters to upload.")
            else:
                print("  [WARN] No R2 credentials in deploy_config.yml — skipping upload.")

    # Step 3: Rewrite config.js
    print("\n[3/4] Rewriting config.js …")
    rewrite_config_js(cfg, r2_urls)

    # Step 4: Git push
    print("\n[4/4] Git commit + push …")
    git_push(cfg["study_area"]["name"])

    print("\n" + "="*60)
    print(f"  Done! {cfg['study_area']['name']} is live.")
    print("="*60 + "\n")


if __name__ == "__main__":
    main()
