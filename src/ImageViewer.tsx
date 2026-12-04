import { useRef, useState } from "react";
import { appPath } from "./appPath";
import { ghostGlowStyle, neutralMarkerStyle, prefersReducedMotion, type GhostRef } from "./ghost";
import type { Edition } from "./types";

export type View = { scale: number; x: number; y: number };
export const INITIAL_VIEW: View = { scale: 1, x: 0, y: 0 };

type Props = {
  edition: Edition;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  view: View;
  onView: (v: View) => void;
  caption?: string;
  ghost?: GhostRef | null;
};

export function ImageViewer({ edition, selectedId, onSelect, view, onView, caption, ghost }: Props) {
  const drag = useRef<{ x: number; y: number; vx: number; vy: number } | null>(null);
  // Which image URL has finished loading (or failed). Evidence stays hidden until its own URL loads.
  const [load, setLoad] = useState<{ src: string; ok: boolean } | null>(null);
  const crop = edition.crop;
  if (!crop) {
    return <div className="viewer empty">No crop loaded for this edition.</div>;
  }
  const src = appPath(crop.url);
  const shown = load?.src === src && load.ok;
  const failed = load?.src === src && !load.ok;
  const reduced = prefersReducedMotion();
  const zoom = (f: number) => onView({ ...view, scale: Math.min(8, Math.max(1, view.scale * f)) });
  return (
    <div
      className="viewer"
      tabIndex={0}
      role="group"
      aria-label={`${caption ?? edition.label} scan. Arrow keys pan, plus and minus zoom.`}
      onWheel={(e) => zoom(e.deltaY < 0 ? 1.15 : 1 / 1.15)}
      onPointerDown={(e) => {
        drag.current = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y };
        (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
      }}
      onPointerMove={(e) => {
        if (!drag.current) return;
        onView({ ...view, x: drag.current.vx + e.clientX - drag.current.x, y: drag.current.vy + e.clientY - drag.current.y });
      }}
      onPointerUp={() => (drag.current = null)}
      onKeyDown={(e) => {
        const step = 40;
        if (e.key === "+" || e.key === "=") zoom(1.25);
        else if (e.key === "-") zoom(0.8);
        else if (e.key === "ArrowLeft") onView({ ...view, x: view.x + step });
        else if (e.key === "ArrowRight") onView({ ...view, x: view.x - step });
        else if (e.key === "ArrowUp") onView({ ...view, y: view.y + step });
        else if (e.key === "ArrowDown") onView({ ...view, y: view.y - step });
        else return;
        e.preventDefault();
      }}
    >
      <div
        className="viewer-inner"
        style={{
          aspectRatio: `${crop.width} / ${crop.height}`,
          transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale})`
        }}
      >
        {/* key remounts the img per URL, so the previous scan is never shown under the new edition's evidence. */}
        <img
          key={src}
          src={src}
          alt={`USGS map scan, ${edition.label}`}
          draggable={false}
          onLoad={() => setLoad({ src, ok: true })}
          onError={() => setLoad({ src, ok: false })}
        />
        {shown && ghost ? (
          <button
            type="button"
            className="ghost-box"
            style={{
              ...ghostGlowStyle(reduced),
              position: "absolute",
              left: `${ghost.box[0] * 100}%`,
              top: `${ghost.box[1] * 100}%`,
              width: `${(ghost.box[2] - ghost.box[0]) * 100}%`,
              height: `${(ghost.box[3] - ghost.box[1]) * 100}%`
            }}
            aria-label="Earlier model reading at this position. Open."
            onPointerDown={(e) => e.stopPropagation()}
            onClick={ghost.onOpen}
          />
        ) : null}
        {shown && edition.reading?.detections.map((d) => (
          <button
            key={d.id}
            type="button"
            className={"box" + (d.id === selectedId ? " selected" : "")}
            style={{
              ...(d.id === selectedId ? {} : neutralMarkerStyle(reduced)),
              left: `${d.box[0] * 100}%`,
              top: `${d.box[1] * 100}%`,
              width: `${(d.box[2] - d.box[0]) * 100}%`,
              height: `${(d.box[3] - d.box[1]) * 100}%`
            }}
            aria-label={`Evidence ${d.label ?? "unlabelled symbol"}`}
            aria-pressed={d.id === selectedId}
            onPointerDown={(e) => e.stopPropagation()}
            onClick={() => onSelect(d.id === selectedId ? null : d.id)}
          />
        ))}
      </div>
      <div className="viewer-controls">
        <button type="button" onClick={() => zoom(1.25)} aria-label="Zoom in">+</button>
        <button type="button" onClick={() => zoom(0.8)} aria-label="Zoom out">&minus;</button>
        <button type="button" onClick={() => onView(INITIAL_VIEW)} aria-label="Reset view">Reset</button>
      </div>
      {failed ? <div role="status">Scan failed to load. Readings are unresolved.</div> : !shown ? <div role="status">Loading {edition.label} scan.</div> : null}
      {caption ? <div className="viewer-caption">{caption}</div> : null}
    </div>
  );
}
