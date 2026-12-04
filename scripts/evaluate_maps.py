#!/usr/bin/env python3
"""Score blinded human annotations against saved, independent model readings.

Stdlib only. No network, no credentials, no model calls. Inputs are JSON files
documented in docs/evaluation.md. Output is one JSON report on stdout.

Usage:
  python3 scripts/evaluate_maps.py --human H.json --model M.json --crops-dir DIR \
      [--paired P.json]

Rules applied here:
- A feature is a match only if it has the same class and IoU >= 0.5 (IOU_THRESHOLD).
- Matching is one-to-one. Candidate pairs are sorted by IoU (descending), then by
  human and model index, and assigned greedily. Each box matches at most once.
- Human boxes are pixels with origin top-left. Model boxes are normalized 0..1
  with the same origin. Human boxes are converted using the crop width and height.
- Invalid model output is rejected and counted, never repaired. Invalid human
  input is a hard error.
- Human `unknown` items and model `unresolved` items are excluded from precision
  and recall denominators. They are reported as counts.
- Every crop is checked against its immutable SHA-256 name before scoring.
- A rate is emitted only when its denominator is greater than zero. With no
  reviewed, non-unknown human items, every rate is null.
"""
import argparse
import hashlib
import json
import math
import os
import sys

CLASSES = ("quarry_gravel_pit", "mine", "cemetery", "oil_gas_well")
UNCERTAINTY = ("low", "medium", "high")
MODEL_STATUSES = ("model_reading", "no_supported_detection", "unresolved")
IOU_THRESHOLD = 0.5
HEX = set("0123456789abcdef")


class InputError(ValueError):
    """Human or paired input is malformed. Scoring stops."""


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def is_sha(v):
    return isinstance(v, str) and len(v) == 64 and set(v) <= HEX


def iou(a, b):
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    if inter <= 0:
        return 0.0
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    return inter / (area_a + area_b - inter)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def check_crop(crops_dir, sha):
    """The crop file must exist under its own hash name and hash to that name."""
    path = os.path.join(crops_dir, sha + ".png")
    if not os.path.isfile(path):
        raise InputError("crop file missing for %s" % sha)
    if sha256_file(path) != sha:
        raise InputError("crop hash mismatch for %s" % sha)


def parse_human(item, idx):
    where = "human item %d" % idx
    if not is_sha(item.get("crop_sha256")):
        raise InputError(where + ": crop_sha256 must be 64 lowercase hex characters")
    w, h = item.get("width"), item.get("height")
    if not (isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0):
        raise InputError(where + ": width and height must be positive integers")
    if not isinstance(item.get("unknown"), bool):
        raise InputError(where + ": unknown must be true or false")
    if not isinstance(item.get("no_listed_class_present", False), bool):
        raise InputError(where + ": no_listed_class_present must be a boolean")
    boxes = []
    for j, b in enumerate(item.get("boxes") or []):
        if b.get("class") not in CLASSES:
            raise InputError("%s box %d: class not in schema" % (where, j))
        px = b.get("box")
        if not (isinstance(px, list) and len(px) == 4 and all(is_number(v) for v in px)):
            raise InputError("%s box %d: box must be four finite numbers" % (where, j))
        x0, y0, x1, y1 = px
        if not (0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h):
            raise InputError("%s box %d: pixel box outside crop or min >= max" % (where, j))
        boxes.append({"class": b["class"], "box": [x0 / w, y0 / h, x1 / w, y1 / h]})
    return {
        "annotation_id": item.get("annotation_id"),
        "sha": item["crop_sha256"],
        "unknown": item["unknown"],
        "negative": bool(item.get("no_listed_class_present", False)),
        "boxes": boxes,
    }


def valid_model_box(b):
    if not isinstance(b, dict) or b.get("class") not in CLASSES:
        return None
    box = b.get("box")
    if not (isinstance(box, list) and len(box) == 4 and all(is_number(v) for v in box)):
        return None
    x0, y0, x1, y1 = box
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        return None
    label = b.get("label_text")
    if label is not None and not isinstance(label, str):
        return None
    if b.get("uncertainty") not in UNCERTAINTY:
        return None
    return {"class": b["class"], "box": [float(v) for v in box]}


