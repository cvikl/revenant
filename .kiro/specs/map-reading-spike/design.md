# Map Reading Spike: Design

## Component

`internal/research/vision_probe.py`, one stdlib-only script (`urllib`, `json`, `hashlib`, `base64`, `argparse`).

```
python3 internal/research/vision_probe.py path/to/crop.png [more.png ...]
```

## Flow per image

1. Read bytes, check the PNG signature, compute SHA-256.
2. Build the request: one `user` content with the prompt text and an `inline_data` part (`image/png`, base64). `generationConfig`: `responseMimeType: application/json`, `maxOutputTokens: 2048`, `temperature: 0`. A `responseSchema` is not used, to keep the request simple. The output is validated locally.
3. POST to `https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent` with the key in the `x-goog-api-key` header, so the key never appears in a URL. Timeout 60 s. One attempt.
4. Parse the model's JSON text. Validate: class in the allowed set, boxes within 0..1 with min < max, label a string or null. Invalid items are kept in a `rejected` list with a reason. They are not silently fixed.
5. Write `internal/research/vision-results/<image-stem>-<sha8>-<UTC timestamp>.json`.

## Configuration

| Env var | Purpose | Default |
| --- | --- | --- |
| `GEMINI_API_KEY`, `GOOGLE_API_KEY` | credential, in that order | none |
| `VISION_PROBE_MODEL` | model ID | `gemini-3.8-flash` |

If the key is not in the process environment, the research script parses only `GEMINI_API_KEY` and `GOOGLE_API_KEY` lines from an existing developer-local credential file. That file is excluded from publication. It keeps no other values, and prints nothing about the source beyond "environment" or "env file".

## Saved record

`prompt_version`, `prompt`, `model`, `image_path`, `image_sha256`, `started_utc`, `elapsed_seconds`, `status` (`ok` or `error`), `http_status`, then either `response_text` and `detections` and `rejected`, or `error` (class and redacted message). Also stored: `usage` token counts if returned. Not stored: key, headers, URL, request body (it contains the image).

## Error handling

HTTP errors, timeouts, network errors, and malformed JSON are each saved as `status: error` with a short safe message. The message is built from the status code and a fixed category. Any Google error text is passed through a redactor that strips the key value and key-like tokens (`AIza...`) and is truncated. An error is never recorded as a non-detection.

## Semantics

- A detection is what the model says is visibly supported in the crop. It is not ground truth.
- The label box is evidence, not the feature footprint.
- Uncertainty is the model's stated `low|medium|high` plus a short reason. It is not calibrated.
- Empty detections means none reported by this call.
- Safety, disappearance, and contamination are never requested or recorded.

## Verification status

Written without shell or network access in the authoring session. It was not executed, not even for a syntax check. The first action for anyone running it is `python3 -m py_compile internal/research/vision_probe.py`.
