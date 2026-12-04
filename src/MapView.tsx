import { useEffect, useRef } from "react";
import { appPath } from "./appPath";
import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { boxContains, boxToLonLatRing, lonLatToNormalized } from "./geo";
import type { Corners, Edition, LonLat } from "./types";

type Props = {
  edition: Edition;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  onCenter: (c: LonLat) => void;
  locationKey: string;
};

const SRC = "scan";
const BOX = "evidence";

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

export function MapView({ edition, selectedId, onSelect, onCenter, locationKey }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const map = useRef<maplibregl.Map | null>(null);
  const ready = useRef(false);
  const latest = useRef({ edition, selectedId, onSelect, onCenter });
  latest.current = { edition, selectedId, onSelect, onCenter };
  const fitted = useRef("");

  function sync() {
    const m = map.current;
    const { edition: ed, selectedId: sel } = latest.current;
    if (!m || !ready.current || !ed.crop) return;
    const url = new URL(appPath(ed.crop.url), window.location.href).href;
    const src = m.getSource(SRC) as maplibregl.ImageSource | undefined;
    if (src) src.updateImage({ url, coordinates: ed.crop.corners });
    else {
      m.addSource(SRC, { type: "image", url, coordinates: ed.crop.corners });
      m.addLayer({ id: SRC, type: "raster", source: SRC, paint: { "raster-fade-duration": 0 } });
    }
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
      m.remove();
      map.current = null;
      ready.current = false;
    };
  }, []);

  useEffect(sync, [edition, selectedId, locationKey]);

  return <div ref={host} className="map-host" role="application" aria-label="Historical map scan. Pan with arrow keys, zoom with plus and minus." />;
}
