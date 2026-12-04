
import { useEffect, useRef, useState } from "react";
import { appPath } from "./appPath";
import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { boxContains, boxToLonLatRing, lonLatToNormalized } from "./geo";
import { ghostGlowStyle, prefersReducedMotion, type GhostRef } from "./ghost";
import type { Corners, Edition, LonLat } from "./types";

type Props = {
  edition: Edition;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  onCenter: (c: LonLat) => void;
  locationKey: string;
  ghost?: GhostRef | null;
};

// Each raster gets its own source and layer id, so a late load for an earlier edition cannot be mistaken for the current one.
const SRC = "scan";
const BOX = "evidence";
const GHOST = "ghost";
const FADE_MS = 200;

type Raster = { id: string; url: string; loaded: boolean };
type Status = { tone: "loading" | "error"; text: string } | null;

export function webglAvailable(): boolean {
  try {
    const c = document.createElement("canvas");
    return !!c.getContext("webgl2");
  } catch {
    return false;
  }
}

function bounds(corners: Corners): maplibregl.LngLatBoundsLike {
  const lons = corners.map((c) => c[0]);
  const lats = corners.map((c) => c[1]);
  return [
    [Math.min(...lons), Math.min(...lats)],
    [Math.max(...lons), Math.max(...lats)]
  ];
}

function absoluteUrl(path: string): string {
  return new URL(appPath(path), window.location.href).href;
}

