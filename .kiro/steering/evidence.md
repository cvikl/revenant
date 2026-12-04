# Evidence rules

- Every displayed claim must resolve to its exact source crop: edition label, raster ID, scan ID, crop SHA-256, model, prompt version and read timestamp.
- Saved readings are labelled "saved" with their timestamp. Live readings are labelled "live". Never present a saved reading as run on demand.
- States: `model_reading`, `no_supported_detection`, `unresolved`. An empty model result is "no supported detection", not "safe" or "absent". Errors, truncation, invalid JSON and missing data are unresolved.
- Validate model output deterministically before display: allowed class, finite box inside 0..1 with min below max, label string or null, uncertainty low/medium/high. Rejected items are counted, not repaired.
- Model uncertainty is not calibrated accuracy. State that next to it.
- Source URLs come only from provider metadata on `prd-tnm.s3.amazonaws.com`. Never load a client-supplied URL on the server.
- Keep failed attempts visible as earlier attempts. Do not hide them behind a later success.
- Do not add benchmark or accuracy numbers unless a measured study with its real size exists.
- Paired checks concern one earlier feature, not every same-class feature in a crop. Preserve the reference detection in reports and show the scope explicitly.
