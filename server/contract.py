import json
import math

CLASSES = ("quarry_gravel_pit", "mine", "cemetery", "oil_gas_well")
UNCERTAINTY = ("low", "medium", "high")
STATES = ("model_reading", "no_supported_detection", "unresolved")
MAX_LABEL = 120
MAX_REASON = 300
MAX_DETECTIONS = 40


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def check_detection(item):
    if not isinstance(item, dict):
        return "not an object"
    if item.get("class") not in CLASSES:
        return "class not allowed"
    box = item.get("box")
    if not (isinstance(box, list) and len(box) == 4 and all(_is_number(v) for v in box)):
        return "box malformed"
    if not all(0 <= v <= 1 for v in box):
        return "box outside 0..1"
    if box[0] >= box[2] or box[1] >= box[3]:
        return "box inverted or empty"
    if "label" not in item:
        return "label missing"
    label = item.get("label")
    if label is not None and (not isinstance(label, str) or not label.strip() or len(label) > MAX_LABEL):
        return "label invalid"
    if item.get("uncertainty") not in UNCERTAINTY:
        return "uncertainty invalid"
    reason = item.get("uncertainty_reason", "")
    if reason is not None and not isinstance(reason, str):
        return "uncertainty_reason not a string"
    return None


def clean_detection(item, index):
    return {
        "id": "d%d" % (index + 1),
        "class": item["class"],
        "label": item.get("label"),
        "box": [float(v) for v in item["box"]],
        "uncertainty": item["uncertainty"],
        "uncertainty_reason": (item.get("uncertainty_reason") or "")[:MAX_REASON],
    }


def validate_model_output(parsed):
    items = parsed.get("detections") if isinstance(parsed, dict) else None
    if not isinstance(items, list):
        return [], [{"reason": "no detections list"}]
    good, bad = [], []
    for it in items[:MAX_DETECTIONS]:
        try:
            reason = check_detection(it)
            cleaned = None if reason else clean_detection(it, len(good))
        except Exception:
            reason, cleaned = "item could not be processed", None
        if reason:
            bad.append({"reason": reason})
        else:
            good.append(cleaned)
    if len(items) > MAX_DETECTIONS:
        bad.append({"reason": "more than %d items, remainder dropped" % MAX_DETECTIONS})
    return good, bad


def interpret(response_text, finish_reason):
    if finish_reason != "STOP":
        return {"state": "unresolved", "detections": [], "rejected": [],
                "unresolved_reason": "model did not finish normally (finish reason %s)" % finish_reason}
    try:
        parsed = json.loads(response_text)
    except (TypeError, ValueError):
        return {"state": "unresolved", "detections": [], "rejected": [],
                "unresolved_reason": "model output was not valid JSON"}
    detections, rejected = validate_model_output(parsed)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("detections"), list):
        return {"state": "unresolved", "detections": [], "rejected": rejected,
                "unresolved_reason": "model output had no detections list"}
    if detections:
        return {"state": "model_reading", "detections": detections, "rejected": rejected,
                "unresolved_reason": None}
    if rejected:
        return {"state": "unresolved", "detections": [], "rejected": rejected,
                "unresolved_reason": "every reported item failed validation"}
    return {"state": "no_supported_detection", "detections": [], "rejected": [],
            "unresolved_reason": None}


COMPARE_STATUS = ("depicted", "not_detected", "unresolved")
MAX_TEXT = 600


def _text(v, limit):
    return isinstance(v, str) and 0 < len(v.strip()) and len(v) <= limit


def validate_compare_output(parsed):
    if not isinstance(parsed, dict):
        return None, "output is not an object"
    status = parsed.get("status")
    if status not in COMPARE_STATUS:
        return None, "status invalid"
    if not _text(parsed.get("explanation"), MAX_TEXT):
        return None, "explanation invalid"
    if not _text(parsed.get("limitation"), MAX_TEXT):
        return None, "limitation invalid"
    label = parsed.get("later_label")
    if label is not None and not _text(label, MAX_LABEL):
        return None, "later_label invalid"
    box = parsed.get("later_box")
    if box is not None:
        if not (isinstance(box, list) and len(box) == 4 and all(_is_number(v) for v in box)):
            return None, "later_box malformed"
        if not all(0 <= v <= 1 for v in box) or box[0] >= box[2] or box[1] >= box[3]:
            return None, "later_box out of range"
        box = [float(v) for v in box]
    if status == "depicted" and box is None:
        return None, "depicted needs later_box"
    if status != "depicted" and (box is not None or label is not None):
        return None, "later_box and later_label only allowed when depicted"
    return {"status": status, "later_label": label, "later_box": box,
            "explanation": parsed["explanation"].strip(), "limitation": parsed["limitation"].strip()}, None


def interpret_compare(response_text, finish_reason):
    if finish_reason != "STOP":
        return unresolved_check("model did not finish normally (finish reason %s)" % finish_reason)
    try:
        parsed = json.loads(response_text)
    except (TypeError, ValueError):
        return unresolved_check("model output was not valid JSON")
    try:
        out, reason = validate_compare_output(parsed)
    except Exception:
        out, reason = None, "output could not be processed"
    if out is None:
        return unresolved_check("model output failed validation: %s" % reason)
    return out


def unresolved_check(reason):
    return {"status": "unresolved", "later_label": None, "later_box": None,
            "explanation": reason, "limitation": "unresolved"}


def error_reading(reason):
    return {"state": "unresolved", "detections": [], "rejected": [], "unresolved_reason": reason}


def _usable(edition):
    reading = edition.get("reading") or {}
    return not edition.get("coverage_note") and bool(edition.get("crop_sha256")) and reading.get("state") in ("model_reading", "no_supported_detection")


def paired_review_eligibility(earlier, later):
    reading = earlier.get("reading") or {}
    if reading.get("state") != "model_reading":
        return {"eligible": False, "reason": "earlier edition has no supported model reading"}
    seen_scans = {earlier.get("scan_id")}
    seen_hashes = {earlier.get("crop_sha256")}
    seen_dates = {earlier.get("effective_year")}
    distinct = []
    for ed in later:
        if not _usable(ed):
            continue
        if ed.get("effective_year") is None or earlier.get("effective_year") is None:
            continue
        if ed["effective_year"] <= earlier["effective_year"]:
            continue
        if ed.get("scan_id") in seen_scans or ed.get("crop_sha256") in seen_hashes:
            continue
        if ed["effective_year"] in seen_dates:
            continue
        seen_scans.add(ed.get("scan_id"))
        seen_hashes.add(ed.get("crop_sha256"))
        seen_dates.add(ed["effective_year"])
        distinct.append(ed)
    if len(distinct) < 2:
        return {"eligible": False, "reason": "needs two distinct later usable editions, found %d" % len(distinct)}
    return {"eligible": True, "reason": "eligible for paired review only; no disappearance is claimed"}
