import type { Crop, Edition, GeocodeMatch, Manifest, Reading, Status, PairedReview } from "./types";
import { appPath } from "./appPath";

export class ApiFailure extends Error {}

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(appPath(url), init);
  } catch {
    throw new ApiFailure("The Revenant server is not reachable.");
  }
  let data: unknown = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) {
    const msg = (data as { error?: { message?: string } } | null)?.error?.message;
    throw new ApiFailure(msg ?? `Request failed (HTTP ${res.status}).`);
  }
  return data as T;
}

const post = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body)
});

export const getManifest = () => call<Manifest>("/api/seed/manifest");
export const getStatus = () => call<Status>("/api/status");
export const geocode = (address: string) =>
  call<{ matches: GeocodeMatch[]; note: string }>(`/api/geocode?address=${encodeURIComponent(address)}`);
export const coverage = (lon: number, lat: number) =>
  call<{ editions: Edition[]; undated: Edition[]; raw_count: number; duplicates_removed: number; filters: string }>(
    `/api/coverage?lon=${lon}&lat=${lat}`
  );
export const fetchCrop = (objectid: number, lon: number, lat: number) =>
  call<{ edition: Edition; crop: Crop }>("/api/crop", post({ objectid, lon, lat }));
export const rereadSeed = (location_id: string, objectid: number) =>
  call<{ reading: Reading }>("/api/reread", post({ source: "seed", location_id, objectid }));
export const rereadCache = (crop_id: string) =>
  call<{ reading: Reading }>("/api/reread", post({ source: "cache", crop_id }));
export const compareSeed = (location_id: string, earlier_objectid: number, detection_id: string, later_objectids: number[]) =>
  call<{ review: PairedReview }>("/api/compare", post({ location_id, earlier_objectid, detection_id, later_objectids }));
