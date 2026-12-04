import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import fc from "fast-check";
import { boxContains, boxToLonLatRing, lonLatToMercator, mercatorToLonLat, validBox } from "../src/geo";
import { deriveGhostReference } from "../src/ghost";
import type { Box, Location } from "../src/types";

// Geodesic distance comes from the server's haversine_m, the repo's only distance utility.
// Pairs are batched into one Python call to keep the fast-check run quick.
const ROOT = path.resolve(import.meta.dirname, "..");
const PY = `
import json, sys
sys.path.insert(0, sys.argv[1])
from server.geo import haversine_m
pairs = json.load(sys.stdin)
print(json.dumps([haversine_m(*p) for p in pairs]))
`;

function geodesicBatch(pairs: number[][]): number[] {
  const out = execFileSync("python3", ["-c", PY, ROOT], { input: JSON.stringify(pairs), encoding: "utf8" });
  return JSON.parse(out) as number[];
}

// Coordinates inside the server's LON_RANGE and LAT_RANGE (the supported US domain).
const lon = fc.double({ min: -179.9, max: -64, noNaN: true });
const lat = fc.double({ min: 17, max: 72, noNaN: true });
const point = fc.tuple(lon, lat);

const box = fc
  .tuple(fc.double({ min: 0, max: 0.99, noNaN: true }), fc.double({ min: 0, max: 0.99, noNaN: true }))
  .chain(([x0, y0]) =>
    fc.tuple(fc.double({ min: x0 + 0.001, max: 1, noNaN: true }), fc.double({ min: y0 + 0.001, max: 1, noNaN: true })).map(
      ([x1, y1]): Box => [x0, y0, Math.min(x1, 1), Math.min(y1, 1)]
    )
  );

describe("geodesic distance (server haversine_m)", () => {
  it("is symmetric, non-negative and zero for identical points", () => {
    const samples = fc.sample(fc.tuple(point, point), { numRuns: 200, seed: 7 });
    const forward = geodesicBatch(samples.map(([a, b]) => [a[0], a[1], b[0], b[1]]));
    const backward = geodesicBatch(samples.map(([a, b]) => [b[0], b[1], a[0], a[1]]));
    const self = geodesicBatch(samples.map(([a]) => [a[0], a[1], a[0], a[1]]));
    samples.forEach((_, i) => {
      expect(Number.isFinite(forward[i])).toBe(true);
      expect(forward[i]).toBeGreaterThanOrEqual(0);
      expect(forward[i]).toBeCloseTo(backward[i], 6);
      expect(self[i]).toBeCloseTo(0, 6);
    });
  });
});

describe("ghost properties on geometry", () => {
  it("mercator projection round-trips across the supported US domain", () => {
    fc.assert(
      fc.property(point, ([lo, la]) => {
        const [x, y] = lonLatToMercator(lo, la);
        const [lo2, la2] = mercatorToLonLat(x, y);
        expect(lo2).toBeCloseTo(lo, 8);
        expect(la2).toBeCloseTo(la, 8);
      })
    );
  });

  it("a box always contains its own centre and is accepted by validBox", () => {
    fc.assert(
      fc.property(box, (b) => {
        expect(validBox(b)).toBe(true);
        expect(boxContains(b, (b[0] + b[2]) / 2, (b[1] + b[3]) / 2)).toBe(true);
      })
    );
  });

  it("box ring is closed and stays inside the crop extent", () => {
    const extent = { xmin: -13579991.73, ymin: 4518577.17, xmax: -13576620.68, ymax: 4521105.45 };
    fc.assert(
      fc.property(box, (b) => {
        const ring = boxToLonLatRing(b, extent, 1600, 1200);
        expect(ring).toHaveLength(5);
        expect(ring[4]).toEqual(ring[0]);
        const [westLon, , eastLon] = [ring[0][0], ring[0][1], ring[1][0]];
        expect(eastLon).toBeGreaterThanOrEqual(westLon);
      })
    );
  });
});

// Real eligible case: the public seed fixture's Lone Mountain location has a candidate_vanished
// paired review for earlier edition 40920 (1895 base, detection d1). Its later editions 35697 (1947)
// and 35694 (1956) both carry not_detected checks whose crop hashes match those editions.
type Manifest = { locations: Location[] };
const seed = JSON.parse(readFileSync(path.join(ROOT, "seed/manifest.json"), "utf8")) as Manifest;
const loneMountain = seed.locations.find((l) => l.id === "lone-mountain");
if (!loneMountain) throw new Error("seed fixture is missing lone-mountain");

const EARLIER_OBJECTID = 40920;
const REVIEWED_LATER = [35697, 35694];
const REVIEWED_OBJECTIDS = new Set(loneMountain.paired_reviews?.flatMap((r) => r.checks.map((c) => c.objectid)) ?? []);
const SEED_HASHES = new Set(loneMountain.editions.map((e) => e.crop?.sha256 ?? "").filter(Boolean));

