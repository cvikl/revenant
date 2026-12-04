import hashlib
import json
import math
import os
import unittest

from server import catalog, contract, geo

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def fixture():
    with open(os.path.join(HERE, "fixtures", "catalog-sample.json"), encoding="utf-8") as fh:
        return json.load(fh)


def manifest():
    with open(os.path.join(ROOT, "seed", "manifest.json"), encoding="utf-8") as fh:
        return json.load(fh)


class GeoTests(unittest.TestCase):
    def test_mercator_round_trip(self):
        for lon, lat in [(-121.976, 37.577), (-83.073, 40.003), (-122.456, 37.676)]:
            x, y = geo.lonlat_to_mercator(lon, lat)
            lon2, lat2 = geo.mercator_to_lonlat(x, y)
            self.assertAlmostEqual(lon, lon2, places=9)
            self.assertAlmostEqual(lat, lat2, places=9)

    def test_pixel_world_round_trip_on_real_extent(self):
        ext = {"xmin": -13579991.730436832, "ymin": 4518577.172578425,
               "xmax": -13576620.687563842, "ymax": 4521105.454733167}
        for px, py in [(0, 0), (1600, 1200), (800, 600), (123.5, 987.25)]:
            x, y = geo.pixel_to_world(px, py, ext, 1600, 1200)
            qx, qy = geo.world_to_pixel(x, y, ext, 1600, 1200)
            self.assertAlmostEqual(px, qx, places=6)
            self.assertAlmostEqual(py, qy, places=6)

    def test_latitude_orientation(self):
        ext = {"xmin": 0.0, "ymin": 0.0, "xmax": 100.0, "ymax": 100.0}
        _, y_top = geo.pixel_to_world(0, 0, ext, 10, 10)
        _, y_bottom = geo.pixel_to_world(0, 10, ext, 10, 10)
        self.assertGreater(y_top, y_bottom)

    def test_corner_order_is_tl_tr_br_bl(self):
        c = geo.corners_lonlat({"xmin": -13579991.7, "ymin": 4518577.1, "xmax": -13576620.6, "ymax": 4521105.4})
        tl, tr, br, bl = c
        self.assertLess(tl[0], tr[0])
        self.assertGreater(tl[1], bl[1])
        self.assertEqual(tl[0], bl[0])
        self.assertEqual(tr[1], tl[1])
        self.assertEqual(br[0], tr[0])

    def test_coordinate_validation(self):
        self.assertTrue(geo.valid_lonlat(-121.9, 37.5))
        for bad in [(0, 0), (-121.9, 90), (float("nan"), 37), (True, 37), ("a", 1), (-121.9, None)]:
            self.assertFalse(geo.valid_lonlat(*bad))

    def test_extent_validation(self):
        self.assertFalse(geo.valid_extent({"xmin": 1, "ymin": 0, "xmax": 0, "ymax": 1}))
        self.assertFalse(geo.valid_extent({"xmin": 0}))
        self.assertFalse(geo.valid_extent(None))

    def test_haversine_known_distance(self):
        d = geo.haversine_m(-122.0, 37.0, -122.0, 38.0)
        self.assertAlmostEqual(d, 111195, delta=200)


class ContractTests(unittest.TestCase):
    def good(self, **over):
        d = {"class": "quarry_gravel_pit", "label": "Gravel Pits", "box": [0.1, 0.1, 0.2, 0.2],
             "uncertainty": "low", "uncertainty_reason": "clear"}
        d.update(over)
        return d

    def read(self, items, finish="STOP"):
        return contract.interpret(json.dumps({"detections": items}), finish)

    def test_valid_detection_becomes_model_reading(self):
        r = self.read([self.good()])
        self.assertEqual(r["state"], "model_reading")
        self.assertEqual(r["detections"][0]["id"], "d1")

    def test_invalid_items_cannot_become_supported(self):
        bad = [
            self.good(box=[0.5, 0.1, 0.2, 0.2]),
            self.good(box=[0.1, 0.1, 1.2, 0.2]),
            self.good(box=[0.1, 0.1, 0.2]),
            self.good(box=[0.1, 0.1, float("nan"), 0.2]),
            self.good(box=[True, 0.1, 0.2, 0.2]),
            self.good(**{"class": "landfill"}),
            self.good(uncertainty="certain"),
            self.good(label=""),
            self.good(label=12),
            "text",
            None,
        ]
        for item in bad:
            r = self.read([item])
            self.assertNotEqual(r["state"], "model_reading", item)
            self.assertEqual(r["detections"], [])

    def test_partial_validity_keeps_valid_and_records_rejection(self):
        r = self.read([self.good(), self.good(box=[0.9, 0.9, 0.1, 0.1])])
        self.assertEqual(r["state"], "model_reading")
        self.assertEqual(len(r["detections"]), 1)
        self.assertEqual(len(r["rejected"]), 1)

    def test_empty_result_is_not_a_safe_or_absent_claim(self):
        r = self.read([])
        self.assertEqual(r["state"], "no_supported_detection")
        self.assertNotIn("absent", json.dumps(r).lower())

    def test_truncated_or_blocked_output_is_unresolved(self):
        for finish in ("MAX_TOKENS", "SAFETY", None, "ERROR"):
            r = self.read([self.good()], finish)
            self.assertEqual(r["state"], "unresolved")
            self.assertEqual(r["detections"], [])

    def test_malformed_json_is_unresolved(self):
        for text in ("{", "", None, "[]", '{"detections": "x"}', '{"other": []}'):
            r = contract.interpret(text, "STOP")
            self.assertEqual(r["state"], "unresolved", text)

    def test_states_never_include_vanished(self):
        self.assertNotIn("vanished", " ".join(contract.STATES).lower())
        self.assertNotIn("disappear", " ".join(contract.STATES).lower())

    def test_detection_cap(self):
        r = self.read([self.good() for _ in range(contract.MAX_DETECTIONS + 5)])
        self.assertEqual(len(r["detections"]), contract.MAX_DETECTIONS)
        self.assertTrue(r["rejected"])


