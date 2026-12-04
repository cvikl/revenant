import { useState } from "react";
import { appPath } from "./appPath";
import { buildCitation, classLabel } from "./citation";
import type { Detection, Edition, Location, Reading, PairedReview } from "./types";
import { compareSeed } from "./api";

export function ReadingBadge({ reading }: { reading: Reading | null | undefined }) {
  if (!reading) return <span className="badge none">No reading for this edition yet</span>;
  const origin = reading.origin === "saved" ? "Saved reading" : "Live reading";
  if (reading.state === "unresolved") return <span className="badge unresolved">Unresolved · {origin}</span>;
  if (reading.state === "no_supported_detection")
    return <span className="badge neutral">No supported detection reported · {origin}</span>;
  return <span className="badge reading">Model reading · {origin}</span>;
}

export function ReadingMeta({ reading }: { reading: Reading }) {
  return (
    <p className="meta">
      {reading.origin === "saved" ? "Saved" : "Live"} reading by {reading.model}, prompt {reading.prompt_version},{" "}
      {reading.read_utc ?? "time unknown"}
      {reading.elapsed_seconds ? `, ${reading.elapsed_seconds}s` : ""}.
      {reading.origin === "saved" ? " Precomputed, not run when you opened this page." : ""}
    </p>
  );
}

function Crop({ edition, det }: { edition: Edition; det: Detection }) {
  const crop = edition.crop!;
  const [x0, y0, x1, y1] = det.box;
  const bw = x1 - x0;
  const bh = y1 - y0;
  const mx = Math.max(bw * 1.5, 0.06);
  const my = Math.max(bh * 1.5, 0.06);
  const rx0 = Math.max(0, x0 - mx);
  const ry0 = Math.max(0, y0 - my);
  const rx1 = Math.min(1, x1 + mx);
  const ry1 = Math.min(1, y1 + my);
  const rw = rx1 - rx0;
  const rh = ry1 - ry0;
  return (
    <div className="evidence-crop" style={{ aspectRatio: `${rw * crop.width} / ${rh * crop.height}` }}>
      <img
        src={appPath(crop.url)}
        alt={`Original crop around ${det.label ?? "an unlabelled symbol"}`}
        style={{ width: `${100 / rw}%`, left: `${(-rx0 / rw) * 100}%`, top: `${(-ry0 / rh) * 100}%` }}
      />
      <span
        className="evidence-box"
        style={{
          left: `${((x0 - rx0) / rw) * 100}%`,
          top: `${((y0 - ry0) / rh) * 100}%`,
          width: `${(bw / rw) * 100}%`,
          height: `${(bh / rh) * 100}%`
        }}
      />
    </div>
  );
}

