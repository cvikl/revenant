# Validation record

Checks performed on 4 December 2026. These are engineering checks and exploratory model observations, not an accuracy study.

## Automated

- 19 Vitest tests, including fast-check geography round trips and evidence provenance.
- 98 Python unittest tests: schema rejection, missing labels, truncated replies, source normalization, geography, paired evidence rules, request validation, traversal, cooldowns and concurrency.
- TypeScript checking and Vite production build passed.
- Offline manifest regeneration verifies all 14 stored PNG hashes and reference detections.

## Real integrations

- Census geocoded `1600 Pennsylvania Avenue NW Washington DC`; the browser selected the match and loaded real historical coverage and a crop.
- USGS coverage and raster export succeeded for Lone Mountain. A fresh export matched the saved 1895 crop SHA-256 exactly.
- Production `/api/reread` returned four cemetery readings for the 1895 crop in 14.63 seconds. The cache-source route also worked, in 15.82 seconds.
- Production `/api/compare` checked Lone Mountain 1895 against 1947 and 1956. Both were `not_detected` for the selected northern cemetery. The retained checks took 8.62 and 8.27 seconds; their timestamps and exact source hashes are in `seed/provenance/comparisons/`.
- The Niles selected southern gravel-pit feature was `depicted` in the 1973 revision and `not_detected` in 1980. It remains `insufficient_evidence`, rather than a candidate. The checks took 10.14 and 9.32 seconds.
- Across the 14 latest saved single-crop readings, observed latency was 8.137–30.587 seconds. This is a small exploratory sample, not a latency guarantee.

## Browser and packaging

Chrome headless exercised desktop (1440×900) and mobile (375×812): startup, paired case, edition B switching, JSON download, Niles counterexample, Columbus coverage warning, Colma evidence, live Census address search and USGS crop. No page JavaScript errors were observed.

The Docker image built and served the frontend, status and manifest on a local port without `internal/`. With no key, saved cases still worked and live inference was disabled. A process inside the container loaded the real credential from its environment, without copying a credential file or printing the value.

A clean extraction of the public source archive also passed `npm ci`, offline manifest regeneration, all 117 automated checks and the production build. The local demo records a real live paired review and address lookup; the captioned video is 120.68 seconds, with no narration or music.

## Kiro evidence and independent review

Kiro CLI 3.8.2 generated the initial app and tests, then implemented the live comparison endpoint. A separate Kiro session performed a read-only review and ran both test suites. Relevant findings led to reference-scoped paired wording, complete timestamps and prompt versions, base-year precedence, stale-request guards, reread hash verification and removal of hard-coded comparison dates.

The actual hook log contains this event (only the absolute checkout path is redacted here):

```text
2026-12-04T13:19:32Z <project>/tests/test_compare.py: python syntax ok
```

This demonstrates one observed `PostFileSave` hook execution. It does not imply the hook reviewed every edit. Specs and steering were extended during the build; the full application spec was not completed before the initial implementation. Codex also wrote and changed product code, as disclosed in the README.

## Limits

No human-annotated ten-site gold set, calibrated accuracy, class-wide precision/recall, physical-site validation, or public deployment check has been completed. Automated paired review is restricted to seeded aligned crops. The broader address flow supports retrieval and single-crop reading. Provider availability and model judgments can vary. A saved `candidate_vanished` is evidence about the selected maps, not a conclusion about physical remains or present-day land conditions.
