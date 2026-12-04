# Revenant: Requirements (first checkpoint)

Scope: a local app that shows historical USGS map crops across editions with saved and live model readings. Context: `README.md`. The spike spec in `.kiro/specs/map-reading-spike` precedes this one.

## Requirements and status

1. Three seeded areas (Niles, Northwest Columbus, Colma) with real crops, catalog metadata and saved readings. Implemented. Centers are labelled approximate.
2. Edition labels show base year and photorevision year. Implemented, covered by tests on a real catalog sample.
3. Crop placed on a MapLibre image source from the returned EPSG:3857 extent, with an interactive-image fallback without WebGL. Implemented. Not visually verified in a browser.
4. Evidence card with crop, normalized box, verbatim label, edition, source link and citation. Implemented.
5. Live reread of a selected edition through Gemini. Implemented and guarded by a 2 KB body limit, per-client cooldown, call cap and at most two concurrent calls. Exercised in tests with a fake model; real calls were made only by the spike probe.
6. Census address search with a no-match path, coordinates input and map pin. Implemented. Census and USGS network calls are covered with injected fetchers only.
7. Coverage route: Category=1, scale <= 62500, deduplicated, ordered by effective date. Implemented.
8. Crop route locks one raster ID, bounds size and bbox, and persists provenance in the cache directory. Implemented.
9. Deterministic reading contract with states `model_reading`, `no_supported_detection`, `unresolved`. Implemented.
10. Paired comparison and any "candidate vanished" state. Not implemented. The only code is an eligibility check for the two-distinct-later-editions rule.

## Out of scope for this checkpoint

Benchmarks, accuracy claims, deployment, hosted demo, demo video, MCP map tools, report export.
