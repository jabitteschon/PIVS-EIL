// =============================================================================
//  EIL WEBMAP — CONFIGURATION FILE
// =============================================================================
//
//  EASIEST: double-click "Quick Setup.bat" (or run quick_setup_gui.py).
//
//  BY HAND: edit only the "QUICK SETUP" block below.
//
//    1. Make the rasters web-ready (WGS84 Cloud-Optimised GeoTIFF):
//         python prepare_raster.py D:\path\to\Hazard.tif --name ABC_EIL_Hazard --nodata 15
//         python prepare_raster.py D:\path\to\Runout.tif --name ABC_Runout     --nodata 0
//       Each command writes rasters/<name>.tif.
//    2. Put those file names, the title and the study area name below.
//    3. Delete the old study area's files from rasters/, then commit and push.
//
//  The map zooms to the hazard raster by itself, so you don't need to change
//  map.center. Leave a raster's file as "" to leave that layer out. A raster
//  can also be an https:// link to a cloud-hosted WGS84 COG (CORS enabled).
//  hazardClasses says which pixel value is which class (see HAZARD_CLASSES).
// =============================================================================

const STUDY_AREA = {

  // ── QUICK SETUP ──────────────────────────────────────────────────────────
  title:       "EIL Webmap — Bukidnon",                 // browser tab text
  name:        "Bukidnon",                              // big header text
  project:     "SLIP Project — EIL Component",          // header subtitle
  description: "Deterministic EIL hazard mapping — Province-scale Newmark sliding block analysis",

  hazardRaster:    "https://pub-39473771ea19483ba83e34fc40363051.r2.dev/Bukidnon_EIL_Hazard_DepositionalZone_Trial70_WGS84_COG.tif",
  hazardClasses:   "1 Depositional zone, 2 High, 3 Moderate, 4 Low",   // one of HAZARD_CLASSES below
  runoutRaster:    "",                                  // 1 = runout zone ("" = no layer)
  hillshadeRaster: "https://pub-39473771ea19483ba83e34fc40363051.r2.dev/Bukidnon_Hillshade_WGS84_20m_COG.tif",

  // Boundaries: GeoJSON (.geojson) or a zipped shapefile (.zip). "" = no layer.
  provinceBoundary:  "https://pub-39473771ea19483ba83e34fc40363051.r2.dev/Bukidnon_ProvincialBoundary_WGS84.geojson",
  municipalBoundary: "https://pub-39473771ea19483ba83e34fc40363051.r2.dev/Bukidnon_MunicipalBoundaries_WGS84.geojson",                                // labelled with Mun_Name
  // ─────────────────────────────────────────────────────────────────────────

};


// What each pixel value in the hazard raster means. Pick one in QUICK SETUP
// (hazardClasses), or add a new entry here for a new class scheme.
const HAZARD_CLASSES = {
  "0 High, 1 Moderate, 2 Low": {
    pixelMap: {
      0: [214, 40, 40, 220],
      1: [123, 45, 139, 220],
      2: [244, 211, 94, 220],
    },
    noDataValues: [5, 15, 255],
    legend: [
      { label: "High",     color: "#d62828" },
      { label: "Moderate", color: "#7b2d8b" },
      { label: "Low",      color: "#f4d35e" },
    ],
  },
  "1 Depositional zone, 2 High, 3 Moderate, 4 Low": {
    pixelMap: {
      1: [0, 112, 255, 220],
      2: [214, 40, 40, 220],
      3: [123, 45, 139, 220],
      4: [244, 211, 94, 220],
    },
    noDataValues: [0, 255],
    legend: [
      { label: "High",              color: "#d62828" },
      { label: "Moderate",          color: "#7b2d8b" },
      { label: "Low",               color: "#f4d35e" },
      { label: "Depositional zone", color: "#0070ff" },
    ],
  },
};

if (!HAZARD_CLASSES[STUDY_AREA.hazardClasses]) {
  console.warn(`Unknown hazardClasses "${STUDY_AREA.hazardClasses}"; using the first scheme.`);
}
const HAZARD_SCHEME = HAZARD_CLASSES[STUDY_AREA.hazardClasses] || Object.values(HAZARD_CLASSES)[0];


