import argparse
import datetime
import hashlib
import json
import math
import mimetypes
import os
import re
import sys
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import catalog, comparison, contract, geo, mcp_client
from .gemini import GeminiReader
from .limits import ClientResolver, ConfigError, Limiter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAX_BODY = 2048
DET_RE = re.compile(r"^d[0-9]{1,3}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
CROP_FILE_RE = re.compile(r"^[a-z0-9-]{1,64}\.png$")
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self' blob:; worker-src 'self' blob:; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
}


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 100_000_000


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class App:
    def __init__(self, dist_dir, seed_dir, cache_dir, max_model_calls=50, model_cooldown=10.0,
                 reader=None, limiter=None, fetch_json=None, fetch_bytes=None,
                 budget_path=None, trusted_proxies=(), mcp=None):
        self.dist_dir = os.path.abspath(dist_dir)
        self.seed_dir = os.path.abspath(seed_dir)
        self.cache_dir = os.path.abspath(cache_dir)
        self.reader = reader or GeminiReader()
        self.limiter = limiter or Limiter(
            {"model": model_cooldown, "crop": 2.0, "coverage": 1.0, "geocode": 1.0}, max_model_calls,
            budget_path=budget_path)
        self.clients = ClientResolver(trusted_proxies)
        self.mcp = mcp
        self.last_mcp_proof = None
        self.fetch_json = fetch_json or catalog.fetch_json
        self.fetch_bytes = fetch_bytes or catalog.fetch_bytes
        self.manifest = self._load_manifest()
        self.seed_files = {c["crop"]["file"] for loc in self.manifest["locations"] for c in loc["editions"]
                           if c.get("crop")}

    def _load_manifest(self):
        path = os.path.join(self.seed_dir, "manifest.json")
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {"locations": [], "generated_utc": None}

    def seed_edition(self, location_id, objectid):
        for loc in self.manifest["locations"]:
            if loc["id"] == location_id:
                for ed in loc["editions"]:
                    if ed["objectid"] == objectid and ed.get("crop"):
                        return ed
        return None

    def read_seed_png(self, name):
        if name not in self.seed_files or not CROP_FILE_RE.match(name):
            return None
        return self._read(os.path.join(self.seed_dir, "crops", name))

    def read_cache_png(self, sha):
        if not SHA_RE.match(sha):
            return None
        return self._read(os.path.join(self.cache_dir, "crops", sha + ".png"))

    @staticmethod
    def _read(path):
        try:
            with open(path, "rb") as fh:
                return fh.read()
        except OSError:
            return None

    def status(self):
        s = self.reader.status()
        s.update(self.limiter.snapshot())
        if not s["configured"]:
            blocked = "no_credential"
        elif not s["budget_available"]:
            blocked = "budget_unavailable"
        elif s["calls_remaining"] <= 0:
            blocked = "call_cap"
        else:
            blocked = None
        s["live_reading_enabled"] = blocked is None
        s["live_reading_blocked"] = blocked
        return s

    @staticmethod
    def refuse_model_call(refusal):
        """Maps a limiter refusal to an error. Any reason not listed still refuses."""
        if refusal == "cap":
            raise ApiError(429, "call_cap", "this server's model call cap has been reached")
        if refusal == "busy":
            raise ApiError(429, "busy", "two model calls are already running, try again shortly")
        raise ApiError(503, "budget_unavailable", "the model call budget cannot be verified, so no call was made")

    def do_geocode(self, client, query):
        address = (query.get("address") or [""])[0].strip()
        if not 3 <= len(address) <= 200:
            raise ApiError(400, "bad_request", "address must be 3 to 200 characters")
        self.rate(client, "geocode")
        try:
            matches = catalog.geocode(address, self.fetch_json)
        except catalog.SourceError as e:
            raise ApiError(502, "geocoder_unavailable", "Census geocoder: %s" % e)
        return {"matches": matches, "provider": "US Census Geocoder",
                "note": "Coordinates are approximate address locations, not property boundaries." if matches
                else "No match from the Census geocoder. Enter coordinates (lat, lon) or drop a map pin."}

    def do_coverage(self, client, query):
        try:
            lon = float((query.get("lon") or [""])[0])
            lat = float((query.get("lat") or [""])[0])
        except ValueError:
            raise ApiError(400, "bad_request", "lon and lat must be numbers")
        if not geo.valid_lonlat(lon, lat):
            raise ApiError(400, "out_of_range", "coordinates are outside the supported United States range")
        self.rate(client, "coverage")
        try:
            result = catalog.coverage(lon, lat, self.fetch_json)
        except catalog.SourceError as e:
            raise ApiError(502, "catalog_unavailable", "USGS catalog: %s" % e)
        result["query"] = {"lon": lon, "lat": lat}
        result["provider"] = "USGS Historical Topographic Maps via ArcGIS ImageServer"
        return result

    def mcp_status(self):
        if self.mcp is None:
            return {"enabled": False, "transport": None, "wire_protocol": False, "tools": [],
                    "last_proof": None, "disclosure": "The historic-maps tools are not enabled on this server."}
        out = dict(self.mcp.describe(), enabled=True, last_proof=self.last_mcp_proof)
        out["disclosure"] = (
            "Calls go through the historic-maps MCP server over stdio (JSON-RPC messages to a child process)."
            if out["wire_protocol"] else
            "Calls use the same tool functions inside this server process. No MCP messages are exchanged.")
        out["scope"] = "Coverage and edition metadata only. No imagery, no model calls."
        return out

    def _mcp_call(self, client, tool, arguments):
        if self.mcp is None:
            raise ApiError(404, "mcp_disabled", "the historic-maps tools are not enabled on this server")
        self.rate(client, "coverage")
        try:
            data, proof = self.mcp.call(tool, arguments)
        except mcp_client.McpToolFailure as e:
            raise ApiError(502, "tool_failed", "historic-maps %s: %s" % (tool, e))
        except mcp_client.McpError as e:
            raise ApiError(502, "mcp_unavailable", "historic-maps MCP: %s" % e)
        self.last_mcp_proof = proof
        return data, proof

    def do_mcp_coverage(self, client, query):
        try:
            lon = float((query.get("lon") or [""])[0])
            lat = float((query.get("lat") or [""])[0])
        except ValueError:
            raise ApiError(400, "bad_request", "lon and lat must be numbers")
        if not geo.valid_lonlat(lon, lat):
            raise ApiError(400, "out_of_range", "coordinates are outside the supported United States range")
        data, proof = self._mcp_call(client, "coverage", {"lon": lon, "lat": lat})
        return {"coverage": data, "mcp": proof}

    def do_mcp_edition(self, client, query):
        try:
            oid = int((query.get("objectid") or [""])[0])
        except ValueError:
            raise ApiError(400, "bad_request", "objectid must be a positive integer")
        if not _is_int(oid):
            raise ApiError(400, "bad_request", "objectid must be a positive integer")
        data, proof = self._mcp_call(client, "edition_metadata", {"objectid": oid})
        return {"edition": data["edition"], "provider": data["provider"], "mcp": proof}

    def do_crop(self, client, body):
        oid = body.get("objectid")
        lon, lat = body.get("lon"), body.get("lat")
        span = body.get("span", 0.012)
        width = body.get("width", 1600)
        if not (isinstance(oid, int) and not isinstance(oid, bool) and 1 <= oid <= 100_000_000):
            raise ApiError(400, "bad_request", "objectid must be a positive integer")
        if not geo.valid_lonlat(lon, lat):
            raise ApiError(400, "out_of_range", "coordinates are outside the supported United States range")
        if isinstance(span, bool) or not isinstance(span, (int, float)) or not 0.004 <= span <= 0.03:
            raise ApiError(400, "bad_request", "span must be between 0.004 and 0.03 degrees")
        if isinstance(width, bool) or not isinstance(width, int) or not 400 <= width <= 1600:
            raise ApiError(400, "bad_request", "width must be an integer between 400 and 1600")
        self.rate(client, "crop")
        try:
            edition = catalog.fetch_edition(oid, self.fetch_json)
            crop = catalog.export_crop(oid, lon, lat, float(span), width, self.fetch_json, self.fetch_bytes)
            prov = catalog.persist_crop(self.cache_dir, edition, crop, lon, lat)
        except catalog.SourceError as e:
            raise ApiError(502, "crop_unavailable", "USGS raster export: %s" % e)
        return {
            "edition": edition,
            "crop": {
                "url": "/api/cache/crop/%s.png" % crop["sha256"],
                "sha256": crop["sha256"], "width": crop["width"], "height": crop["height"],
                "extent": crop["extent"], "corners": geo.corners_lonlat(crop["extent"]),
                "retrieved_utc": prov["retrieved_utc"],
            },
        }

    def do_reread(self, client, body):
        source = body.get("source")
        if source == "seed":
            loc_id, oid = body.get("location_id"), body.get("objectid")
            if not isinstance(loc_id, str) or not isinstance(oid, int) or isinstance(oid, bool):
                raise ApiError(400, "bad_request", "location_id and objectid are required")
            ed = self.seed_edition(loc_id, oid)
            if ed is None:
                raise ApiError(404, "not_found", "no such seeded edition")
            png = self.read_seed_png(ed["crop"]["file"])
            sha = ed["crop"]["sha256"]
        elif source == "cache":
            sha = body.get("crop_id")
            if not isinstance(sha, str) or not SHA_RE.match(sha):
                raise ApiError(400, "bad_request", "crop_id must be a 64-character hex digest")
            png = self.read_cache_png(sha)
        else:
            raise ApiError(400, "bad_request", "source must be 'seed' or 'cache'")
        if png is None:
            raise ApiError(404, "not_found", "crop is not available")
        if hashlib.sha256(png).hexdigest() != sha:
            raise ApiError(500, "integrity", "crop bytes do not match the recorded hash")
        if not self.reader.status()["configured"]:
            raise ApiError(503, "model_unconfigured", "no model credential is configured on this server")
        self.rate(client, "model")
        refusal = self.limiter.reserve_model_call()
        if refusal is not None:
            self.refuse_model_call(refusal)
        try:
            reading = self.reader.read(png)
        finally:
            self.limiter.release_model_call()
        reading["crop_sha256"] = sha
        self._persist_reading(sha, reading)
        return {"reading": reading}

    def do_compare(self, client, body):
        loc_id, earlier_id = body.get("location_id"), body.get("earlier_objectid")
        det_id, later_ids = body.get("detection_id"), body.get("later_objectids")
        if not isinstance(loc_id, str) or not DET_RE.match(det_id if isinstance(det_id, str) else ""):
            raise ApiError(400, "bad_request", "location_id and detection_id are required")
        if not _is_int(earlier_id):
            raise ApiError(400, "bad_request", "earlier_objectid must be an integer")
        if not (isinstance(later_ids, list) and len(later_ids) == 2 and all(_is_int(i) for i in later_ids)):
            raise ApiError(400, "bad_request", "later_objectids must be exactly two integers")
        if len(set(later_ids)) != 2 or earlier_id in later_ids:
            raise ApiError(400, "bad_request", "later_objectids must be two different editions, neither the earlier one")
        loc = next((l for l in self.manifest["locations"] if l["id"] == loc_id), None)
        if loc is None:
            raise ApiError(404, "not_found", "no such seeded location")
        by_id = {e["objectid"]: e for e in loc["editions"]}
        earlier = by_id.get(earlier_id)
        laters = [by_id.get(i) for i in later_ids]
        if earlier is None or any(l is None for l in laters):
            raise ApiError(404, "not_found", "edition is not in this seeded location")
        reading = earlier.get("reading") or {}
        det = next((d for d in reading.get("detections", []) if d["id"] == det_id), None)
        if reading.get("state") != "model_reading" or det is None:
            raise ApiError(404, "not_found", "no such saved detection on the earlier edition")
        if det.get("uncertainty") != "low":
            raise ApiError(422, "not_comparable", "the earlier detection must have low model uncertainty")
        group = [earlier] + laters
        for ed in group:
            if not ed.get("crop") or ed.get("coverage_note"):
                raise ApiError(422, "not_comparable", "every edition needs a usable crop with no coverage warning")
        if not earlier.get("effective_year") or any(not l.get("effective_year") or l["effective_year"] <= earlier["effective_year"] for l in laters):
            raise ApiError(422, "not_comparable", "both later editions must have a later effective date")
        for attr, msg in (("effective_year", "dates"), ("scan_id", "scans")):
            vals = [ed.get(attr) for ed in group]
            if None in vals or len(set(vals)) != 3:
                raise ApiError(422, "not_comparable", "editions must have distinct %s" % msg)
        if len({ed["crop"]["sha256"] for ed in group}) != 3:
            raise ApiError(422, "not_comparable", "editions must have distinct crop hashes")
        e0 = earlier["crop"]
        for ed in laters:
            c = ed["crop"]
            same = all(math.isclose(c["extent"][k], e0["extent"][k], rel_tol=0, abs_tol=1e-6)
                       for k in ("xmin", "ymin", "xmax", "ymax"))
            if not same or (c["width"], c["height"]) != (e0["width"], e0["height"]):
                raise ApiError(422, "not_comparable", "crops must share the same EPSG:3857 extent and size")
        pngs = []
        for ed in group:
            data = self.read_seed_png(ed["crop"]["file"])
            if data is None or not data.startswith(catalog.PNG_MAGIC) or hashlib.sha256(data).hexdigest() != ed["crop"]["sha256"]:
                raise ApiError(500, "integrity", "a stored crop does not match its recorded hash")
            pngs.append(data)
        if not self.reader.status()["configured"]:
            raise ApiError(503, "model_unconfigured", "no model credential is configured on this server")
        self.rate(client, "model")
        budget = self.limiter.snapshot()
        if not budget["budget_available"]:
            self.refuse_model_call("budget_unavailable")
        if budget["calls_remaining"] < 2:
            raise ApiError(429, "call_cap", "fewer than two model calls remain under this server's cap")
        checks = []
        for ed, png in zip(laters, pngs[1:]):
            refusal = self.limiter.reserve_model_call()
            if refusal is not None:
                why = {"cap": "call cap reached", "busy": "model capacity busy"}.get(
                    refusal, "call budget could not be verified")
                outcome = dict(contract.unresolved_check("model call not made: " + why),
                    finish_reason=None, read_utc=None, elapsed_seconds=0,
                    model=self.reader.status()["model"], prompt_version=None)
            else:
                try:
                    outcome = self.reader.compare(pngs[0], png, det)
                finally:
                    self.limiter.release_model_call()
            checks.append({
                "status": outcome["status"],
                "earlier_label": det.get("label"),
                "later_label": outcome["later_label"],
                "later_box": outcome["later_box"],
                "explanation": outcome["explanation"],
                "limitation": outcome["limitation"],
                "objectid": ed["objectid"],
                "label": ed["label"],
                "scan_id": ed["scan_id"],
                "effective_year": ed["effective_year"],
                "earlier_sha256": e0["sha256"],
                "later_sha256": ed["crop"]["sha256"],
                "finish_reason": outcome.get("finish_reason"),
                "model": outcome.get("model"),
                "prompt_version": outcome.get("prompt_version"),
                "read_utc": outcome.get("read_utc"),
                "elapsed_seconds": outcome.get("elapsed_seconds"),
                "source_url": ed.get("source_url"),
                "coverage_note": None,
            })
        summary_earlier = {"crop_sha256": e0["sha256"], "effective_year": earlier["effective_year"],
                           "scan_id": earlier.get("scan_id"),
                           "coverage_note": earlier.get("coverage_note")}
        review = {
            "earlier_objectid": earlier_id,
            "detection_id": det_id,
            "earlier_detection": det,
            "earlier_reading": {k: reading.get(k) for k in ("origin", "model", "prompt_version", "read_utc")},
            "scope": "Only the selected earlier feature is compared; other features of the same class may remain elsewhere in these crops.",
            "origin": "live",
            "created_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "checks": checks,
            "summary": comparison.summarize(summary_earlier, det, checks),
        }
        self._persist_comparison(loc_id, review)
        return {"review": review}

    def _persist_comparison(self, loc_id, review):
        try:
            d = os.path.join(self.cache_dir, "comparisons")
            os.makedirs(d, exist_ok=True)
            name = "%s-%s-%d-%s.json" % (review["created_utc"].replace(":", ""), loc_id,
                                          review["earlier_objectid"], review["detection_id"])
            with open(os.path.join(d, name), "w", encoding="utf-8") as fh:
                json.dump(review, fh, indent=2)
        except OSError:
            pass

    def _persist_reading(self, sha, reading):
        try:
            d = os.path.join(self.cache_dir, "readings")
            os.makedirs(d, exist_ok=True)
            stamp = (reading.get("read_utc") or "unknown").replace(":", "")
            with open(os.path.join(d, "%s-%s.json" % (sha[:16], stamp)), "w", encoding="utf-8") as fh:
                json.dump(reading, fh, indent=2)
        except OSError:
            pass

    def rate(self, client, kind):
        ok, wait = self.limiter.check(client, kind)
        if not ok:
            raise ApiError(429, "cooldown", "please wait %.0f seconds before repeating this request" % max(wait, 1))


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "Revenant/0.1"
        protocol_version = "HTTP/1.1"

        def setup(self):
            super().setup()
            self.connection.settimeout(30)

        def log_message(self, fmt, *args):
            sys.stderr.write("%s %s\n" % (self.command, urllib.parse.urlsplit(self.path).path))

        def client(self):
            return app.clients.resolve(self.client_address[0], self.headers.get_all("X-Forwarded-For"))

        def send_bytes(self, status, data, ctype, extra=None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            for k, v in SECURITY_HEADERS.items():
                self.send_header(k, v)
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def send_json(self, status, obj):
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_bytes(status, data, "application/json; charset=utf-8", {"Cache-Control": "no-store"})

        def fail(self, e):
            self.send_json(e.status, {"error": {"code": e.code, "message": e.message}})

        def read_body(self):
            if "json" not in (self.headers.get("Content-Type") or ""):
                raise ApiError(415, "unsupported_media_type", "send application/json")
            try:
                n = int(self.headers.get("Content-Length") or "")
            except ValueError:
                raise ApiError(411, "length_required", "Content-Length is required")
            if n < 0 or n > MAX_BODY:
                raise ApiError(413, "too_large", "request body must be at most %d bytes" % MAX_BODY)
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8"))
            except ValueError:
                raise ApiError(400, "bad_json", "body is not valid JSON")
            if not isinstance(body, dict):
                raise ApiError(400, "bad_json", "body must be a JSON object")
            return body

        def do_GET(self):
            self.route("GET")

        def do_HEAD(self):
            self.route("GET")

        def do_POST(self):
            self.route("POST")

        def route(self, method):
            try:
                parts = urllib.parse.urlsplit(self.path)
                path = parts.path
                query = urllib.parse.parse_qs(parts.query, max_num_fields=10)
                if path.startswith("/api/"):
                    self.api(method, path, query)
                elif method == "GET":
                    self.static(path)
                else:
                    raise ApiError(405, "method_not_allowed", "method not allowed")
            except ApiError as e:
                self.fail(e)
            except Exception:
                self.fail(ApiError(500, "internal", "internal error"))

        def api(self, method, path, query):
            if method == "GET" and path == "/api/status":
                return self.send_json(200, app.status())
            if method == "GET" and path == "/api/seed/manifest":
                return self.send_json(200, app.manifest)
            if method == "GET" and path.startswith("/api/seed/crop/"):
                data = app.read_seed_png(path.rsplit("/", 1)[1])
                return self.png(data)
            if method == "GET" and path.startswith("/api/cache/crop/") and path.endswith(".png"):
                data = app.read_cache_png(path.rsplit("/", 1)[1][:-4])
                return self.png(data)
            if method == "GET" and path == "/api/mcp/status":
                return self.send_json(200, app.mcp_status())
            if method == "GET" and path == "/api/mcp/coverage":
                return self.send_json(200, app.do_mcp_coverage(self.client(), query))
            if method == "GET" and path == "/api/mcp/edition":
                return self.send_json(200, app.do_mcp_edition(self.client(), query))
            if method == "GET" and path == "/api/geocode":
                return self.send_json(200, app.do_geocode(self.client(), query))
            if method == "GET" and path == "/api/coverage":
                return self.send_json(200, app.do_coverage(self.client(), query))
            if method == "POST" and path == "/api/crop":
                return self.send_json(200, app.do_crop(self.client(), self.read_body()))
            if method == "POST" and path == "/api/compare":
                return self.send_json(200, app.do_compare(self.client(), self.read_body()))
            if method == "POST" and path == "/api/reread":
                return self.send_json(200, app.do_reread(self.client(), self.read_body()))
            raise ApiError(404, "not_found", "unknown API route")

        def png(self, data):
            if data is None:
                raise ApiError(404, "not_found", "image not available")
            self.send_bytes(200, data, "image/png", {"Cache-Control": "public, max-age=3600"})

        def static(self, path):
            if not os.path.isdir(app.dist_dir):
                raise ApiError(503, "not_built", "frontend not built: run npm run build")
            rel = urllib.parse.unquote(path).lstrip("/")
            target = os.path.realpath(os.path.join(app.dist_dir, rel))
            inside = target == app.dist_dir or target.startswith(app.dist_dir + os.sep)
            if not inside or not os.path.isfile(target):
                if "." in os.path.basename(rel):
                    raise ApiError(404, "not_found", "not found")
                target = os.path.join(app.dist_dir, "index.html")
                if not os.path.isfile(target):
                    raise ApiError(503, "not_built", "frontend not built: run npm run build")
            ctype = mimetypes.guess_type(target)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            with open(target, "rb") as fh:
                data = fh.read()
            cache = "public, max-age=31536000, immutable" if "/assets/" in target else "no-cache"
            self.send_bytes(200, data, ctype, {"Cache-Control": cache})

    return Handler


def build_server(host, port, app):
    srv = ThreadingHTTPServer((host, port), make_handler(app))
    srv.daemon_threads = True
    return srv


def make_mcp(mode):
    if mode == "stdio":
        return mcp_client.StdioMcpClient()
    if mode == "direct":
        return mcp_client.DirectTools()
    if mode == "off":
        return None
    raise ConfigError("mcp mode must be stdio, direct or off")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m server", description="Revenant local server")
    ap.add_argument("--host", default=os.environ.get("REVENANT_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("REVENANT_PORT", "8000")))
    ap.add_argument("--max-model-calls", type=int, default=int(os.environ.get("REVENANT_MAX_MODEL_CALLS", "50")))
    ap.add_argument("--model-cooldown", type=float, default=float(os.environ.get("REVENANT_MODEL_COOLDOWN", "10")))
    ap.add_argument("--budget-path", default=os.environ.get("REVENANT_BUDGET_PATH") or None,
                    help="JSON file that keeps the model call count across restarts; without it the count is per process")
    ap.add_argument("--trusted-proxy", action="append",
                    default=[p for p in os.environ.get("REVENANT_TRUSTED_PROXIES", "").split(",") if p.strip()],
                    help="IP or CIDR of a reverse proxy whose X-Forwarded-For is trusted (repeatable)")
    ap.add_argument("--mcp", choices=("stdio", "direct", "off"), default=os.environ.get("REVENANT_MCP", "stdio"),
                    help="how /api/mcp/* reaches the historic-maps tools: stdio MCP child process, "
                         "direct in-process calls (no MCP messages), or off")
    ap.add_argument("--cache-dir", default=os.environ.get("REVENANT_CACHE_DIR", os.path.join(ROOT, ".cache")))
    args = ap.parse_args(argv)
    try:
        app = App(os.path.join(ROOT, "dist"), os.path.join(ROOT, "seed"), args.cache_dir,
                  args.max_model_calls, args.model_cooldown,
                  budget_path=args.budget_path, trusted_proxies=args.trusted_proxy,
                  mcp=make_mcp(args.mcp))
    except ConfigError as e:
        print("configuration error: %s" % e, file=sys.stderr)
        return 2
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("warning: listening on %s; live model calls are guarded only by the built-in caps" % args.host,
              file=sys.stderr)
        if not args.trusted_proxy:
            print("note: no trusted proxy configured; clients behind a reverse proxy share one cooldown",
                  file=sys.stderr)
    if not args.budget_path:
        print("note: no budget path; the model call count resets when this process restarts", file=sys.stderr)
    srv = build_server(args.host, args.port, app)
    st = app.status()
    print("historic-maps tools: %s" % ("off" if app.mcp is None else app.mcp.describe()["transport"]))
    print("Revenant on http://%s:%d  model=%s credential=%s" % (
        args.host, srv.server_address[1], st["model"], "configured" if st["configured"] else "missing"))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        if app.mcp is not None:
            app.mcp.close()
    return 0
