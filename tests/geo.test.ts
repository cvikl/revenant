import { describe, expect, it } from "vitest";
import fc from "fast-check";
import {
  boxContains,
  boxToLonLatRing,
  lonLatToMercator,
  lonLatToNormalized,
  mercatorToLonLat,
  pixelToWorld,
  validBox,
  worldToPixel
} from "../src/geo";
import type { Extent } from "../src/types";

const niles: Extent = { xmin: -13579991.730436832, ymin: 4518577.172578425, xmax: -13576620.687563842, ymax: 4521105.454733167 };

describe("geography", () => {
  it("round-trips lon/lat through web mercator", () => {
    fc.assert(
      fc.property(fc.double({ min: -179, max: -65, noNaN: true }), fc.double({ min: 18, max: 71, noNaN: true }), (lon, lat) => {
        const [x, y] = lonLatToMercator(lon, lat);
        const [lon2, lat2] = mercatorToLonLat(x, y);
        expect(lon2).toBeCloseTo(lon, 8);
        expect(lat2).toBeCloseTo(lat, 8);
      })
    );
  });

  it("round-trips pixel and world coordinates on a real returned extent", () => {
    fc.assert(
      fc.property(fc.double({ min: 0, max: 1600, noNaN: true }), fc.double({ min: 0, max: 1200, noNaN: true }), (px, py) => {
        const [x, y] = pixelToWorld(px, py, niles, 1600, 1200);
        const [qx, qy] = worldToPixel(x, y, niles, 1600, 1200);
        expect(qx).toBeCloseTo(px, 6);
        expect(qy).toBeCloseTo(py, 6);
      })
    );
  });

  it("puts pixel row 0 at the northern edge", () => {
    expect(pixelToWorld(0, 0, niles, 1600, 1200)[1]).toBe(niles.ymax);
    expect(pixelToWorld(1600, 1200, niles, 1600, 1200)[0]).toBeCloseTo(niles.xmax, 6);
    expect(pixelToWorld(1600, 1200, niles, 1600, 1200)[1]).toBeCloseTo(niles.ymin, 6);
  });

  it("builds a closed ring whose first vertex is the top-left of the box", () => {
    const ring = boxToLonLatRing([0.25, 0.5, 0.5, 0.75], niles, 1600, 1200);
    expect(ring).toHaveLength(5);
    expect(ring[0]).toEqual(ring[4]);
    expect(ring[1][0]).toBeGreaterThan(ring[0][0]);
    expect(ring[2][1]).toBeLessThan(ring[1][1]);
  });

  it("maps a lon/lat inside the crop back to its normalized position", () => {
    const [lon, lat] = mercatorToLonLat((niles.xmin + niles.xmax) / 2, (niles.ymin + niles.ymax) / 2);
    const [nx, ny] = lonLatToNormalized(lon, lat, niles);
    expect(nx).toBeCloseTo(0.5, 9);
    expect(ny).toBeCloseTo(0.5, 9);
  });

  it("hit-tests boxes inclusively", () => {
    expect(boxContains([0.1, 0.1, 0.2, 0.2], 0.15, 0.15)).toBe(true);
    expect(boxContains([0.1, 0.1, 0.2, 0.2], 0.3, 0.15)).toBe(false);
  });

  it("rejects invalid boxes", () => {
    for (const bad of [[0.5, 0.1, 0.2, 0.2], [0, 0, 1.1, 1], [0, 0, NaN, 1], [0, 0, 1], "x", null, [0.1, 0.1, 0.1, 0.2]]) {
      expect(validBox(bad)).toBe(false);
    }
    expect(validBox([0, 0, 1, 1])).toBe(true);
  });
});
