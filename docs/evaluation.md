# Evaluation scorer

`scripts/evaluate_maps.py` scores blinded human annotations against saved,
independent model readings for the same crops. It uses only the Python standard
library. It makes no network calls, needs no credentials and calls no model.

No accuracy or precision figure exists yet. The scorer produces numbers only
once a real annotated packet and a saved model result set are scored. Do not
quote a figure from a synthetic test run.

## Run

```
python3 scripts/evaluate_maps.py \
  --human human_labels.json \
  --model model_readings.json \
  --crops-dir internal/bernard-revisions/acquisition/crops \
  [--paired paired_adjudications.json]
```

The report is printed as JSON on stdout. Input errors print a message on
stderr and exit with status 2.

## Inputs

### Human labels (`--human`)

Fill the `items` of `annotations_template.json` from the annotation packet, then
add the crop hash from `packet_key.json`. Each item:

```json
{
  "items": [
    {
      "annotation_id": "a-0001",
      "crop_sha256": "<64 lowercase hex characters>",
      "width": 1600,
      "height": 1100,
      "annotator": "blind-1",
      "unknown": false,
      "no_listed_class_present": false,
      "boxes": [
        {"class": "cemetery", "box": [120, 40, 380, 260], "label_text": "CEMETERY", "confidence": "high"}
      ]
    }
  ]
}
```

- `box` is `[x_min, y_min, x_max, y_max]` in pixels. Origin is top-left, so row
  0 is the north edge. The scorer requires `0 <= x_min < x_max <= width` and the
  same for y.
- `class` is one of `quarry_gravel_pit`, `mine`, `cemetery`, `oil_gas_well`.
- `unknown: true` means the crop cannot be judged. It must not carry boxes.
- `no_listed_class_present: true` is a reviewed negative. An item with no boxes
  and no negative flag is an error. It is never read as absent.
- Invalid human input stops the run. Nothing is repaired.

### Model readings (`--model`)

Saved readings from one model and prompt version. Model boxes are normalized
to 0..1 with the same top-left origin.

```json
{
  "model": "gemini-model-name",
  "prompt_version": "revenant-read-1",
  "items": [
    {
      "crop_sha256": "<64 lowercase hex characters>",
      "status": "model_reading",
      "read_utc": "2026-12-04T12:00:00Z",
      "boxes": [
        {"class": "cemetery", "box": [0.08, 0.2, 0.24, 0.24], "label_text": null, "uncertainty": "low"}
      ]
    }
  ]
}
```

- `status` is `model_reading`, `no_supported_detection` or `unresolved`.
- `no_supported_detection` must have no boxes. An empty result is not "safe"
  or "absent". It is scored as a model that made no detection.
- `unresolved` covers errors, truncation, invalid JSON and missing data.
  These crops are excluded from precision and recall, and are counted.
- A box is rejected if its class is not in the schema, its box is not finite
  and inside 0..1 with min below max, its `label_text` is neither a string nor
  null, or its `uncertainty` is not `low`, `medium` or `high`.
  Rejected boxes are counted in `model_rejected_entries`. A `model_reading`
  item that has any rejected box becomes `unresolved`. The scorer does not
  drop the bad box and keep the rest.

### Paired adjudications (`--paired`, optional)

Each pair concerns one earlier feature, named by the annotation that holds its
reference box. Same-class features elsewhere in the crop are not scored.

```json
{
  "items": [
    {
      "pair_id": "p-01",
      "reference_annotation_id": "a-0001",
      "model_flag": true,
      "model_status": "model_reading",
      "adjudication": "not_confirmed",
      "adjudicator": "human-2"
    }
  ]
}
```

- `adjudication` is `confirmed`, `not_confirmed` or `unresolved`. The
  adjudicator is a person who was not the model and who is recorded for each
  pair. The adjudicator must be a non-empty string.
- `reference_annotation_id` and `adjudicator` must be non-empty strings.

## Method

- **Match rule.** A model box matches a human box when the classes are equal
  and IoU is at least 0.5 (`IOU_THRESHOLD`). A pair at exactly 0.5 matches. A
  pair at 0.49 does not.
- **One-to-one.** Candidate pairs are sorted by IoU, highest first, then by
  index. Each pair is assigned greedily, and each box is used at most once.
  Greedy assignment can differ from an optimal assignment when boxes overlap in
  complex ways. This is stated in the report as `matching`.
- **Counts per class.** `tp` is a matched pair. `fp` is an unmatched model box.
  `fn` is an unmatched human box.
- **Precision** is `tp / (tp + fp)`. Its denominator is the number of model
  boxes of that class on scored crops.
- **Recall** is `tp / (tp + fn)`. Its denominator is the number of human boxes of
  that class on scored crops.
- **Scored crops** have a non-unknown human item and a model item whose status
  is not `unresolved`.
- **Slices.** The report gives two denominators: the number of scored crops
  with human boxes (the detection slice), and the number of scored crops with
  the reviewed negative flag (the negative slice). The number of unknown human
  crops is reported separately. Unknown crops are never counted as negatives.
- **Paired flags.** The false flag rate is `false_flags / adjudicated_flags`.
  `adjudicated_flags` counts flags with a `confirmed` or `not_confirmed` answer.
  Unresolved flags are counted, but not in the denominator.
- **Null rates.** A rate is `null` when its denominator is 0. If the human file
  has no reviewed, non-unknown items, every rate is `null` and the report says
  "no numbers reported".
- **Hash check.** Each human crop must exist at `<crops-dir>/<crop_sha256>.png`.
  The file's SHA-256 must equal its name. A missing file or a mismatch stops
  the run. The model file is not read against crop bytes, so every model item
  must name a `crop_sha256` in the human file, or it is ignored.

## Limits

- Model uncertainty is the model's own label. It is not calibrated accuracy.
- Human labels come from a single blinded pass unless a second annotator is
  recorded. Report inter-annotator agreement separately before quoting any
  figure.
- Crops are sampled by site hypothesis, not randomly from all editions. A
  rate describes this packet, not USGS maps in general.
- Map labels are not feature positions, and box matching measures agreement
  with the human box, not ground truth on the land.

## Tests

```
python3 -m unittest tests/test_evaluate_maps.py
```

The tests use generated crops in a temporary directory. They cover the IoU
threshold, one-to-one matching, denominators, null rates, rejected model output,
hash checks and paired adjudication. They use no real packet and no model.

## Not implemented

Collecting model predictions from the server is not part of this scorer. The
scorer reads saved readings only.
