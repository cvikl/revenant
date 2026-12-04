# Product

Revenant shows what a vision model read on historical USGS topographic maps around a US location, edition by edition, with the original crop as evidence.

- Call the experience "map history" or "map readings". Do not call it detection of hazards, contamination, safety or disappearance.
- Supported feature classes in the schema: quarry_gravel_pit, mine, cemetery, oil_gas_well. Only advertise a class once it has been measured. Nothing has been measured yet.
- `candidate_vanished` means a map-change candidate for one selected earlier feature. It requires low-uncertainty earlier evidence and explicit non-detections in two distinct later usable editions. Never turn it into a physical-disappearance claim. Both saved and live paired reviews are implemented for seeded locations.
- Model is Gemini through the server. Bedrock was the original proposal and was not verified. Document this architecture change in technical and submission documentation.
- Locations are approximate exploration centers, not addresses or park boundaries.
- No hosted demo or benchmark exists. Do not write copy that implies one. Check the submission folder for current local video assets.