def ed(oid, scan, year, sha, state="model_reading"):
    return {"objectid": oid, "scan_id": scan, "effective_year": year, "crop_sha256": sha,
            "reading": {"state": state}}


class TransitionRuleTests(unittest.TestCase):
    def test_two_distinct_later_editions_qualify_for_review_only(self):
        r = contract.paired_review_eligibility(
            ed(1, 10, 1953, "a"), [ed(2, 11, 1973, "b", "no_supported_detection"), ed(3, 12, 1980, "c", "no_supported_detection")])
        self.assertTrue(r["eligible"])
        self.assertIn("no disappearance", r["reason"])

    def test_duplicate_scan_does_not_count_twice(self):
        r = contract.paired_review_eligibility(
            ed(1, 10, 1953, "a"), [ed(2, 11, 1973, "b"), ed(3, 11, 1980, "c")])
        self.assertFalse(r["eligible"])

    def test_identical_pixels_do_not_count_twice(self):
        r = contract.paired_review_eligibility(
            ed(1, 10, 1953, "a"), [ed(2, 11, 1973, "b"), ed(3, 12, 1980, "b")])
        self.assertFalse(r["eligible"])

    def test_same_effective_date_does_not_count_twice(self):
        r = contract.paired_review_eligibility(
            ed(1, 10, 1953, "a"), [ed(2, 11, 1973, "b"), ed(3, 12, 1973, "c")])
        self.assertFalse(r["eligible"])

    def test_copy_of_earlier_edition_does_not_count(self):
        r = contract.paired_review_eligibility(
            ed(1, 10, 1953, "a"), [ed(2, 10, 1973, "x"), ed(3, 12, 1980, "a")])
        self.assertFalse(r["eligible"])

    def test_earlier_or_equal_dates_do_not_count(self):
        r = contract.paired_review_eligibility(
            ed(1, 10, 1961, "a"), [ed(2, 11, 1953, "b"), ed(3, 12, 1961, "c")])
        self.assertFalse(r["eligible"])

    def test_unresolved_or_missing_crop_is_not_usable(self):
        r = contract.paired_review_eligibility(
            ed(1, 10, 1953, "a"), [ed(2, 11, 1973, "b", "unresolved"), ed(3, 12, 1980, None)])
        self.assertFalse(r["eligible"])

    def test_earlier_without_supported_reading_is_ineligible(self):
        r = contract.paired_review_eligibility(
            ed(1, 10, 1953, "a", "no_supported_detection"), [ed(2, 11, 1973, "b"), ed(3, 12, 1980, "c")])
        self.assertFalse(r["eligible"])

    def test_order_of_later_editions_is_irrelevant(self):
        later = [ed(2, 11, 1973, "b"), ed(3, 12, 1980, "c")]
        a = contract.paired_review_eligibility(ed(1, 10, 1953, "a"), later)
        b = contract.paired_review_eligibility(ed(1, 10, 1953, "a"), list(reversed(later)))
        self.assertEqual(a, b)


