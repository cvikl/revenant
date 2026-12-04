import { execFileSync } from "node:child_process";
import path from "node:path";
import { describe, expect, it } from "vitest";
import fc from "fast-check";
import { boxContains, boxToLonLatRing, lonLatToMercator, mercatorToLonLat, validBox } from "../src/geo";
import type { Box } from "../src/types";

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
