import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as api from "./api";
import { classLabel } from "./citation";
import { EvidenceCard, ReadingBadge, ReadingMeta } from "./Evidence";
import { INITIAL_VIEW, ImageViewer, type View } from "./ImageViewer";
import { MapView, webglAvailable } from "./MapView";
import { downloadReport } from "./report";
import type { Edition, GeocodeMatch, Location, LonLat, Manifest, Reading, Status, PairedReview } from "./types";

const COORD = /^\s*(-?\d+(?:\.\d+)?)\s*[, ]\s*(-?\d+(?:\.\d+)?)\s*$/;
const KEYWORDS: Record<string, string> = {
  niles: "niles",
  fremont: "niles",
  "quarry lakes": "niles",
  "alameda creek": "niles",
  columbus: "columbus",
  "quarry trails": "columbus",
  colma: "colma"
  ,"lone mountain": "lone-mountain", "san francisco": "lone-mountain"
};

function fmt(c: LonLat) {
  return `${c[1].toFixed(4)}, ${c[0].toFixed(4)}`;
}

export function App() {
  const [manifest, setManifest] = useState<Manifest | null>(null);
  const [status, setStatus] = useState<Status | null>(null);
  const [fatal, setFatal] = useState<string | null>(null);
  const [locId, setLocId] = useState("lone-mountain");
  const [idx, setIdx] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const [live, setLive] = useState<Location | null>(null);
  const [overrides, setOverrides] = useState<Record<string, Reading>>({});
  const [reviewOverrides, setReviewOverrides] = useState<Record<string, PairedReview>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<GeocodeMatch[]>([]);
  const [compare, setCompare] = useState(false);
  const [cmpIdx, setCmpIdx] = useState(2);
  const [view, setView] = useState<View>(INITIAL_VIEW);
  const [sourceOpen, setSourceOpen] = useState(false);
  const [panelOpen, setPanelOpen] = useState(false);
  const center = useRef<LonLat>([-122.449, 37.780]);
  const attemptedCrops = useRef(new Set<string>());
  const gl = useMemo(() => webglAvailable(), []);

  useEffect(() => {
    api.getManifest().then(setManifest).catch((e: Error) => setFatal(e.message));
    api.getStatus().then(setStatus).catch(() => setStatus(null));
  }, []);

  const loc: Location | null = useMemo(() => {
    const base = locId === "live" ? live : manifest?.locations.find((l) => l.id === locId) ?? null;
    if (!base) return null;
    return {
      ...base,
      paired_reviews: [
        ...(base.paired_reviews ?? []).filter(r => !reviewOverrides[`${base.id}:${r.earlier_objectid}:${r.detection_id}`]),
        ...Object.entries(reviewOverrides).filter(([key]) => key.startsWith(`${base.id}:`)).map(([,value]) => value)
      ],
      editions: base.editions.map((e) => {
        const o = overrides[`${base.id}:${e.objectid}`];
        return o ? { ...e, reading: o } : e;
      })
    };
  }, [manifest, live, locId, overrides, reviewOverrides]);

  const edition: Edition | null = loc ? loc.editions[Math.min(idx, loc.editions.length - 1)] ?? null : null;
  const other: Edition | null = loc ? loc.editions[Math.min(cmpIdx, loc.editions.length - 1)] ?? null : null;
  const det = edition?.reading?.detections.find((d) => d.id === selected) ?? null;

  useEffect(() => {
    if (!loc || !edition || edition.crop || !loc.live || busy) return;
    const requestKey = `${loc.center}:${edition.objectid}`;
    if (attemptedCrops.current.has(requestKey)) return;
    attemptedCrops.current.add(requestKey);
    setBusy(`Requesting a ${edition.label} crop of scan ${edition.scan_id ?? edition.objectid} from the USGS image service`);
    api
      .fetchCrop(edition.objectid, loc.center[0], loc.center[1])
      .then((r) =>
        setLive((l) =>
          l && l.center.join() === loc.center.join() ? { ...l, editions: l.editions.map((e) => (e.objectid === r.edition.objectid ? { ...e, ...r.edition, crop: r.crop, crop_sha256: r.crop.sha256 } : e)) } : l
        )
      )
      .catch((e: Error) => setNotice(e.message))
      .finally(() => setBusy(null));
  }, [loc, edition, busy]);

  const pick = useCallback((id: string) => {
    setLocId(id);
    setIdx(0);
    setCmpIdx(2);
    setSelected(null);
    setCompare(false);
    setView(INITIAL_VIEW);
    setMatches([]);
    setNotice(null);
  }, []);

  async function openCoverage(lon: number, lat: number, name: string) {
    setBusy("Querying the USGS historical map catalog for this point");
    setNotice(null);
    try {
      const r = await api.coverage(lon, lat);
      if (!r.editions.length) {
        setNotice("No Category 1 topographic editions at scale 1:62,500 or larger cover this point.");
        return;
      }
      const l: Location = {
        id: "live",
        name,
        short: name,
        center: [lon, lat],
        center_note: "Coordinates you supplied or the Census geocoder returned. Approximate, not a property boundary.",
        editions: r.editions,
        live: true
      };
      setLive(l);
      pick("live");
      setNotice(
        `${r.editions.length} distinct editions from ${r.raw_count} catalog records (${r.duplicates_removed} duplicates removed${
          r.undated.length ? `, ${r.undated.length} with unresolved dates left out` : ""
        }). Not a seeded location: crops load on demand and have no saved readings.`
      );
    } catch (e) {
      setNotice((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function search(ev: React.FormEvent) {
    ev.preventDefault();
    const q = query.trim();
    if (!q) return;
    const kw = Object.keys(KEYWORDS).find((k) => q.toLowerCase() === k);
    if (kw) return pick(KEYWORDS[kw]);
    const m = COORD.exec(q);
    if (m) {
      const lat = Number(m[1]);
      const lon = Number(m[2]);
      return openCoverage(lon, lat, `Pin ${lat.toFixed(4)}, ${lon.toFixed(4)}`);
    }
    setBusy("Asking the US Census geocoder for this address");
    setNotice(null);
    try {
      const r = await api.geocode(q);
      setMatches(r.matches);
      setNotice(r.matches.length ? r.note : r.note);
    } catch (e) {
      setNotice((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function reread() {
    if (!loc || !edition) return;
    setBusy(`Sending the ${edition.label} crop to ${status?.model ?? "the model"} and validating the reply. This can take 10 to 40 seconds`);
    setNotice(null);
    try {
      const r = loc.live
        ? await api.rereadCache(edition.crop!.sha256)
        : await api.rereadSeed(loc.id, edition.objectid);
      if (loc.live) {
        setLive((l) =>
          l && l.center.join() === loc.center.join() ? { ...l, editions: l.editions.map((e) => (e.objectid === edition.objectid && e.crop?.sha256 === edition.crop?.sha256 ? { ...e, reading: r.reading } : e)) } : l
        );
      } else {
        setOverrides((o) => ({ ...o, [`${loc.id}:${edition.objectid}`]: r.reading }));
      }
      setSelected(null);
      api.getStatus().then(setStatus).catch(() => undefined);
    } catch (e) {
      setNotice((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && (setSourceOpen(false), setSelected(null));
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  if (fatal) {
    return (
      <main className="fatal">
        <h1>Revenant</h1>
        <p>{fatal}</p>
        <p>Start the server with <code>python3 -m server</code> after <code>npm run build</code>.</p>
      </main>
    );
  }
  if (!manifest || !loc || !edition) {
    return (
      <main className="fatal">
        <h1>Revenant</h1>
        <p>{busy ?? "Loading the seeded location manifest from the local server"}</p>
      </main>
    );
  }

  const sameScan = compare && other && (other.objectid === edition.objectid || (other.crop_sha256 && other.crop_sha256 === edition.crop_sha256));
  const n = loc.editions.length;
  const canReread = !!status?.live_reading_enabled && !!edition.crop && !busy;

  return (
    <div className={`app${det ? " has-evidence" : ""}`}>
      <header className="topbar">
        <div className="brand"><h1 className="logo">Revenant<span className="brand-dot">.</span></h1><span className="tagline">The past leaves a trace.</span></div>
        <form className="search" onSubmit={search} role="search">
          <input
            aria-label="Search address or coordinates"
            placeholder="Explore a US address or lat, lon"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <button type="submit">Search</button>
          <button
            type="button"
            title={gl && !compare ? "Use the current map center as a pin" : "Use this location's center as a pin"}
            onClick={() => {
              const point = gl && !compare ? center.current : loc.center;
              openCoverage(point[0], point[1], `Pin ${fmt(point)}`);
            }}
          >
            Pin
          </button>
        </form>
        <div className="top-actions">
          <button type="button" className="mobile-only" onClick={() => setPanelOpen((v) => !v)} aria-expanded={panelOpen}>
            Context
          </button>
          <button type="button" aria-pressed={compare} onClick={() => setCompare((v) => !v)}>
            Compare
          </button>
          <button type="button" onClick={() => setSourceOpen(true)}>
            Source
          </button>
        </div>
      </header>

      <main className="stage">
        {compare ? (
          <div className="compare">
            <ImageViewer edition={edition} selectedId={selected} onSelect={setSelected} view={view} onView={setView} caption={`A: ${edition.label}`} />
            {other ? (
              <ImageViewer edition={other} selectedId={null} onSelect={() => undefined} view={view} onView={setView} caption={`B: ${other.label}`} />
            ) : null}
            {sameScan ? <p className="warn">A and B are the same scan. Choose a different edition for B.</p> : null}
            <label className="cmp-pick">
              Edition B
              <select value={cmpIdx} onChange={(e) => setCmpIdx(Number(e.target.value))}>
                {loc.editions.map((e, i) => (
                  <option key={e.objectid} value={i}>
                    {e.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
        ) : gl && edition.crop ? (
          <MapView edition={edition} selectedId={selected} onSelect={setSelected} onCenter={(c) => (center.current = c)} locationKey={loc.id + loc.center.join()} />
        ) : edition.crop ? (
          <div className="fallback">
            <p className="meta">WebGL is unavailable, so the scan is shown as an interactive image.</p>
            <ImageViewer edition={edition} selectedId={selected} onSelect={setSelected} view={view} onView={setView} />
          </div>
        ) : (
          <div className="viewer empty">{busy ?? "No crop for this edition."}</div>
        )}
        {busy ? (
          <div className="busy" role="status">
            {busy}
          </div>
        ) : null}
        {notice ? (
          <div className="notice" role="status">
            {notice}
            <button type="button" onClick={() => setNotice(null)} aria-label="Dismiss">
              &times;
            </button>
          </div>
        ) : null}
      </main>

      <section className={"context" + (panelOpen ? " open" : "")} aria-label="Location and readings">
        <label className="loc-pick">
          Location
          <select value={locId} onChange={(e) => pick(e.target.value)}>
            {manifest.locations.map((l) => (
              <option key={l.id} value={l.id}>
                {l.short}
              </option>
            ))}
            {live ? <option value="live">Search result: {live.short}</option> : null}
          </select>
        </label>
        <h2>{loc.name}</h2>
        {loc.paired_reviews?.map((review) => (
          <button type="button" className={`case-story ${review.summary.state}`} key={review.earlier_objectid}
            onClick={() => {
              setIdx(loc.editions.findIndex(e => e.objectid === review.earlier_objectid));
              setSelected(review.detection_id); setCompare(true); setCmpIdx(2); setPanelOpen(false);
            }}>
            <span className="eyebrow">Follow the evidence</span>
            <strong>{loc.id === "lone-mountain" ? "The cemetery north of Lone Mountain" : "A missing label is not enough"}</strong>
            <span>{[loc.editions.find(e => e.objectid === review.earlier_objectid)?.effective_year,
              ...review.checks.map(c => loc.editions.find(e => e.objectid === c.objectid)?.effective_year)].join(" → ")} · Open the case ↗</span>
          </button>
        ))}
        <p className="meta">
          {fmt(loc.center)}. {loc.center_note}
        </p>
        {matches.length ? (
          <ul className="matches">
            {matches.map((m) => (
              <li key={m.label}>
                <button type="button" onClick={() => openCoverage(m.lon, m.lat, m.label)}>
                  {m.label}
                </button>
              </li>
            ))}
          </ul>
        ) : null}
        <h3>{edition.label}</h3>
        <p className="meta">
          {edition.map_name}, {edition.state}, 1:{edition.scale}. Scan {edition.scan_id}, raster ID {edition.objectid}.
          {edition.imprint_year && edition.imprint_year !== edition.base_year ? ` Printed ${edition.imprint_year}; timeline follows map content dates.` : ""}
        </p>
        <ReadingBadge reading={edition.reading} />
        {edition.reading ? <ReadingMeta reading={edition.reading} /> : null}
        {edition.reading?.state === "unresolved" ? (
          <p className="warn">Unresolved: {edition.reading.unresolved_reason}. This is not a negative result.</p>
        ) : null}
        {edition.reading?.state === "no_supported_detection" ? (
          <p className="meta">The model reported nothing for this crop. That is not evidence that nothing is there.</p>
        ) : null}
        {edition.coverage_note ? <p className="warn">{edition.coverage_note}</p> : null}
        {edition.reading?.earlier_attempts?.length ? (
          <p className="meta">
            Earlier saved attempts: {edition.reading.earlier_attempts.map((a) => `${a.state} (${a.read_utc})`).join("; ")}.
          </p>
        ) : null}
        <button type="button" className="primary" disabled={!canReread} onClick={reread}>
          Reread this edition live
        </button>
        <p className="meta">
          {status
            ? status.live_reading_enabled
              ? `Calls ${status.model}. ${status.calls_used} of ${status.calls_cap} server calls used.`
              : "Live reading is unavailable: no model credential on this server."
            : "Server status unavailable."}
        </p>
        <h3>Evidence in this crop</h3>
        {edition.reading?.detections.length ? (
          <ul className="evidence-list">
            {edition.reading.detections.map((d) => (
              <li key={d.id}>
                <button type="button" aria-pressed={d.id === selected} onClick={() => setSelected(d.id === selected ? null : d.id)}>
                  <span className="cls">{classLabel(d.class)}</span>
                  <span>{d.label ?? "symbol, no text"}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="meta">None to list.</p>
        )}
      </section>

      {det && edition.reading ? <EvidenceCard key={`${loc.id}:${edition.objectid}:${det.id}`} loc={loc} edition={edition} det={det}
        canCompare={!!status?.live_reading_enabled && !busy}
        onReview={r => {
          setReviewOverrides(old => ({...old, [`${loc.id}:${r.earlier_objectid}:${r.detection_id}`]: r}));
          api.getStatus().then(setStatus).catch(() => undefined);
        }} onClose={() => setSelected(null)} /> : null}

      <nav className="timeline" aria-label="Map editions">
        <input
          type="range"
          min={0}
          max={Math.max(0, n - 1)}
          step={1}
          value={Math.min(idx, n - 1)}
          aria-label="Edition"
          aria-valuetext={edition.label}
          onChange={(e) => {
            setIdx(Number(e.target.value));
            setSelected(null);
          }}
        />
        <ol>
          {loc.editions.map((e, i) => (
            <li key={e.objectid}>
              <button
                type="button"
                aria-current={i === idx ? "true" : undefined}
                className={i === idx ? "on" : ""}
                onClick={() => {
                  setIdx(i);
                  setSelected(null);
                }}
              >
                {e.label}
              </button>
            </li>
          ))}
        </ol>
      </nav>

      {sourceOpen ? (
        <div className="modal" role="dialog" aria-modal="true" aria-label="Sources" onClick={() => setSourceOpen(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h2>Sources</h2>
            <p>
              Map images are crops from the USGS Historical Topographic Map Collection, retrieved through the Esri ArcGIS
              ImageServer, each locked to one raster ID. Readings come from {status?.model ?? "a Gemini model"}.
            </p>
            <p>
              The saved readings were produced earlier and are labelled with their timestamps. Readings are model output, not
              ground truth. Centers are approximate exploration centers, not geocoded addresses.
            </p>
            {edition.source_url ? (
              <p>
                <a href={edition.source_url} target="_blank" rel="noreferrer noopener">
                  Current edition source scan ({edition.label})
                </a>
              </p>
            ) : null}
            {edition.citation ? <p className="meta">{edition.citation}</p> : null}
            <p className="meta">Original scans have different scales and georeferencing accuracy. The overlaid boxes locate printed evidence; they do not establish exact ground boundaries.</p>
            <p><button type="button" className="primary" onClick={() => downloadReport(loc)}>Download evidence report (.json)</button></p>
            <button type="button" className="primary" onClick={() => setSourceOpen(false)}>
              Close
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}