class CatalogTests(unittest.TestCase):
    def records(self, name):
        return [catalog.normalize_record(f["attributes"]) for f in fixture()[name]]

    def test_niles_revision_labels(self):
        by_id = {r["objectid"]: r for r in self.records("quarry-lakes") if r}
        self.assertEqual(by_id[34220]["label"], "1953 base")
        self.assertEqual(by_id[34218]["label"], "1961 base")
        self.assertEqual(by_id[34216]["label"], "1961 base \u00b7 1973 photorevision")
        self.assertEqual(by_id[34214]["label"], "1961 base \u00b7 1980 photorevision")
        self.assertEqual(by_id[34214]["effective_year"], 1980)
        self.assertEqual(by_id[34214]["base_year"], 1961)

    def test_source_url_only_from_trusted_host(self):
        for r in self.records("quarry-lakes"):
            if r and r["source_url"]:
                self.assertTrue(r["source_url"].startswith("https://" + catalog.SOURCE_HOST + "/"))
        rec = catalog.normalize_record({"OBJECTID": 1, "Category": 1, "Map_Scale": 24000, "Date_On_Map": 1950,
                                        "DownloadG": "https://evil.example/x.tif"})
        self.assertIsNone(rec["source_url"])
        rec = catalog.normalize_record({"OBJECTID": 1, "Category": 1, "Map_Scale": 24000, "Date_On_Map": 1950,
                                        "DownloadG": "http://prd-tnm.s3.amazonaws.com/x.tif"})
        self.assertIsNone(rec["source_url"])

    def test_category_and_scale_filters(self):
        base = {"OBJECTID": 5, "Date_On_Map": 1950}
        self.assertIsNone(catalog.normalize_record(dict(base, Category=2, Map_Scale=24000)))
        self.assertIsNone(catalog.normalize_record(dict(base, Category=1, Map_Scale=100000)))
        self.assertIsNotNone(catalog.normalize_record(dict(base, Category=1, Map_Scale=62500)))
        self.assertIsNone(catalog.normalize_record(dict(base, Category=1, Map_Scale="24000")))
        self.assertIsNone(catalog.normalize_record({"Category": 1, "Map_Scale": 24000}))

    def test_dedupe_and_ordering_on_real_catalog(self):
        raw = [r for r in self.records("quarry-lakes") if r]
        unique = catalog.dedupe(raw)
        self.assertLessEqual(len(unique), len(raw))
        keys = [(r["map_name"], r["scale"], r["base_year"], r["effective_year"]) for r in unique]
        self.assertEqual(len(keys), len(set(keys)))
        ordered, undated = catalog.order_editions(unique)
        years = [r["effective_year"] for r in ordered]
        self.assertEqual(years, sorted(years))
        self.assertEqual(undated, [])

    def test_dedupe_keeps_lowest_objectid_deterministically(self):
        a = {"objectid": 9, "map_name": "X", "scale": 24000, "base_year": 1960, "effective_year": 1960}
        b = dict(a, objectid=3)
        self.assertEqual(catalog.dedupe([a, b])[0]["objectid"], 3)
        self.assertEqual(catalog.dedupe([b, a])[0]["objectid"], 3)

    def test_colma_null_year_uses_date_on_map(self):
        recs = [r for r in self.records("colma") if r]
        self.assertTrue(any(r["base_year"] == 1956 for r in recs))
        self.assertTrue(all(r["date_status"] == "ok" for r in recs if r["base_year"]))

    def test_undated_record_is_flagged_not_dropped(self):
        rec = catalog.normalize_record({"OBJECTID": 7, "Category": 1, "Map_Scale": 24000})
        self.assertEqual(rec["date_status"], "unresolved")
        ordered, undated = catalog.order_editions([rec])
        self.assertEqual(ordered, [])
        self.assertEqual(len(undated), 1)

    def test_coverage_with_injected_fetch_and_query_shape(self):
        seen = []

        def fake(url):
            seen.append(url)
            return {"features": fixture()["quarry-lakes"]}

        out = catalog.coverage(-121.976, 37.577, fake)
        self.assertIn("Category%3D1+AND+Map_Scale%3C%3D62500", seen[0])
        self.assertTrue(seen[0].startswith(catalog.SERVICE))
        self.assertEqual(out["raw_count"], 17)
        self.assertEqual(out["duplicates_removed"] + len(out["editions"]) + len(out["undated"]), 17)

    def test_coverage_rejects_bad_coordinates_and_bad_provider_data(self):
        with self.assertRaises(ValueError):
            catalog.coverage(0, 0, lambda u: {})
        with self.assertRaises(catalog.SourceError):
            catalog.coverage(-121.9, 37.5, lambda u: {"nothing": 1})

    def test_url_host_allowlist(self):
        for url in ["http://historical1.arcgis.com/x", "https://evil.example/x", "https://historical1.arcgis.com.evil.example/x", "file:///etc/passwd"]:
            with self.assertRaises(catalog.SourceError):
                catalog.fetch_bytes(url, 10)

    def test_export_rejects_untrusted_href_and_bad_extent(self):
        good_ext = {"xmin": 0, "ymin": 0, "xmax": 1, "ymax": 1}

        def run(payload, png=b"\x89PNG\r\n\x1a\nxx"):
            return catalog.export_crop(5, -121.9, 37.5, 0.012, 1600, lambda u: payload, lambda u, m: png)

        ok = {"href": "https://historical1.arcgis.com/a.png", "width": 1600, "height": 1200, "extent": good_ext}
        self.assertEqual(run(ok)["sha256"], hashlib.sha256(b"\x89PNG\r\n\x1a\nxx").hexdigest())
        with self.assertRaises(catalog.SourceError):
            run(dict(ok, href="https://evil.example/a.png"))
        with self.assertRaises(catalog.SourceError):
            run(dict(ok, extent={"xmin": 1, "ymin": 0, "xmax": 0, "ymax": 1}))
        with self.assertRaises(catalog.SourceError):
            run(dict(ok, width=800))
        with self.assertRaises(catalog.SourceError):
            run(ok, png=b"GIF89a")

    def test_export_locks_exact_raster_id(self):
        urls = []

        def fake(url):
            urls.append(url)
            return {"href": "https://historical1.arcgis.com/a.png", "width": 1600, "height": 1200,
                    "extent": {"xmin": 0, "ymin": 0, "xmax": 1, "ymax": 1}}

        catalog.export_crop(34214, -121.976, 37.577, 0.012, 1600, fake, lambda u, m: b"\x89PNG\r\n\x1a\n")
        self.assertIn("esriMosaicLockRaster", urllib_unquote(urls[0]))
        self.assertIn("[34214]", urllib_unquote(urls[0]))


