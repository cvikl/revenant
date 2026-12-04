import type { Box, Extent, LonLat } from "./types";

const R = 6378137;

export function mercatorToLonLat(x: number, y: number): LonLat {
  return [(x / R) * (180 / Math.PI), (2 * Math.atan(Math.exp(y / R)) - Math.PI / 2) * (180 / Math.PI)];
}

export function lonLatToMercator(lon: number, lat: number): [number, number] {
  return [(lon * Math.PI) / 180 * R, Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360)) * R];
}

export function pixelToWorld(px: number, py: number, e: Extent, w: number, h: number): [number, number] {
  return [e.xmin + (px / w) * (e.xmax - e.xmin), e.ymax - (py / h) * (e.ymax - e.ymin)];
}

export function worldToPixel(x: number, y: number, e: Extent, w: number, h: number): [number, number] {
  return [((x - e.xmin) / (e.xmax - e.xmin)) * w, ((e.ymax - y) / (e.ymax - e.ymin)) * h];
}

export function boxToLonLatRing(box: Box, e: Extent, w: number, h: number): LonLat[] {
  const [x0, y0, x1, y1] = box;
  const pts: [number, number][] = [
    [x0, y0],
    [x1, y0],
    [x1, y1],
    [x0, y1],
    [x0, y0]
  ];
  return pts.map(([nx, ny]) => {
    const [wx, wy] = pixelToWorld(nx * w, ny * h, e, w, h);
    return mercatorToLonLat(wx, wy);
  });
}

export function lonLatToNormalized(lon: number, lat: number, e: Extent): [number, number] {
  const [x, y] = lonLatToMercator(lon, lat);
  const [px, py] = worldToPixel(x, y, e, 1, 1);
  return [px, py];
}

export function boxContains(box: Box, nx: number, ny: number): boolean {
  return nx >= box[0] && nx <= box[2] && ny >= box[1] && ny <= box[3];
}

export function validBox(box: unknown): box is Box {
  return (
    Array.isArray(box) &&
    box.length === 4 &&
    box.every((v) => typeof v === "number" && Number.isFinite(v) && v >= 0 && v <= 1) &&
    box[0] < box[2] &&
    box[1] < box[3]
  );
}
