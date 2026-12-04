import math

EARTH_RADIUS = 6378137.0
LON_RANGE = (-179.9, -64.0)
LAT_RANGE = (17.0, 72.0)


def lonlat_to_mercator(lon, lat):
    x = math.radians(lon) * EARTH_RADIUS
    y = math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) * EARTH_RADIUS
    return x, y


def mercator_to_lonlat(x, y):
    lon = math.degrees(x / EARTH_RADIUS)
    lat = math.degrees(2 * math.atan(math.exp(y / EARTH_RADIUS)) - math.pi / 2)
    return lon, lat


def pixel_to_world(px, py, extent, width, height):
    x = extent["xmin"] + (px / width) * (extent["xmax"] - extent["xmin"])
    y = extent["ymax"] - (py / height) * (extent["ymax"] - extent["ymin"])
    return x, y


def world_to_pixel(x, y, extent, width, height):
    px = (x - extent["xmin"]) / (extent["xmax"] - extent["xmin"]) * width
    py = (extent["ymax"] - y) / (extent["ymax"] - extent["ymin"]) * height
    return px, py


def corners_lonlat(extent):
    tl = mercator_to_lonlat(extent["xmin"], extent["ymax"])
    tr = mercator_to_lonlat(extent["xmax"], extent["ymax"])
    br = mercator_to_lonlat(extent["xmax"], extent["ymin"])
    bl = mercator_to_lonlat(extent["xmin"], extent["ymin"])
    return [list(tl), list(tr), list(br), list(bl)]


def valid_extent(extent):
    if not isinstance(extent, dict):
        return False
    try:
        vals = [float(extent[k]) for k in ("xmin", "ymin", "xmax", "ymax")]
    except (KeyError, TypeError, ValueError):
        return False
    return all(math.isfinite(v) for v in vals) and vals[0] < vals[2] and vals[1] < vals[3]


def valid_lonlat(lon, lat):
    if isinstance(lon, bool) or isinstance(lat, bool):
        return False
    if not isinstance(lon, (int, float)) or not isinstance(lat, (int, float)):
        return False
    if not (math.isfinite(lon) and math.isfinite(lat)):
        return False
    return LON_RANGE[0] <= lon <= LON_RANGE[1] and LAT_RANGE[0] <= lat <= LAT_RANGE[1]


def haversine_m(lon1, lat1, lon2, lat2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371008.8 * math.asin(math.sqrt(a))