def urllib_unquote(s):
    import urllib.parse
    return urllib.parse.unquote_plus(s)


class SeedManifestTests(unittest.TestCase):
    def test_every_crop_hash_matches_file_and_corners_match_extent(self):
        m = manifest()
        self.assertEqual({l["id"] for l in m["locations"]}, {"niles", "columbus", "colma", "lone-mountain"})
        for loc in m["locations"]:
            self.assertIn("approximate", loc["center_note"].lower())
            for e in loc["editions"]:
                c = e["crop"]
                with open(os.path.join(ROOT, "seed", "crops", c["file"]), "rb") as fh:
                    self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), c["sha256"])
                self.assertEqual(e["crop_sha256"], c["sha256"])
                for got, want in zip(c["corners"], geo.corners_lonlat(c["extent"])):
                    self.assertAlmostEqual(got[0], want[0], places=9)
                    self.assertAlmostEqual(got[1], want[1], places=9)

    def test_niles_editions_are_the_four_expected_distinct_scans(self):
        loc = next(l for l in manifest()["locations"] if l["id"] == "niles")
        self.assertEqual([e["label"] for e in loc["editions"]], [
            "1953 base", "1961 base", "1961 base \u00b7 1973 photorevision", "1961 base \u00b7 1980 photorevision"])
        self.assertEqual(len({e["scan_id"] for e in loc["editions"]}), 4)
        self.assertEqual(len({e["crop"]["sha256"] for e in loc["editions"]}), 4)

    def test_saved_readings_obey_the_contract_and_carry_provenance(self):
        for loc in manifest()["locations"]:
            for e in loc["editions"]:
                r = e.get("reading")
                if r is None:
                    continue
                self.assertEqual(r["origin"], "saved")
                self.assertTrue(r["read_utc"] and r["model"] and r["prompt_version"])
                self.assertIn(r["state"], contract.STATES)
                for d in r["detections"]:
                    self.assertIsNone(contract.check_detection(d), d)

    def test_candidate_state_requires_two_distinct_later_negatives(self):
        for loc in manifest()["locations"]:
            eds = {e["objectid"]: e for e in loc["editions"]}
            for p in loc.get("paired_reviews", []):
                earlier = eds[p["earlier_objectid"]]
                neg = {(c["scan_id"], c["later_sha256"], c["effective_year"]) for c in p["checks"]
                       if c["status"] == "not_detected" and c["effective_year"] > earlier["effective_year"]}
                flagged = p["summary"]["state"] == "candidate_vanished"
                if flagged:
                    self.assertGreaterEqual(len(neg), 2)
                    self.assertTrue(all(c["status"] == "not_detected" for c in p["checks"]))
                if len(neg) < 2 or any(c["status"] != "not_detected" for c in p["checks"]):
                    self.assertFalse(flagged)

    def test_manifest_has_no_local_paths_or_secrets(self):
        text = json.dumps(manifest())
        for needle in ["/home/", "internal/", "AIza", ".env", "x-goog-api-key"]:
            self.assertNotIn(needle, text)

    def test_every_detection_box_is_inside_its_crop(self):
        for loc in manifest()["locations"]:
            for e in loc["editions"]:
                for d in (e.get("reading") or {}).get("detections", []):
                    self.assertTrue(all(0 <= v <= 1 for v in d["box"]))
                    self.assertTrue(math.isfinite(sum(d["box"])))


if __name__ == "__main__":
    unittest.main()
