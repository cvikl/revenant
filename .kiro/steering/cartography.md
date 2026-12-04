# Cartography rules

- `Year` in the USGS catalog is the base year, not necessarily the observation year. Show base year plus photorevision year, for example "1961 base · 1980 photorevision".
- Duplicate scans and prints are not distinct editions. Deduplicate by sheet name, scale, base year and revision year, keeping the lowest OBJECTID.
- Reject or flag records without a resolvable date. Use `Date_On_Map` when `Year` is null.
- Catalog filter: Category=1 and Map_Scale <= 62500.
- Export crops with EPSG:3857 output and a `esriMosaicLockRaster` rule locked to one OBJECTID. Never use the service mosaic.
- Use the extent returned by the export, not the requested bbox, for pixel and world conversion. Pixel row 0 is the northern edge.
- MapLibre image corners are top-left, top-right, bottom-right, bottom-left, as lon/lat.
- Blank areas, sheet edges and legends are missing evidence, never negative results.
- A label position is not the feature position. Do not turn a label box into a footprint.
- Use geodesic distance for user-facing distances. EPSG:3857 distances are not ground distances.
- Census coordinates are approximate and are not property boundaries.