export function MapView({ edition, selectedId, onSelect, onCenter, locationKey, ghost }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const map = useRef<maplibregl.Map | null>(null);
  const ready = useRef(false);
  const latest = useRef({ edition, selectedId, onSelect, onCenter, ghost });
  latest.current = { edition, selectedId, onSelect, onCenter, ghost };
  const fitted = useRef("");
  const ghostMarker = useRef<maplibregl.Marker | null>(null);
  const raster = useRef<Raster | null>(null);
  const generation = useRef(0);
  const [status, setStatus] = useState<Status>(null);

  function setOverlaysVisible(m: maplibregl.Map, visible: boolean) {
    const value = visible ? "visible" : "none";
    for (const id of [BOX, GHOST, `${GHOST}-line`]) {
      if (m.getLayer(id)) m.setLayoutProperty(id, "visibility", value);
    }
    if (ghostMarker.current) ghostMarker.current.getElement().style.display = visible ? "" : "none";
  }

  function removeRaster(m: maplibregl.Map) {
    const old = raster.current;
    if (!old) return;
    if (m.getLayer(old.id)) m.removeLayer(old.id);
    if (m.getSource(old.id)) m.removeSource(old.id);
    raster.current = null;
  }

  function startRaster(m: maplibregl.Map, url: string, corners: Corners, label: string) {
    removeRaster(m);
    const id = `${SRC}-${++generation.current}`;
    m.addSource(id, { type: "image", url, coordinates: corners });
    const before = [BOX, GHOST].find((l) => m.getLayer(l));
    m.addLayer(
      { id, type: "raster", source: id, paint: { "raster-fade-duration": prefersReducedMotion() ? 0 : FADE_MS } },
      before
    );
    raster.current = { id, url, loaded: false };
    setOverlaysVisible(m, false);
    setStatus({ tone: "loading", text: `Loading ${label} scan.` });
  }

  function syncGhost(m: maplibregl.Map, ed: Edition, g: GhostRef | null | undefined) {
    const crop = ed.crop;
    const ring = g && crop ? boxToLonLatRing(g.box, crop.extent, crop.width, crop.height) : null;
    const data: maplibregl.GeoJSONSourceSpecification["data"] = {
      type: "FeatureCollection",
      features: ring ? [{ type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [ring] } }] : []
    };
    const src = m.getSource(GHOST) as maplibregl.GeoJSONSource | undefined;
    if (src) src.setData(data);
    else {
      m.addSource(GHOST, { type: "geojson", data });
      m.addLayer({ id: GHOST, type: "fill", source: GHOST, paint: { "fill-color": "#4be39a", "fill-opacity": 0.14 } });
      m.addLayer({ id: `${GHOST}-line`, type: "line", source: GHOST, paint: { "line-color": "#4be39a", "line-width": 1.5, "line-opacity": 0.7 } });
    }

    if (!g || !ring) {
      ghostMarker.current?.remove();
      ghostMarker.current = null;
      return;
    }

    // Anchor the marker at the mean of the box corners. Box corners are label bounds, not a feature footprint.
    const corners = ring.slice(0, 4);
    const lng = corners.reduce((s, p) => s + p[0], 0) / 4;
    const lat = corners.reduce((s, p) => s + p[1], 0) / 4;

    if (!ghostMarker.current) {
      const el = document.createElement("button");
      el.type = "button";
      el.className = "ghost-marker";
      el.setAttribute("aria-label", "Earlier model reading at this position. Open.");
      el.title = "Earlier model reading";
      Object.assign(el.style, ghostGlowStyle(prefersReducedMotion()), {
        width: "18px",
        height: "18px",
        borderRadius: "50%",
        padding: "0",
        cursor: "pointer"
      });
      // Keep map drag, click-to-deselect and double-click zoom from reacting to this marker.
      for (const type of ["pointerdown", "mousedown", "touchstart", "dblclick"]) {
        el.addEventListener(type, (ev) => ev.stopPropagation());
      }
      el.addEventListener("click", (ev) => {
        ev.stopPropagation();
        latest.current.ghost?.onOpen();
      });
      ghostMarker.current = new maplibregl.Marker({ element: el }).setLngLat([lng, lat]).addTo(m);
    } else {
      ghostMarker.current.setLngLat([lng, lat]);
    }
  }

  // Evidence and ghost are drawn only for a raster that has rendered.
  function drawOverlays(m: maplibregl.Map, ed: Edition, sel: string | null, g: GhostRef | null | undefined) {
    if (!ed.crop) return;
    const det = ed.reading?.detections.find((d) => d.id === sel);
    const ring = det ? boxToLonLatRing(det.box, ed.crop.extent, ed.crop.width, ed.crop.height) : null;
    const data: maplibregl.GeoJSONSourceSpecification["data"] = {
      type: "FeatureCollection",
      features: ring ? [{ type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [ring] } }] : []
    };
    const box = m.getSource(BOX) as maplibregl.GeoJSONSource | undefined;
    if (box) box.setData(data);
    else {
      m.addSource(BOX, { type: "geojson", data });
      m.addLayer({
        id: BOX,
        type: "line",
        source: BOX,
        paint: { "line-color": "#4be39a", "line-width": 3 }
      });
    }
    syncGhost(m, ed, g);
    setOverlaysVisible(m, true);
  }

  function sync() {
    const m = map.current;
    const { edition: ed, selectedId: sel, ghost: g } = latest.current;
    if (!m || !ready.current) return;
    if (!ed.crop) {
      removeRaster(m);
      setOverlaysVisible(m, false);
      setStatus(null);
      return;
    }
    const url = absoluteUrl(ed.crop.url);
    // Same URL: keep the loaded raster. Ghost and selection changes never refetch the scan.
    if (raster.current?.url !== url) startRaster(m, url, ed.crop.corners, ed.label);
    if (raster.current?.loaded) drawOverlays(m, ed, sel, g);
    const key = locationKey;
    if (fitted.current !== key) {
      fitted.current = key;
      m.fitBounds(bounds(ed.crop.corners), { padding: 30, duration: 0 });
    }
  }

  useEffect(() => {
    if (!host.current) return;
    const m = new maplibregl.Map({
      container: host.current,
      style: {
        version: 8,
        sources: {},
        layers: [{ id: "bg", type: "background", paint: { "background-color": "#121416" } }]
      },
      attributionControl: false,
      renderWorldCopies: false
    });
    m.addControl(
      new maplibregl.AttributionControl({
        customAttribution: "Scans: USGS Historical Topographic Maps, served by Esri ImageServer. Backdrop: none (neutral)."
      })
    );
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    map.current = m;
    m.on("load", () => {
      ready.current = true;
      sync();
    });
    m.on("sourcedata", (e) => {
      const r = raster.current;
      if (!r || r.loaded || e.sourceId !== r.id || !e.isSourceLoaded || e.sourceDataType !== "idle") return;
      r.loaded = true;
      setStatus(null);
      const { edition: ed, selectedId: sel, ghost: g } = latest.current;
      // If the displayed edition has moved on, sync() starts the raster for it.
      if (!ed.crop || absoluteUrl(ed.crop.url) !== r.url) return;
      drawOverlays(m, ed, sel, g);
    });
    m.on("error", (e) => {
      const r = raster.current;
      const sourceId = (e as unknown as { sourceId?: string }).sourceId;
      if (!r || r.loaded || sourceId !== r.id) return;
      setStatus({ tone: "error", text: "Scan failed to load. Readings are unresolved." });
    });
    m.on("moveend", () => {
      const c = m.getCenter();
      latest.current.onCenter([c.lng, c.lat]);
    });
    m.on("click", (ev) => {
      const { edition: ed } = latest.current;
      if (!ed.crop || !ed.reading) return;
      const [nx, ny] = lonLatToNormalized(ev.lngLat.lng, ev.lngLat.lat, ed.crop.extent);
      const hit = ed.reading.detections.find((d) => boxContains(d.box, nx, ny));
      latest.current.onSelect(hit ? hit.id : null);
    });
    return () => {
      ghostMarker.current?.remove();
      ghostMarker.current = null;
      raster.current = null;
      m.remove();
      map.current = null;
      ready.current = false;
    };
  }, []);

  const ghostKey = ghost ? ghost.box.join(",") : "";
  useEffect(sync, [edition, selectedId, locationKey, ghostKey]);

  return (
    <>
      <div ref={host} className="map-host" role="application" aria-label="Historical map scan. Pan with arrow keys, zoom with plus and minus." />
      {status ? (
        <div
          role="status"
          aria-live="polite"
          style={{
            position: "absolute",
            inset: 0,
            display: "grid",
            placeItems: "center",
            pointerEvents: "none",
            color: "#c9b99a",
            fontFamily: "inherit"
          }}
        >
          {status.text}
        </div>
      ) : null}
    </>
  );
}
