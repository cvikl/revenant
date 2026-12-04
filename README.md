# Revenant

**The past leaves a trace.** Explore historical USGS maps and follow one feature across editions, with the original printed evidence attached to every finding.

Start with Lone Mountain: a cemetery label in the 1895 map is not depicted in the selected 1947 and 1956 editions. Then try Niles: a gravel-pit label moves, and only one later edition is a non-detection. Revenant refuses to flag the second case as vanished.

These are model judgments about maps, not findings about present-day ground conditions. No accuracy benchmark is claimed.

![Revenant showing the original 1895 Lone Mountain map](docs/screenshots/hero.png)

## Run

Node 22.12+ (24 recommended) and Python 3.10+:

```sh
npm ci
npm run build
python3 -m server
```

Open **http://127.0.0.1:8000**. The saved readings and the four seeded cases work without credentials.

Live reading and paired review are off until a Gemini key is set in the server process environment. Set either `GEMINI_API_KEY` or `GOOGLE_API_KEY`:

```sh
export GEMINI_API_KEY="your-key"
python3 -m server
```

To read the key from a file instead, set `GEMINI_API_KEY_FILE` to the file path. When that variable is set, the file is the only key source. If the file is missing or unreadable, the server runs without a credential and does not fall back to the other variables. The key must never go into a frontend variable or into the repository.

Live model calls are capped per process (default 50) and reset on restart. To keep the count across restarts, set `REVENANT_BUDGET_PATH` (or `--budget-path`) to a writable file path:

```sh
REVENANT_BUDGET_PATH="$HOME/.cache/revenant/budget.json" python3 -m server
```

The server prints a note at startup when no budget path is set. A budget file that cannot be read or written blocks live calls and never resets to zero.

Docker, with live reading optional:

```sh
docker build -t revenant .
docker run --rm -p 127.0.0.1:8000:8000 revenant
```

To pass a key into the container, add `-e GEMINI_API_KEY` to the `docker run` command after exporting that variable on the host. The container runs as a non-root user. `internal/` is excluded from the image and is not needed.

Other options: `--host`, `--port`, `--cache-dir`, `--budget-path`, `--max-model-calls`, `--model-cooldown`. The matching environment variables are `REVENANT_HOST`, `REVENANT_PORT`, `REVENANT_CACHE_DIR`, `REVENANT_BUDGET_PATH`, `REVENANT_MAX_MODEL_CALLS` and `REVENANT_MODEL_COOLDOWN`. `REVENANT_MODEL` overrides the default model, `gemini-3.8-flash`.

**Public deployment.** The initial build is live at https://vantapointlabs.com/revenant/, and the source is public at https://github.com/cvikl/revenant under the MIT License. The revised story and reveal are staged for deployment, so the live site may show the earlier build until that deploy completes. Live reading is disabled on the public app because no key is configured there.

## Explore

- Four seeded locations with 14 saved editions: Lone Mountain (1895–1956), Niles (1953–1980), Colma (1947–1993) and northwest Columbus (1955–1995). Locations are approximate exploration centers, not addresses or park boundaries.
- An edition timeline, MapLibre scans aligned to the georeferenced extent, synchronized image comparison, and clickable evidence boxes. An image fallback works in browsers without WebGL.
- Original labels, qualitative uncertainty, source GeoTIFF links, crop SHA-256 hashes and copyable citations. The saved dataset holds 51 model-reported detections. That is a count of what the model reported, not a measure of correctness.
- Saved and live readings are labelled separately, with their timestamps. Live paired review compares one selected saved detection with two later seeded editions. Errors and ambiguous replies stay unresolved.
- Live reading uses prompt version `revenant-2` and is single-crop. It keeps only cemetery and quarry/gravel-pit detections. Older saved readings, including those made with `revenant-1`, are kept unchanged and show their own prompt version.
- US Census address search and direct `lat, lon` entry fetch USGS coverage and crops for other US locations. Live reading applies to those crops as well. Automated paired review requires the seeded, aligned crops.
- **Source → Download evidence report** exports the current location, source metadata, readings and paired checks as JSON.

## Evidence contract

The schema supports quarry/gravel-pit, mine, cemetery and oil/gas-well evidence. Live readings currently cover only cemetery and quarry/gravel-pit. No class has a measured performance figure.

