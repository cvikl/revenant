import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { buildCitation, classLabel } from "../src/citation";
import { validBox } from "../src/geo";
import type { Manifest } from "../src/types";

const manifest: Manifest = JSON.parse(readFileSync(new URL("../seed/manifest.json", import.meta.url), "utf-8"));
const niles = manifest.locations.find((l) => l.id === "niles")!;

describe("seed manifest as served to the UI", () => {
  it("contains the seeded locations with approximate-center labelling", () => {
    expect(manifest.locations.map((l) => l.id).sort()).toEqual(["colma", "columbus", "lone-mountain", "niles"]);
    for (const l of manifest.locations) expect(l.center_note.toLowerCase()).toContain("approximate");
  });

  it("lists the four Niles editions with exact base and revision labels", () => {
    expect(niles.editions.map((e) => e.label)).toEqual([
      "1953 base",
      "1961 base",
      "1961 base \u00b7 1973 photorevision",
      "1961 base \u00b7 1980 photorevision"
    ]);
  });

  it("never marks a saved reading as live and always carries timestamp and model", () => {
    for (const l of manifest.locations)
      for (const e of l.editions) {
        if (!e.reading) continue;
        expect(e.reading.origin).toBe("saved");
        expect(e.reading.read_utc).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/);
        expect(e.reading.model.length).toBeGreaterThan(0);
        expect(["model_reading", "no_supported_detection", "unresolved"]).toContain(e.reading.state);
      }
  });

  it("has only valid normalized boxes", () => {
    for (const l of manifest.locations)
      for (const e of l.editions) for (const d of e.reading?.detections ?? []) expect(validBox(d.box)).toBe(true);
  });

  it("only flags a map-change candidate after two distinct later non-detections", () => {
    type Check = { status: string; objectid: number; scan_id: number; later_sha256: string; effective_year: number };
    type Pair = { earlier_objectid: number; checks: Check[]; summary: { state: string } };
    for (const l of manifest.locations) {
      const pairs = ((l as unknown as { paired_reviews?: Pair[] }).paired_reviews ?? []);
      for (const p of pairs) {
        const earlier = l.editions.find((e) => e.objectid === p.earlier_objectid)!;
        expect(earlier).toBeTruthy();
        const negatives = p.checks.filter((c) => c.status === "not_detected" && c.effective_year > earlier.effective_year!);
        const distinct = new Set(negatives.map((c) => `${c.scan_id}|${c.later_sha256}|${c.effective_year}`));
        const allowed = distinct.size >= 2 && p.checks.every((c) => c.status === "not_detected" || c.status === "depicted" || c.status === "unresolved");
        if (p.summary.state === "candidate_vanished") expect(allowed).toBe(true);
        if (distinct.size < 2) expect(p.summary.state).not.toBe("candidate_vanished");
        if (p.checks.some((c) => c.status === "depicted" || c.status === "unresolved")) expect(p.summary.state).not.toBe("candidate_vanished");
      }
    }
  });

  it("does not flag the Niles gravel-pit label that is still depicted in 1973", () => {
    const pairs = (niles as unknown as { paired_reviews: { summary: { state: string } }[] }).paired_reviews;
    expect(pairs.length).toBeGreaterThan(0);
    expect(pairs.some((p) => p.summary.state === "candidate_vanished")).toBe(false);
  });

  it("keeps unresolved readings free of detections", () => {
    for (const l of manifest.locations)
      for (const e of l.editions)
        if (e.reading?.state === "unresolved") {
          expect(e.reading.detections).toHaveLength(0);
          expect(e.reading.unresolved_reason).toBeTruthy();
        }
  });
});

describe("citation provenance", () => {
  const ed = niles.editions.find((e) => e.reading?.detections.length)!;
  const det = ed.reading!.detections[0];
  const text = buildCitation(niles, ed, det);

  it("names the edition, raster, scan, model, timestamp and crop hash", () => {
    expect(text).toContain(ed.label);
    expect(text).toContain(`raster ID ${ed.objectid}`);
    expect(text).toContain(`Scan ID ${ed.scan_id}`);
    expect(text).toContain(ed.reading!.model);
    expect(text).toContain(ed.reading!.read_utc!);
    expect(text).toContain(ed.crop!.sha256);
  });

  it("quotes the verbatim label and states the box is not a footprint", () => {
    if (det.label) expect(text).toContain(`"${det.label}"`);
    expect(text).toContain("not a feature footprint");
    expect(text).toContain("Not ground truth");
  });

  it("only links to the trusted USGS staging host", () => {
    for (const e of niles.editions) if (e.source_url) expect(e.source_url.startsWith("https://prd-tnm.s3.amazonaws.com/")).toBe(true);
    expect(text).toContain(ed.source_url!);
  });

  it("describes a symbol without text honestly", () => {
    const symbol = { ...det, label: null };
    expect(buildCitation(niles, ed, symbol)).toContain("unlabelled symbol");
  });

  it("formats class names for display", () => {
    expect(classLabel("quarry_gravel_pit")).toBe("quarry gravel pit");
    expect(classLabel("oil_gas_well")).toBe("oil/gas well");
  });
});