const CONFIG = {

  // --------------------------------------------------------------------------
  //  STUDY AREA METADATA (filled from QUICK SETUP)
  // --------------------------------------------------------------------------
  studyArea: {
    title:       STUDY_AREA.title,
    name:        STUDY_AREA.name,
    project:     STUDY_AREA.project,
    description: STUDY_AREA.description,
    reviewer:    "",
  },

  // --------------------------------------------------------------------------
  //  MAP VIEW (center/zoom are only used until the first raster loads)
  // --------------------------------------------------------------------------
  map: {
    center:  [12.0, 122.5],   // Philippines
    zoom:    6,
    minZoom: 5,
    maxZoom: 18,
    basemapOpacity: 0.75,
  },

  // --------------------------------------------------------------------------
  //  RASTER LAYERS
  //  url: a WGS84 (EPSG:4326) GeoTIFF, ideally a COG. Relative paths load from
  //  this repo; a full https:// URL also works.
  // --------------------------------------------------------------------------
  rasters: [
    {
      id:          "hillshade",
      label:       "Hillshade",
      url:         STUDY_AREA.hillshadeRaster,
      opacity:     0.6,
      visible:     true,
      zIndex:      1,
      resolution:  256,
      pixelMap:    null,        // null = draw the values as grayscale
      noDataValues: [0],        // 0 = outside the hillshade's mask
      legend:      [],
    },
    {
      id:          "hazard",
      label:       "EIL Hazard Map",
      url:         STUDY_AREA.hazardRaster,
      opacity:     0.75,
      visible:     true,
      zIndex:      2,
      resolution:  256,
      ...HAZARD_SCHEME,
    },
    {
      id:          "runout",
      label:       "Runout Zone",
      url:         STUDY_AREA.runoutRaster,
      opacity:     0.75,
      visible:     false,
      zIndex:      3,
      resolution:  256,
      pixelMap: {
        1: [244, 162, 97, 220],
      },
      noDataValues: [0, 255],
      legend: [
        { label: "Runout zone", color: "#f4a261" },
      ],
    },
  ].filter(r => r.url),   // a raster left as "" is not shown at all

  // --------------------------------------------------------------------------
  //  VECTOR LAYERS
  // --------------------------------------------------------------------------
  layers: [
    {
      id:        "municipal",
      label:     "Municipal boundaries",
      geometry:  "line",
      source:    { url: STUDY_AREA.municipalBoundary },
      style:     { color: "#222222", weight: 1.2, opacity: 0.9, dashArray: "5 4", fill: false },
      interactive: false,       // clicks go through to the map (pins)
      labelField:  "Mun_Name",  // attribute shown as a label ("" = no labels)
      labelTitle:  "Municipality names",   // its own on/off switch in the panel
      labelsVisible: true,
      labelMinZoom: 10,         // labels appear from this zoom level up
      visible:   true,
    },
    {
      id:        "province",
      label:     "Provincial boundary",
      geometry:  "line",
      source:    { url: STUDY_AREA.provinceBoundary },
      style:     { color: "#000000", weight: 2.5, opacity: 1, fill: false },
      interactive: false,
      visible:   true,
    },
  ].filter(l => l.source.url),

  // --------------------------------------------------------------------------
  //  PINS / COMMENTS
  // --------------------------------------------------------------------------
  pins: {
    sheetId:   "1_2mDXGv7sUEZv_HcQYSnlnFe3JC7iyG8MnrhcJwbZTE",
    apiKey:    "AIzaSyB_E1teg071HwUZ66LGdtUfpjE51OuBayw",
    scriptUrl: "https://script.google.com/macros/s/AKfycbzs2OXDMHNdd23s4h1Ms4vZGrUYD_pLwt1VHUyUm5KnVGMgdUq5qpdsS4A__jaPbgdOVQ/exec",
    categories: [
      { label: "EIL Hazard", color: "#e63946", icon: "▲" },
      { label: "Depositional Zone", color: "#f4a261", icon: "◆" },
      { label: "Other", color: "#8b949e", icon: "●" },
    ],
  },

  // --------------------------------------------------------------------------
  //  REVIEWER ACCESS
  // --------------------------------------------------------------------------
  auth: {
    requireName: true,
    prompt:      "Enter your name to begin reviewing:",
  },

};
