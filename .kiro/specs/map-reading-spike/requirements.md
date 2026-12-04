# Map Reading Spike: Requirements

Scope: a bounded research spike. It is not the Revenant application build. Source context: `internal/BUILD_BRIEF.md`. That brief and the existing `internal/research/probe_sources.py` were written by Codex, not Kiro. This spec and `vision_probe.py` are the Kiro work.

## Goal

Measure what a real vision model reads from the existing USGS historical map crops (1600x1200 PNG, one catalog record each). Record the results with provenance. Document runtime access as unresolved until a call has actually succeeded.

## Requirements

1. **Input.** The probe takes one or more PNG paths on the command line. It records the SHA-256 of each input file.
2. **Feature classes.** The model is asked only for visually supported detections of: quarry/gravel pit, mine, cemetery, oil/gas well.
3. **Detection fields.** Each detection has: class, the verbatim visible label (or null if none), a normalized bounding box `[x_min, y_min, x_max, y_max]` in 0..1 of the evidence (label or symbol), and an uncertainty note/level.
4. **No inference beyond the image.** The prompt forbids inferring safety, actual physical disappearance, contamination, or accuracy. Model-reported uncertainty is not calibrated accuracy and must not be presented as such. An empty list means "none reported", not "absent".
5. **API.** Gemini REST `generateContent`, inline PNG data, `responseMimeType: application/json`. Default model `gemini-3.8-flash`, overridable by environment variable.
6. **Limits.** Request timeout 60 s. `maxOutputTokens` 2048. No retries.
7. **Credentials.** `GEMINI_API_KEY` or `GOOGLE_API_KEY` from the process environment, else from an existing developer-local credential file (excluded from publication). The key is never printed, logged, or saved. The key is sent in a header, and no request headers or URLs are stored.
8. **Saved record** in `internal/research/vision-results/`: prompt, model, input SHA-256, timing, response (parsed, plus raw text), and status. On error: only the HTTP status or error class and a redacted safe message. No raw request URL.
9. **Dependencies.** Python standard library only. No installs.
10. **Not in scope.** UI, commit, deploy, publish, retries, benchmarks, or any accuracy claim.

## Acceptance for this spike

- The script exists and is syntactically valid.
- Whether it works against the live API is **not verified**. No network call was made while writing it.
- A later authorized run on the ten existing crops would give measured observations. Even then, reading quality needs human-labelled ground truth to be called accuracy.

## Unresolved runtime access

- Whether a valid key exists in either location, and whether it has access to the configured model ID (`gemini-3.8-flash` is the requested default and is unconfirmed).
- Quota, rate limits, and cost.
- Whether Gemini is the production runtime provider. The brief names Bedrock; this is undecided.
- Whether the key may be used from the deployment host.