def parse_model(doc):
    """Returns (items by sha, rejected count). Invalid entries are dropped and counted."""
    items, rejected = {}, 0
    for idx, item in enumerate(doc.get("items") or []):
        sha = item.get("crop_sha256")
        status = item.get("status")
        if not is_sha(sha) or status not in MODEL_STATUSES:
            rejected += 1
            continue
        if sha in items:
            raise InputError("duplicate model item for crop %s" % sha)
        boxes, bad = [], False
        for b in item.get("boxes") or []:
            ok = valid_model_box(b)
            if ok is None:
                bad = True
                rejected += 1
            else:
                boxes.append(ok)
        if status == "no_supported_detection" and item.get("boxes"):
            # An empty result is the only valid "no supported detection" output.
            rejected += 1
            continue
        if status == "model_reading" and bad:
            # A reading with any rejected box is unresolved. It is not repaired by dropping the box.
            status = "unresolved"
        items[sha] = {"status": status, "boxes": boxes}
    return items, rejected


def match_crop(human_boxes, model_boxes):
    """One-to-one greedy match on same class and IoU >= threshold."""
    cands = []
    for hi, hb in enumerate(human_boxes):
        for mi, mb in enumerate(model_boxes):
            if hb["class"] != mb["class"]:
                continue
            v = iou(hb["box"], mb["box"])
            if v >= IOU_THRESHOLD:
                cands.append((-v, hi, mi))
    cands.sort()
    used_h, used_m, pairs = set(), set(), []
    for negv, hi, mi in cands:
        if hi in used_h or mi in used_m:
            continue
        used_h.add(hi)
        used_m.add(mi)
        pairs.append((hi, mi, -negv))
    return pairs


def ratio(num, den):
    return round(num / den, 4) if den > 0 else None


def score_boxes(humans, models):
    per = {c: {"tp": 0, "fp": 0, "fn": 0} for c in CLASSES}
    for sha, h in humans.items():
        m = models.get(sha)
        if m is None or m["status"] == "unresolved":
            continue
        pairs = match_crop(h["boxes"], m["boxes"])
        matched_h = {p[0] for p in pairs}
        matched_m = {p[1] for p in pairs}
        for hi, mi, _ in pairs:
            per[h["boxes"][hi]["class"]]["tp"] += 1
        for mi, mb in enumerate(m["boxes"]):
            if mi not in matched_m:
                per[mb["class"]]["fp"] += 1
        for hi, hb in enumerate(h["boxes"]):
            if hi not in matched_h:
                per[hb["class"]]["fn"] += 1
    out = {}
    for c, v in per.items():
        out[c] = {
            "tp": v["tp"], "fp": v["fp"], "fn": v["fn"],
            "precision": ratio(v["tp"], v["tp"] + v["fp"]),
            "precision_denominator": v["tp"] + v["fp"],
            "recall": ratio(v["tp"], v["tp"] + v["fn"]),
            "recall_denominator": v["tp"] + v["fn"],
        }
    return out


def score_paired(doc):
    """Each pair is one earlier feature with one model flag and one separate human adjudication."""
    items = doc.get("items") or []
    flags = adjudicated = false_flags = unresolved = 0
    refs = []
    for idx, it in enumerate(items):
        if not isinstance(it.get("reference_annotation_id"), str) or not it["reference_annotation_id"]:
            raise InputError("paired item %d: reference_annotation_id required" % idx)
        if not isinstance(it.get("adjudicator"), str) or not it["adjudicator"]:
            raise InputError("paired item %d: adjudicator required" % idx)
        if it.get("adjudication") not in ("confirmed", "not_confirmed", "unresolved"):
            raise InputError("paired item %d: adjudication must be confirmed, not_confirmed or unresolved" % idx)
        if not isinstance(it.get("model_flag"), bool):
            raise InputError("paired item %d: model_flag must be boolean" % idx)
        if not it["model_flag"] or it.get("model_status") != "model_reading":
            continue
        flags += 1
        refs.append(it["reference_annotation_id"])
        if it["adjudication"] == "unresolved":
            unresolved += 1
        else:
            adjudicated += 1
            if it["adjudication"] == "not_confirmed":
                false_flags += 1
    return {
        "scope": "one earlier feature per pair; same-class features in a crop are not scored",
        "model_flags": flags,
        "adjudicated_flags": adjudicated,
        "unresolved_flags": unresolved,
        "false_flags": false_flags,
        "false_flag_rate": ratio(false_flags, adjudicated),
        "false_flag_rate_denominator": adjudicated,
        "reference_annotation_ids": refs,
    }


