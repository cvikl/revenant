import datetime
import glob
import hashlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from server import catalog, contract, geo, comparison

SEED = os.path.join(ROOT, "seed")
EVIDENCE = os.path.join(SEED, "provenance", "evidence")
RESULTS = os.path.join(SEED, "provenance", "readings")
COMPARISONS = os.path.join(SEED, "provenance", "comparisons")

COVERAGE_NOTES = {
    122286: "The lower third of this crop is blank (sheet boundary). A reading of this crop cannot support claims about the whole window.",
}

LOCATIONS = [
    {"id": "lone-mountain", "name": "Lone Mountain, San Francisco, CA", "short": "Lone Mountain, CA",
     "prefix": "lone-mountain", "center": [-122.449, 37.780], "ids": [40920, 40910, 35697, 35694]},
    {"id": "niles", "name": "Niles / Alameda Creek map area, Fremont, CA", "short": "Niles, CA",
     "prefix": "quarry-lakes", "center": [-121.976, 37.577], "ids": [34220, 34218, 34216, 34214]},
    {"id": "columbus", "name": "Northwest Columbus / Quarry Trails area, OH", "short": "Columbus, OH",
     "prefix": "quarry-trails", "center": [-83.073, 40.003], "ids": [122286, 122284, 122281]},
    {"id": "colma", "name": "Colma, CA", "short": "Colma, CA",
     "prefix": "colma", "center": [-122.456, 37.676], "ids": [35706, 35703, 35699]},
]


def load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def saved_readings():
    by_sha = {}
    for path in sorted(glob.glob(os.path.join(RESULTS, "*.json"))):
        rec = load_json(path)
        by_sha.setdefault(rec["image_sha256"], []).append(rec)
    return by_sha


def convert_reading(rec):
    if rec.get("status") == "ok":
        outcome = contract.interpret(rec.get("response_text"), rec.get("finish_reason"))
    else:
        outcome = contract.interpret(rec.get("response_text"), rec.get("finish_reason") or "ERROR")
    usage = rec.get("usage") or {}
    return dict(outcome, **{
        "origin": "saved",
        "model": rec["model"],
        "prompt_version": rec["prompt_version"],
        "read_utc": rec["started_utc"],
        "elapsed_seconds": rec.get("elapsed_seconds"),
        "finish_reason": rec.get("finish_reason"),
        "usage": {"prompt": usage.get("promptTokenCount"), "output": usage.get("candidatesTokenCount"),
                  "thoughts": usage.get("thoughtsTokenCount"), "total": usage.get("totalTokenCount")},
    })


def main():
    readings = saved_readings()
    os.makedirs(os.path.join(SEED, "crops"), exist_ok=True)
    out = {"generated_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "coordinate_note": "Centers are approximate exploration centers, not geocoded addresses.",
           "locations": []}
    for loc in LOCATIONS:
        cat = load_json(os.path.join(EVIDENCE, loc["prefix"] + "-catalog.json"))["result"]
        by_id = {f["attributes"]["OBJECTID"]: f["attributes"] for f in cat["features"]}
        editions = []
        for oid in loc["ids"]:
            rec = catalog.normalize_record(by_id[oid])
            meta = load_json(os.path.join(EVIDENCE, "%s-%d.json" % (loc["prefix"], oid)))
            src_png = os.path.join(SEED, "crops", "%s-%d.png" % (loc["prefix"], oid))
            with open(src_png, "rb") as fh:
                data = fh.read()
            sha = hashlib.sha256(data).hexdigest()
            if sha != meta["sha256"]:
                raise SystemExit("hash mismatch for %s" % src_png)
            fname = "%s-%d.png" % (loc["prefix"], oid)
            ext = {k: meta["response"]["extent"][k] for k in ("xmin", "ymin", "xmax", "ymax")}
            rec["crop"] = {
                "file": fname, "url": "/api/seed/crop/" + fname, "sha256": sha,
                "width": meta["response"]["width"], "height": meta["response"]["height"],
                "extent": ext, "corners": geo.corners_lonlat(ext),
            }
            rec["crop_sha256"] = sha
            catalog.annotate_coverage(rec, ext, *loc["center"])
            if oid in COVERAGE_NOTES:
                rec["coverage_note"] = COVERAGE_NOTES[oid]
            saved = readings.get(sha)
            rec["reading"] = convert_reading(saved[-1]) if saved else None
            if saved and len(saved) > 1:
                rec["reading"]["earlier_attempts"] = [
                    {"read_utc": r["started_utc"], "state": convert_reading(r)["state"]} for r in saved[:-1]]
            editions.append(rec)
        editions.sort(key=lambda e: (e["effective_year"], e["objectid"]))
        by_oid = {e["objectid"]: e for e in editions}
        case = {"lone-mountain": (40920, "d1", [35697, 35694]),
                "niles": (34220, "d2", [34216, 34214])}.get(loc["id"])
        reviews = []
        if case:
            early_id, detection_id, later_ids = case
            early = by_oid[early_id]
            detection = next(d for d in early["reading"]["detections"] if d["id"] == detection_id)
            paths = sorted(glob.glob(os.path.join(COMPARISONS, "*-%s-%d-%s.json" % (loc["id"], early_id, detection_id))))
            if paths:
                review = load_json(paths[-1])
                checks = review["checks"]
                for check in checks:
                    later = by_oid[check["objectid"]]
                    if check["earlier_sha256"] != early["crop_sha256"] or check["later_sha256"] != later["crop_sha256"]:
                        raise SystemExit("paired crop provenance mismatch")
                if review.get("earlier_detection") != detection:
                    raise SystemExit("paired reference detection changed")
                review["origin"] = "saved"
                review["summary"] = comparison.summarize(early, detection, checks)
                reviews.append(review)
        out["locations"].append({
            "id": loc["id"], "name": loc["name"], "short": loc["short"], "center": loc["center"],
            "center_note": "Approximate exploration center, not a geocoded address.",
            "editions": editions,
            "paired_reviews": reviews,
        })
    with open(os.path.join(SEED, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    for loc in out["locations"]:
        print(loc["id"], [(e["label"], (e["reading"] or {}).get("state")) for e in loc["editions"]])


if __name__ == "__main__":
    main()
