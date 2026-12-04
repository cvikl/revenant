import { useEffect, useMemo, useRef, useState } from "react";
import * as api from "./api";
import { appPath } from "./appPath";
import { classLabel } from "./citation";
import { EvidenceCard, ReadingBadge, ReadingMeta } from "./Evidence";
import { INITIAL_VIEW, ImageViewer, type View } from "./ImageViewer";
import { MapView, webglAvailable } from "./MapView";
import { downloadReport } from "./report";
import { deriveGhostReference, type GhostRef } from "./ghost";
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
const COLMA_HISTORY_URL = "https://www.colmahistory.com/history/";

function fmt(c: LonLat) {
  return `${c[1].toFixed(4)}, ${c[0].toFixed(4)}`;
}

// Opens a location on its 1895 edition when one exists, otherwise on the first edition.
function startIndex(l: Location | null) {
  return Math.max(0, l?.editions.findIndex((e) => e.effective_year === 1895) ?? 0);
}

export function App() {
  const [manifest, setManifest] = useState<Manifest | null>(null);
  const [status, setStatus] = useState<Status | null>(null);
  const [fatal, setFatal] = useState<string | null>(null);
  const [locId, setLocId] = useState("lone-mountain");
  const [idx, setIdx] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const [live, setLive] = useState<Location | null>(null);
  const [liveNote, setLiveNote] = useState<string | null>(null);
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
  // Each search or location change gets a number. Responses from older requests are ignored.
  const seq = useRef(0);
  const gl = useMemo(() => webglAvailable(), []);

  useEffect(() => {
    api.getManifest().then(setManifest).catch((e: Error) => setFatal(e.message));
    api.getStatus().then(setStatus).catch(() => setStatus(null));
  }, []);

  useEffect(() => {
    if (!manifest) return;
    const first = manifest.locations.find((l) => l.id === "lone-mountain") ?? null;
    if (first) {
      setIdx(startIndex(first));
      center.current = first.center;
    }
  }, [manifest]);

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
  const ghostRef = loc && edition ? deriveGhostReference(loc, edition) : null;
  // Opens compare with the earlier edition as A (its detection selected) and the clicked current edition as B.
  const ghost: GhostRef | null = ghostRef
    ? {
        box: ghostRef.box,
        onOpen: () => {
          setIdx(ghostRef.earlierIndex);
          setCmpIdx(idx);
          setSelected(ghostRef.detectionId);
          setCompare(true);
        }
      }
    : null;
  const liveStatus = status as (Status & { live_reading_blocked?: string | null }) | null;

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

  // Switches the visible location and clears view state that belonged to the previous one.
  function applyLocation(id: string, base: Location | null) {
    setLocId(id);
    setIdx(startIndex(base));
    setCmpIdx(2);
    setSelected(null);
    setCompare(false);
    setView(INITIAL_VIEW);
    setMatches([]);
    if (base) center.current = base.center;
  }

  function pick(id: string) {
    seq.current += 1;
    setBusy(null);
    setNotice(null);
    setLiveNote(null);
    const base = manifest?.locations.find((l) => l.id === id) ?? null;
    applyLocation(id, base);
  }

  async function openCoverage(lon: number, lat: number, name: string) {
    const id = ++seq.current;
    setBusy("Querying the USGS historical map catalog for this point");
    setNotice(null);
    setMatches([]);
    try {
      const r = await api.coverage(lon, lat);
      if (id !== seq.current) return;
      if (!r.editions.length) {
        setNotice(`No USGS historical map editions cover ${name}. Nothing was read at this point, so this is not a negative result.`);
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
      setLiveNote(
        `${r.editions.length} distinct editions from ${r.raw_count} catalog records (${r.duplicates_removed} duplicates removed${
          r.undated.length ? `, ${r.undated.length} with unresolved dates left out` : ""
        }). Not a built-in location: crops load on demand and have no saved readings.`
      );
      applyLocation("live", l);
    } catch (e) {
      if (id === seq.current) setNotice(`Coverage lookup failed, so no editions were read. ${(e as Error).message}`);
    } finally {
      if (id === seq.current) setBusy(null);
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
    const id = ++seq.current;
    setBusy("Asking the US Census geocoder for this address");
    setNotice(null);
    setMatches([]);
    try {
      const r = await api.geocode(q);
      if (id !== seq.current) return;
      if (r.matches.length === 1) {
        const only = r.matches[0];
        return openCoverage(only.lon, only.lat, only.label);
      }
      if (!r.matches.length) {
        setNotice(`The Census geocoder found no match for "${q}". Try a nearby address or lat, lon coordinates.`);
        return;
      }
      setMatches(r.matches);
    } catch (e) {
      if (id === seq.current) setNotice((e as Error).message);
    } finally {
      if (id === seq.current) setBusy(null);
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
        <p>{busy ?? "Loading the location list from the local server"}</p>
      </main>
    );
  }

  const sameScan = compare && other && (other.objectid === edition.objectid || (other.crop_sha256 && other.crop_sha256 === edition.crop_sha256));
  const n = loc.editions.length;
  const canReread = !!status?.live_reading_enabled && !!edition.crop && !busy;
  const blocked = liveStatus?.live_reading_blocked ?? null;
  const statusLine = status
    ? status.live_reading_enabled
      ? `Live rereads are on, using ${status.model}. ${status.calls_used} of ${status.calls_cap} model calls used on this server.`
      : blocked === "call_cap"
        ? `Live rereads are paused: this server reached its limit of ${status.calls_cap} model calls.`
        : blocked === "budget_unavailable"
          ? "Live rereads are paused: this server cannot read its call counter right now."
          : "Live rereads are off: this server has no model key configured."
    : "Server status is unavailable, so live rereads cannot be checked.";
  const storyReview = loc.paired_reviews?.find((r) => r.summary.state === "candidate_vanished") ?? null;
  const storyEarlier = storyReview ? loc.editions.find((e) => e.objectid === storyReview.earlier_objectid)?.effective_year : null;
  const storyLater = storyReview
    ? storyReview.checks
        .filter((c) => c.status === "not_detected")
        .map((c) => loc.editions.find((e) => e.objectid === c.objectid)?.effective_year)
        .filter((y): y is number => y != null)
    : [];
  const onLaterCheck = !!storyReview?.checks.some((c) => c.status === "not_detected" && c.objectid === edition.objectid);
  // On a later scan with a linked ghost, the banner shrinks to one note so the map and ghost stay visible.
  const bannerCollapsed = loc.id === "lone-mountain" && onLaterCheck && !!ghost && storyEarlier != null;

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
            title={gl && !compare ? "Read the map at its current center" : "Read the center of this location"}
            onClick={() => {
              const point = gl && !compare ? center.current : loc.center;
              openCoverage(point[0], point[1], `Pin ${fmt(point)}`);
            }}
          >
            Read this spot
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

      {!compare ? (
        <aside className={`intro-banner${bannerCollapsed ? " collapsed" : ""}`} aria-labelledby="intro-title">
          <h2 id="intro-title">See what old maps show</h2>
          <p className="intro-audience">For historians, reporters and homebuyers.</p>
          {bannerCollapsed ? (
            <p className="intro-story">
              The green box marks the {storyEarlier} cemetery reading on this scan. It is a map-change candidate, not proof of removal.
            </p>
          ) : loc.id === "lone-mountain" && storyReview && storyEarlier != null && storyLater.length ? (
            <p className="intro-story">
              An {storyEarlier} scan marks a cemetery here. {storyLater.length === 2 ? "Two later scans" : "Later scans"}, from{" "}
              {storyLater.join(" and ")}, do not depict that same feature.
            </p>
          ) : null}
          <p className="intro-actions">
            {bannerCollapsed ? null : loc.id === "lone-mountain" ? (
              <button type="button" onClick={() => pick("colma")}>Explore Colma</button>
            ) : (
              <button type="button" onClick={() => pick("lone-mountain")}>Back to Lone Mountain</button>
            )}
            <a href={COLMA_HISTORY_URL} target="_blank" rel="noreferrer noopener">Colma cemetery history ↗</a>
          </p>
        </aside>
      ) : null}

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
          <MapView edition={edition} selectedId={selected} onSelect={setSelected} onCenter={(c) => (center.current = c)} locationKey={loc.id + loc.center.join()} ghost={ghost} />
        ) : edition.crop ? (
          <div className="fallback">
            <p className="meta">WebGL is unavailable, so the scan is shown as an interactive image.</p>
            <ImageViewer edition={edition} selectedId={selected} onSelect={setSelected} view={view} onView={setView} ghost={ghost} />
          </div>
        ) : (
          <div className="viewer empty">{busy ?? "No crop for this edition."}</div>
        )}
        {matches.length > 1 ? (
          <div className="match-picker" role="region" aria-label="Choose a geocoder match">
            <p className="meta">Choose the location to read.</p>
            <ul>
              {matches.map((m) => (
                <li key={m.label}>
                  <button type="button" onClick={() => openCoverage(m.lon, m.lat, m.label)}>
                    {m.label}
                  </button>
                </li>
              ))}
            </ul>
            <button type="button" onClick={() => setMatches([])}>
              Cancel
            </button>
          </div>
        ) : null}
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
            <span className="eyebrow">Start here</span>
            <strong>{loc.id === "lone-mountain" ? "One selected cemetery is not depicted in 1947 or 1956" : "A missing label is not enough"}</strong>
            <span className="case-detail">{loc.id === "lone-mountain" ? "Map-change candidate, not proof of removal. " : ""}{[loc.editions.find(e => e.objectid === review.earlier_objectid)?.effective_year,
              ...review.checks.map(c => loc.editions.find(e => e.objectid === c.objectid)?.effective_year)].join(" → ")} · Open the evidence ↗</span>
          </button>
        ))}
        <h3>{edition.label}</h3>
        <p className="meta">
          {edition.map_name}, {edition.state}.
        </p>
        {ghost && ghostRef ? (
          <p className="ghost-note">
            The green box is the {loc.editions[ghostRef.earlierIndex].label} reading, placed on this crop. Label positions are approximate.{" "}
            <button type="button" className="linklike" onClick={ghost.onOpen}>Open linked preview</button>
          </p>
        ) : null}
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
        <p className="credit">Map images: USGS Historical Topographic Map Collection.</p>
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
            <h3>Technical details</h3>
            <p className="meta">Center: {fmt(loc.center)}. {loc.center_note}</p>
            <p className="meta">
              {edition.map_name}, {edition.state}, 1:{edition.scale}. Scan {edition.scan_id}, raster ID {edition.objectid}.
              {edition.imprint_year && edition.imprint_year !== edition.base_year ? ` Printed ${edition.imprint_year}; timeline follows map content dates.` : ""}
            </p>
            {liveNote && loc.live ? <p className="meta">{liveNote}</p> : null}
            <p className="meta">{statusLine}</p>
            <p className="meta">
              Map images: USGS Historical Topographic Map Collection. Model uncertainty is not calibrated accuracy; see{" "}
              <a href={appPath("accuracy.html")} target="_blank" rel="noreferrer noopener">accuracy and limits</a>.
            </p>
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
