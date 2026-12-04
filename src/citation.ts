import type { Detection, Edition, Location } from "./types";

export function buildCitation(loc: Location, ed: Edition, det: Detection): string {
  const r = ed.reading;
  const parts = [
    ed.citation ?? `U.S. Geological Survey, ${ed.map_name ?? "map"}, 1:${ed.scale}`,
    `Edition: ${ed.label}. Scan ID ${ed.scan_id ?? "unknown"}, ArcGIS ImageServer raster ID ${ed.objectid}.`,
    ed.source_url ? `Source: ${ed.source_url}` : "Source link not available from provider metadata.",
    `Evidence: ${det.label ? `printed label "${det.label}"` : "unlabelled symbol"}, class ${det.class}, box [${det.box
      .map((v) => v.toFixed(3))
      .join(", ")}] (normalized, label or symbol, not a feature footprint).`,
    r
      ? `Model reading (${r.origin}) by ${r.model}, prompt ${r.prompt_version}, ${r.read_utc ?? "time unknown"}. Not ground truth.`
      : "",
    ed.crop ? `Crop SHA-256 ${ed.crop.sha256}.` : "",
    `Location: ${loc.name} (approximate exploration center).`
  ];
  return parts.filter(Boolean).join(" ");
}

export function classLabel(c: string): string {
  return c.replace(/_/g, " ").replace("oil gas", "oil/gas");
}
