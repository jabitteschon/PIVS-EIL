# EIL Webmap

Leaflet webmap for reviewing EIL hazard, runout and hillshade rasters, with
reviewer pins saved to a Google Sheet. The study area currently set is **Bukidnon**
(hazard with depositional zone and a hillshade, both hosted on Cloudflare R2).

## Switching to a new study area: Quick Setup window

Double-click **`Quick Setup.bat`**, or run `python quick_setup_gui.py`.

1. Type the study area name. The tab title and file name prefix fill in from it,
   and you can change them.
2. For each raster, either:
   - **paste a link** to a cloud-hosted WGS84 COG (`https://…`). It goes into
     `config.js` as is. Apply checks that the link returns a GeoTIFF and warns if
     the host has no CORS header or ignores range requests. Or
   - **Browse** to a local file in any projection. Apply converts it to a WGS84
     COG in `rasters/`.

   Leave a box blank to keep the current raster, or tick *Hide this layer*.
   Pick the **Hazard classes** that match the hazard raster (see *Raster values*).
3. **Apply** updates `config.js`. With *Delete the replaced rasters* ticked, it
   also removes the old study area's files from `rasters/`.
4. **Preview in browser** opens the map from this folder at
   `http://127.0.0.1:8765` so you can check it. Rasters linked from a bucket load
   there only if the bucket's CORS rule also allows `http://127.0.0.1:8765`.
   Otherwise, check them on the live site after pushing.
5. **Commit & push** sends the change to GitHub. The live site updates in a
   minute or two.

For cloud-hosted rasters, the bucket's CORS rule must allow `GET` from the
GitHub Pages site, and the file must be WGS84 (EPSG:4326). A COG in another
projection won't display.

## Boundaries (province and municipalities)

The map draws a provincial boundary and municipal boundaries over the rasters,
with municipality names in Inter Bold with a white halo. The names have their
own on/off switch in the layer panel and appear from zoom 10 up. Boundaries
don't catch clicks, so you can still place pins inside them.

Each boundary can be:
- a **GeoJSON** file in WGS84 (`.geojson`), the lightest option for the web, or
- a **zipped shapefile** (`.zip` holding `.shp`, `.dbf`, `.shx` and `.prj`). The
  map reprojects it using the `.prj`.

Upload them to the R2 bucket (the same bucket and CORS rule as the rasters work),
then either paste the links into the **Boundaries** rows of the Quick Setup
window, or set them in `config.js`:

```js
provinceBoundary:  "https://pub-….r2.dev/Bukidnon_ProvincialBoundary_WGS84.geojson",
municipalBoundary: "https://pub-….r2.dev/Bukidnon_MunicipalBoundaries_WGS84.geojson",
```

In the window you can also **Browse** to a local `.shp`, `.gpkg` or `.geojson` in
any projection. Apply converts it to WGS84 GeoJSON in `layers/`, which is pushed
with the repo, so no upload is needed.

Municipality names come from the `Mun_Name` attribute. For data with a
different field name, change `labelField` in the `municipal` layer in `config.js`.
Line colours and widths are in each layer's `style`.

## Switching by hand

1. **Convert the rasters** to WGS84 Cloud-Optimised GeoTIFFs. The map only
   displays WGS84 (EPSG:4326), so a PRS92 or UTM raster has to be converted first:

   ```
   python prepare_raster.py D:\EIL\ABC_Hazard.tif --name ABC_EIL_Hazard --nodata 15
   python prepare_raster.py D:\EIL\ABC_Runout.tif --name ABC_Runout     --nodata 0
   ```

   Each command writes `rasters/<name>.tif`. Leave out `--nodata` to use the value
   stored in the file. The script needs GDAL's `gdalwarp`, which comes with QGIS or
   OSGeo4W, or can be installed with `conda install -c conda-forge gdal`.

2. **Edit the QUICK SETUP block** at the top of `config.js`:

   ```js
   title:        "EIL Webmap — ABC Province",
   name:         "ABC Province",
   project:      "SLIP Project — EIL Component",
   hazardRaster:    "rasters/ABC_EIL_Hazard.tif",   // or an https:// link
   hazardClasses:   "0 High, 1 Moderate, 2 Low",
   runoutRaster:    "rasters/ABC_Runout.tif",
   hillshadeRaster: "",
   ```

   The map zooms to the rasters by itself. Set a raster to `""` to leave that
   layer out.

3. **Delete the old study area's files** from `rasters/`, then commit and push.
   GitHub Pages updates within a minute or two.

## Raster values

The hazard raster's meaning is set by `hazardClasses`, which names one entry
of `HAZARD_CLASSES` in `config.js`:

| `hazardClasses`                                    | Transparent |
|----------------------------------------------------|-------------|
| `0 High, 1 Moderate, 2 Low` (e.g. Davao del Norte) | 5, 15, 255  |
| `1 Depositional zone, 2 High, 3 Moderate, 4 Low` (e.g. Bukidnon Trial 70) | 0, 255 |

For a new scheme, add an entry to `HAZARD_CLASSES` (pixel colours and legend).
The window's dropdown lists it automatically.

| Layer     | Values                         | Transparent |
|-----------|--------------------------------|-------------|
| Runout    | 1 Runout zone                  | 0, 255      |
| Hillshade | 1–255 grayscale, drawn under the hazard | 0 (outside the hillshade's mask) |

## Notes

- The rasters are streamed: the browser downloads only the tiles in view, so a
  large raster still opens quickly. GitHub rejects files over 100 MB. For a
  bigger raster, host it elsewhere and use its `https://` URL.
- `deploy.py` is the older pipeline that uploads to Cloudflare R2. It rewrites
  `config.js` and removes the QUICK SETUP block, so don't use it for rasters
  kept in this repo.
- To test without the window, use a server that supports range requests, e.g.
  `npx http-server . -p 8765`. Python's `http.server` does not support them.
