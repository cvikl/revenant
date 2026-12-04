# Revenant: Design

## Components

- `server/app.py`: one `ThreadingHTTPServer` process. Serves `dist/`, a whitelisted seed crop route, a cache crop route keyed by SHA-256, and the JSON API. Security headers and a strict CSP on every response. Accepts `--budget-path` (or `REVENANT_BUDGET_PATH`) for a persistent call budget. Without it, the call count resets on restart and the server prints a note.
- `server/catalog.py`: builds USGS ImageServer and Census URLs on a fixed host allowlist. No redirects, 25 s timeout, size caps. Normalizes catalog records, deduplicates, orders, exports a locked-raster crop and writes `<sha>.png` and `<sha>.json` provenance under the cache directory.
- `server/contract.py`: validates model output into the three reading states. Contains the paired-review eligibility check. The schema lists four classes: `quarry_gravel_pit`, `mine`, `cemetery`, `oil_gas_well`.
- `server/gemini.py`: Gemini `generateContent` with the key in the `x-goog-api-key` header, 8192 output tokens, temperature 0. Prompt version `revenant-2`, single-crop. Live readings keep only `LIVE_CLASSES` (`cemetery`, `quarry_gravel_pit`). Other classes are dropped from live output. The key comes from `GEMINI_API_KEY`, then `GOOGLE_API_KEY`. `GEMINI_API_KEY_FILE` is opt-in. When it is set, the file is the only key source, and a bad file gives no credential without falling back. Errors become `unresolved` with a short redacted reason.
- `server/limits.py`: per-client, per-kind cooldowns, a global model call cap (default 50), a semaphore of two, and an optional persistent budget file. The budget file is written under an exclusive lock with an atomic replace. If it cannot be read or written, live calls are blocked with `budget_unavailable`.
- `server/mcp_server.py`: the `historic-maps` MCP server, read-only `coverage` and `edition_metadata` tools over stdio. The app's stdio path and Kiro's MCP client were both verified against it.
- `seed/manifest.json`: generated offline by `scripts/build_seed.py` from committed `seed/provenance/` records and `seed/crops/`. Holds editions, hashes, extents, corners, readings and timestamped paired reviews. Readings keep the prompt version they were made with. Older `revenant-1` readings are not rewritten.
- `src/`: React app. `MapView` (MapLibre image source plus a GeoJSON evidence box), `ImageViewer` (fallback and compare), `Evidence` (card and citation), `geo.ts`, `citation.ts`, `api.ts`.

## Data flow

Seeded: manifest, then crop image from `/api/seed/crop/<file>`, then optional `POST /api/reread` with `source: seed`.
Live: coverage query, then `POST /api/crop` (edition metadata is re-fetched from the provider by OBJECTID), then optional `POST /api/reread` with `source: cache` and the crop hash. Live reading is a single-crop call with prompt version `revenant-2`.

## Decisions

- Gemini instead of Bedrock because only a Gemini credential was verified.
- Live reading is limited to the two classes that paired review uses (`cemetery`, `quarry_gravel_pit`). Other classes remain in the schema but are not offered for live reading.
- Neutral dark backdrop, no external basemap tiles, to avoid unverified attribution and service terms.
- Saved readings are kept distinct from live readings with `origin`. Each saved reading keeps its own prompt version, and older readings are not rewritten when the prompt changes.
- Cache and secrets stay outside the public tree via `.gitignore`. The API key is supplied only through the server environment or the opt-in key file, never through a frontend variable or the repository.

## Deployment status

- Initial build: live at https://vantapointlabs.com/revenant/. The source is public at https://github.com/cvikl/revenant (MIT).
- Revised story and reveal: staged for deployment. Do not describe them as live until the deploy is confirmed.
- Live Gemini inference: not enabled on the public app. It needs a key in that server environment.

## Known gaps

Browser flows, Docker build and startup, live reading, and paired seeded review were exercised on 4 December 2026. The MCP stdio runtime and Kiro's MCP client were both verified.

Remaining limits:

- No human accuracy figure. 52 blinded, independent crop files from 11 sites are prepared for human review and have not been scored.
- No automated paired review for arbitrary searched crops.
- No public Gemini inference yet.
- The open items in `docs/kiro-revision-log.md` are unresolved, including the failing type check in `tests/ghost-properties.test.ts` and the unconfirmed fix for the 1947 raster flash.

Scoring method and inputs: `docs/evaluation.md`.
