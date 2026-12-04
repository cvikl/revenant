"""Read-only historic-maps tools, shared by the MCP stdio server and direct in-process calls.

Two tools exist: coverage (which USGS editions cover a point) and edition_metadata
(catalog fields for one raster ID). Neither exports imagery, geocodes, or calls a model.
Both only contact PROVIDER_HOST.
"""
import math
import urllib.parse

from . import catalog, geo

PROVIDER_HOST = "historical1.arcgis.com"
PROVIDER_LABEL = "USGS Historical Topographic Maps via ArcGIS ImageServer"
MAX_OBJECTID = 100_000_000


class ToolError(Exception):
    """A tool failed. The message is safe to show to the caller."""


class InvalidArguments(ToolError):
    pass


def provider_fetch(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname != PROVIDER_HOST:
        raise catalog.SourceError("host not allowed for historic-maps tools")
    return catalog.fetch_json(url)


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _check_args(arguments, names):
    if not isinstance(arguments, dict):
        raise InvalidArguments("arguments must be an object")
    extra = sorted(set(arguments) - set(names))
    if extra:
        raise InvalidArguments("unknown argument: %s" % ", ".join(str(e)[:40] for e in extra))
    missing = [n for n in names if n not in arguments]
    if missing:
        raise InvalidArguments("missing argument: %s" % ", ".join(missing))


def coverage(arguments, fetch=provider_fetch):
    _check_args(arguments, ("lon", "lat"))
    lon, lat = arguments["lon"], arguments["lat"]
    if not (_number(lon) and _number(lat)):
        raise InvalidArguments("lon and lat must be finite numbers")
    if not geo.valid_lonlat(lon, lat):
        raise InvalidArguments("coordinates are outside the supported United States range")
    try:
        result = catalog.coverage(float(lon), float(lat), fetch)
    except catalog.SourceError as e:
        raise ToolError("USGS catalog: %s" % e)
    result["query"] = {"lon": float(lon), "lat": float(lat)}
    result["provider"] = PROVIDER_LABEL
    return result


def edition_metadata(arguments, fetch=provider_fetch):
    _check_args(arguments, ("objectid",))
    oid = arguments["objectid"]
    if not isinstance(oid, int) or isinstance(oid, bool) or not 1 <= oid <= MAX_OBJECTID:
        raise InvalidArguments("objectid must be a positive integer")
    try:
        edition = catalog.fetch_edition(oid, fetch)
    except catalog.SourceError as e:
        raise ToolError("USGS catalog: %s" % e)
    return {"edition": edition, "provider": PROVIDER_LABEL}


TOOLS = {
    "coverage": {
        "description": (
            "List USGS historical topographic map editions (Category=1, scale 1:62,500 or larger) whose sheet "
            "covers a US point, deduplicated by sheet name, scale, base year and revision year, with the "
            "catalog base year and photorevision year. Catalog metadata only: no imagery and no map readings."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "lon": {"type": "number", "description": "Longitude in degrees, WGS84."},
                "lat": {"type": "number", "description": "Latitude in degrees, WGS84."},
            },
            "required": ["lon", "lat"],
            "additionalProperties": False,
        },
        "handler": coverage,
    },
    "edition_metadata": {
        "description": (
            "Return catalog metadata for one USGS historical topographic map raster ID (OBJECTID): sheet name, "
            "scale, base year, revision year, sheet bounds and provider source link. Metadata only."),
        "inputSchema": {
            "type": "object",
            "properties": {"objectid": {"type": "integer", "minimum": 1, "maximum": MAX_OBJECTID,
                                        "description": "Raster ID (OBJECTID) from the coverage tool."}},
            "required": ["objectid"],
            "additionalProperties": False,
        },
        "handler": edition_metadata,
    },
}


def call(name, arguments, fetch=provider_fetch):
    tool = TOOLS.get(name)
    if tool is None:
        raise ToolError("unknown tool")
    return tool["handler"](arguments, fetch)
