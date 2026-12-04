# Revenant

**The past leaves a trace.** Explore historical USGS maps and follow one feature across editions, with the original printed evidence attached to every finding.

Start with Lone Mountain: a cemetery label in the 1895 map is not depicted in the selected 1947 and 1956 editions. Then try Niles: a gravel-pit label moves, and only one later edition is a non-detection. Revenant refuses to flag the second case as vanished.

These are model judgments about maps, not findings about present-day ground conditions. No accuracy benchmark is claimed.

![Revenant showing the original 1895 Lone Mountain map](docs/screenshots/hero.png)

## Run

Node 22.12+ (24 recommended), Python 3.10+:

```sh
npm ci
npm run build
python3 -m server
```

Open **http://127.0.0.1:8000**. All four saved cases work without credentials. Live reading and paired review require `GEMINI_API_KEY` or `GOOGLE_API_KEY` in the server process environment. Never put it in a frontend variable or commit it.

```sh
docker build -t revenant .
docker run --rm -p 127.0.0.1:8000:8000 revenant
```

To enable live inference in Docker, add `-e GEMINI_API_KEY` after setting that variable in your environment. The container runs as a non-root user. `internal/` is excluded and is not required.

Options: `--host`, `--port`, `--cache-dir`, `--max-model-calls`, `--model-cooldown`. Equivalent variables: `REVENANT_HOST`, `REVENANT_PORT`, `REVENANT_CACHE_DIR`, `REVENANT_MAX_MODEL_CALLS`, `REVENANT_MODEL_COOLDOWN`. `REVENANT_MODEL` overrides the tested model, `gemini-3.8-flash`.

## Explore

- Four locations and 14 real editions: Lone Mountain (1895–1956), Niles (1953–1980), Colma (1947–1993), northwest Columbus (1955–1995).
- An edition timeline, geographically aligned MapLibre scans, synchronized image comparison, and clickable evidence boxes. An interactive image fallback supports browsers without WebGL.
- Original labels, qualitative uncertainty, source GeoTIFF links, crop SHA-256 hashes and copyable citations. The saved dataset contains 51 model-reported detections; that is a count, not a correctness score.
- Saved and live readings are distinguished. Live paired review compares a selected saved detection with two later seeded editions. Errors and ambiguous replies stay unresolved.
- US Census address search and direct `lat, lon` entry retrieve actual coverage and crops for additional US locations. These can be read live. Automated paired review currently requires the seeded, aligned crops.
- **Source → Download evidence report** exports the current location, source metadata, readings and paired checks as JSON.

## Evidence contract

The schema supports quarry/gravel-pit, cemetery, mine and oil/gas-well evidence. The demo exercises cemetery and gravel-pit cases; performance for all classes has not been measured.

`model_reading` means at least one valid detection. `no_supported_detection` means the model reported none, not that none exists. Truncation, invalid output and provider errors become `unresolved`.

`candidate_vanished` is a **map-change candidate for one selected feature**. It requires low-uncertainty earlier evidence and explicit paired non-detections on two distinct later usable editions, with different dates, scans and crop hashes. Same-class features elsewhere in the crop do not automatically refer to the selected feature. A label box is not a physical feature boundary. This app does not establish physical disappearance, safety or contamination.

Base year, photorevision/content date and imprint year are retained separately. Crops use the service's **returned** EPSG:3857 extent. Partial sheet coverage is marked and cannot qualify for paired absence checks.

## Sources and reproducibility

Pixels come from the [USGS Historical Topographic Map Collection](https://www.usgs.gov/programs/national-geospatial-program/historical-topographic-maps-preserving-past), through the [Esri historical USGS ImageServer](https://historical1.arcgis.com/arcgis/rest/services/USGS_Historical_Topographic_Maps/ImageServer). Each export locks to one raster ID. Original source links point to USGS GeoTIFFs. Address coordinates come from the [US Census Geocoder](https://geocoding.geo.census.gov/).

`seed/crops/` contains the exact PNGs. `seed/provenance/` retains catalog/export metadata, original reading responses and timestamped paired results. Regenerate offline with `python3 scripts/build_seed.py`. This verifies hashes, retains failed reading attempts, and recomputes comparison summaries. New model calls may give different answers; the original results remain inspectable.

## Implementation and validation

React, TypeScript, Vite and MapLibre provide the interface. A Python standard-library server serves frontend and API. Live model requests stay server-side; the key travels in an HTTP header. External fetches use fixed provider hosts, bounded responses and timeouts.

Model calls have a per-client cooldown, a per-process cap (default 50), and at most two concurrent calls. Paired review uses two calls. The cap resets at restart; it is not an account spending limit. Users behind a proxy may share a cooldown.

```sh
npm test
npm run build
```

Tests cover source normalization, geography, schema rejection, provenance, duplicate editions, the two-negative rule, routing, traversal and limits. Real integration checks also exercised Census search, USGS export, live reading and both paired cases. Desktop and 375px browser flows were checked, including report download. Docker startup and environment credential loading worked without `internal/`. See [validation](docs/validation.md).

API: `GET /api/status`, `/api/seed/manifest`, `/api/seed/crop/<file>`, `/api/geocode`, `/api/coverage`, `/api/cache/crop/<sha>.png`; `POST /api/crop`, `/api/reread`, `/api/compare`.

## Kiro usage

Kiro CLI 3.8.2 wrote the initial reading spike, application backend and frontend, tests, documentation and live comparison endpoint. Specs and steering live in root `.kiro/`. The `PostFileSave` validation hook actually fired while Kiro wrote `tests/test_compare.py`. Its script syntax-checks Python, parses JSON and type-checks TypeScript. A separate Kiro session reviewed the result.

Codex conducted source research, orchestrated and verified Kiro runs, integrated paired evidence, and changed UI, provenance, coverage handling and packaging. This is **not** an entirely-Kiro-authored codebase. Gemini is the runtime reader; the original Bedrock plan was not used because AWS runtime access was not verified.

## Status and license

The local app and submission assets are prepared. Publication and hackathon submission are separate steps. No hosted URL is asserted here. No ten-site human-label benchmark or calibrated accuracy study has been completed.

Application code: **MIT**, see [LICENSE](LICENSE). USGS source maps and third-party libraries retain their own attribution and terms.
