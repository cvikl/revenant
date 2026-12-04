# Map finder design

- Search goes through the server geocoder. The client never loads a client-supplied URL.
- Auto-recenter runs only when the geocoder returns one unique result.
- Multiple and empty results render as separate states in the compact search panel.
- Crop requests use EPSG:3857 output and the extent returned by the export for pixel conversion.
- Top bar keeps the Revenant logo, the compact search and the Source button.
- Map canvas fills the screen. The backdrop is neutral, with attribution visible.
