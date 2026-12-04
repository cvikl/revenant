import type { Location } from "./types";

export function evidenceReport(location: Location) {
  return {
    format: "revenant-evidence-report-1",
    exported_utc: new Date().toISOString(),
    interpretation: "Historical map readings, not ground truth or a finding about present-day site conditions. Evidence boxes identify printed labels or symbols, not physical footprints. Non-detection refers only to the reviewed scans.",
    location,
    sources: {
      collection: "USGS Historical Topographic Map Collection",
      raster_service: "https://historical1.arcgis.com/arcgis/rest/services/USGS_Historical_Topographic_Maps/ImageServer",
      projection: "EPSG:3857 for crop extents; WGS84 longitude, latitude for corners",
      crop_urls: "Relative crop URLs refer to the running Revenant server. Use source_url for original GeoTIFF scans.",
    },
  };
}

export function downloadReport(location: Location) {
  const blob = new Blob([JSON.stringify(evidenceReport(location), null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `revenant-${location.id}-evidence.json`;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
