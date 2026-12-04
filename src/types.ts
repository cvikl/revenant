export type Extent = { xmin: number; ymin: number; xmax: number; ymax: number };
export type LonLat = [number, number];
export type Corners = [LonLat, LonLat, LonLat, LonLat];
export type Box = [number, number, number, number];

export type Detection = {
  id: string;
  class: string;
  label: string | null;
  box: Box;
  uncertainty: "low" | "medium" | "high";
  uncertainty_reason: string;
};

export type ReadingState = "model_reading" | "no_supported_detection" | "unresolved";

export type Reading = {
  origin: "saved" | "live";
  state: ReadingState;
  model: string;
  prompt_version: string;
  read_utc: string | null;
  elapsed_seconds: number | null;
  finish_reason: string | null;
  unresolved_reason: string | null;
  detections: Detection[];
  rejected: { reason: string }[];
  earlier_attempts?: { read_utc: string; state: ReadingState }[];
};

export type Crop = {
  url: string;
  sha256: string;
  width: number;
  height: number;
  extent: Extent;
  corners: Corners;
};

export type Edition = {
  objectid: number;
  scan_id: number | null;
  map_name: string | null;
  state: string | null;
  scale: number;
  base_year: number | null;
  revision_year: number | null;
  imprint_year?: number | null;
  effective_year: number | null;
  label: string;
  citation: string | null;
  source_url: string | null;
  crop?: Crop | null;
  crop_sha256?: string;
  reading?: Reading | null;
  coverage_note?: string;
};

export type Location = {
  id: string;
  name: string;
  short: string;
  center: LonLat;
  center_note: string;
  editions: Edition[];
  live?: boolean;
  paired_reviews?: PairedReview[];
};

export type PairedReview = {
  earlier_objectid: number;
  detection_id: string;
  origin: "saved" | "live";
  summary: { state: string; negative_editions: number; reason: string };
  created_utc?: string;
  earlier_detection?: Detection;
  scope?: string;
  checks: { objectid: number; label: string; status: string; explanation: string;
    model: string; later_sha256: string; earlier_sha256: string; source_url: string | null;
    prompt_version?: string; read_utc?: string; scan_id?: number }[];
};

export type Manifest = { generated_utc: string | null; coordinate_note: string; locations: Location[] };

export type Status = {
  configured: boolean;
  credential_source: string | null;
  model: string;
  provider: string;
  prompt_version: string;
  calls_used: number;
  calls_cap: number;
  max_concurrent: number;
  model_cooldown_seconds: number;
  live_reading_enabled: boolean;
};

export type GeocodeMatch = { label: string; lon: number; lat: number };