`model_reading` means at least one valid detection. `no_supported_detection` means the model reported none. It does not mean that no feature exists. Truncation, invalid output and provider errors become `unresolved`.

`candidate_vanished` is a **map-change candidate for one selected feature**. It requires low-uncertainty earlier evidence and explicit paired non-detections on two distinct later usable editions. Those editions must have different dates, scans and crop hashes. Same-class features elsewhere in a crop do not count as the selected feature. A label box is not a physical feature boundary. The app does not establish physical disappearance, safety or contamination.

Base year, photorevision year and imprint year are kept separately. Crops use the extent returned by the service, not the requested bounding box. Partial sheet coverage is marked and cannot qualify for paired absence checks.

## Sources and reproducibility

Pixels come from the [USGS Historical Topographic Map Collection](https://www.usgs.gov/programs/national-geospatial-program/historical-topographic-maps-preserving-past), through the [Esri historical USGS ImageServer](https://historical1.arcgis.com/arcgis/rest/services/USGS_Historical_Topographic_Maps/ImageServer). Each export locks to one raster ID. Original source links point to USGS GeoTIFFs. Address coordinates come from the [US Census Geocoder](https://geocoding.geo.census.gov/).

`seed/crops/` contains the exact PNGs. `seed/provenance/` holds catalog and export metadata, the original reading responses and timestamped paired results. Regenerate the manifest offline with `python3 scripts/build_seed.py`. The script verifies hashes, keeps failed reading attempts visible, and recomputes comparison summaries. New model calls may return different answers. The original results stay in provenance.

## Implementation and validation

React, TypeScript, Vite and MapLibre make up the interface. A Python standard-library server serves the frontend and the API. Live model requests stay on the server, and the key is sent in an HTTP header. External fetches go to fixed provider hosts, with bounded responses and timeouts.

Model calls have a per-client cooldown, a per-process cap, and at most two concurrent calls. Paired review uses two calls. A persistent budget file keeps the count across restarts when `REVENANT_BUDGET_PATH` is set. Users behind a shared proxy may share a cooldown.

```sh
npm test
npm run build
```

The tests cover source normalization, geography, schema rejection, provenance, duplicate editions, the two-negative rule, routing, path traversal and limits. Browser flows were checked on desktop and at 375px, including report download. Docker startup and credential loading from the environment were checked without `internal/`.

**MCP.** The `historic-maps` server runs over stdio (`python3 -m server.mcp_server`). Both the app's stdio path and Kiro's MCP client were verified against it. It exposes two read-only tools: `coverage` and `edition_metadata`.

**Evaluation.** No human accuracy figure exists yet. 52 blinded, independent crop files from 11 sites are prepared for human review, and none has been scored. [docs/evaluation.md](docs/evaluation.md) describes the scorer and its inputs. The scorer makes no network calls and calls no model.

API: `GET /api/status`, `/api/seed/manifest`, `/api/seed/crop/<file>`, `/api/geocode`, `/api/coverage`, `/api/cache/crop/<sha>.png`, `/api/mcp/coverage`; `POST /api/crop`, `/api/reread`, `/api/compare`.

## Kiro usage

Kiro CLI 3.8.2 wrote the initial reading spike, the application backend and frontend, the tests, the documentation and the live comparison endpoint. Specs, steering, hooks, the custom `evidence-checker` agent and the MCP settings live in the root `.kiro/` directory. The `PostFileSave` validation hook ran while Kiro wrote `tests/test_compare.py`. Its script syntax-checks Python, parses JSON and type-checks TypeScript.

Codex orchestrated the Kiro runs, did source research, integrated paired evidence, and changed the UI, provenance, coverage handling and packaging. The codebase is therefore not written entirely by Kiro.

The Kiro revision record, including what was checked and what remains open, is in [docs/kiro-revision-log.md](docs/kiro-revision-log.md). Gemini is the runtime reader. The original Bedrock plan was not used because AWS runtime access was not verified.

## Status and license

The initial build is live. The revised story and reveal are staged, not yet deployed. Live Gemini readings are not enabled on the public app. The project is not finished: the open items in [docs/kiro-revision-log.md](docs/kiro-revision-log.md) are still unresolved, and no human accuracy study has been completed.

Application code: **MIT**, see [LICENSE](LICENSE). USGS source maps and third-party libraries keep their own attribution and terms.
