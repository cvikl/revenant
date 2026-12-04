# Revenant: Design

## Components

- `server/app.py`: one `ThreadingHTTPServer` process. Serves `dist/`, a whitelisted seed crop route, a cache crop route keyed by SHA-256, and the JSON API. Security headers and a strict CSP on every response.
- `server/catalog.py`: builds USGS ImageServer and Census URLs on a fixed host allowlist. No redirects, 25 s timeout, size caps. Normalizes catalog records, deduplicates, orders, exports a locked-raster crop and writes `<sha>.png` and `<sha>.json` provenance under the cache directory.
- `server/contract.py`: validates model output into the three reading states. Contains the paired-review eligibility check.
- `server/gemini.py`: Gemini `generateContent` with the key in the `x-goog-api-key` header, 8192 output tokens, temperature 0. Prompt version `revenant-1`. Errors become `unresolved` with a short redacted reason.
- `server/limits.py`: per-client, per-kind cooldowns, a global model call cap and a semaphore of two.
- `seed/manifest.json`: generated offline by `scripts/build_seed.py` from committed `seed/provenance/` records and `seed/crops/`. Holds editions, hashes, extents, corners, readings and timestamped paired reviews.
- `src/`: React app. `MapView` (MapLibre image source plus a GeoJSON evidence box), `ImageViewer` (fallback and compare), `Evidence` (card and citation), `geo.ts`, `citation.ts`, `api.ts`.

## Data flow

Seeded: manifest, then crop image from `/api/seed/crop/<file>`, then optional `POST /api/reread` with `source: seed`.
Live: coverage query, then `POST /api/crop` (edition metadata is re-fetched from the provider by OBJECTID), then optional `POST /api/reread` with `source: cache` and the crop hash.

## Decisions

- Gemini instead of Bedrock because only a Gemini credential was verified.
- Neutral dark backdrop, no external basemap tiles, to avoid unverified attribution and service terms.
- Saved readings are kept distinct from live readings with `origin`.
- Cache and secrets stay outside the public tree via `.gitignore`.

## Known gaps

Browser flows, Docker build/startup, live reading and paired seeded review were exercised on 4 December 2026. Remaining limits: no human-label accuracy benchmark, no automated paired review for arbitrary searched crops, and no hosted deployment verified.
