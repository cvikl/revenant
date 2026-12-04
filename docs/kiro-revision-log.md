# Kiro revision log

Handoff for Bernard. This records what Kiro did in the revision, what was checked, and what is still open. It covers committed history through `b9dc199` plus the uncommitted files listed below. It makes no accuracy, precision, label or testimonial claims.

## Tool and commits

- Kiro CLI 3.8.2.
- `fec49a0`: five new spec sets (`evidence-report`, `map-finder`, `map-reader`, `map-reckoner`, `reveal-ui`), each with requirements, design and tasks. Committed before the revised code.
- `86f6802`: evaluation scorer, geometry and ghost property tests, the `evidence-checker` agent, and the `check-staged` hook.
- `b9dc199`: bounded live inference and the `historic-maps` MCP server.
- Codex orchestrated the Kiro runs, wrote the workspace MCP config, tested independently, and deployed. Kiro wrote the product changes and specs.

## Workspace counts

- Spec directories: 7 in `.kiro/specs` (five from `fec49a0`, plus `revenant` and `map-reading-spike` from earlier).
- Steering files: 4 (`cartography`, `design`, `evidence`, `product`).
- Hook files: 3 in `.kiro/hooks`. `check-staged` is a PreToolUse hook. `validate-on-save` and `geometry-properties` are PostFileSave hooks. `geometry-properties.json` is untracked.
- Custom agent: `.kiro/agents/evidence-checker.json`. An untracked `evidence-checker.json.bak` sits beside it and was not touched.

## Hook evidence

- `validate.log` records a PostFileSave syntax check of `tests/test_compare.py` at 2026-12-04 13:19:32 UTC: "python syntax ok".
- `tests/ghost-properties.test.ts` passed `tsc --noEmit` at 14:29:42 UTC. A later save at 14:41:00 UTC failed type checking (TS2339 on `fc.hexaString`, and implicit `any` on the parameter at line 154). The latest logged result is therefore a failure. It has not been fixed in this revision.

## Commit and pre-commit checks

- The real git pre-commit hook ran clean on the repository.
- In a throwaway repository, `scripts/check_staged.py` run on the staged files rejected a synthetic AWS-style example and a fixture that dropped the required citation.
- The `check-staged` PreToolUse hook did not block the dedicated witness run. The blocking path through Kiro is therefore unproven. Only the checker script is verified.

## MCP evidence

- Server: `historic-maps`, configured in `.kiro/settings/mcp.json` as `python3 -m server.mcp_server`.
- Kiro called `@historic-maps/edition_metadata` with OBJECTID 40920. It resolved to San Francisco 1895.
- Kiro called `@historic-maps/coverage` at Lone Mountain. It returned 10 dated, distinct editions.
- The app's `/api/mcp/coverage` route exercised the server over stdio JSON-RPC with protocol version 2025-06-18, using both read-only tools.

## Evidence checker

- The `evidence-checker` agent ran against the seed manifest.
- It flagged that feature-specific wording is needed. The 1956 edition has a separate Columbarium, so a non-detection must name the feature it covers.
- `objectid` is the raster ID. Paired review origin is inherited from the earlier feature.

## Property tests

- Geometry property tests passed. They caught no bug.

## Browser QA

- Browser QA found an initial flash of the old raster, where the 1947 ghost switched on early.
- This is not fixed. Do not treat it as fixed until the parent verifies it.

## First draft against spec

- Before `b9dc199`, `server/app.py` set `live_reading_enabled = bool(s["configured"])`. Live reading showed as enabled whenever a key was configured, with no check for budget or cap.
- The spec committed in `fec49a0` (`.kiro/specs/map-reader/design.md`) says: "Cap exhaustion returns an unresolved state with the reason, not an empty result."
- `b9dc199` replaced that flag with `live_reading_blocked` (`no_credential`, `budget_unavailable`, or `call_cap`). It also added `refuse_model_call`, which returns coded HTTP errors (429 for cap or busy, 503 for unverifiable budget).
- The spec says "unresolved state". The code returns an HTTP error with a reason code. Whether that satisfies the spec is not verified.

## Open items

- `tests/ghost-properties.test.ts` has a failing type check in its latest logged save.
- The 1947 old-raster flash is not confirmed fixed.
- The PreToolUse blocker has not been shown to block an execute_bash call.
- Uncommitted or untracked files remain in the working tree: `.kiro/hooks/geometry-properties.json`, `src/ghost.ts`, `tests/test_launch_reader.py`, `.kiro/agents/evidence-checker.json.bak`, plus modified files under `src/` and `server/`. This log does not cover their content.