def evaluate(human_doc, model_doc, crops_dir, paired_doc=None):
    if not isinstance(human_doc.get("items"), list):
        raise InputError("human file needs an items list")
    humans, seen = {}, set()
    for idx, raw in enumerate(human_doc["items"]):
        h = parse_human(raw, idx)
        if h["sha"] in seen:
            raise InputError("duplicate human item for crop %s" % h["sha"])
        if h["unknown"] and h["boxes"]:
            raise InputError("human item %d: unknown items cannot carry boxes" % idx)
        if not h["unknown"] and not h["boxes"] and not h["negative"]:
            raise InputError("human item %d: needs boxes or no_listed_class_present" % idx)
        seen.add(h["sha"])
        check_crop(crops_dir, h["sha"])
        humans[h["sha"]] = h

    models, rejected = parse_model(model_doc)
    reviewed = {s: h for s, h in humans.items() if not h["unknown"]}
    scored = {s: h for s, h in reviewed.items() if s in models}
    scored_models = {s: models[s] for s in scored}
    unresolved_model = sum(1 for s in scored if scored_models[s]["status"] == "unresolved")
    unscored = {s: m for s, m in scored_models.items() if m["status"] != "unresolved"}

    detection_slice = [s for s in unscored if scored[s]["boxes"]]
    negative_slice = [s for s in unscored if scored[s]["negative"]]
    has_labels = len(reviewed) > 0

    report = {
        "iou_threshold": IOU_THRESHOLD,
        "matching": "one-to-one greedy by IoU, same class only",
        "model": {"name": model_doc.get("model"), "prompt_version": model_doc.get("prompt_version")},
        "counts": {
            "human_items": len(humans),
            "human_unknown": len(humans) - len(reviewed),
            "human_reviewed": len(reviewed),
            "model_items": len(models),
            "model_rejected_entries": rejected,
            "paired_human_and_model": len(scored),
            "human_without_model": len(reviewed) - len(scored),
            "model_unresolved": unresolved_model,
            "scored_crops": len(unscored),
            "hash_checked": len(humans),
        },
        "slices": {
            "detection_slice_crops_with_human_boxes": len(detection_slice),
            "negative_slice_crops_marked_no_listed_class": len(negative_slice),
            "unknown_human_crops_excluded": len(humans) - len(reviewed),
        },
        "per_class": None,
        "paired_flags": None,
    }
    if not has_labels:
        report["note"] = "no reviewed non-unknown human labels; no numbers reported"
    else:
        report["per_class"] = score_boxes(
            {s: scored[s] for s in unscored}, unscored)
        if not unscored:
            report["note"] = "no scored crops after excluding unknown and unresolved items"
    if paired_doc is not None:
        report["paired_flags"] = score_paired(paired_doc) if has_labels else {
            "note": "no reviewed non-unknown human labels; no numbers reported"}
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--human", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--crops-dir", required=True, help="directory of <sha256>.png crops")
    ap.add_argument("--paired", default=None)
    args = ap.parse_args(argv)
    try:
        report = evaluate(load_json(args.human), load_json(args.model), args.crops_dir,
                          load_json(args.paired) if args.paired else None)
    except (InputError, KeyError, TypeError, OSError, ValueError) as e:
        print("error: %s" % e, file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