function freshLocation(): Location {
  return structuredClone(loneMountain!);
}

function indexOf(loc: Location, objectid: number): number {
  const i = loc.editions.findIndex((e) => e.objectid === objectid);
  if (i < 0) throw new Error(`edition ${objectid} missing from fixture`);
  return i;
}

type Mutation = { name: string; apply: (loc: Location, current: number) => void };

const EXTENT_KEYS = ["xmin", "ymin", "xmax", "ymax"] as const;

const HEX64 = fc.stringMatching(/^[0-9a-f]{64}$/);

const mutations: fc.Arbitrary<Mutation> = fc.oneof(
  HEX64.filter((h) => !SEED_HASHES.has(h)).map((h): Mutation => ({
    name: "current crop hash",
    apply: (loc, i) => {
      loc.editions[i].crop!.sha256 = h;
    }
  })),
  fc.record({
    key: fc.constantFrom(...EXTENT_KEYS),
    delta: fc.double({ min: 1e-6, max: 1e4, noNaN: true }),
    sign: fc.constantFrom(1, -1)
  }).map(({ key, delta, sign }): Mutation => ({
    name: `current extent ${key}`,
    apply: (loc, i) => {
      loc.editions[i].crop!.extent[key] += sign * delta;
    }
  })),
  fc.record({
    axis: fc.constantFrom("width", "height" as const),
    delta: fc.integer({ min: -50, max: 50 }).filter((d) => d !== 0)
  }).map(({ axis, delta }): Mutation => ({
    name: `current crop ${axis}`,
    apply: (loc, i) => {
      loc.editions[i].crop![axis] += delta;
    }
  })),
  fc.oneof(fc.integer({ min: 1000, max: 1895 }), fc.constant(null)).map((year): Mutation => ({
    name: "current effective year at or before earlier edition",
    apply: (loc, i) => {
      loc.editions[i].effective_year = year;
    }
  })),
  fc.integer({ min: 0, max: 100 }).map((later): Mutation => ({
    name: "earlier effective year at or after current edition",
    apply: (loc, i) => {
      loc.editions[indexOf(loc, EARLIER_OBJECTID)].effective_year = loc.editions[i].effective_year! + later;
    }
  })),
  HEX64.filter((h) => !SEED_HASHES.has(h)).map((h): Mutation => ({
    name: "earlier crop hash",
    apply: (loc) => {
      loc.editions[indexOf(loc, EARLIER_OBJECTID)].crop!.sha256 = h;
    }
  })),
  fc.record({
    objectid: fc.integer({ min: 1, max: 999999 }).filter((o) => !REVIEWED_OBJECTIDS.has(o) && o !== EARLIER_OBJECTID),
    year: fc.integer({ min: 1896, max: 2026 })
  }).map(({ objectid, year }): Mutation => ({
    name: "current replaced by unreviewed edition",
    apply: (loc, i) => {
      loc.editions[i] = { ...structuredClone(loc.editions[i]), objectid, effective_year: year };
    }
  })),
  fc.integer({ min: 1896, max: 2026 }).map((year): Mutation => ({
    name: "current replaced by the earlier edition",
    apply: (loc, i) => {
      loc.editions[i] = { ...structuredClone(loc.editions[indexOf(loc, EARLIER_OBJECTID)]), effective_year: year };
    }
  }))
);

describe("ghost reference on the seed's Lone Mountain candidate_vanished review", () => {
  it("shows the earlier detection for every reviewed later edition", () => {
    const earlierDetection = loneMountain!.paired_reviews!.find((r) => r.earlier_objectid === EARLIER_OBJECTID)!.earlier_detection!;
    for (const objectid of REVIEWED_LATER) {
      const loc = freshLocation();
      const ref = deriveGhostReference(loc, loc.editions[indexOf(loc, objectid)]);
      expect(ref).not.toBeNull();
      expect(ref!.earlierIndex).toBe(indexOf(loc, EARLIER_OBJECTID));
      expect(ref!.detectionId).toBe("d1");
      expect(ref!.box).toEqual(earlierDetection.box);
    }
  });

  it("returns no ghost for an unreviewed edition with the same crop and extent", () => {
    const loc = freshLocation();
    const unreviewed = loc.editions[indexOf(loc, 40910)];
    expect(deriveGhostReference(loc, unreviewed)).toBeNull();
  });

  it("returns no ghost after any stale, earlier or unreviewed change to the valid case", () => {
    fc.assert(
      fc.property(fc.constantFrom(...REVIEWED_LATER), mutations, (objectid, mutation) => {
        const loc = freshLocation();
        const i = indexOf(loc, objectid);
        mutation.apply(loc, i);
        const current = loc.editions[i];
        expect(deriveGhostReference(loc, current), mutation.name).toBeNull();
      }),
      { numRuns: 200 }
    );
  });
});