export function EvidenceCard({
  loc,
  edition,
  det,
  onClose,
  canCompare,
  onReview
}: {
  loc: Location;
  edition: Edition;
  det: Detection;
  onClose: () => void;
  canCompare: boolean;
  onReview: (review: PairedReview) => void;
}) {
  const [copied, setCopied] = useState<"" | "ok" | "fail">("");
  const citation = buildCitation(loc, edition, det);
  const reading = edition.reading!;
  const review = reading.origin === "saved" ? loc.paired_reviews?.find(r => r.earlier_objectid === edition.objectid && r.detection_id === det.id) : null;
  const [comparing, setComparing] = useState(false);
  const [compareError, setCompareError] = useState("");
  const later = review?.checks.map(c => c.objectid) ?? loc.editions.filter(e =>
    (e.effective_year ?? 0) > (edition.effective_year ?? 9999) && !e.coverage_note && e.crop
  ).slice(-2).map(e => e.objectid);
  async function runComparison() {
    setComparing(true); setCompareError("");
    try { onReview((await compareSeed(loc.id, edition.objectid, det.id, later)).review); }
    catch (error) { setCompareError((error as Error).message); }
    finally { setComparing(false); }
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText(citation);
      setCopied("ok");
    } catch {
      setCopied("fail");
    }
  }
  return (
    <aside className="evidence-card" aria-label="Selected evidence">
      <div className="card-head">
        <h2>{classLabel(det.class)}</h2>
        <button type="button" onClick={onClose} aria-label="Close evidence">
          &times;
        </button>
      </div>
      <ReadingBadge reading={reading} />
      {review ? <div className="comparison-verdict">
        <strong>{review.summary.state === "candidate_vanished" ? "Candidate vanished" : review.summary.state === "still_depicted" ? "Still depicted" : review.summary.state === "unresolved" ? "Unresolved" : "Not enough evidence"}</strong>
        <span>{review.summary.negative_editions} qualifying later non-detections · map evidence only</span>
      </div> : null}
      <Crop edition={edition} det={det} />
      <dl>
        <dt>Printed label (verbatim)</dt>
        <dd className="label-text">{det.label ?? "No text. Symbol only."}</dd>
        <dt>Edition</dt>
        <dd>{edition.label}</dd>
        <dt>Model uncertainty</dt>
        <dd>
          {det.uncertainty}. {det.uncertainty_reason} Not calibrated accuracy.
        </dd>
        <dt>Evidence box</dt>
        <dd>
          [{det.box.map((v) => v.toFixed(3)).join(", ")}] around the label or symbol. It is not the footprint of the
          feature.
        </dd>
      </dl>
      <ReadingMeta reading={reading} />
      {review ? <section className="paired-review">
        <span className="eyebrow">{review.origin === "live" ? "Live" : "Saved"} paired review</span>
        <h3>{{candidate_vanished: "Candidate vanished", still_depicted: "Still depicted", unresolved: "Unresolved", insufficient_evidence: "Insufficient evidence"}[review.summary.state] ?? "Unresolved"}</h3>
        <p>{review.summary.reason}</p>
        <p className="meta">Only this selected feature is compared. Other features of the same class may remain elsewhere in these crops.</p>
        {review.checks.map(c => <details key={c.objectid}>
          <summary>{c.label} · {c.status === "not_detected" ? "Not depicted" : c.status === "depicted" ? "Still depicted" : "Unresolved"}</summary>
          <p>{c.explanation}</p>
          <p className="meta">Paired reading by {c.model}, prompt {c.prompt_version ?? "research pair probe"}, {c.read_utc ?? "timestamp not recorded"}. Scan {c.scan_id}, raster {c.objectid}. Earlier SHA-256: {c.earlier_sha256}. Later SHA-256: {c.later_sha256}</p>
          {c.source_url ? <a href={c.source_url} target="_blank" rel="noreferrer">Later source scan ↗</a> : null}
        </details>)}
        <p className="meta">Model judgments on these scans only. This does not establish physical disappearance, safety, or contamination.</p>
      </section> : <p className="meta">Paired review: not run for this reading. No later-edition comparison is implied.</p>}
      {!loc.live && reading.origin === "saved" && det.uncertainty === "low" && later.length === 2 ?
        <p><span className="meta">Compare with {later.map(id => loc.editions.find(e => e.objectid === id)?.label).join(" and ")}. </span><button className="primary" disabled={!canCompare || comparing} onClick={runComparison}>
          {comparing ? "Checking two later maps…" : "Run paired review live · 2 calls"}
        </button></p> : null}
      {comparing ? <p role="status" className="meta">Comparing the same feature across two later editions. Allow up to a minute.</p> : null}
      {compareError ? <p role="alert" className="warn">{compareError}</p> : null}
      {edition.source_url ? (
        <a className="source-link" href={edition.source_url} target="_blank" rel="noreferrer noopener">
          Source scan (USGS GeoTIFF)
        </a>
      ) : (
        <p className="meta">No source link in provider metadata.</p>
      )}
      <textarea className="citation" readOnly value={citation} aria-label="Citation" rows={5} />
      <button type="button" className="primary" onClick={copy}>
        Copy citation
      </button>
      <span role="status" className="meta">
        {copied === "ok" ? "Copied." : copied === "fail" ? "Copy blocked. Select the text above." : ""}
      </span>
    </aside>
  );
}
