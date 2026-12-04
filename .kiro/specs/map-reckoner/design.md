# Map reckoner design

- Input is one earlier feature reference plus two later edition checks with their crops.
- Each check records state: model_reading, no_supported_detection or unresolved.
- A label position is not a feature footprint. Geometry is stored with properties that say it is an approximate label point.
- Legend areas are masked from evidence before any reading is counted.
- Uncertainty is shown as the model's low, medium or high value, with the note that it is not calibrated accuracy.
- Result text is "map-change candidate", never "vanished" or "gone".
