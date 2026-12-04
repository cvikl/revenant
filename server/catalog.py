import datetime
import hashlib
import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request

from . import geo

SERVICE = "https://historical1.arcgis.com/arcgis/rest/services/USGS_Historical_Topographic_Maps/ImageServer"
CENSUS = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
ALLOWED_HOSTS = {"historical1.arcgis.com", "geocoding.geo.census.gov"}
SOURCE_HOST = "prd-tnm.s3.amazonaws.com"
MAX_SCALE = 62500
TIMEOUT = 25
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_PNG_BYTES = 12 * 1024 * 1024
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
OUT_FIELDS = ",".join([
    "OBJECTID", "Category", "Map_Scale", "Map_Name", "State", "Scan_Id", "Year", "Date_On_Map",
    "DateCurrent", "Photo_Revision", "Photo_Revision_Year", "Imprint_Year", "Citation", "DownloadG",
    "N_Lat", "S_Lat", "W_Long", "E_Long", "Scan_File_Name",
])


class SourceError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SourceError("unexpected redirect from provider")


_OPENER = urllib.request.build_opener(_NoRedirect)


def _check_url(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
        raise SourceError("host not allowed")
    return url


def fetch_bytes(url, max_bytes):
    _check_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": "revenant/0.1 (local research app)"})
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as resp:
            data = resp.read(max_bytes + 1)
    except SourceError:
        raise
    except urllib.error.HTTPError as e:
        raise SourceError("provider returned HTTP %d" % e.code)
    except (urllib.error.URLError, TimeoutError, OSError):
        raise SourceError("provider unreachable or timed out")
    if len(data) > max_bytes:
        raise SourceError("provider response too large")
    return data


def fetch_json(url):
    data = fetch_bytes(url, MAX_JSON_BYTES)
    try:
        parsed = json.loads(data.decode("utf-8"))
    except ValueError:
        raise SourceError("provider returned invalid JSON")
    if isinstance(parsed, dict) and "error" in parsed:
        raise SourceError("provider reported an error")
    return parsed


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def normalize_record(attrs):
    oid = _int(attrs.get("OBJECTID"))
    scale = attrs.get("Map_Scale")
    if oid is None or not isinstance(scale, (int, float)):
        return None
    if attrs.get("Category") != 1 or scale > MAX_SCALE:
        return None
    base = _int(attrs.get("Year")) or _int(attrs.get("Date_On_Map"))
    revision = _int(attrs.get("Photo_Revision_Year")) or _int(attrs.get("Photo_Revision"))
    current = _int(attrs.get("DateCurrent"))
    effective = revision or current or base
    if base is None or effective is None:
        date_status = "unresolved"
    else:
        date_status = "ok"
    if revision and base and revision != base:
        label = "%d base \u00b7 %d photorevision" % (base, revision)
    elif base:
        label = "%d base" % base
        if current and current != base:
            label += " · %d content date" % current
    else:
        label = "date unresolved"
    source_url = attrs.get("DownloadG")
    if not (isinstance(source_url, str) and urllib.parse.urlsplit(source_url).hostname == SOURCE_HOST
            and source_url.startswith("https://")):
        source_url = None
    return {
        "objectid": oid,
        "scan_id": _int(attrs.get("Scan_Id")),
        "map_name": attrs.get("Map_Name"),
        "state": attrs.get("State"),
        "scale": int(scale),
        "base_year": base,
        "revision_year": revision if revision and revision != base else None,
        "imprint_year": _int(attrs.get("Imprint_Year")),
        "bounds": {"north": attrs.get("N_Lat"), "south": attrs.get("S_Lat"),
                   "west": attrs.get("W_Long"), "east": attrs.get("E_Long")},
        "effective_year": effective,
        "date_status": date_status,
        "label": label,
        "citation": attrs.get("Citation") if isinstance(attrs.get("Citation"), str) else None,
        "source_url": source_url,
    }


def dedupe(records):
    best = {}
    for rec in records:
        key = (rec["map_name"], rec["scale"], rec["base_year"], rec["effective_year"])
        cur = best.get(key)
        if cur is None or (rec["objectid"] < cur["objectid"]):
            best[key] = rec
    return list(best.values())


def order_editions(records):
    dated = [r for r in records if r["date_status"] == "ok"]
    undated = [r for r in records if r["date_status"] != "ok"]
    dated.sort(key=lambda r: (r["effective_year"], r["base_year"], r["objectid"]))
    return dated, undated


def coverage(lon, lat, fetch=fetch_json):
    if not geo.valid_lonlat(lon, lat):
        raise ValueError("coordinates outside supported range")
    params = {
        "f": "json", "geometry": "%.6f,%.6f" % (lon, lat), "geometryType": "esriGeometryPoint",
        "inSR": 4326, "spatialRel": "esriSpatialRelIntersects",
        "where": "Category=1 AND Map_Scale<=%d" % MAX_SCALE,
        "outFields": OUT_FIELDS, "returnGeometry": "false",
        "orderByFields": "DateCurrent", "resultRecordCount": 200,
    }
    data = fetch(SERVICE + "/query?" + urllib.parse.urlencode(params))
    feats = data.get("features") if isinstance(data, dict) else None
    if not isinstance(feats, list):
        raise SourceError("provider returned no feature list")
    if data.get("exceededTransferLimit"):
        raise SourceError("catalog result was truncated; choose a different point")
    raw = [normalize_record(f.get("attributes") or {}) for f in feats if isinstance(f, dict)]
    raw = [r for r in raw if r]
    unique = dedupe(raw)
    editions, undated = order_editions(unique)
    return {
        "editions": editions,
        "undated": undated,
        "raw_count": len(feats),
        "duplicates_removed": len(raw) - len(unique),
        "filters": "Category=1, scale <= 1:%d, deduplicated by sheet, base year and revision year" % MAX_SCALE,
    }


def fetch_edition(objectid, fetch=fetch_json):
    params = {"f": "json", "objectIds": str(objectid), "outFields": OUT_FIELDS, "returnGeometry": "false"}
    data = fetch(SERVICE + "/query?" + urllib.parse.urlencode(params))
    feats = data.get("features") if isinstance(data, dict) else None
    if not feats:
        raise SourceError("raster ID not found in provider catalog")
    rec = normalize_record(feats[0].get("attributes") or {})
    if rec is None or rec["objectid"] != objectid:
        raise SourceError("raster ID is not an accepted topographic edition")
    return rec


def export_bbox(lon, lat, span, width):
    height = round(width * 0.75)
    half_h = span * 0.75
    bbox = (lon - span, lat - half_h, lon + span, lat + half_h)
    return bbox, height


def export_crop(objectid, lon, lat, span, width, fetch=fetch_json, get_bytes=fetch_bytes):
    if not geo.valid_lonlat(lon, lat):
        raise ValueError("coordinates outside supported range")
    bbox, height = export_bbox(lon, lat, span, width)
    params = {
        "f": "json", "bbox": ",".join("%.6f" % v for v in bbox), "bboxSR": 4326, "imageSR": 3857,
        "size": "%d,%d" % (width, height), "format": "png", "interpolation": "RSP_NearestNeighbor",
        "mosaicRule": json.dumps({"mosaicMethod": "esriMosaicLockRaster", "lockRasterIds": [objectid]}),
    }
    exported = fetch(SERVICE + "/exportImage?" + urllib.parse.urlencode(params))
    href = exported.get("href") if isinstance(exported, dict) else None
    extent = exported.get("extent") if isinstance(exported, dict) else None
    if not isinstance(href, str) or urllib.parse.urlsplit(href).hostname != "historical1.arcgis.com":
        raise SourceError("provider returned an untrusted image location")
    if not geo.valid_extent(extent):
        raise SourceError("provider returned no usable extent")
    if exported.get("width") != width or exported.get("height") != height:
        raise SourceError("provider returned unexpected image dimensions")
    png = get_bytes(href, MAX_PNG_BYTES)
    if not png.startswith(PNG_MAGIC):
        raise SourceError("provider image was not a PNG")
    return {
        "png": png,
        "sha256": hashlib.sha256(png).hexdigest(),
        "width": width,
        "height": height,
        "extent": {k: float(extent[k]) for k in ("xmin", "ymin", "xmax", "ymax")},
        "requested_bbox": list(bbox),
    }


def persist_crop(cache_dir, edition, crop, lon, lat):
    annotate_coverage(edition, crop["extent"], lon, lat)
    crops = os.path.join(cache_dir, "crops")
    os.makedirs(crops, exist_ok=True)
    sha = crop["sha256"]
    png_path = os.path.join(crops, sha + ".png")
    json_path = os.path.join(crops, sha + ".json")
    if not os.path.exists(png_path):
        with open(png_path + ".tmp", "wb") as fh:
            fh.write(crop["png"])
        os.replace(png_path + ".tmp", png_path)
    prov = {
        "edition": edition,
        "crop_sha256": sha,
        "width": crop["width"],
        "height": crop["height"],
        "extent_3857": crop["extent"],
        "requested_bbox_4326": crop["requested_bbox"],
        "request_center": [lon, lat],
        "retrieved_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "provider": "USGS Historical Topographic Maps ImageServer (ArcGIS), locked to one raster ID",
    }
    with open(json_path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(prov, fh, indent=2)
    os.replace(json_path + ".tmp", json_path)
    return prov


def annotate_coverage(edition, extent, lon, lat):
    bounds = edition.get("bounds") or {}
    if not all(isinstance(bounds.get(k), (int, float)) and math.isfinite(bounds[k])
               for k in ("north", "south", "west", "east")):
        edition["coverage_note"] = "Source sheet bounds are unavailable; completeness has not been verified."
        return
    if not (bounds["west"] <= lon <= bounds["east"] and bounds["south"] <= lat <= bounds["north"]):
        raise SourceError("the selected sheet does not cover this point")
    corners = geo.corners_lonlat(extent)
    if any(not (bounds["west"] <= x <= bounds["east"] and bounds["south"] <= y <= bounds["north"]) for x, y in corners):
        edition["coverage_note"] = "The crop crosses the source sheet boundary. Blank or clipped areas cannot support a non-detection."


def geocode(address, fetch=fetch_json):
    params = {"address": address, "benchmark": "Public_AR_Current", "format": "json"}
    data = fetch(CENSUS + "?" + urllib.parse.urlencode(params))
    matches = (((data or {}).get("result") or {}).get("addressMatches")) if isinstance(data, dict) else None
    out = []
    for m in matches or []:
        c = m.get("coordinates") or {}
        lon, lat = c.get("x"), c.get("y")
        if geo.valid_lonlat(lon, lat) and isinstance(m.get("matchedAddress"), str):
            out.append({"label": m["matchedAddress"][:200], "lon": lon, "lat": lat})
    return out[:5]
