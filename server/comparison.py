"""Conservative aggregation of explicit paired map readings, never physical absence."""


def summarize(earlier, detection, checks):
    if detection.get("uncertainty") != "low" or earlier.get("coverage_note"):
        return {"state": "unresolved", "negative_editions": 0,
                "reason": "Earlier evidence must be clear and the crop usable."}
    if any(c.get("status") == "unresolved" or c.get("finish_reason") != "STOP" for c in checks):
        return {"state": "unresolved", "negative_editions": 0,
                "reason": "A paired review is unresolved. It cannot count as a non-detection."}
    seen_dates = {earlier.get("effective_year")}
    seen_scans = {earlier.get("scan_id")}
    seen_hashes = {earlier.get("crop_sha256")}
    usable = []
    for check in checks:
        year, scan, sha = (check.get(k) for k in ("effective_year", "scan_id", "later_sha256"))
        if (check.get("earlier_sha256") != earlier.get("crop_sha256")
                or not year or year <= (earlier.get("effective_year") or 9999)
                or not scan or not sha or check.get("coverage_note")
                or check.get("finish_reason") != "STOP"
                or check.get("status") not in ("depicted", "not_detected")
                or year in seen_dates or scan in seen_scans or sha in seen_hashes):
            continue
        seen_dates.add(year)
        seen_scans.add(scan)
        seen_hashes.add(sha)
        usable.append(check)
    usable.sort(key=lambda c: c["effective_year"])
    last_depicted = max((c["effective_year"] for c in usable if c["status"] == "depicted"), default=0)
    negatives = [c for c in usable if c["status"] == "not_detected" and c["effective_year"] > last_depicted]
    if len(negatives) >= 2:
        return {"state": "candidate_vanished", "negative_editions": len(negatives),
                "reason": "Not depicted in two distinct later map editions after the last positive review. A map-change candidate, not proof of physical disappearance."}
    if usable and usable[-1]["status"] == "depicted":
        return {"state": "still_depicted", "negative_editions": len(negatives),
                "reason": "The latest paired review still depicts this feature."}
    return {"state": "insufficient_evidence", "negative_editions": len(negatives),
            "reason": "Fewer than two distinct later non-detections. Do not flag as vanished."}
