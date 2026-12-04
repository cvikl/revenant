import type { Crop, Edition, GeocodeMatch, Manifest, Reading, Status, PairedReview } from "./types";
import { appPath } from "./appPath";

export class ApiFailure extends Error {
  status: number | null;
  constructor(message: string, status: number | null = null) {
    super(message);
    this.status = status;
  }
}

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(appPath(url), init);
  } catch {
    throw new ApiFailure("The Revenant server is not reachable.", null);
  }
  let data: unknown = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) {
    const msg = (data as { error?: { message?: string } } | null)?.error?.message;
    throw new ApiFailure(msg ?? `Request failed (HTTP ${res.status}).`, res.status);
  }
  return data as T;
}

const post = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body)
});

export type CoverageResult = {
  editions: Edition[];
  undated: Edition[];
  raw_count: number;
  duplicates_removed: number;
  filters: string;
};

export const getManifest = () => call<Manifest>("/api/seed/manifest");
export const getStatus = () => call<Status>("/api/status");
export const geocode = (address: string) =>
  call<{ matches: GeocodeMatch[]; note: string }>(`/api/geocode?address=${encodeURIComponent(address)}`);

/**
 * Catalog coverage for a point. Uses the MCP route and unwraps `.coverage`.
 * Falls back to the direct route only when the MCP route answers 404 (disabled or an older server).
 * Other failures, including 502 and 429, are thrown without retrying.
 */
export async function coverage(lon: number, lat: number): Promise<CoverageResult> {
  const query = `lon=${lon}&lat=${lat}`;
  try {
    const r = await call<{ coverage: CoverageResult }>(`/api/mcp/coverage?${query}`);
    return r.coverage;
  } catch (e) {
    if (e instanceof ApiFailure && e.status === 404) {
      return call<CoverageResult>(`/api/coverage?${query}`);
    }
    throw e;
  }
}
export const fetchCrop = (objectid: number, lon: number, lat: number) =>
  call<{ edition: Edition; crop: Crop }>("/api/crop", post({ objectid, lon, lat }));
export const rereadSeed = (location_id: string, objectid: number) =>
  call<{ reading: Reading }>("/api/reread", post({ source: "seed", location_id, objectid }));
export const rereadCache = (crop_id: string) =>
  call<{ reading: Reading }>("/api/reread", post({ source: "cache", crop_id }));
export const compareSeed = (location_id: string, earlier_objectid: number, detection_id: string, later_objectids: number[]) =>
  call<{ review: PairedReview }>("/api/compare", post({ location_id, earlier_objectid, detection_id, later_objectids }));
