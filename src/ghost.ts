import type { CSSProperties } from "react";
import { validBox } from "./geo";
import type { Box, Edition, Extent, Location } from "./types";

/** Optional earlier-reading marker passed to MapView and ImageViewer. Box is normalized 0..1 on the current aligned crop. */
export type GhostRef = { box: Box; onOpen: () => void };

/** Eligible earlier reading derived from a paired candidate_vanished review. */
export type GhostReference = { earlierIndex: number; detectionId: string; box: Box };

const EXTENT_TOLERANCE = 1e-9;

function sameExtent(a: Extent, b: Extent): boolean {
  return (
    Math.abs(a.xmin - b.xmin) <= EXTENT_TOLERANCE &&
    Math.abs(a.ymin - b.ymin) <= EXTENT_TOLERANCE &&
    Math.abs(a.xmax - b.xmax) <= EXTENT_TOLERANCE &&
    Math.abs(a.ymax - b.ymax) <= EXTENT_TOLERANCE
  );
}

function cropHash(ed: Edition): string | null {
  const h = ed.crop?.sha256 ?? ed.crop_sha256 ?? null;
  return h ? h : null;
}

/**
 * Finds the earlier reading that a current edition's paired review points at.
 * Returns null unless every check passes: candidate_vanished summary, a not_detected
 * check for the current objectid with matching crop hash, identical crop extent and size
 * on both editions, matching earlier crop hash, an earlier effective year, and a valid
 * earlier detection box.
 */
export function deriveGhostReference(location: Location, edition: Edition): GhostReference | null {
  const current = edition.crop;
  const currentHash = cropHash(edition);
  if (!current || !currentHash || !location.paired_reviews) return null;

  for (const review of location.paired_reviews) {
    if (review.summary.state !== "candidate_vanished") continue;

    const check = review.checks.find(
      (c) => c.objectid === edition.objectid && c.status === "not_detected" && c.later_sha256 === currentHash
    );
    if (!check) continue;

    const earlierIndex = location.editions.findIndex((e) => e.objectid === review.earlier_objectid);
    if (earlierIndex < 0) continue;
    const earlier = location.editions[earlierIndex];
    if (earlier.objectid === edition.objectid) continue;

    const earlierCrop = earlier.crop;
    const earlierHash = cropHash(earlier);
    if (!earlierCrop || !earlierHash || check.earlier_sha256 !== earlierHash) continue;
    if (
      earlierCrop.width !== current.width ||
      earlierCrop.height !== current.height ||
      !sameExtent(earlierCrop.extent, current.extent)
    ) {
      continue;
    }

    if (earlier.effective_year == null || edition.effective_year == null) continue;
    if (earlier.effective_year >= edition.effective_year) continue;

    const det = earlier.reading?.detections.find((d) => d.id === review.detection_id);
    if (!det || !validBox(det.box)) continue;

    return { earlierIndex, detectionId: det.id, box: [det.box[0], det.box[1], det.box[2], det.box[3]] };
  }
  return null;
}

export function prefersReducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

/** Soft green glow for the earlier reading. Plain fades only when motion is allowed. */
export function ghostGlowStyle(reduced: boolean): CSSProperties {
  return {
    background: "rgba(75, 227, 154, 0.12)",
    border: "1px solid rgba(75, 227, 154, 0.65)",
    borderRadius: 4,
    boxShadow: "0 0 14px 4px rgba(75, 227, 154, 0.35)",
    transition: reduced ? "none" : "box-shadow 240ms ease, background-color 240ms ease"
  };
}

/** Neutral style for normal detection markers. Green is reserved for the selected evidence and the ghost. */
export function neutralMarkerStyle(reduced: boolean): CSSProperties {
  return {
    background: "transparent",
    border: "1px solid rgba(233, 224, 205, 0.7)",
    transition: reduced ? "none" : "border-color 200ms ease, background-color 200ms ease"
  };
}
