"""
Make a raster ready for the webmap: reproject to WGS84 (EPSG:4326) and save it
as an 8-bit Cloud-Optimised GeoTIFF in rasters/.

    python prepare_raster.py D:\\EIL\\ABC_Hazard.tif --name ABC_EIL_Hazard --nodata 15
    python prepare_raster.py D:\\EIL\\ABC_Runout.tif --name ABC_Runout     --nodata 0

Then put "rasters/<name>.tif" in the QUICK SETUP block of config.js,
or use quick_setup_gui.py, which does both steps.

Works on any projection GDAL can read (PRS92 zones, UTM, ...). Class values
(0 High, 1 Moderate, 2 Low; 1 = runout) are kept as they are; nearest-neighbour
resampling is used so no new values appear.

Needs GDAL's gdalwarp (3.1 or newer). It is found on PATH, in the GDALWARP
environment variable, or in the usual QGIS / OSGeo4W / TauDEM install folders.
In a conda env:  conda install -c conda-forge gdal
"""

import argparse
import glob
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def find_gdalwarp() -> str:
    candidates = [os.environ.get("GDALWARP"), shutil.which("gdalwarp")]
    for pattern in (
        r"C:\Program Files\QGIS*\bin\gdalwarp.exe",
        r"C:\OSGeo4W*\bin\gdalwarp.exe",
        r"C:\Program Files\TauDEM\bin\gdalwarp.exe",
    ):
        candidates += sorted(glob.glob(pattern), reverse=True)
    for c in candidates:
        if c and Path(c).exists():
            return c
    raise RuntimeError("gdalwarp not found. Install GDAL (conda install -c conda-forge gdal) "
                       "or set GDALWARP to the full path of gdalwarp.exe.")


def convert(src, dst, nodata=None, log=print) -> Path:
    """Reproject src to a WGS84 8-bit COG at dst. Raises RuntimeError on failure."""
    src, dst = Path(src), Path(dst)
    if not src.exists():
        raise RuntimeError(f"Input not found: {src}")
    if src.resolve() == dst.resolve():
        raise RuntimeError(f"Input and output are the same file: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)

    cmd = [find_gdalwarp(), "-overwrite", "-t_srs", "EPSG:4326", "-r", "near", "-ot", "Byte",
           "-of", "COG", "-co", "COMPRESS=DEFLATE", "-co", "OVERVIEW_RESAMPLING=NEAREST"]
    if nodata is not None and str(nodata).strip() != "":
        nd = f"{float(nodata):g}"
        cmd += ["-srcnodata", nd, "-dstnodata", nd]
    cmd += [str(src), str(dst)]

    log("Running: " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=flags)
    for line in (proc.stdout + proc.stderr).splitlines():
        if line.strip():
            log("  " + line.strip())
    if proc.returncode != 0:
        raise RuntimeError("gdalwarp failed (see the messages above).")

    size_mb = dst.stat().st_size / 1_048_576
    log(f"[OK] {dst.name}  ({size_mb:.1f} MB)")
    if size_mb > 95:
        log("[WARN] GitHub rejects files over 100 MB. Host it elsewhere and use its https URL.")
    return dst


def main():
    ap = argparse.ArgumentParser(description="Reproject a raster to a WGS84 COG for the webmap.")
    ap.add_argument("input", help="source raster (any projection)")
    ap.add_argument("--name", help="output file name without .tif (default: input name + _WGS84)")
    ap.add_argument("--nodata", type=float,
                    help="NoData value of the source (default: the value stored in the file)")
    ap.add_argument("--out-dir", default=str(HERE / "rasters"), help="output folder (default: rasters/)")
    args = ap.parse_args()

    src = Path(args.input)
    dst = Path(args.out_dir) / f"{args.name or src.stem + '_WGS84'}.tif"
    try:
        convert(src, dst, args.nodata)
    except RuntimeError as e:
        sys.exit(f"[ERROR] {e}")
    rel = dst.resolve().relative_to(HERE).as_posix() if dst.resolve().is_relative_to(HERE) else str(dst)
    print(f'Put this in config.js QUICK SETUP:  "{rel}"')


if __name__ == "__main__":
    main()
